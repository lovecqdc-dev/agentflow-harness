import asyncio

from app.config import Settings
from app.executor.models import (
    ExecutorStartDecision,
    ExecutorStartResult,
    StepExecutionDecision,
    StepExecutionResult,
)
from app.planner.contracts import PlanningDecision, PlanningResult
from app.run.consumer import RedisRunConsumer
from app.run.models import RunStartDecision, RunStartResult
from app.run.stream_key import build_run_stream_key


class FakeRunStartService:
    """记录消费者传入的租户、Run 和来源，也可以模拟临时数据库故障。"""

    def __init__(
        self,
        result: RunStartResult | None = None,
        failure: Exception | None = None,
        rejection_failure: Exception | None = None,
    ):
        self.result = result
        self.failure = failure
        self.rejection_failure = rejection_failure
        self.calls: list[tuple[str, str, str]] = []
        self.rejections: list[tuple[str, str, str, str]] = []

    async def start(self, tenant_id: str, run_id: str, source: str) -> RunStartResult:
        self.calls.append((tenant_id, run_id, source))
        if self.failure is not None:
            raise self.failure
        assert self.result is not None
        return self.result

    async def record_rejection(
        self,
        tenant_id: str,
        run_id: str,
        source: str,
        reason: str,
    ) -> None:
        self.rejections.append((tenant_id, run_id, source, reason))
        if self.rejection_failure is not None:
            raise self.rejection_failure


class FakePlannerService:
    """模拟 Planner 最终结果或临时故障，便于验证 Redis ACK 时机。"""

    def __init__(
        self,
        result: PlanningResult | None = None,
        failure: Exception | None = None,
    ):
        self.result = result or PlanningResult(
            PlanningDecision.PLAN_READY, "PLAN_READY"
        )
        self.failure = failure
        self.calls: list[tuple[str, str]] = []

    async def plan(self, tenant_id: str, run_id: str) -> PlanningResult:
        self.calls.append((tenant_id, run_id))
        if self.failure is not None:
            raise self.failure
        return self.result


class FakeExecutorService:
    """模拟 Executor 启动结果或数据库临时故障，用于验证最终 ACK 边界。"""

    def __init__(
        self,
        result: ExecutorStartResult | None = None,
        failure: Exception | None = None,
        step_result: StepExecutionResult | None = None,
        step_results: list[StepExecutionResult] | None = None,
        step_failure: Exception | None = None,
        step_delay_seconds: float = 0,
    ):
        self.result = result or ExecutorStartResult(
            ExecutorStartDecision.STARTED, "RUNNING"
        )
        self.failure = failure
        self.step_result = step_result or StepExecutionResult(
            StepExecutionDecision.SUCCEEDED,
            "SUCCEEDED",
        )
        self.step_results = list(step_results or [])
        self.step_failure = step_failure
        self.step_delay_seconds = step_delay_seconds
        self.calls: list[tuple[str, str]] = []
        self.step_calls: list[tuple[str, str]] = []

    async def start(self, tenant_id: str, run_id: str) -> ExecutorStartResult:
        self.calls.append((tenant_id, run_id))
        if self.failure is not None:
            raise self.failure
        return self.result

    async def execute_next_step(
        self,
        tenant_id: str,
        run_id: str,
    ) -> StepExecutionResult:
        """模拟一次 Tool Gateway 单步执行结果。"""
        self.step_calls.append((tenant_id, run_id))
        if self.step_delay_seconds:
            await asyncio.sleep(self.step_delay_seconds)
        if self.step_failure is not None:
            raise self.step_failure
        if self.step_results:
            return self.step_results.pop(0)
        return self.step_result

    async def execute_next_tool_step(
        self,
        tenant_id: str,
        run_id: str,
    ) -> StepExecutionResult:
        """保留旧方法名，确保测试桩与生产 Service 的兼容入口一致。"""
        return await self.execute_next_step(tenant_id, run_id)


class CoordinatedExecutorService(FakeExecutorService):
    """要求两个步骤同时进入，用确定性同步验证消息处理不是串行的。"""

    def __init__(self):
        super().__init__()
        self._both_entered = asyncio.Event()

    async def execute_next_step(
        self,
        tenant_id: str,
        run_id: str,
    ) -> StepExecutionResult:
        self.step_calls.append((tenant_id, run_id))
        if len(self.step_calls) >= 2:
            self._both_entered.set()
        await asyncio.wait_for(self._both_entered.wait(), timeout=1)
        return self.step_result


class FakeRedis:
    """实现消费者测试需要的 Redis Stream 最小协议。"""

    def __init__(self, stream: str | None = None, records=None, pending_records=None):
        self.stream = stream
        self.records = records or []
        self.pending_records = pending_records or []
        self.acks: list[tuple[str, str, str]] = []
        self.created_groups: list[tuple[str, str, str, bool]] = []
        self.renewals: list[tuple[int, tuple[object, ...]]] = []
        self.renew_result = 1

    async def scan_iter(self, match: str, count: int):
        if self.stream is not None:
            yield self.stream

    async def xgroup_create(self, stream: str, group: str, id: str, mkstream: bool):
        self.created_groups.append((stream, group, id, mkstream))

    async def xautoclaim(self, *args, **kwargs):
        pending_records = self.pending_records
        self.pending_records = []
        return ["0-0", pending_records]

    async def xreadgroup(self, *args, **kwargs):
        records = self.records
        self.records = []
        return records

    async def xack(self, stream: str, group: str, message_id: str):
        self.acks.append((stream, group, message_id))
        return 1

    async def eval(self, script: str, number_of_keys: int, *args):
        """记录原子续租调用，不解析 Lua 正文。"""
        self.renewals.append((number_of_keys, args))
        return self.renew_result


def _settings() -> Settings:
    return Settings(
        runtime_consumer_enabled=False,
        run_dispatch_stream_prefix="agentflow:tenant",
        runtime_consumer_retry_delay_seconds=0.1,
        runtime_consumer_max_operations_per_message=3,
    )


def _fields(tenant_id: str = "default") -> dict[str, str]:
    return {
        "eventType": "RUN_QUEUED",
        "tenantId": tenant_id,
        "runId": "run_consumer_test",
        "attempt": "1",
    }


def _consumer(
    redis: FakeRedis,
    start_service: FakeRunStartService,
    planner_service: FakePlannerService | None = None,
    executor_service: FakeExecutorService | None = None,
    settings: Settings | None = None,
) -> RedisRunConsumer:
    """为每个测试创建包含启动、规划和 Executor 领取三个阶段的完整消费者。"""
    return RedisRunConsumer(
        redis,
        start_service,
        planner_service or FakePlannerService(),
        executor_service or FakeExecutorService(),
        settings or _settings(),
    )


def test_valid_and_duplicate_messages_are_acknowledged():
    """Executor 成功启动或已经运行的重复消息应 ACK，避免同一个 Run 被无限重复投递。"""
    stream = build_run_stream_key("agentflow:tenant", "default")
    for decision, run_status in (
        (RunStartDecision.STARTED, "PLANNING"),
        (RunStartDecision.ALREADY_ACCEPTED, "RUNNING"),
    ):
        redis = FakeRedis()
        service = FakeRunStartService(RunStartResult(decision, run_status))
        consumer = _consumer(redis, service)

        acknowledged = asyncio.run(
            consumer.handle_message(stream, "1-0", _fields())
        )

        assert acknowledged is True
        assert redis.acks == [(stream, "agentflow-runtime", "1-0")]
        assert service.calls == [("default", "run_consumer_test", "REDIS_STREAM")]


def test_tenant_mismatch_and_malformed_messages_are_permanently_acknowledged():
    """租户 key 不匹配或格式非法属于毒消息，应拒绝且 ACK，不能进入业务启动服务。"""
    default_stream = build_run_stream_key("agentflow:tenant", "default")
    service = FakeRunStartService(RunStartResult(RunStartDecision.STARTED, "PLANNING"))
    redis = FakeRedis()
    consumer = _consumer(redis, service)

    mismatch = asyncio.run(
        consumer.handle_message(default_stream, "2-0", _fields("other"))
    )
    malformed = asyncio.run(
        consumer.handle_message(default_stream, "3-0", {**_fields(), "attempt": "0"})
    )

    assert mismatch is True
    assert malformed is True
    assert service.calls == []
    assert service.rejections == [
        ("default", "run_consumer_test", "REDIS_STREAM", "STREAM_TENANT_MISMATCH")
    ]
    assert len(redis.acks) == 2


def test_transient_start_failure_remains_pending_for_reclaim():
    """数据库等临时故障不能 ACK，消息应留在 PEL 中等待后续 XAUTOCLAIM。"""
    stream = build_run_stream_key("agentflow:tenant", "default")
    redis = FakeRedis()
    service = FakeRunStartService(failure=RuntimeError("database unavailable"))
    consumer = _consumer(redis, service)

    acknowledged = asyncio.run(
        consumer.handle_message(stream, "4-0", _fields())
    )

    assert acknowledged is False
    assert redis.acks == []


def test_tenant_rejection_audit_failure_remains_pending():
    """跨租户拒绝审计没有持久化时不能 ACK，否则会丢失必须保留的安全证据。"""
    stream = build_run_stream_key("agentflow:tenant", "default")
    redis = FakeRedis()
    service = FakeRunStartService(
        result=RunStartResult(RunStartDecision.STARTED, "PLANNING"),
        rejection_failure=RuntimeError("database unavailable"),
    )
    consumer = _consumer(redis, service)

    acknowledged = asyncio.run(
        consumer.handle_message(stream, "4-1", _fields("other"))
    )

    assert acknowledged is False
    assert redis.acks == []


def test_consume_once_creates_group_from_zero_and_reads_existing_message():
    """新租户 Stream 的消费组从 0-0 创建，确保组创建前的消息也会被读取。"""
    stream = build_run_stream_key("agentflow:tenant", "default")
    records = [(stream, [("5-0", _fields())])]
    redis = FakeRedis(stream=stream, records=records)
    service = FakeRunStartService(
        RunStartResult(RunStartDecision.STARTED, "PLANNING")
    )
    consumer = _consumer(redis, service)

    processed = asyncio.run(consumer.consume_once())

    assert processed is True
    assert redis.created_groups == [(stream, "agentflow-runtime", "0-0", False)]
    assert redis.acks == [(stream, "agentflow-runtime", "5-0")]


def test_consume_once_reclaims_stale_pending_message():
    """XAUTOCLAIM 返回的超时 Pending 消息必须重新执行并在成功后 ACK。"""
    stream = build_run_stream_key("agentflow:tenant", "default")
    redis = FakeRedis(
        stream=stream,
        pending_records=[("6-0", _fields())],
    )
    service = FakeRunStartService(
        RunStartResult(RunStartDecision.ALREADY_ACCEPTED, "RUNNING")
    )
    consumer = _consumer(redis, service)

    processed = asyncio.run(consumer.consume_once())

    assert processed is True
    assert service.calls == [("default", "run_consumer_test", "REDIS_STREAM")]
    assert redis.acks == [(stream, "agentflow-runtime", "6-0")]


def test_transient_planner_failure_remains_pending():
    """模型限流或网络故障时不能 ACK，XAUTOCLAIM 后应重新进入规划。"""
    stream = build_run_stream_key("agentflow:tenant", "default")
    redis = FakeRedis()
    start_service = FakeRunStartService(
        RunStartResult(RunStartDecision.STARTED, "PLANNING")
    )
    planner_service = FakePlannerService(
        failure=RuntimeError("provider unavailable")
    )
    consumer = _consumer(redis, start_service, planner_service)

    acknowledged = asyncio.run(
        consumer.handle_message(stream, "7-0", _fields())
    )

    assert acknowledged is False
    assert redis.acks == []
    assert planner_service.calls == [("default", "run_consumer_test")]


def test_persisted_planner_failure_is_acknowledged():
    """不可恢复错误已原子写入 FAILED、Trace 和 Audit 后，消息可以安全 ACK。"""
    stream = build_run_stream_key("agentflow:tenant", "default")
    redis = FakeRedis()
    start_service = FakeRunStartService(
        RunStartResult(RunStartDecision.STARTED, "PLANNING")
    )
    planner_service = FakePlannerService(
        PlanningResult(PlanningDecision.FAILED, "FAILED")
    )
    consumer = _consumer(redis, start_service, planner_service)

    acknowledged = asyncio.run(
        consumer.handle_message(stream, "8-0", _fields())
    )

    assert acknowledged is True
    assert redis.acks == [(stream, "agentflow-runtime", "8-0")]


def test_plan_ready_run_starts_executor_before_acknowledgement():
    """重复消息观察到 PLAN_READY 时必须补做 Executor 启动，不能直接 ACK 留下停滞 Run。"""
    stream = build_run_stream_key("agentflow:tenant", "default")
    redis = FakeRedis()
    start_service = FakeRunStartService(
        RunStartResult(RunStartDecision.ALREADY_ACCEPTED, "PLAN_READY")
    )
    executor_service = FakeExecutorService()
    consumer = _consumer(
        redis,
        start_service,
        executor_service=executor_service,
    )

    acknowledged = asyncio.run(
        consumer.handle_message(stream, "9-0", _fields())
    )

    assert acknowledged is True
    assert executor_service.calls == [("default", "run_consumer_test")]
    assert executor_service.step_calls == [("default", "run_consumer_test")]
    assert redis.acks == [(stream, "agentflow-runtime", "9-0")]


def test_transient_executor_failure_remains_pending():
    """Executor 数据库事务临时失败时不能 ACK，消息应由 XAUTOCLAIM 再次恢复。"""
    stream = build_run_stream_key("agentflow:tenant", "default")
    redis = FakeRedis()
    start_service = FakeRunStartService(
        RunStartResult(RunStartDecision.ALREADY_ACCEPTED, "PLAN_READY")
    )
    executor_service = FakeExecutorService(
        failure=RuntimeError("database unavailable")
    )
    consumer = _consumer(
        redis,
        start_service,
        executor_service=executor_service,
    )

    acknowledged = asyncio.run(
        consumer.handle_message(stream, "10-0", _fields())
    )

    assert acknowledged is False
    assert redis.acks == []


def test_persisted_executor_failure_is_acknowledged():
    """损坏计划已原子收敛为 FAILED 后可以 ACK，避免永久占用 Pending。"""
    stream = build_run_stream_key("agentflow:tenant", "default")
    redis = FakeRedis()
    start_service = FakeRunStartService(
        RunStartResult(RunStartDecision.ALREADY_ACCEPTED, "PLAN_READY")
    )
    executor_service = FakeExecutorService(
        ExecutorStartResult(ExecutorStartDecision.FAILED, "FAILED")
    )
    consumer = _consumer(
        redis,
        start_service,
        executor_service=executor_service,
    )

    acknowledged = asyncio.run(
        consumer.handle_message(stream, "11-0", _fields())
    )

    assert acknowledged is True
    assert redis.acks == [(stream, "agentflow-runtime", "11-0")]


def test_retryable_tool_failure_remains_pending():
    """连续可重试失败达到单消息操作上限后仍不能提前 ACK。"""
    stream = build_run_stream_key("agentflow:tenant", "default")
    redis = FakeRedis()
    start_service = FakeRunStartService(
        RunStartResult(RunStartDecision.ALREADY_ACCEPTED, "RUNNING")
    )
    executor_service = FakeExecutorService(
        step_result=StepExecutionResult(
            StepExecutionDecision.FAILED_RETRYABLE,
            "RUNNING",
        )
    )
    consumer = _consumer(
        redis,
        start_service,
        executor_service=executor_service,
    )

    acknowledged = asyncio.run(
        consumer.handle_message(stream, "12-0", _fields())
    )

    assert acknowledged is False
    assert redis.acks == []
    assert len(executor_service.step_calls) == 3


def test_waiting_review_tool_step_is_durably_acknowledged():
    """需审核步骤已经持久化 WAITING_REVIEW 后应 ACK，避免重复创建审核阻断记录。"""
    stream = build_run_stream_key("agentflow:tenant", "default")
    redis = FakeRedis()
    start_service = FakeRunStartService(
        RunStartResult(RunStartDecision.ALREADY_ACCEPTED, "RUNNING")
    )
    executor_service = FakeExecutorService(
        step_result=StepExecutionResult(
            StepExecutionDecision.WAITING_REVIEW,
            "WAITING_REVIEW",
        )
    )
    consumer = _consumer(
        redis,
        start_service,
        executor_service=executor_service,
    )

    acknowledged = asyncio.run(
        consumer.handle_message(stream, "13-0", _fields())
    )

    assert acknowledged is True
    assert redis.acks == [(stream, "agentflow-runtime", "13-0")]


def test_late_step_result_after_cancel_acknowledges_pending_message():
    """取消已提交后，迟到调用不能让原消息永久留在 Pending。"""
    stream = build_run_stream_key("agentflow:tenant", "default")
    redis = FakeRedis()
    start_service = FakeRunStartService(
        RunStartResult(RunStartDecision.ALREADY_ACCEPTED, "RUNNING")
    )
    executor_service = FakeExecutorService(
        step_result=StepExecutionResult(
            StepExecutionDecision.IN_PROGRESS,
            "CANCELED",
        )
    )
    consumer = _consumer(
        redis,
        start_service,
        executor_service=executor_service,
    )

    acknowledged = asyncio.run(
        consumer.handle_message(stream, "13-cancel-0", _fields())
    )

    assert acknowledged is True
    assert redis.acks == [
        (stream, "agentflow-runtime", "13-cancel-0")
    ]


def test_successful_tool_steps_continue_until_run_is_terminal():
    """前一步成功但 Run 仍在运行时，应立即从数据库重选下一步，最终终态后才 ACK。"""
    stream = build_run_stream_key("agentflow:tenant", "default")
    redis = FakeRedis()
    start_service = FakeRunStartService(
        RunStartResult(RunStartDecision.ALREADY_ACCEPTED, "RUNNING")
    )
    executor_service = FakeExecutorService(
        step_results=[
            StepExecutionResult(StepExecutionDecision.SUCCEEDED, "RUNNING"),
            StepExecutionResult(StepExecutionDecision.SUCCEEDED, "SUCCEEDED"),
        ]
    )
    consumer = _consumer(
        redis,
        start_service,
        executor_service=executor_service,
    )

    acknowledged = asyncio.run(
        consumer.handle_message(stream, "14-0", _fields())
    )

    assert acknowledged is True
    assert len(executor_service.step_calls) == 2
    assert redis.acks == [(stream, "agentflow-runtime", "14-0")]


def test_slow_message_processing_renews_pending_ownership():
    """处理超过一个续租周期时，消费者必须原子刷新 Pending 空闲时间。"""
    stream = build_run_stream_key("agentflow:tenant", "default")
    records = [(stream, [("15-0", _fields())])]
    redis = FakeRedis(stream=stream, records=records)
    start_service = FakeRunStartService(
        RunStartResult(RunStartDecision.ALREADY_ACCEPTED, "RUNNING")
    )
    executor_service = FakeExecutorService(step_delay_seconds=0.45)
    consumer = _consumer(
        redis,
        start_service,
        executor_service=executor_service,
        settings=Settings(
            runtime_consumer_enabled=False,
            run_dispatch_stream_prefix="agentflow:tenant",
            runtime_consumer_claim_idle_ms=1000,
            runtime_consumer_retry_delay_seconds=0.1,
            runtime_consumer_max_operations_per_message=3,
        ),
    )

    processed = asyncio.run(consumer.consume_once())

    assert processed is True
    assert redis.renewals
    assert redis.acks == [(stream, "agentflow-runtime", "15-0")]


def test_message_batch_uses_bounded_concurrency():
    """一个长 Run 不应阻塞同批其他消息，两个并发槽必须允许它们同时进入 Executor。"""
    stream = build_run_stream_key("agentflow:tenant", "default")
    records = [
        (
            stream,
            [
                ("16-0", _fields()),
                ("17-0", _fields()),
            ],
        )
    ]
    redis = FakeRedis(stream=stream, records=records)
    start_service = FakeRunStartService(
        RunStartResult(RunStartDecision.ALREADY_ACCEPTED, "RUNNING")
    )
    executor_service = CoordinatedExecutorService()
    consumer = _consumer(
        redis,
        start_service,
        executor_service=executor_service,
        settings=Settings(
            runtime_consumer_enabled=False,
            run_dispatch_stream_prefix="agentflow:tenant",
            runtime_consumer_concurrency=2,
            runtime_consumer_retry_delay_seconds=0.1,
            runtime_consumer_max_operations_per_message=3,
        ),
    )

    processed = asyncio.run(consumer.consume_once())

    assert processed is True
    assert len(executor_service.step_calls) == 2
    assert set(redis.acks) == {
        (stream, "agentflow-runtime", "16-0"),
        (stream, "agentflow-runtime", "17-0"),
    }
