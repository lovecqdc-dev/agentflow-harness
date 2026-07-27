import hashlib
import json
from typing import Protocol

from asyncpg import Pool

from app.run.models import (
    RunControlDecision,
    RunControlResult,
    RunStartDecision,
    RunStartResult,
)
from app.state.models import AgentState


class RunStartRepository(Protocol):
    """为启动服务定义可替换的持久化边界，便于在单元测试中验证状态决策。"""

    async def start(self, tenant_id: str, run_id: str, source: str) -> RunStartResult:
        """尝试在指定租户内原子领取一个 Run。"""

    async def record_rejection(
        self,
        tenant_id: str,
        run_id: str,
        source: str,
        reason: str,
    ) -> None:
        """持久化消费者在进入状态领取前发现的安全拒绝事件。"""


class RunControlRepository(Protocol):
    """定义恢复和取消所需的事务化持久化边界。"""

    async def resume(
        self,
        tenant_id: str,
        run_id: str,
        requested_by: str,
        source: str,
    ) -> RunControlResult:
        """尝试恢复当前租户内的 PAUSED Run。"""

    async def cancel(
        self,
        tenant_id: str,
        run_id: str,
        requested_by: str,
        source: str,
    ) -> RunControlResult:
        """尝试取消当前租户内仍允许取消的 Run。"""


class PostgresRunStartRepository:
    """
    使用 PostgreSQL 行锁和预期状态条件实现 QUEUED → PLANNING。

    状态更新、Trace 和 Audit 位于同一事务中，避免出现状态已推进但治理证据缺失的部分提交。
    """

    _ALREADY_ACCEPTED_STATUSES = frozenset(
        {
            "PLANNING",
            "PLAN_READY",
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
        """保存共享 asyncpg 连接池，启动和拒绝审计分别使用独立短事务。"""
        self._pool = pool

    async def start(self, tenant_id: str, run_id: str, source: str) -> RunStartResult:
        """
        原子领取 Run，并对重复投递返回幂等结果。

        查询始终同时使用 tenant_id 和 run_id。即使 run_id 全局唯一，也不能把它当作跨租户访问句柄。
        """
        async with self._pool.acquire() as connection:
            async with connection.transaction():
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
                if row is None:
                    await self._record_audit(
                        connection, tenant_id, run_id, source, "FAILED", "RUN_NOT_FOUND"
                    )
                    return RunStartResult(RunStartDecision.NOT_FOUND, None)

                current_status = row["status"]
                if current_status == "QUEUED":
                    update_result = await connection.execute(
                        """
                        UPDATE agent_run
                        SET status = 'PLANNING',
                            started_at = COALESCE(started_at, NOW()),
                            updated_at = NOW()
                        WHERE tenant_id = $1 AND run_id = $2 AND status = 'QUEUED'
                        """,
                        tenant_id,
                        run_id,
                    )
                    if update_result != "UPDATE 1":
                        raise RuntimeError("Run 状态领取发生并发冲突。")
                    await self._record_trace(connection, tenant_id, run_id)
                    await self._record_audit(connection, tenant_id, run_id, source, "SUCCESS", None)
                    return RunStartResult(RunStartDecision.STARTED, "PLANNING")

                if current_status in self._ALREADY_ACCEPTED_STATUSES:
                    return RunStartResult(RunStartDecision.ALREADY_ACCEPTED, current_status)

                await self._record_audit(
                    connection, tenant_id, run_id, source, "FAILED", "RUN_STATUS_INVALID", current_status
                )
                return RunStartResult(RunStartDecision.INVALID_STATE, current_status)

    async def record_rejection(
        self,
        tenant_id: str,
        run_id: str,
        source: str,
        reason: str,
    ) -> None:
        """在独立短事务中记录消息租户边界等前置校验失败。"""
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                await self._record_audit(
                    connection,
                    tenant_id,
                    run_id,
                    source,
                    "FAILED",
                    reason,
                )

    async def _record_trace(self, connection, tenant_id: str, run_id: str) -> None:
        """写入不含任务输入的状态 Span，并让重复写入保持幂等。"""
        output_json = json.dumps({"runStatus": "PLANNING"}, ensure_ascii=False)
        await connection.execute(
            """
            INSERT INTO trace_span
            (tenant_id, run_id, span_id, span_type, span_name, output_json, status)
            VALUES ($1, $2, $3, 'RUN_STATE', 'PLANNING', $4::jsonb, 'PLANNING')
            ON CONFLICT (run_id, span_id) DO NOTHING
            """,
            tenant_id,
            run_id,
            f"{run_id}:PLANNING",
            output_json,
        )

    async def _record_audit(
        self,
        connection,
        tenant_id: str,
        run_id: str,
        source: str,
        result: str,
        reason: str | None,
        current_status: str | None = None,
    ) -> None:
        """审计只保存调度来源和安全原因码，不复制用户任务或 Redis 原始消息。"""
        request_params = {"source": source}
        if reason is not None:
            request_params["reason"] = reason
        if current_status is not None:
            request_params["currentStatus"] = current_status
        await connection.execute(
            """
            INSERT INTO audit_log
            (tenant_id, user_id, action, resource_type, resource_id, request_params, result, risk_level)
            VALUES ($1, 'agentflow-runtime', 'run.start', 'AGENT_RUN', $2, $3::jsonb, $4, 'LOW')
            """,
            tenant_id,
            run_id,
            json.dumps(request_params, ensure_ascii=False),
            result,
        )


class PostgresRunControlRepository:
    """
    使用 PostgreSQL 事实状态实现恢复和取消。

    取消事务先锁定活动 Tool Call，再锁定 Run 和步骤。Tool 完成事务使用相同的
    Tool Call → Run/Step 顺序，因此并发取消不会形成锁顺序反转；事务提交后旧 claim_token
    已失效，迟到的外部结果也不能覆盖 CANCELED 终态。
    """

    _CANCELABLE_STATUSES = frozenset({"RUNNING", "WAITING_REVIEW", "PAUSED"})
    _RESUMABLE_STEP_STATUSES = frozenset(
        {"READY", "RUNNING", "FAILED_RETRYABLE"}
    )

    def __init__(self, pool: Pool):
        """保存共享连接池；每次控制操作只占用一个短事务。"""
        self._pool = pool

    async def resume(
        self,
        tenant_id: str,
        run_id: str,
        requested_by: str,
        source: str,
    ) -> RunControlResult:
        """
        原子执行 PAUSED → RUNNING，并保存恢复快照、Trace 和 Audit。

        RUNNING 被视为同一恢复请求的幂等重试。其他状态不会被猜测性推进，特别是
        WAITING_REVIEW 必须由后续 Human Review 流程处理。
        """
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                run_row = await self._lock_run(connection, tenant_id, run_id)
                if run_row is None:
                    await self._record_audit(
                        connection,
                        tenant_id,
                        run_id,
                        requested_by,
                        "run.resume",
                        source,
                        "FAILED",
                        "RUN_NOT_FOUND",
                        None,
                    )
                    return RunControlResult(RunControlDecision.NOT_FOUND, None)
                if not await self._is_active_requester(
                    connection,
                    tenant_id,
                    requested_by,
                ):
                    await self._record_audit(
                        connection,
                        tenant_id,
                        run_id,
                        requested_by,
                        "run.resume",
                        source,
                        "FAILED",
                        "REQUESTER_INACTIVE",
                        run_row["status"],
                    )
                    return RunControlResult(
                        RunControlDecision.REQUESTER_INACTIVE,
                        run_row["status"],
                    )

                current_status = run_row["status"]
                if current_status == "RUNNING":
                    return RunControlResult(
                        RunControlDecision.ALREADY_APPLIED,
                        current_status,
                    )
                if current_status != "PAUSED":
                    await self._record_audit(
                        connection,
                        tenant_id,
                        run_id,
                        requested_by,
                        "run.resume",
                        source,
                        "FAILED",
                        "RUN_STATUS_INVALID",
                        current_status,
                    )
                    return RunControlResult(
                        RunControlDecision.INVALID_STATE,
                        current_status,
                    )

                steps = await self._load_steps(
                    connection,
                    tenant_id,
                    run_id,
                    for_update=True,
                )
                resumable_step_nos = [
                    int(row["step_no"])
                    for row in steps
                    if row["status"] in self._RESUMABLE_STEP_STATUSES
                ]
                waiting_review = any(
                    row["status"] == "WAITING_REVIEW" for row in steps
                )
                if not resumable_step_nos or waiting_review:
                    await self._record_audit(
                        connection,
                        tenant_id,
                        run_id,
                        requested_by,
                        "run.resume",
                        source,
                        "FAILED",
                        (
                            "RUN_REQUIRES_REVIEW"
                            if waiting_review
                            else "RUN_HAS_NO_RESUMABLE_STEP"
                        ),
                        current_status,
                    )
                    return RunControlResult(
                        RunControlDecision.INVALID_STATE,
                        current_status,
                    )

                current_step_no = run_row["current_step_no"]
                if current_step_no not in resumable_step_nos:
                    current_step_no = min(resumable_step_nos)
                updated = await connection.execute(
                    """
                    UPDATE agent_run
                    SET status = 'RUNNING', current_step_no = $3, updated_at = NOW()
                    WHERE tenant_id = $1 AND run_id = $2 AND status = 'PAUSED'
                    """,
                    tenant_id,
                    run_id,
                    current_step_no,
                )
                if updated != "UPDATE 1":
                    raise RuntimeError("恢复 Run 时发生状态并发冲突。")

                sequence_row = await connection.fetchrow(
                    """
                    SELECT COUNT(*) AS resume_count
                    FROM agent_state_snapshot
                    WHERE tenant_id = $1 AND run_id = $2
                      AND snapshot_type = 'RUN_RESUMED'
                    """,
                    tenant_id,
                    run_id,
                )
                sequence = int(sequence_row["resume_count"]) + 1
                snapshot_id = self._identity(
                    run_id,
                    "RUN_RESUMED",
                    sequence,
                )
                await self._record_snapshot(
                    connection,
                    tenant_id,
                    run_id,
                    snapshot_id,
                    "RUN_RESUMED",
                    current_step_no,
                )
                await self._record_state_trace(
                    connection,
                    tenant_id,
                    run_id,
                    "RUNNING",
                    snapshot_id,
                    {"control": "RESUME", "sequence": sequence},
                )
                await self._record_audit(
                    connection,
                    tenant_id,
                    run_id,
                    requested_by,
                    "run.resume",
                    source,
                    "SUCCESS",
                    None,
                    "RUNNING",
                )
                return RunControlResult(
                    RunControlDecision.RESUMED,
                    "RUNNING",
                )

    async def cancel(
        self,
        tenant_id: str,
        run_id: str,
        requested_by: str,
        source: str,
    ) -> RunControlResult:
        """
        以一个事务完成 CANCELING → CANCELED，并撤销全部未完成执行租约。

        已成功步骤和调用保留原始事实；只有尚未完成的步骤、活动 Tool Call、待审核记录和运行中
        Trace 会被关闭。外部 HTTP/模型调用可能仍在远端运行，但其旧 claim_token 无法再提交结果。
        """
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                run_row = await self._lock_run(connection, tenant_id, run_id)
                if run_row is None:
                    await self._record_audit(
                        connection,
                        tenant_id,
                        run_id,
                        requested_by,
                        "run.cancel",
                        source,
                        "FAILED",
                        "RUN_NOT_FOUND",
                        None,
                    )
                    return RunControlResult(RunControlDecision.NOT_FOUND, None)
                await connection.fetch(
                    """
                    SELECT id
                    FROM tool_call_log
                    WHERE tenant_id = $1 AND run_id = $2
                      AND status IN ('EXECUTING', 'REVIEW_REQUIRED', 'REVIEW_APPROVED')
                    ORDER BY id
                    FOR UPDATE
                    """,
                    tenant_id,
                    run_id,
                )
                if not await self._is_active_requester(
                    connection,
                    tenant_id,
                    requested_by,
                ):
                    await self._record_audit(
                        connection,
                        tenant_id,
                        run_id,
                        requested_by,
                        "run.cancel",
                        source,
                        "FAILED",
                        "REQUESTER_INACTIVE",
                        run_row["status"],
                    )
                    return RunControlResult(
                        RunControlDecision.REQUESTER_INACTIVE,
                        run_row["status"],
                    )

                current_status = run_row["status"]
                if current_status == "CANCELED":
                    return RunControlResult(
                        RunControlDecision.ALREADY_APPLIED,
                        current_status,
                    )
                if (
                    current_status not in self._CANCELABLE_STATUSES
                    and current_status != "CANCELING"
                ):
                    await self._record_audit(
                        connection,
                        tenant_id,
                        run_id,
                        requested_by,
                        "run.cancel",
                        source,
                        "FAILED",
                        "RUN_STATUS_INVALID",
                        current_status,
                    )
                    return RunControlResult(
                        RunControlDecision.INVALID_STATE,
                        current_status,
                    )

                if current_status != "CANCELING":
                    updated = await connection.execute(
                        """
                        UPDATE agent_run
                        SET status = 'CANCELING', updated_at = NOW()
                        WHERE tenant_id = $1 AND run_id = $2 AND status = $3
                        """,
                        tenant_id,
                        run_id,
                        current_status,
                    )
                    if updated != "UPDATE 1":
                        raise RuntimeError("开始取消 Run 时发生状态并发冲突。")
                    canceling_snapshot_id = self._identity(
                        run_id,
                        "RUN_CANCELING",
                        1,
                    )
                    await self._record_snapshot(
                        connection,
                        tenant_id,
                        run_id,
                        canceling_snapshot_id,
                        "RUN_CANCELING",
                        run_row["current_step_no"],
                    )
                    await self._record_state_trace(
                        connection,
                        tenant_id,
                        run_id,
                        "CANCELING",
                        canceling_snapshot_id,
                        {"control": "CANCEL"},
                    )
                    await self._record_audit(
                        connection,
                        tenant_id,
                        run_id,
                        requested_by,
                        "run.cancel.start",
                        source,
                        "SUCCESS",
                        None,
                        "CANCELING",
                    )

                await self._cancel_unfinished_execution(
                    connection,
                    tenant_id,
                    run_id,
                )
                completed = await connection.execute(
                    """
                    UPDATE agent_run
                    SET status = 'CANCELED',
                        current_step_no = NULL,
                        failure_type = 'canceled',
                        failure_reason = 'RUN_CANCELED',
                        completed_at = COALESCE(completed_at, NOW()),
                        updated_at = NOW()
                    WHERE tenant_id = $1 AND run_id = $2 AND status = 'CANCELING'
                    """,
                    tenant_id,
                    run_id,
                )
                if completed != "UPDATE 1":
                    raise RuntimeError("完成取消 Run 时发生状态并发冲突。")

                canceled_snapshot_id = self._identity(
                    run_id,
                    "RUN_CANCELED",
                    1,
                )
                await self._record_snapshot(
                    connection,
                    tenant_id,
                    run_id,
                    canceled_snapshot_id,
                    "RUN_CANCELED",
                    None,
                )
                await self._record_state_trace(
                    connection,
                    tenant_id,
                    run_id,
                    "CANCELED",
                    canceled_snapshot_id,
                    {"control": "CANCEL", "reason": "RUN_CANCELED"},
                )
                await self._record_audit(
                    connection,
                    tenant_id,
                    run_id,
                    requested_by,
                    "run.cancel.complete",
                    source,
                    "SUCCESS",
                    None,
                    "CANCELED",
                )
                return RunControlResult(
                    RunControlDecision.CANCELED,
                    "CANCELED",
                )

    @staticmethod
    async def _lock_run(connection, tenant_id: str, run_id: str):
        """按租户和 Run 标识锁定唯一事实行，并读取控制所需最小字段。"""
        return await connection.fetchrow(
            """
            SELECT status, current_step_no
            FROM agent_run
            WHERE tenant_id = $1 AND run_id = $2
            FOR UPDATE
            """,
            tenant_id,
            run_id,
        )

    @staticmethod
    async def _is_active_requester(
        connection,
        tenant_id: str,
        requested_by: str,
    ) -> bool:
        """内部令牌不替代用户存活校验，操作人必须仍是同租户 ACTIVE 账户。"""
        row = await connection.fetchrow(
            """
            SELECT user_id
            FROM user_account
            WHERE tenant_id = $1 AND user_id = $2 AND status = 'ACTIVE'
            """,
            tenant_id,
            requested_by,
        )
        return row is not None

    @staticmethod
    async def _load_steps(
        connection,
        tenant_id: str,
        run_id: str,
        *,
        for_update: bool,
    ):
        """按步骤顺序读取 AgentState 所需状态；控制事务需要时同时锁行。"""
        lock_clause = "FOR UPDATE" if for_update else ""
        return await connection.fetch(
            f"""
            SELECT step_no, status
            FROM agent_step
            WHERE tenant_id = $1 AND run_id = $2
            ORDER BY step_no
            {lock_clause}
            """,
            tenant_id,
            run_id,
        )

    async def _cancel_unfinished_execution(
        self,
        connection,
        tenant_id: str,
        run_id: str,
    ) -> None:
        """关闭所有未完成执行事实，同时保留已经成功或失败的历史结果。"""
        await connection.execute(
            """
            UPDATE agent_step
            SET status = 'CANCELED',
                claim_token = NULL,
                lease_expires_at = NULL,
                completed_at = COALESCE(completed_at, NOW()),
                error_message = 'RUN_CANCELED',
                updated_at = NOW()
            WHERE tenant_id = $1 AND run_id = $2
              AND status IN ('PENDING', 'READY', 'RUNNING',
                             'WAITING_REVIEW', 'FAILED_RETRYABLE')
            """,
            tenant_id,
            run_id,
        )
        await connection.execute(
            """
            UPDATE tool_call_log
            SET status = 'FAILED_TERMINAL',
                claim_token = NULL,
                lease_expires_at = NULL,
                error_message = 'RUN_CANCELED',
                updated_at = NOW()
            WHERE tenant_id = $1 AND run_id = $2
              AND status IN ('EXECUTING', 'REVIEW_REQUIRED', 'REVIEW_APPROVED')
            """,
            tenant_id,
            run_id,
        )
        await connection.execute(
            """
            UPDATE human_review
            SET review_status = 'CANCELED', reviewed_at = COALESCE(reviewed_at, NOW())
            WHERE tenant_id = $1 AND run_id = $2
              AND review_status IN ('CREATED', 'PENDING')
            """,
            tenant_id,
            run_id,
        )
        await connection.execute(
            """
            UPDATE trace_span
            SET status = 'CANCELED',
                error_message = COALESCE(error_message, 'RUN_CANCELED')
            WHERE tenant_id = $1 AND run_id = $2
              AND span_type IN ('TOOL_CALL', 'SYNTHESIS')
              AND status IN ('RUNNING', 'WAITING_REVIEW', 'REVIEW_APPROVED')
            """,
            tenant_id,
            run_id,
        )

    async def _record_snapshot(
        self,
        connection,
        tenant_id: str,
        run_id: str,
        snapshot_id: str,
        snapshot_type: str,
        step_no: int | None,
    ) -> None:
        """从已锁定数据库事实构造最小 AgentState，不复制输入、输出或凭据。"""
        run_row = await connection.fetchrow(
            """
            SELECT status, current_step_no
            FROM agent_run
            WHERE tenant_id = $1 AND run_id = $2
            """,
            tenant_id,
            run_id,
        )
        steps = await self._load_steps(
            connection,
            tenant_id,
            run_id,
            for_update=False,
        )
        calls = await connection.fetch(
            """
            SELECT DISTINCT ON (step_no) step_no, id, status
            FROM tool_call_log
            WHERE tenant_id = $1 AND run_id = $2 AND status = 'SUCCEEDED'
            ORDER BY step_no, attempt_no DESC, id DESC
            """,
            tenant_id,
            run_id,
        )
        by_status: dict[str, list[int]] = {}
        for row in steps:
            by_status.setdefault(row["status"], []).append(int(row["step_no"]))
        outputs = {
            str(row["step_no"]): {
                "toolCallId": int(row["id"]),
                "status": row["status"],
            }
            for row in calls
        }
        state = AgentState(
            runStatus=run_row["status"],
            currentStepNo=run_row["current_step_no"],
            readyStepNos=by_status.get("READY", []),
            runningStepNos=by_status.get("RUNNING", []),
            pendingStepNos=by_status.get("PENDING", []),
            waitingReviewStepNos=by_status.get("WAITING_REVIEW", []),
            retryableStepNos=by_status.get("FAILED_RETRYABLE", []),
            completedStepNos=by_status.get("SUCCEEDED", []),
            failedStepNos=by_status.get("FAILED_TERMINAL", []),
            canceledStepNos=by_status.get("CANCELED", []),
            outputs=outputs,
        )
        inserted = await connection.execute(
            """
            INSERT INTO agent_state_snapshot
            (tenant_id, run_id, snapshot_id, snapshot_version, step_no,
             snapshot_type, state_json, created_at)
            VALUES ($1, $2, $3, 2, $4, $5, $6::jsonb, NOW())
            ON CONFLICT (tenant_id, run_id, snapshot_id) DO NOTHING
            """,
            tenant_id,
            run_id,
            snapshot_id,
            step_no,
            snapshot_type,
            state.model_dump_json(by_alias=True),
        )
        if inserted not in {"INSERT 0 1", "INSERT 0 0"}:
            raise RuntimeError("保存 Run 控制 AgentState 快照失败。")

    @staticmethod
    async def _record_state_trace(
        connection,
        tenant_id: str,
        run_id: str,
        status: str,
        span_id: str,
        metadata: dict[str, object],
    ) -> None:
        """记录不含业务输入的控制状态 Trace。"""
        await connection.execute(
            """
            INSERT INTO trace_span
            (tenant_id, run_id, span_id, span_type, span_name,
             output_json, status)
            VALUES ($1, $2, $3, 'RUN_STATE', $4, $5::jsonb, $4)
            ON CONFLICT (run_id, span_id) DO NOTHING
            """,
            tenant_id,
            run_id,
            span_id,
            status,
            json.dumps(
                {"runStatus": status, **metadata},
                ensure_ascii=False,
            ),
        )

    @staticmethod
    async def _record_audit(
        connection,
        tenant_id: str,
        run_id: str,
        requested_by: str,
        action: str,
        source: str,
        result: str,
        reason: str | None,
        current_status: str | None,
    ) -> None:
        """审计只保存控制来源、状态和稳定原因码，不保存 HTTP 请求或业务内容。"""
        request_params: dict[str, object] = {"source": source}
        if reason is not None:
            request_params["reason"] = reason
        if current_status is not None:
            request_params["currentStatus"] = current_status
        await connection.execute(
            """
            INSERT INTO audit_log
            (tenant_id, user_id, action, resource_type, resource_id,
             request_params, result, risk_level)
            VALUES ($1, $2, $3, 'AGENT_RUN', $4, $5::jsonb, $6, 'MEDIUM')
            """,
            tenant_id,
            requested_by,
            action,
            run_id,
            json.dumps(request_params, ensure_ascii=False),
            result,
        )

    @staticmethod
    def _identity(run_id: str, event: str, sequence: int) -> str:
        """使用定长摘要生成可重复且不会超过数据库列上限的控制证据标识。"""
        digest = hashlib.sha256(
            f"{run_id}:{event}:{sequence}".encode("utf-8")
        ).hexdigest()
        return f"run-control:{digest}"
