import json
from typing import Protocol

from asyncpg import Pool

from app.run.models import RunStartDecision, RunStartResult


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
