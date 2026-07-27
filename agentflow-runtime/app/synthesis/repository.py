import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Protocol

from asyncpg import Pool

from app.state.models import AgentState
from app.synthesis.contracts import (
    SynthesisContext,
    SynthesisDecision,
    SynthesisEvidence,
    SynthesisExecutionResult,
    SynthesisGeneration,
    SynthesisPermanentError,
    SynthesisPreparation,
)


class SynthesisRepository(Protocol):
    """定义 SYNTHESIS 两阶段执行所需的事务化持久化能力。"""

    async def prepare(
        self,
        tenant_id: str,
        run_id: str,
        claim_token: str,
    ) -> SynthesisPreparation:
        """领取可执行的合成步骤，或返回已有稳定状态。"""

    async def finish(
        self,
        context: SynthesisContext,
        generation: SynthesisGeneration,
    ) -> SynthesisExecutionResult:
        """原子提交最终输出、终态、快照、Trace 和 Audit。"""

    async def fail(
        self,
        context: SynthesisContext,
        failure_type: str,
        reason_code: str,
        retryable: bool,
    ) -> SynthesisExecutionResult:
        """按领取令牌记录可重试或终态失败。"""


class PostgresSynthesisRepository:
    """
    使用 PostgreSQL 行锁实现 SYNTHESIS 的有限租约和两阶段提交。

    模型调用必须在事务外执行。准备事务先领取步骤并留下可恢复证据，完成事务再校验 claim_token，
    因此租约过期后的旧执行者不能覆盖新执行者已经提交的结果。
    """

    _TERMINAL_STATUSES = frozenset(
        {
            "SUCCEEDED",
            "PARTIAL_SUCCEEDED",
            "FAILED",
            "CANCELED",
            "TIMEOUT",
        }
    )

    def __init__(
        self,
        pool: Pool,
        max_attempts: int,
        lease_seconds: int,
    ):
        """保存连接池、总尝试次数和单次模型调用租约长度。"""
        self._pool = pool
        self._max_attempts = max_attempts
        self._lease_seconds = lease_seconds

    async def prepare(
        self,
        tenant_id: str,
        run_id: str,
        claim_token: str,
    ) -> SynthesisPreparation:
        """锁定 Run 和唯一 SYNTHESIS 步骤，校验上下文后写入 RUNNING 领取状态。"""
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                run_row = await connection.fetchrow(
                    """
                    SELECT status, user_id, user_task, input_json, agent_id, agent_version
                    FROM agent_run
                    WHERE tenant_id = $1 AND run_id = $2
                    FOR UPDATE
                    """,
                    tenant_id,
                    run_id,
                )
                if run_row is None:
                    return SynthesisPreparation(
                        result=self._result(SynthesisDecision.NOT_FOUND, None)
                    )
                run_status = run_row["status"]
                if run_status == "SUCCEEDED":
                    return SynthesisPreparation(
                        result=self._result(
                            SynthesisDecision.SUCCEEDED,
                            run_status,
                        )
                    )
                if run_status in self._TERMINAL_STATUSES:
                    return SynthesisPreparation(
                        result=self._result(
                            SynthesisDecision.FAILED_TERMINAL,
                            run_status,
                        )
                    )
                if run_status != "RUNNING":
                    return SynthesisPreparation(
                        result=self._result(
                            SynthesisDecision.INVALID_STATE,
                            run_status,
                        )
                    )

                synthesis_rows = await connection.fetch(
                    """
                    SELECT step_no, step_type, status, depends_on, retry_count,
                           claim_token, lease_expires_at
                    FROM agent_step
                    WHERE tenant_id = $1 AND run_id = $2 AND step_type = 'SYNTHESIS'
                    ORDER BY step_no
                    FOR UPDATE
                    """,
                    tenant_id,
                    run_id,
                )
                if len(synthesis_rows) != 1:
                    return SynthesisPreparation(
                        result=await self._fail_locked(
                            connection,
                            tenant_id,
                            run_id,
                            None,
                            1,
                            "executor_error",
                            "SYNTHESIS_STEP_COUNT_INVALID",
                        )
                    )
                step_row = synthesis_rows[0]
                step_no = int(step_row["step_no"])
                step_status = step_row["status"]
                retry_count = int(step_row["retry_count"] or 0)
                if step_status == "RUNNING" and self._lease_is_active(
                    step_row["lease_expires_at"]
                ):
                    return SynthesisPreparation(
                        result=self._result(
                            SynthesisDecision.IN_PROGRESS,
                            run_status,
                        )
                    )
                if step_status not in {"READY", "FAILED_RETRYABLE", "RUNNING"}:
                    return SynthesisPreparation(
                        result=self._result(
                            SynthesisDecision.INVALID_STATE,
                            run_status,
                        )
                    )

                attempt_no = retry_count + 1
                if attempt_no > self._max_attempts:
                    return SynthesisPreparation(
                        result=await self._fail_locked(
                            connection,
                            tenant_id,
                            run_id,
                            step_no,
                            max(1, retry_count),
                            "executor_error",
                            "SYNTHESIS_RETRY_EXHAUSTED",
                        )
                    )

                dependencies_valid = await self._dependencies_succeeded(
                    connection,
                    tenant_id,
                    run_id,
                    step_row["depends_on"],
                )
                if not dependencies_valid:
                    return SynthesisPreparation(
                        result=await self._fail_locked(
                            connection,
                            tenant_id,
                            run_id,
                            step_no,
                            attempt_no,
                            "executor_error",
                            "SYNTHESIS_DEPENDENCIES_INVALID",
                        )
                    )

                try:
                    context_values = await self._load_context_values(
                        connection,
                        tenant_id,
                        run_id,
                        run_row,
                    )
                except SynthesisPermanentError as exception:
                    return SynthesisPreparation(
                        result=await self._fail_locked(
                            connection,
                            tenant_id,
                            run_id,
                            step_no,
                            attempt_no,
                            exception.failure_type,
                            exception.reason_code,
                        )
                    )

                updated = await connection.execute(
                    """
                    UPDATE agent_step
                    SET status = 'RUNNING',
                        retry_count = $4,
                        claim_token = $5,
                        lease_expires_at = NOW() + ($6 * INTERVAL '1 second'),
                        started_at = COALESCE(started_at, NOW()),
                        completed_at = NULL,
                        error_message = NULL,
                        updated_at = NOW()
                    WHERE tenant_id = $1 AND run_id = $2 AND step_no = $3
                      AND status = $7
                    """,
                    tenant_id,
                    run_id,
                    step_no,
                    attempt_no,
                    claim_token,
                    self._lease_seconds,
                    step_status,
                )
                if updated != "UPDATE 1":
                    raise RuntimeError("领取 SYNTHESIS 步骤时发生状态并发冲突。")
                await connection.execute(
                    """
                    UPDATE agent_run
                    SET current_step_no = $3, updated_at = NOW()
                    WHERE tenant_id = $1 AND run_id = $2 AND status = 'RUNNING'
                    """,
                    tenant_id,
                    run_id,
                    step_no,
                )

                context = SynthesisContext(
                    tenant_id=tenant_id,
                    run_id=run_id,
                    step_no=step_no,
                    attempt_no=attempt_no,
                    claim_token=claim_token,
                    **context_values,
                )
                await self._record_state_snapshot(
                    connection,
                    context,
                    "SYNTHESIS_STARTED",
                    "STARTED",
                )
                await self._insert_trace(connection, context)
                await self._record_audit(
                    connection,
                    context,
                    "run.synthesis.start",
                    "SUCCESS",
                    {
                        "stepNo": step_no,
                        "attemptNo": attempt_no,
                        "evidenceCount": len(context.evidence),
                    },
                )
                return SynthesisPreparation(context=context)

    async def finish(
        self,
        context: SynthesisContext,
        generation: SynthesisGeneration,
    ) -> SynthesisExecutionResult:
        """只允许当前 claim_token 把已校验输出提交为 Run 终态。"""
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                locked = await self._lock_claimed_step(connection, context)
                if locked is None:
                    return await self._replay_claim_loss(
                        connection,
                        context.tenant_id,
                        context.run_id,
                    )

                updated_step = await connection.execute(
                    """
                    UPDATE agent_step
                    SET status = 'SUCCEEDED',
                        claim_token = NULL,
                        lease_expires_at = NULL,
                        completed_at = NOW(),
                        error_message = NULL,
                        updated_at = NOW()
                    WHERE tenant_id = $1 AND run_id = $2 AND step_no = $3
                      AND status = 'RUNNING' AND claim_token = $4
                    """,
                    context.tenant_id,
                    context.run_id,
                    context.step_no,
                    context.claim_token,
                )
                if updated_step != "UPDATE 1":
                    raise RuntimeError("提交 SYNTHESIS 步骤时丢失领取权。")
                updated_run = await connection.execute(
                    """
                    UPDATE agent_run
                    SET status = 'SUCCEEDED',
                        current_step_no = NULL,
                        final_output = $3::jsonb,
                        total_tokens = COALESCE(total_tokens, 0) + $4,
                        total_duration_ms = COALESCE(total_duration_ms, 0) + $5,
                        completed_at = NOW(),
                        updated_at = NOW()
                    WHERE tenant_id = $1 AND run_id = $2 AND status = 'RUNNING'
                    """,
                    context.tenant_id,
                    context.run_id,
                    json.dumps(generation.output_data, ensure_ascii=False),
                    generation.total_tokens,
                    generation.duration_ms,
                )
                if updated_run != "UPDATE 1":
                    raise RuntimeError("提交 SYNTHESIS 最终输出时发生 Run 状态并发冲突。")

                await self._record_state_snapshot(
                    connection,
                    context,
                    "SYNTHESIS_SUCCEEDED",
                    "SUCCEEDED",
                )
                await self._complete_trace(
                    connection,
                    context,
                    "SUCCEEDED",
                    generation.duration_ms,
                    None,
                    {
                        "stepNo": context.step_no,
                        "attemptNo": context.attempt_no,
                        "modelName": generation.model_name,
                        "totalTokens": generation.total_tokens,
                    },
                )
                await self._insert_run_state_trace(
                    connection,
                    context,
                    "SUCCEEDED",
                    None,
                    None,
                )
                await self._record_audit(
                    connection,
                    context,
                    "run.synthesis.complete",
                    "SUCCESS",
                    {
                        "stepNo": context.step_no,
                        "attemptNo": context.attempt_no,
                        "modelName": generation.model_name,
                        "totalTokens": generation.total_tokens,
                    },
                )
                return self._result(
                    SynthesisDecision.SUCCEEDED,
                    "SUCCEEDED",
                )

    async def fail(
        self,
        context: SynthesisContext,
        failure_type: str,
        reason_code: str,
        retryable: bool,
    ) -> SynthesisExecutionResult:
        """按尝试预算记录模型失败，并清除 claim_token 和租约。"""
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                locked = await self._lock_claimed_step(connection, context)
                if locked is None:
                    return await self._replay_claim_loss(
                        connection,
                        context.tenant_id,
                        context.run_id,
                    )

                can_retry = retryable and context.attempt_no < self._max_attempts
                if can_retry:
                    updated = await connection.execute(
                        """
                        UPDATE agent_step
                        SET status = 'FAILED_RETRYABLE',
                            claim_token = NULL,
                            lease_expires_at = NULL,
                            error_message = $5,
                            updated_at = NOW()
                        WHERE tenant_id = $1 AND run_id = $2 AND step_no = $3
                          AND status = 'RUNNING' AND claim_token = $4
                        """,
                        context.tenant_id,
                        context.run_id,
                        context.step_no,
                        context.claim_token,
                        reason_code,
                    )
                    if updated != "UPDATE 1":
                        raise RuntimeError("记录 SYNTHESIS 可重试失败时丢失领取权。")
                    await self._record_state_snapshot(
                        connection,
                        context,
                        "SYNTHESIS_RETRYABLE",
                        "FAILED_RETRYABLE",
                    )
                    await self._complete_trace(
                        connection,
                        context,
                        "FAILED_RETRYABLE",
                        None,
                        reason_code,
                        {
                            "stepNo": context.step_no,
                            "attemptNo": context.attempt_no,
                            "status": "FAILED_RETRYABLE",
                        },
                    )
                    await self._record_audit(
                        connection,
                        context,
                        "run.synthesis.retry",
                        "FAILED",
                        {
                            "stepNo": context.step_no,
                            "attemptNo": context.attempt_no,
                            "failureType": failure_type,
                            "reason": reason_code,
                        },
                    )
                    return self._result(
                        SynthesisDecision.FAILED_RETRYABLE,
                        "RUNNING",
                        failure_type,
                        reason_code,
                    )

                terminal_reason = (
                    "SYNTHESIS_RETRY_EXHAUSTED" if retryable else reason_code
                )
                return await self._fail_claimed_locked(
                    connection,
                    context,
                    failure_type,
                    terminal_reason,
                )

    async def _load_context_values(
        self,
        connection,
        tenant_id: str,
        run_id: str,
        run_row,
    ) -> dict[str, Any]:
        """读取固定 Agent 版本、可选 Output Schema、活动用户和已校验工具输出。"""
        config_row = await connection.fetchrow(
            """
            SELECT a.system_prompt, a.model_provider, a.model_name,
                   a.output_schema_id, s.schema_json
            FROM agent_config a
            LEFT JOIN output_schema s
              ON s.tenant_id = a.tenant_id AND s.id = a.output_schema_id
            WHERE a.tenant_id = $1 AND a.id = $2 AND a.version = $3
            """,
            tenant_id,
            run_row["agent_id"],
            run_row["agent_version"],
        )
        if config_row is None:
            raise SynthesisPermanentError(
                "SYNTHESIS_AGENT_CONFIG_MISSING",
                "executor_error",
            )
        if (
            config_row["output_schema_id"] is not None
            and config_row["schema_json"] is None
        ):
            raise SynthesisPermanentError("AGENT_OUTPUT_SCHEMA_MISSING")

        active_user = await connection.fetchval(
            """
            SELECT 1
            FROM user_account
            WHERE tenant_id = $1 AND user_id = $2 AND status = 'ACTIVE'
            """,
            tenant_id,
            run_row["user_id"],
        )
        if active_user is None:
            raise SynthesisPermanentError(
                "SYNTHESIS_INITIATING_USER_INACTIVE",
                "permission_denied",
            )

        evidence_rows = await connection.fetch(
            """
            SELECT DISTINCT ON (step_no)
                   step_no, tool_code, id, output_json
            FROM tool_call_log
            WHERE tenant_id = $1 AND run_id = $2 AND status = 'SUCCEEDED'
            ORDER BY step_no, attempt_no DESC, id DESC
            """,
            tenant_id,
            run_id,
        )
        evidence = tuple(
            SynthesisEvidence(
                step_no=int(row["step_no"]),
                tool_code=row["tool_code"],
                tool_call_id=int(row["id"]),
                output_data=self._json_object(
                    row["output_json"],
                    "SYNTHESIS_EVIDENCE_INVALID",
                ),
            )
            for row in evidence_rows
        )
        output_schema = (
            None
            if config_row["output_schema_id"] is None
            else self._json_object(
                config_row["schema_json"],
                "AGENT_OUTPUT_SCHEMA_INVALID",
            )
        )
        return {
            "user_task": run_row["user_task"],
            "input_data": self._nullable_json_object(
                run_row["input_json"],
                "SYNTHESIS_RUN_INPUT_INVALID",
            ),
            "system_prompt": config_row["system_prompt"],
            "model_provider": config_row["model_provider"],
            "model_name": config_row["model_name"],
            "output_schema": output_schema,
            "evidence": evidence,
        }

    async def _fail_claimed_locked(
        self,
        connection,
        context: SynthesisContext,
        failure_type: str,
        reason_code: str,
    ) -> SynthesisExecutionResult:
        """把当前已领取尝试收敛为 FAILED，并完成开始阶段创建的 Trace。"""
        updated_step = await connection.execute(
            """
            UPDATE agent_step
            SET status = 'FAILED_TERMINAL',
                claim_token = NULL,
                lease_expires_at = NULL,
                completed_at = NOW(),
                error_message = $5,
                updated_at = NOW()
            WHERE tenant_id = $1 AND run_id = $2 AND step_no = $3
              AND status = 'RUNNING' AND claim_token = $4
            """,
            context.tenant_id,
            context.run_id,
            context.step_no,
            context.claim_token,
            reason_code,
        )
        if updated_step != "UPDATE 1":
            raise RuntimeError("记录 SYNTHESIS 终态失败时丢失领取权。")
        updated_run = await connection.execute(
            """
            UPDATE agent_run
            SET status = 'FAILED',
                current_step_no = $3,
                failure_type = $4,
                failure_reason = $5,
                completed_at = NOW(),
                updated_at = NOW()
            WHERE tenant_id = $1 AND run_id = $2 AND status = 'RUNNING'
            """,
            context.tenant_id,
            context.run_id,
            context.step_no,
            failure_type,
            reason_code,
        )
        if updated_run != "UPDATE 1":
            raise RuntimeError("记录 SYNTHESIS 失败时发生 Run 状态并发冲突。")
        await self._record_state_snapshot(
            connection,
            context,
            "SYNTHESIS_FAILED",
            "FAILED",
        )
        await self._complete_trace(
            connection,
            context,
            "FAILED",
            None,
            reason_code,
            {
                "stepNo": context.step_no,
                "attemptNo": context.attempt_no,
                "status": "FAILED",
                "failureType": failure_type,
            },
        )
        await self._insert_run_state_trace(
            connection,
            context,
            "FAILED",
            failure_type,
            reason_code,
        )
        await self._record_audit(
            connection,
            context,
            "run.synthesis.complete",
            "FAILED",
            {
                "stepNo": context.step_no,
                "attemptNo": context.attempt_no,
                "failureType": failure_type,
                "reason": reason_code,
            },
        )
        return self._result(
            SynthesisDecision.FAILED_TERMINAL,
            "FAILED",
            failure_type,
            reason_code,
        )

    async def _fail_locked(
        self,
        connection,
        tenant_id: str,
        run_id: str,
        step_no: int | None,
        attempt_no: int,
        failure_type: str,
        reason_code: str,
    ) -> SynthesisExecutionResult:
        """在模型调用前发现不可恢复上下文错误时，直接原子终止 Run。"""
        if step_no is not None:
            await connection.execute(
                """
                UPDATE agent_step
                SET status = 'FAILED_TERMINAL',
                    retry_count = GREATEST(retry_count, $4),
                    claim_token = NULL,
                    lease_expires_at = NULL,
                    completed_at = NOW(),
                    error_message = $5,
                    updated_at = NOW()
                WHERE tenant_id = $1 AND run_id = $2 AND step_no = $3
                """,
                tenant_id,
                run_id,
                step_no,
                attempt_no,
                reason_code,
            )
        updated_run = await connection.execute(
            """
            UPDATE agent_run
            SET status = 'FAILED',
                current_step_no = $3,
                failure_type = $4,
                failure_reason = $5,
                completed_at = NOW(),
                updated_at = NOW()
            WHERE tenant_id = $1 AND run_id = $2 AND status = 'RUNNING'
            """,
            tenant_id,
            run_id,
            step_no,
            failure_type,
            reason_code,
        )
        if updated_run != "UPDATE 1":
            raise RuntimeError("记录 SYNTHESIS 前置失败时发生 Run 状态并发冲突。")

        span_id = self._span_id(run_id, step_no or 0, attempt_no)
        await connection.execute(
            """
            INSERT INTO trace_span
            (tenant_id, run_id, span_id, parent_span_id, span_type, span_name,
             output_json, status, error_message)
            VALUES ($1, $2, $3, $4, 'SYNTHESIS', '最终结果合成',
                    $5::jsonb, 'FAILED', $6)
            ON CONFLICT (run_id, span_id) DO UPDATE
            SET status = 'FAILED', error_message = EXCLUDED.error_message,
                output_json = EXCLUDED.output_json
            """,
            tenant_id,
            run_id,
            span_id,
            self._bounded_identity(run_id, "EXECUTOR_START", 128),
            json.dumps(
                {
                    "stepNo": step_no,
                    "attemptNo": attempt_no,
                    "status": "FAILED",
                    "failureType": failure_type,
                },
                ensure_ascii=False,
            ),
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
            self._bounded_identity(run_id, "FAILED", 128),
            span_id,
            json.dumps(
                {"runStatus": "FAILED", "failureType": failure_type},
                ensure_ascii=False,
            ),
            reason_code,
        )
        await connection.execute(
            """
            INSERT INTO audit_log
            (tenant_id, user_id, action, resource_type, resource_id,
             request_params, result, risk_level)
            VALUES ($1, 'agentflow-runtime', 'run.synthesis.reject', 'AGENT_RUN',
                    $2, $3::jsonb, 'FAILED', 'LOW')
            """,
            tenant_id,
            run_id,
            json.dumps(
                {
                    "stepNo": step_no,
                    "attemptNo": attempt_no,
                    "failureType": failure_type,
                    "reason": reason_code,
                },
                ensure_ascii=False,
            ),
        )
        return self._result(
            SynthesisDecision.FAILED_TERMINAL,
            "FAILED",
            failure_type,
            reason_code,
        )

    @staticmethod
    async def _dependencies_succeeded(
        connection,
        tenant_id: str,
        run_id: str,
        raw_dependencies: Any,
    ) -> bool:
        """重新读取数据库步骤状态，不能信任选择阶段或模型声明的依赖完成情况。"""
        try:
            dependencies = (
                json.loads(raw_dependencies)
                if isinstance(raw_dependencies, str)
                else raw_dependencies
            )
        except (TypeError, json.JSONDecodeError):
            return False
        if (
            not isinstance(dependencies, list)
            or any(
                not isinstance(item, int) or isinstance(item, bool)
                for item in dependencies
            )
            or len(set(dependencies)) != len(dependencies)
        ):
            return False
        if not dependencies:
            return True
        rows = await connection.fetch(
            """
            SELECT step_no, status
            FROM agent_step
            WHERE tenant_id = $1 AND run_id = $2 AND step_no = ANY($3::int[])
            FOR UPDATE
            """,
            tenant_id,
            run_id,
            dependencies,
        )
        return len(rows) == len(dependencies) and all(
            row["status"] == "SUCCEEDED" for row in rows
        )

    @staticmethod
    async def _lock_claimed_step(connection, context: SynthesisContext):
        """同时锁定 Run 和步骤，并只返回仍由当前 claim_token 持有的执行。"""
        run_row = await connection.fetchrow(
            """
            SELECT status
            FROM agent_run
            WHERE tenant_id = $1 AND run_id = $2
            FOR UPDATE
            """,
            context.tenant_id,
            context.run_id,
        )
        if run_row is None or run_row["status"] != "RUNNING":
            return None
        return await connection.fetchrow(
            """
            SELECT status
            FROM agent_step
            WHERE tenant_id = $1 AND run_id = $2 AND step_no = $3
              AND status = 'RUNNING' AND claim_token = $4
            FOR UPDATE
            """,
            context.tenant_id,
            context.run_id,
            context.step_no,
            context.claim_token,
        )

    @staticmethod
    async def _replay_claim_loss(
        connection,
        tenant_id: str,
        run_id: str,
    ) -> SynthesisExecutionResult:
        """领取权丢失时只回放数据库稳定状态，不允许旧执行者写入任何结果。"""
        row = await connection.fetchrow(
            """
            SELECT status, failure_type, failure_reason
            FROM agent_run
            WHERE tenant_id = $1 AND run_id = $2
            """,
            tenant_id,
            run_id,
        )
        if row is None:
            return PostgresSynthesisRepository._result(
                SynthesisDecision.NOT_FOUND,
                None,
            )
        if row["status"] == "SUCCEEDED":
            return PostgresSynthesisRepository._result(
                SynthesisDecision.SUCCEEDED,
                "SUCCEEDED",
            )
        if row["status"] in PostgresSynthesisRepository._TERMINAL_STATUSES:
            return PostgresSynthesisRepository._result(
                SynthesisDecision.FAILED_TERMINAL,
                row["status"],
                row["failure_type"],
                row["failure_reason"],
            )
        return PostgresSynthesisRepository._result(
            SynthesisDecision.IN_PROGRESS,
            row["status"],
        )

    async def _record_state_snapshot(
        self,
        connection,
        context: SynthesisContext,
        snapshot_type: str,
        outcome: str,
    ) -> None:
        """从数据库事实构造最小 AgentState，不复制最终输出或工具原始结果。"""
        run_row = await connection.fetchrow(
            """
            SELECT status, current_step_no
            FROM agent_run
            WHERE tenant_id = $1 AND run_id = $2
            """,
            context.tenant_id,
            context.run_id,
        )
        steps = await connection.fetch(
            """
            SELECT step_no, status
            FROM agent_step
            WHERE tenant_id = $1 AND run_id = $2
            ORDER BY step_no
            """,
            context.tenant_id,
            context.run_id,
        )
        calls = await connection.fetch(
            """
            SELECT DISTINCT ON (step_no) step_no, id, status
            FROM tool_call_log
            WHERE tenant_id = $1 AND run_id = $2 AND status = 'SUCCEEDED'
            ORDER BY step_no, attempt_no DESC, id DESC
            """,
            context.tenant_id,
            context.run_id,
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
        snapshot_id = self._snapshot_id(
            context.run_id,
            context.step_no,
            context.attempt_no,
            outcome,
        )
        inserted = await connection.execute(
            """
            INSERT INTO agent_state_snapshot
            (tenant_id, run_id, snapshot_id, snapshot_version, step_no,
             snapshot_type, state_json, created_at)
            VALUES ($1, $2, $3, 2, $4, $5, $6::jsonb, NOW())
            ON CONFLICT (tenant_id, run_id, snapshot_id) DO NOTHING
            """,
            context.tenant_id,
            context.run_id,
            snapshot_id,
            context.step_no,
            snapshot_type,
            state.model_dump_json(by_alias=True),
        )
        if inserted != "INSERT 0 1":
            raise RuntimeError("SYNTHESIS AgentState 快照发生幂等冲突。")

    async def _insert_trace(self, connection, context: SynthesisContext) -> None:
        """模型调用前创建不含 Prompt 和证据正文的 Trace。"""
        inserted = await connection.execute(
            """
            INSERT INTO trace_span
            (tenant_id, run_id, span_id, parent_span_id, span_type, span_name,
             output_json, status)
            VALUES ($1, $2, $3, $4, 'SYNTHESIS', '最终结果合成',
                    $5::jsonb, 'RUNNING')
            ON CONFLICT (run_id, span_id) DO NOTHING
            """,
            context.tenant_id,
            context.run_id,
            self._span_id(context.run_id, context.step_no, context.attempt_no),
            self._bounded_identity(context.run_id, "EXECUTOR_START", 128),
            json.dumps(
                {
                    "stepNo": context.step_no,
                    "attemptNo": context.attempt_no,
                    "evidenceCount": len(context.evidence),
                },
                ensure_ascii=False,
            ),
        )
        if inserted != "INSERT 0 1":
            raise RuntimeError("SYNTHESIS 开始 Trace 已存在，拒绝覆盖不一致尝试。")

    async def _complete_trace(
        self,
        connection,
        context: SynthesisContext,
        status: str,
        duration_ms: int | None,
        error_message: str | None,
        output: dict[str, Any],
    ) -> None:
        """完成当前尝试的 Trace，只写入计量、状态和稳定原因码。"""
        updated = await connection.execute(
            """
            UPDATE trace_span
            SET status = $4, duration_ms = $5, error_message = $6,
                output_json = $7::jsonb
            WHERE tenant_id = $1 AND run_id = $2 AND span_id = $3
            """,
            context.tenant_id,
            context.run_id,
            self._span_id(context.run_id, context.step_no, context.attempt_no),
            status,
            duration_ms,
            error_message,
            json.dumps(output, ensure_ascii=False),
        )
        if updated != "UPDATE 1":
            raise RuntimeError("完成 SYNTHESIS 时缺少模型调用前 Trace 证据。")

    @staticmethod
    async def _insert_run_state_trace(
        connection,
        context: SynthesisContext,
        status: str,
        failure_type: str | None,
        reason_code: str | None,
    ) -> None:
        """记录最终 Run 状态，不复制 final_output。"""
        await connection.execute(
            """
            INSERT INTO trace_span
            (tenant_id, run_id, span_id, parent_span_id, span_type, span_name,
             output_json, status, error_message)
            VALUES ($1, $2, $3, $4, 'RUN_STATE', $5, $6::jsonb, $5, $7)
            ON CONFLICT (run_id, span_id) DO NOTHING
            """,
            context.tenant_id,
            context.run_id,
            PostgresSynthesisRepository._bounded_identity(
                context.run_id,
                status,
                128,
            ),
            PostgresSynthesisRepository._span_id(
                context.run_id,
                context.step_no,
                context.attempt_no,
            ),
            status,
            json.dumps(
                {
                    "runStatus": status,
                    **(
                        {"failureType": failure_type}
                        if failure_type is not None
                        else {}
                    ),
                },
                ensure_ascii=False,
            ),
            reason_code,
        )

    @staticmethod
    async def _record_audit(
        connection,
        context: SynthesisContext,
        action: str,
        result: str,
        request_params: dict[str, Any],
    ) -> None:
        """记录合成治理元数据，不保存 Prompt、证据、模型原文或最终业务输出。"""
        await connection.execute(
            """
            INSERT INTO audit_log
            (tenant_id, user_id, action, resource_type, resource_id,
             request_params, result, risk_level)
            VALUES ($1, 'agentflow-runtime', $2, 'AGENT_RUN', $3,
                    $4::jsonb, $5, 'LOW')
            """,
            context.tenant_id,
            action,
            context.run_id,
            json.dumps(request_params, ensure_ascii=False),
            result,
        )

    @staticmethod
    def _json_object(value: Any, reason_code: str) -> dict[str, Any]:
        """解析必须为 JSON 对象的数据库字段，并转换为稳定契约错误。"""
        try:
            parsed = json.loads(value) if isinstance(value, str) else value
        except (TypeError, json.JSONDecodeError) as exception:
            raise SynthesisPermanentError(reason_code) from exception
        if not isinstance(parsed, dict):
            raise SynthesisPermanentError(reason_code)
        return parsed

    @classmethod
    def _nullable_json_object(
        cls,
        value: Any,
        reason_code: str,
    ) -> dict[str, Any] | None:
        """允许 Run 输入为 NULL，其余非对象值仍按损坏数据拒绝。"""
        return None if value is None else cls._json_object(value, reason_code)

    @staticmethod
    def _lease_is_active(lease_expires_at: datetime | None) -> bool:
        """兼容 asyncpg 返回的无时区时间，并按 UTC 判断租约是否仍有效。"""
        if lease_expires_at is None:
            return False
        now = datetime.now(timezone.utc)
        if lease_expires_at.tzinfo is None:
            now = now.replace(tzinfo=None)
        return lease_expires_at > now

    @staticmethod
    def _snapshot_id(
        run_id: str,
        step_no: int,
        attempt_no: int,
        outcome: str,
    ) -> str:
        """生成合成快照的确定性业务标识。"""
        return PostgresSynthesisRepository._bounded_identity(
            run_id,
            f"STEP:{step_no}:ATTEMPT:{attempt_no}:{outcome}",
            192,
        )

    @staticmethod
    def _span_id(run_id: str, step_no: int, attempt_no: int) -> str:
        """生成一次合成尝试的确定性 Trace 标识。"""
        return PostgresSynthesisRepository._bounded_identity(
            run_id,
            f"SYNTHESIS:{step_no}:{attempt_no}",
            128,
        )

    @staticmethod
    def _bounded_identity(prefix: str, suffix: str, max_length: int) -> str:
        """超长业务标识使用 SHA-256 后缀，避免简单截断造成主键碰撞。"""
        value = f"{prefix}:{suffix}"
        if len(value) <= max_length:
            return value
        digest = hashlib.sha256(value.encode("utf-8")).hexdigest()
        retained = max_length - len(digest) - 1
        return f"{value[:retained]}:{digest}"

    @staticmethod
    def _result(
        decision: SynthesisDecision,
        run_status: str | None,
        failure_type: str | None = None,
        failure_reason: str | None = None,
    ) -> SynthesisExecutionResult:
        """创建不携带模型输出的稳定执行结果。"""
        return SynthesisExecutionResult(
            decision=decision,
            run_status=run_status,
            failure_type=failure_type,
            failure_reason=failure_reason,
        )
