import json
from typing import Any, Protocol

from asyncpg import Pool

from app.executor.models import (
    ExecutorStartDecision,
    ExecutorStartResult,
    PersistedStep,
    StepSelectionDecision,
    StepSelectionResult,
)
from app.state.models import AgentState
from app.tools.models import ToolInvocation


class ExecutorRepository(Protocol):
    """定义 Executor 启动阶段所需的事务化持久化能力。"""

    async def start(self, tenant_id: str, run_id: str) -> ExecutorStartResult:
        """尝试原子推进 PLAN_READY → RUNNING 并保存首次 AgentState。"""

    async def select_next_tool_step(
        self,
        tenant_id: str,
        run_id: str,
    ) -> StepSelectionResult:
        """选择一个 READY、可重试或需要恢复租约的 TOOL 步骤。"""


class PostgresExecutorRepository:
    """
    使用 PostgreSQL 行锁启动 Executor。

    Run 状态、首批 READY 步骤、AgentState、Trace 和 Audit 必须一次提交，避免消费者确认消息后留下
    无法恢复的半启动状态。本类不执行步骤，也不持有任何 Tool Gateway 凭据。
    """

    _ALREADY_STARTED_STATUSES = frozenset(
        {
            "RUNNING",
            "WAITING_INPUT",
            "WAITING_REVIEW",
            "PAUSED",
            "SUCCEEDED",
            "PARTIAL_SUCCEEDED",
            "FAILED",
            "CANCELING",
            "CANCELED",
            "TIMEOUT",
        }
    )

    def __init__(self, pool: Pool):
        """保存共享 asyncpg 连接池，具体连接只在单次方法调用期间领取。"""
        self._pool = pool

    async def start(self, tenant_id: str, run_id: str) -> ExecutorStartResult:
        """锁定租户内 Run，校验计划并提交首次执行状态。"""
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                current_status = await self._lock_run(connection, tenant_id, run_id)
                if current_status is None:
                    return ExecutorStartResult(
                        ExecutorStartDecision.NOT_FOUND, None
                    )
                if current_status in self._ALREADY_STARTED_STATUSES:
                    return ExecutorStartResult(
                        ExecutorStartDecision.ALREADY_STARTED, current_status
                    )
                if current_status != "PLAN_READY":
                    return ExecutorStartResult(
                        ExecutorStartDecision.INVALID_STATE, current_status
                    )

                try:
                    steps = await self._load_and_validate_steps(
                        connection, tenant_id, run_id
                    )
                except ExecutorPlanError as exception:
                    await self._fail_locked_run(
                        connection,
                        tenant_id,
                        run_id,
                        exception.reason_code,
                    )
                    return ExecutorStartResult(
                        ExecutorStartDecision.FAILED, "FAILED"
                    )

                ready_step_nos = [
                    step.step_no for step in steps if not step.depends_on
                ]
                pending_step_nos = [
                    step.step_no for step in steps if step.depends_on
                ]
                current_step_no = min(ready_step_nos)

                updated_steps = await connection.execute(
                    """
                    UPDATE agent_step
                    SET status = 'READY', updated_at = NOW()
                    WHERE tenant_id = $1
                      AND run_id = $2
                      AND step_no = ANY($3::int[])
                      AND status = 'PENDING'
                    """,
                    tenant_id,
                    run_id,
                    ready_step_nos,
                )
                if updated_steps != f"UPDATE {len(ready_step_nos)}":
                    raise RuntimeError("Executor 更新首批 READY 步骤时发生并发冲突。")

                updated_run = await connection.execute(
                    """
                    UPDATE agent_run
                    SET status = 'RUNNING',
                        current_step_no = $3,
                        updated_at = NOW()
                    WHERE tenant_id = $1 AND run_id = $2 AND status = 'PLAN_READY'
                    """,
                    tenant_id,
                    run_id,
                    current_step_no,
                )
                if updated_run != "UPDATE 1":
                    raise RuntimeError("Executor 启动 Run 时发生状态并发冲突。")

                state = AgentState(
                    currentStepNo=current_step_no,
                    readyStepNos=ready_step_nos,
                    pendingStepNos=pending_step_nos,
                )
                snapshot_id = f"{run_id}:EXECUTION_STARTED"
                await self._record_snapshot(
                    connection,
                    tenant_id,
                    run_id,
                    snapshot_id,
                    current_step_no,
                    state,
                )
                await self._record_success_trace(
                    connection,
                    tenant_id,
                    run_id,
                    snapshot_id,
                    ready_step_nos,
                    pending_step_nos,
                )
                await self._record_audit(
                    connection,
                    tenant_id,
                    run_id,
                    "SUCCESS",
                    {
                        "snapshotId": snapshot_id,
                        "readyStepCount": len(ready_step_nos),
                        "pendingStepCount": len(pending_step_nos),
                    },
                )
                return ExecutorStartResult(
                    ExecutorStartDecision.STARTED, "RUNNING"
                )

    async def select_next_tool_step(
        self,
        tenant_id: str,
        run_id: str,
    ) -> StepSelectionResult:
        """
        按步骤顺序读取下一次执行候选。

        本方法只构造调用意图，不改变步骤状态。Tool Gateway 准备事务会再次加锁并执行全部治理校验，
        因此并发 Runtime 实例不能仅凭这次读取直接运行适配器。
        """
        async with self._pool.acquire() as connection:
            run_row = await connection.fetchrow(
                """
                SELECT status
                FROM agent_run
                WHERE tenant_id = $1 AND run_id = $2
                """,
                tenant_id,
                run_id,
            )
            if run_row is None:
                return StepSelectionResult(
                    StepSelectionDecision.NOT_FOUND,
                    run_status=None,
                )
            run_status = run_row["status"]
            if run_status != "RUNNING":
                return StepSelectionResult(
                    StepSelectionDecision.INVALID_STATE,
                    run_status=run_status,
                )

            rows = await connection.fetch(
                """
                SELECT s.step_no, s.step_type, s.status, s.tool_code,
                       s.input_json, s.retry_count,
                       s.claim_token AS synthesis_claim_token,
                       s.lease_expires_at AS synthesis_lease_expires_at,
                       s.lease_expires_at IS NOT NULL
                           AND s.lease_expires_at <= NOW() AS synthesis_lease_expired,
                       c.idempotency_key AS tool_idempotency_key,
                       c.lease_expires_at AS tool_lease_expires_at,
                       c.lease_expires_at IS NOT NULL
                           AND c.lease_expires_at <= NOW() AS tool_lease_expired
                FROM agent_step s
                LEFT JOIN LATERAL (
                    SELECT idempotency_key, lease_expires_at
                    FROM tool_call_log
                    WHERE tenant_id = s.tenant_id
                      AND run_id = s.run_id
                      AND step_no = s.step_no
                      AND status = 'EXECUTING'
                    ORDER BY attempt_no DESC
                    LIMIT 1
                ) c ON TRUE
                WHERE s.tenant_id = $1 AND s.run_id = $2
                  AND s.status IN ('READY', 'FAILED_RETRYABLE', 'RUNNING')
                ORDER BY s.step_no
                """,
                tenant_id,
                run_id,
            )
            if not rows:
                return StepSelectionResult(
                    StepSelectionDecision.NO_READY_STEP,
                    run_status=run_status,
                )

            row = rows[0]
            if row["status"] == "RUNNING":
                if row["step_type"] == "SYNTHESIS":
                    if row["synthesis_claim_token"] is None:
                        return StepSelectionResult(
                            StepSelectionDecision.INVALID_STATE,
                            run_status=run_status,
                        )
                    if not bool(row["synthesis_lease_expired"]):
                        return StepSelectionResult(
                            StepSelectionDecision.IN_PROGRESS,
                            run_status=run_status,
                        )
                elif row["tool_idempotency_key"] is None:
                    return StepSelectionResult(
                        StepSelectionDecision.INVALID_STATE,
                        run_status=run_status,
                    )
                elif not bool(row["tool_lease_expired"]):
                    return StepSelectionResult(
                        StepSelectionDecision.IN_PROGRESS,
                        run_status=run_status,
                    )
            if row["step_type"] == "SYNTHESIS":
                return StepSelectionResult(
                    StepSelectionDecision.SYNTHESIS_READY,
                    run_status=run_status,
                )
            if row["step_type"] != "TOOL" or not row["tool_code"]:
                return StepSelectionResult(
                    StepSelectionDecision.INVALID_STATE,
                    run_status=run_status,
                )

            input_data = self._json_object(
                row["input_json"],
                "EXECUTOR_STEP_INPUT_INVALID",
            )
            attempt_no = int(row["retry_count"]) + 1
            idempotency_key = (
                row["tool_idempotency_key"]
                if row["status"] == "RUNNING" and row["tool_idempotency_key"]
                else f"{run_id}:{int(row['step_no'])}:{attempt_no}"
            )
            return StepSelectionResult(
                StepSelectionDecision.READY,
                ToolInvocation(
                    tenant_id=tenant_id,
                    run_id=run_id,
                    step_no=int(row["step_no"]),
                    tool_code=row["tool_code"],
                    input_data=input_data,
                    idempotency_key=idempotency_key,
                ),
                run_status,
            )

    @staticmethod
    def _json_object(value: Any, reason_code: str) -> dict[str, Any]:
        """读取 Executor 交给 Gateway 的参数对象，非法历史数据由后续失败路径处理。"""
        try:
            parsed = json.loads(value) if isinstance(value, str) else value
        except (TypeError, json.JSONDecodeError) as exception:
            raise ExecutorPlanError(reason_code) from exception
        if not isinstance(parsed, dict):
            raise ExecutorPlanError(reason_code)
        return parsed

    @staticmethod
    async def _lock_run(connection, tenant_id: str, run_id: str) -> str | None:
        """始终以 tenant_id + run_id 锁定 Run，阻断跨租户状态推进。"""
        row = await connection.fetchrow(
            """
            SELECT status
            FROM agent_run
            WHERE tenant_id = $1 AND run_id = $2
            FOR UPDATE
            """,
            tenant_id,
            run_id,
        )
        return None if row is None else row["status"]

    @classmethod
    async def _load_and_validate_steps(
        cls,
        connection,
        tenant_id: str,
        run_id: str,
    ) -> tuple[PersistedStep, ...]:
        """
        锁定计划步骤并执行防御性校验。

        Planner 已校验过模型输出，但 Executor 仍不能假设数据库内容可信；被人工修改或历史版本写入
        的非法步骤必须使 Run 明确失败，不能直接进入执行阶段。
        """
        rows = await connection.fetch(
            """
            SELECT step_no, step_type, status, tool_code, depends_on
            FROM agent_step
            WHERE tenant_id = $1 AND run_id = $2
            ORDER BY step_no
            FOR UPDATE
            """,
            tenant_id,
            run_id,
        )
        if not rows:
            raise ExecutorPlanError("EXECUTOR_PLAN_EMPTY")

        steps = tuple(cls._map_step(row) for row in rows)
        step_numbers = {step.step_no for step in steps}
        if step_numbers != set(range(1, len(steps) + 1)):
            raise ExecutorPlanError("EXECUTOR_STEP_SEQUENCE_INVALID")

        has_ready_candidate = False
        synthesis_count = 0
        for index, step in enumerate(steps, start=1):
            if step.status != "PENDING":
                raise ExecutorPlanError("EXECUTOR_STEP_STATUS_INVALID")
            if step.step_type not in {"TOOL", "SYNTHESIS"}:
                raise ExecutorPlanError("EXECUTOR_STEP_TYPE_INVALID")
            if step.step_type == "TOOL" and not step.tool_code:
                raise ExecutorPlanError("EXECUTOR_TOOL_CODE_MISSING")
            if step.step_type == "SYNTHESIS":
                synthesis_count += 1
                if step.tool_code is not None:
                    raise ExecutorPlanError("EXECUTOR_SYNTHESIS_TOOL_INVALID")
                if index != len(steps):
                    raise ExecutorPlanError("EXECUTOR_SYNTHESIS_NOT_LAST")
            if any(
                dependency not in step_numbers or dependency >= step.step_no
                for dependency in step.depends_on
            ):
                raise ExecutorPlanError("EXECUTOR_DEPENDENCY_INVALID")
            if not step.depends_on:
                has_ready_candidate = True

        if synthesis_count > 1:
            raise ExecutorPlanError("EXECUTOR_MULTIPLE_SYNTHESIS_STEPS")
        if not has_ready_candidate:
            raise ExecutorPlanError("EXECUTOR_NO_READY_STEP")
        return steps

    @staticmethod
    def _map_step(row) -> PersistedStep:
        """兼容 asyncpg JSONB 字符串和测试原生列表，并拒绝非整数依赖。"""
        raw_dependencies: Any = row["depends_on"]
        try:
            dependencies = (
                json.loads(raw_dependencies)
                if isinstance(raw_dependencies, str)
                else raw_dependencies
            )
        except (TypeError, json.JSONDecodeError) as exception:
            raise ExecutorPlanError("EXECUTOR_DEPENDENCY_INVALID") from exception
        if (
            not isinstance(dependencies, list)
            or any(
                not isinstance(dependency, int) or isinstance(dependency, bool)
                for dependency in dependencies
            )
            or len(set(dependencies)) != len(dependencies)
        ):
            raise ExecutorPlanError("EXECUTOR_DEPENDENCY_INVALID")
        return PersistedStep(
            step_no=int(row["step_no"]),
            step_type=row["step_type"],
            status=row["status"],
            tool_code=row["tool_code"],
            depends_on=tuple(dependencies),
        )

    @staticmethod
    async def _record_snapshot(
        connection,
        tenant_id: str,
        run_id: str,
        snapshot_id: str,
        current_step_no: int,
        state: AgentState,
    ) -> None:
        """保存不可变的首次快照；确定性 snapshot_id 为重复消费提供数据库兜底。"""
        insert_result = await connection.execute(
            """
            INSERT INTO agent_state_snapshot
            (tenant_id, run_id, snapshot_id, snapshot_version, step_no,
             snapshot_type, state_json, created_at)
            VALUES ($1, $2, $3, 2, $4, 'EXECUTION_STARTED', $5::jsonb, NOW())
            ON CONFLICT (tenant_id, run_id, snapshot_id) DO NOTHING
            """,
            tenant_id,
            run_id,
            snapshot_id,
            current_step_no,
            state.model_dump_json(by_alias=True),
        )
        if insert_result != "INSERT 0 1":
            raise RuntimeError("Executor 首次 AgentState 快照已存在，拒绝覆盖不一致状态。")

    @staticmethod
    async def _record_success_trace(
        connection,
        tenant_id: str,
        run_id: str,
        snapshot_id: str,
        ready_step_nos: list[int],
        pending_step_nos: list[int],
    ) -> None:
        """记录 Executor 启动摘要，不复制步骤参数或业务输入。"""
        await connection.execute(
            """
            INSERT INTO trace_span
            (tenant_id, run_id, span_id, parent_span_id, span_type, span_name,
             output_json, status)
            VALUES ($1, $2, $3, $4, 'EXECUTOR', 'Executor 启动',
                    $5::jsonb, 'SUCCEEDED')
            ON CONFLICT (run_id, span_id) DO NOTHING
            """,
            tenant_id,
            run_id,
            f"{run_id}:EXECUTOR_START",
            f"{run_id}:PLAN_READY",
            json.dumps(
                {
                    "snapshotId": snapshot_id,
                    "readyStepNos": ready_step_nos,
                    "pendingStepNos": pending_step_nos,
                },
                ensure_ascii=False,
            ),
        )
        await connection.execute(
            """
            INSERT INTO trace_span
            (tenant_id, run_id, span_id, parent_span_id, span_type, span_name,
             output_json, status)
            VALUES ($1, $2, $3, $4, 'RUN_STATE', 'RUNNING',
                    $5::jsonb, 'RUNNING')
            ON CONFLICT (run_id, span_id) DO NOTHING
            """,
            tenant_id,
            run_id,
            f"{run_id}:RUNNING",
            f"{run_id}:EXECUTOR_START",
            json.dumps({"runStatus": "RUNNING"}, ensure_ascii=False),
        )

    async def _fail_locked_run(
        self,
        connection,
        tenant_id: str,
        run_id: str,
        reason_code: str,
    ) -> None:
        """将损坏的持久化计划原子收敛为 FAILED，并保留 Trace 与 Audit 证据。"""
        updated_run = await connection.execute(
            """
            UPDATE agent_run
            SET status = 'FAILED',
                failure_type = 'executor_error',
                failure_reason = $3,
                completed_at = NOW(),
                updated_at = NOW()
            WHERE tenant_id = $1 AND run_id = $2 AND status = 'PLAN_READY'
            """,
            tenant_id,
            run_id,
            reason_code,
        )
        if updated_run != "UPDATE 1":
            raise RuntimeError("Executor 记录计划损坏失败时发生状态并发冲突。")
        await connection.execute(
            """
            INSERT INTO trace_span
            (tenant_id, run_id, span_id, parent_span_id, span_type, span_name,
             status, error_message)
            VALUES ($1, $2, $3, $4, 'EXECUTOR', 'Executor 启动', 'FAILED', $5)
            ON CONFLICT (run_id, span_id) DO NOTHING
            """,
            tenant_id,
            run_id,
            f"{run_id}:EXECUTOR_START",
            f"{run_id}:PLAN_READY",
            reason_code,
        )
        await connection.execute(
            """
            INSERT INTO trace_span
            (tenant_id, run_id, span_id, parent_span_id, span_type, span_name,
             output_json, status, error_message)
            VALUES ($1, $2, $3, $4, 'RUN_STATE', 'FAILED',
                    $5::jsonb, 'FAILED', $6)
            ON CONFLICT (run_id, span_id) DO NOTHING
            """,
            tenant_id,
            run_id,
            f"{run_id}:FAILED",
            f"{run_id}:EXECUTOR_START",
            json.dumps(
                {"runStatus": "FAILED", "failureType": "executor_error"},
                ensure_ascii=False,
            ),
            reason_code,
        )
        await self._record_audit(
            connection,
            tenant_id,
            run_id,
            "FAILED",
            {"failureType": "executor_error", "reason": reason_code},
        )

    @staticmethod
    async def _record_audit(
        connection,
        tenant_id: str,
        run_id: str,
        result: str,
        request_params: dict[str, Any],
    ) -> None:
        """记录 Executor 生命周期事件，不保存 AgentState 正文或步骤参数。"""
        await connection.execute(
            """
            INSERT INTO audit_log
            (tenant_id, user_id, action, resource_type, resource_id,
             request_params, result, risk_level)
            VALUES ($1, 'agentflow-runtime', 'run.execute.start', 'AGENT_RUN',
                    $2, $3::jsonb, $4, 'LOW')
            """,
            tenant_id,
            run_id,
            json.dumps(request_params, ensure_ascii=False),
            result,
        )


class ExecutorPlanError(RuntimeError):
    """表示数据库中的持久化计划不满足 Executor 的安全前置条件。"""

    def __init__(self, reason_code: str):
        """保存可进入 Trace/Audit 的稳定原因码，不携带原始数据库内容。"""
        super().__init__(reason_code)
        self.reason_code = reason_code
