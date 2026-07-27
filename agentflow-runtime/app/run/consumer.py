import asyncio
import logging
import os
import socket
import uuid
from collections.abc import Mapping, Sequence

from pydantic import ValidationError
from redis.asyncio import Redis
from redis.exceptions import ResponseError

from app.config import Settings
from app.executor.models import ExecutorStartDecision, StepExecutionDecision
from app.executor.service import ExecutorService
from app.planner.contracts import PlanningDecision
from app.planner.service import PlannerService
from app.run.models import RunStartDecision
from app.run.service import RunStartService
from app.run.stream_key import build_run_stream_key, parse_tenant_from_run_stream_key
from app.schemas import RunDispatchMessage

LOGGER = logging.getLogger(__name__)

_RENEW_PENDING_MESSAGE_SCRIPT = """
local pending = redis.call(
    'XPENDING', KEYS[1], ARGV[1], ARGV[3], ARGV[3], 1, ARGV[2]
)
if #pending == 0 then
    return 0
end
local claimed = redis.call(
    'XCLAIM', KEYS[1], ARGV[1], ARGV[2], 0, ARGV[3], 'JUSTID'
)
return #claimed
"""


class RedisRunConsumer:
    """
    通过 Redis Consumer Group 消费租户隔离的 Run 投递消息。

    消费者只在 Executor 已启动、重复投递已完成、不可恢复失败已落库或消息被判定为永久非法时
    ACK。数据库和模型服务等临时故障不会 ACK，消息会留在 Pending Entries List 中并由
    XAUTOCLAIM 恢复。
    """

    def __init__(
        self,
        redis: Redis,
        start_service: RunStartService,
        planner_service: PlannerService,
        executor_service: ExecutorService,
        settings: Settings,
    ):
        """注入消息、状态机和执行服务，并创建当前 Runtime 实例的有界消息处理槽位。"""
        self._redis = redis
        self._start_service = start_service
        self._planner_service = planner_service
        self._executor_service = executor_service
        self._settings = settings
        self._stopping = asyncio.Event()
        self._consumer_name = settings.runtime_consumer_name or self._build_consumer_name()
        self._known_streams: set[str] = set()
        self._message_slots = asyncio.Semaphore(
            settings.runtime_consumer_concurrency
        )

    async def run(self) -> None:
        """持续发现租户 Stream，并处理新消息和其他实例遗留的超时 Pending 消息。"""
        while not self._stopping.is_set():
            try:
                processed = await self.consume_once()
                if not processed:
                    await self._wait(self._settings.runtime_consumer_scan_interval_seconds)
            except asyncio.CancelledError:
                raise
            except Exception as exception:
                LOGGER.warning(
                    "Runtime 消费循环发生可重试故障，failureType=%s",
                    exception.__class__.__name__,
                )
                await self._wait(self._settings.runtime_consumer_error_delay_seconds)

    async def stop(self) -> None:
        """通知空闲等待尽快结束；应用生命周期随后会取消可能阻塞的 Redis 读取。"""
        self._stopping.set()

    async def consume_once(self) -> bool:
        """
        执行一次发现、Pending 恢复和新消息读取。

        返回值只表示本轮是否看到消息，用于控制空队列时的扫描频率。
        """
        streams = await self._discover_streams()
        if not streams:
            return False

        for stream in streams:
            if stream not in self._known_streams:
                await self._ensure_group(stream)
                self._known_streams.add(stream)

        processed = False
        for stream in streams:
            recovered = await self._redis.xautoclaim(
                stream,
                self._settings.runtime_consumer_group,
                self._consumer_name,
                min_idle_time=self._settings.runtime_consumer_claim_idle_ms,
                start_id="0-0",
                count=self._settings.runtime_consumer_batch_size,
            )
            pending_messages = recovered[1] if len(recovered) > 1 else []
            if pending_messages:
                processed = True
                await self._process_records(((stream, pending_messages),))

        records = await self._redis.xreadgroup(
            self._settings.runtime_consumer_group,
            self._consumer_name,
            streams={stream: ">" for stream in streams},
            count=self._settings.runtime_consumer_batch_size,
            block=self._settings.runtime_consumer_block_ms,
        )
        if records:
            processed = True
            await self._process_records(records)
        return processed

    async def handle_message(
        self,
        stream: str,
        message_id: str,
        fields: Mapping[str, str],
    ) -> bool:
        """
        处理单条消息并返回是否已经 ACK。

        永久非法消息必须 ACK，否则会无限占用 Pending 队列；临时基础设施异常则保留待重试。
        """
        try:
            message = RunDispatchMessage.from_redis(fields)
        except ValidationError:
            LOGGER.warning(
                "拒绝格式非法的 Run 投递消息，messageId=%s",
                self._safe_log_identifier(message_id),
            )
            await self._ack(stream, message_id)
            return True

        actual_tenant_id = parse_tenant_from_run_stream_key(
            self._settings.run_dispatch_stream_prefix,
            stream,
        )
        expected_stream = build_run_stream_key(
            self._settings.run_dispatch_stream_prefix,
            message.tenant_id,
        )
        if actual_tenant_id is None or stream != expected_stream:
            LOGGER.warning(
                "拒绝租户 Stream 不匹配的 Run 投递消息，runId=%s，messageId=%s",
                self._safe_log_identifier(message.run_id),
                self._safe_log_identifier(message_id),
            )
            try:
                await self._start_service.record_rejection(
                    actual_tenant_id or message.tenant_id,
                    message.run_id,
                    "REDIS_STREAM",
                    "STREAM_TENANT_MISMATCH",
                )
            except Exception as exception:
                LOGGER.warning(
                    "租户边界拒绝审计暂时失败，将保留消息等待重试，runId=%s，failureType=%s",
                    self._safe_log_identifier(message.run_id),
                    exception.__class__.__name__,
                )
                return False
            await self._ack(stream, message_id)
            return True

        try:
            result = await self._start_service.start(
                message.tenant_id,
                message.run_id,
                "REDIS_STREAM",
            )
        except Exception as exception:
            LOGGER.warning(
                "Run 启动暂时失败，将保留消息等待重试，runId=%s，failureType=%s",
                self._safe_log_identifier(message.run_id),
                exception.__class__.__name__,
            )
            return False

        if result.decision in {
            RunStartDecision.STARTED,
            RunStartDecision.ALREADY_ACCEPTED,
        }:
            run_status = result.run_status
            if run_status == "PLANNING":
                try:
                    planning_result = await self._planner_service.plan(
                        message.tenant_id,
                        message.run_id,
                    )
                except Exception as exception:
                    LOGGER.warning(
                        "Run 规划暂时失败，将保留消息等待重试，runId=%s，failureType=%s",
                        self._safe_log_identifier(message.run_id),
                        exception.__class__.__name__,
                    )
                    return False

                if planning_result.decision not in {
                    PlanningDecision.PLAN_READY,
                    PlanningDecision.ALREADY_COMPLETED,
                    PlanningDecision.FAILED,
                }:
                    LOGGER.warning(
                        "Run 规划未形成可确认结果，消息将保留等待重试，runId=%s，decision=%s",
                        self._safe_log_identifier(message.run_id),
                        planning_result.decision.value,
                    )
                    return False
                run_status = planning_result.run_status

            if run_status == "PLAN_READY":
                try:
                    executor_result = await self._executor_service.start(
                        message.tenant_id,
                        message.run_id,
                    )
                except Exception as exception:
                    LOGGER.warning(
                        "Executor 启动暂时失败，将保留消息等待重试，runId=%s，failureType=%s",
                        self._safe_log_identifier(message.run_id),
                        exception.__class__.__name__,
                    )
                    return False

                if executor_result.decision not in {
                    ExecutorStartDecision.STARTED,
                    ExecutorStartDecision.ALREADY_STARTED,
                    ExecutorStartDecision.FAILED,
                }:
                    LOGGER.warning(
                        "Executor 启动未形成可确认结果，消息将保留等待重试，runId=%s，decision=%s",
                        self._safe_log_identifier(message.run_id),
                        executor_result.decision.value,
                    )
                    return False
                run_status = executor_result.run_status

            if run_status == "RUNNING":
                completed = await self._execute_steps(message.tenant_id, message.run_id)
                if not completed:
                    return False
            await self._ack(stream, message_id)
            return True

        LOGGER.warning(
            "Run 投递消息被永久拒绝并确认，runId=%s，decision=%s",
            self._safe_log_identifier(message.run_id),
            result.decision.value,
        )
        await self._ack(stream, message_id)
        return True

    async def _discover_streams(self) -> list[str]:
        """使用增量 SCAN 发现动态租户 Stream，避免阻塞 Redis 的 KEYS 命令。"""
        pattern = f"{self._settings.run_dispatch_stream_prefix}:*:run-dispatch"
        streams = [
            stream
            async for stream in self._redis.scan_iter(match=pattern, count=100)
            if parse_tenant_from_run_stream_key(
                self._settings.run_dispatch_stream_prefix,
                stream,
            )
            is not None
        ]
        return sorted(streams)

    async def _ensure_group(self, stream: str) -> None:
        """从 0-0 创建消费组，使组创建前已经发布的消息也不会被跳过。"""
        try:
            await self._redis.xgroup_create(
                stream,
                self._settings.runtime_consumer_group,
                id="0-0",
                mkstream=False,
            )
        except ResponseError as exception:
            if "BUSYGROUP" not in str(exception):
                raise

    async def _process_records(
        self,
        records: Sequence[tuple[str, Sequence[tuple[str, Mapping[str, str]]]]],
    ) -> None:
        """
        在有界并发内处理同批消息。

        长 Run 可能包含多个外部调用，不能让它串行阻塞其他租户。并发上限防止单实例无界创建任务；
        同一 Run 的重复消息仍由 PostgreSQL 行锁、步骤 claim_token 和 Tool 幂等键收敛。
        """
        tasks = [
            asyncio.create_task(
                self._process_record(stream, message_id, fields),
                name=f"run-record-{self._safe_log_identifier(message_id)}",
            )
            for stream, messages in records
            for message_id, fields in messages
        ]
        if tasks:
            await asyncio.gather(*tasks)

    async def _process_record(
        self,
        stream: str,
        message_id: str,
        fields: Mapping[str, str],
    ) -> None:
        """占用一个并发槽处理消息，并隔离单条消息的意外异常。"""
        async with self._message_slots:
            try:
                await self._handle_message_with_heartbeat(
                    stream,
                    message_id,
                    fields,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exception:
                LOGGER.warning(
                    "Run 消息处理发生可重试故障，消息保留在 Pending，"
                    "messageId=%s，failureType=%s",
                    self._safe_log_identifier(message_id),
                    exception.__class__.__name__,
                )

    async def _execute_steps(self, tenant_id: str, run_id: str) -> bool:
        """
        在一条已领取消息内连续推进有限个步骤。

        每轮都从 PostgreSQL 重新选择步骤，不复用内存计划。工具成功且 Run 仍为 RUNNING 时继续；
        可重试失败经过短暂退避后重新进入 Tool Gateway；等待审核和终态结果已经持久化，可以确认
        消息。达到本地操作上限时保留 Pending，让其他消费者后续从数据库事实继续恢复。
        """
        for operation_no in range(
            1,
            self._settings.runtime_consumer_max_operations_per_message + 1,
        ):
            try:
                step_result = await self._executor_service.execute_next_step(
                    tenant_id,
                    run_id,
                )
            except Exception as exception:
                LOGGER.warning(
                    "Executor 步骤推进暂时失败，将保留消息等待重试，"
                    "runId=%s，failureType=%s",
                    self._safe_log_identifier(run_id),
                    exception.__class__.__name__,
                )
                return False

            if step_result.decision == StepExecutionDecision.SUCCEEDED:
                if step_result.run_status == "RUNNING":
                    continue
                return True
            if step_result.decision == StepExecutionDecision.FAILED_RETRYABLE:
                LOGGER.info(
                    "步骤发生可重试失败，退避后继续，runId=%s，operationNo=%s",
                    self._safe_log_identifier(run_id),
                    operation_no,
                )
                await self._wait(self._settings.runtime_consumer_retry_delay_seconds)
                continue
            if step_result.decision in {
                StepExecutionDecision.FAILED_TERMINAL,
                StepExecutionDecision.WAITING_REVIEW,
            }:
                return True
            if step_result.decision in {
                StepExecutionDecision.IN_PROGRESS,
                StepExecutionDecision.NOT_FOUND,
                StepExecutionDecision.INVALID_STATE,
                StepExecutionDecision.NO_READY_STEP,
                StepExecutionDecision.SYNTHESIS_READY,
            }:
                if step_result.run_status in {
                    "SUCCEEDED",
                    "PARTIAL_SUCCEEDED",
                    "FAILED",
                    "CANCELED",
                    "TIMEOUT",
                }:
                    return True
                LOGGER.info(
                    "步骤暂时不能继续推进，消息保留在 Pending，runId=%s，decision=%s",
                    self._safe_log_identifier(run_id),
                    step_result.decision.value,
                )
                return False

        LOGGER.warning(
            "单条消息达到最大步骤操作次数，消息保留在 Pending，runId=%s，maxOperations=%s",
            self._safe_log_identifier(run_id),
            self._settings.runtime_consumer_max_operations_per_message,
        )
        return False

    async def _handle_message_with_heartbeat(
        self,
        stream: str,
        message_id: str,
        fields: Mapping[str, str],
    ) -> bool:
        """
        处理消息时持续刷新当前消费者的 Pending 空闲时间。

        续租使用 Lua 将“确认当前 owner”和“XCLAIM 刷新空闲时间”放在 Redis 单个原子操作中。
        如果消息已经不属于当前消费者或 Redis 无法确认续租，就取消本地处理；数据库中的 Tool
        claim_token 和租约会阻止被取消的旧执行者覆盖新结果。
        """
        processing_task = asyncio.create_task(
            self.handle_message(stream, message_id, fields),
            name=f"run-message-{self._safe_log_identifier(message_id)}",
        )
        heartbeat_task = asyncio.create_task(
            self._heartbeat(stream, message_id),
            name=f"run-message-heartbeat-{self._safe_log_identifier(message_id)}",
        )
        done, _ = await asyncio.wait(
            {processing_task, heartbeat_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        if processing_task in done:
            heartbeat_task.cancel()
            await asyncio.gather(heartbeat_task, return_exceptions=True)
            return await processing_task

        processing_task.cancel()
        await asyncio.gather(processing_task, return_exceptions=True)
        heartbeat_result = await asyncio.gather(
            heartbeat_task,
            return_exceptions=True,
        )
        failure = heartbeat_result[0]
        if isinstance(failure, BaseException) and not isinstance(
            failure,
            asyncio.CancelledError,
        ):
            LOGGER.warning(
                "Run 消息续租失败，已停止本地处理，messageId=%s，failureType=%s",
                self._safe_log_identifier(message_id),
                failure.__class__.__name__,
            )
        return False

    async def _heartbeat(self, stream: str, message_id: str) -> None:
        """按 claim idle 的三分之一间隔续租；返回表示租约已丢失，调用方必须停止业务处理。"""
        interval_seconds = max(
            0.2,
            min(10.0, self._settings.runtime_consumer_claim_idle_ms / 3000),
        )
        while True:
            await asyncio.sleep(interval_seconds)
            renewed = await self._redis.eval(
                _RENEW_PENDING_MESSAGE_SCRIPT,
                1,
                stream,
                self._settings.runtime_consumer_group,
                self._consumer_name,
                message_id,
            )
            if int(renewed) != 1:
                return

    async def _ack(self, stream: str, message_id: str) -> None:
        """只确认当前消费组中的指定消息。"""
        await self._redis.xack(stream, self._settings.runtime_consumer_group, message_id)

    async def _wait(self, seconds: float) -> None:
        """允许 stop 信号中断退避等待，缩短容器优雅停止时间。"""
        try:
            await asyncio.wait_for(self._stopping.wait(), timeout=seconds)
        except TimeoutError:
            return

    @staticmethod
    def _build_consumer_name() -> str:
        """为每个 Runtime 进程生成唯一消费者名称，支持后续水平扩容。"""
        host = socket.gethostname().replace(":", "_")
        return f"{host}-{os.getpid()}-{uuid.uuid4().hex[:8]}"

    @staticmethod
    def _safe_log_identifier(value: str) -> str:
        """日志标识只保留可打印的安全字符，防止控制字符破坏日志结构。"""
        return "".join(
            character if character.isalnum() or character in {"_", "-", "."} else "?"
            for character in value[:128]
        )
