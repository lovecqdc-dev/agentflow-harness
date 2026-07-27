import hashlib
import json
from dataclasses import dataclass
from typing import Any, Protocol

from asyncpg import Pool

from app.state.models import AgentState
from app.tools.models import (
    PreparedToolCall,
    ToolContract,
    ToolExecutionResult,
    ToolExecutionStatus,
    ToolInvocation,
    ToolPreparation,
)
from app.tools.policy import ToolGatewayPolicy, ToolPolicyError


class ToolGatewayRepository(Protocol):
    """定义 Tool Gateway 两段事务的持久化协议。"""

    async def prepare(
        self,
        invocation: ToolInvocation,
        claim_token: str,
    ) -> ToolPreparation:
        """在适配器调用前完成治理检查和数据库领取。"""

    async def finish(
        self,
        prepared_call: PreparedToolCall,
        result: ToolExecutionResult,
        duration_ms: int,
    ) -> ToolExecutionResult:
        """提交适配器结果及关联状态。"""


@dataclass(frozen=True)
class _LockedStep:
    """保存准备事务锁定后的 Run 和步骤字段。"""

    run_status: str
    agent_id: int
    user_id: str
    step_type: str
    step_status: str
    tool_code: str | None
    input_data: Any
    retry_count: int


class PostgresToolGatewayRepository:
    """
    使用 PostgreSQL 实现 Tool Gateway 的治理和幂等事实记录。

    prepare 事务必须先写入 RUNNING、Tool Call、AgentState、Trace 和 Audit，之后调用适配器；
    finish 事务使用 claim_token 防止租约过期的旧执行者覆盖新结果。
    """

    _TERMINAL_RUN_STATUSES = frozenset(
        {"SUCCEEDED", "FAILED", "CANCELED", "TIMEOUT"}
    )

    def __init__(self, pool: Pool, policy: ToolGatewayPolicy):
        """保存数据库连接池和纯策略对象，确保准备与完成事务使用同一治理规则。"""
        self._pool = pool
        self._policy = policy

    async def prepare(
        self,
        invocation: ToolInvocation,
        claim_token: str,
    ) -> ToolPreparation:
        """锁定目标步骤，重新校验所有治理条件，并领取一次有租约的调用。"""
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                locked = await self._lock_step(connection, invocation)
                if locked is None:
                    return ToolPreparation(
                        result=self._result(
                            ToolExecutionStatus.FAILED_TERMINAL,
                            "permission_denied",
                            "TOOL_STEP_NOT_FOUND",
                            None,
                        )
                    )
                if locked.run_status in self._TERMINAL_RUN_STATUSES:
                    return ToolPreparation(
                        result=self._result(
                            ToolExecutionStatus.FAILED_TERMINAL,
                            "tool_execution_error",
                            "RUN_ALREADY_TERMINAL",
                            locked.run_status,
                        )
                    )
                if (
                    locked.run_status == "WAITING_REVIEW"
                    and locked.step_status == "WAITING_REVIEW"
                ):
                    return ToolPreparation(
                        result=self._result(
                            ToolExecutionStatus.WAITING_REVIEW,
                            None,
                            None,
                            "WAITING_REVIEW",
                        )
                    )
                if locked.run_status != "RUNNING":
                    return ToolPreparation(
                        result=self._result(
                            ToolExecutionStatus.IN_PROGRESS,
                            None,
                            "RUN_NOT_READY_FOR_TOOL",
                            locked.run_status,
                        )
                    )
                if locked.step_type != "TOOL":
                    return await self._reject(
                        connection,
                        invocation,
                        locked,
                        "executor_error",
                        "TOOL_GATEWAY_STEP_TYPE_INVALID",
                        None,
                        None,
                    )

                contract = await self._load_contract(
                    connection,
                    invocation.tenant_id,
                    locked.agent_id,
                    locked.tool_code,
                )
                if contract is None:
                    return await self._reject(
                        connection,
                        invocation,
                        locked,
                        "permission_denied",
                        "TOOL_NOT_BOUND_OR_DISABLED",
                        None,
                        None,
                    )

                expected_attempt = locked.retry_count + 1
                expected_key = self._idempotency_key(
                    invocation.run_id,
                    invocation.step_no,
                    expected_attempt,
                )
                if not isinstance(locked.input_data, dict):
                    return await self._reject(
                        connection,
                        invocation,
                        locked,
                        "invalid_tool_arguments",
                        "TOOL_STEP_INPUT_INVALID",
                        contract,
                        expected_attempt,
                    )
                if (
                    invocation.tool_code != locked.tool_code
                    or invocation.input_data != locked.input_data
                    or invocation.idempotency_key != expected_key
                ):
                    return await self._reject(
                        connection,
                        invocation,
                        locked,
                        "permission_denied",
                        "TOOL_INVOCATION_MISMATCH",
                        contract,
                        expected_attempt,
                    )

                if not await self._is_active_user(
                    connection,
                    invocation.tenant_id,
                    locked.user_id,
                ):
                    return await self._reject(
                        connection,
                        invocation,
                        locked,
                        "permission_denied",
                        "TOOL_USER_NOT_ACTIVE",
                        contract,
                        expected_attempt,
                    )

                try:
                    self._policy.validate_contract(contract)
                    self._policy.validate_input(contract, locked.input_data)
                except ToolPolicyError as exception:
                    return await self._reject(
                        connection,
                        invocation,
                        locked,
                        exception.failure_type,
                        exception.reason_code,
                        contract,
                        expected_attempt,
                    )

                if expected_attempt > contract.retry_count + 1:
                    return await self._reject(
                        connection,
                        invocation,
                        locked,
                        "tool_execution_error",
                        "TOOL_RETRY_EXHAUSTED",
                        contract,
                        expected_attempt,
                    )

                existing = await self._load_call_by_key(
                    connection,
                    invocation.tenant_id,
                    invocation.idempotency_key,
                )
                if existing is not None:
                    replay = await self._replay_or_reclaim(
                        connection,
                        invocation,
                        locked,
                        contract,
                        existing,
                        claim_token,
                    )
                    if replay is not None:
                        return replay

                if self._policy.requires_review(contract):
                    return await self._hold_for_review(
                        connection,
                        invocation,
                        locked,
                        contract,
                        expected_attempt,
                    )

                call_id = await self._insert_executing_call(
                    connection,
                    invocation,
                    contract,
                    expected_attempt,
                    claim_token,
                )
                await self._mark_step_running(connection, invocation)
                await self._record_started_evidence(
                    connection,
                    invocation,
                    contract,
                    call_id,
                    expected_attempt,
                )
                return ToolPreparation(
                    prepared_call=PreparedToolCall(
                        call_id=call_id,
                        claim_token=claim_token,
                        attempt_no=expected_attempt,
                        invocation=invocation,
                        contract=contract,
                    )
                )

    async def finish(
        self,
        prepared_call: PreparedToolCall,
        result: ToolExecutionResult,
        duration_ms: int,
    ) -> ToolExecutionResult:
        """使用领取令牌提交结果，原子推进步骤、依赖步骤、Run 和可观测记录。"""
        invocation = prepared_call.invocation
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                call_row = await connection.fetchrow(
                    """
                    SELECT status, output_json
                    FROM tool_call_log
                    WHERE tenant_id = $1 AND id = $2 AND claim_token = $3
                    FOR UPDATE
                    """,
                    invocation.tenant_id,
                    prepared_call.call_id,
                    prepared_call.claim_token,
                )
                if call_row is None:
                    run_row = await connection.fetchrow(
                        """
                        SELECT status
                        FROM agent_run
                        WHERE tenant_id = $1 AND run_id = $2
                        """,
                        invocation.tenant_id,
                        invocation.run_id,
                    )
                    return ToolExecutionResult(
                        ToolExecutionStatus.IN_PROGRESS,
                        None,
                        None,
                        "TOOL_CALL_CLAIM_LOST",
                        None if run_row is None else run_row["status"],
                    )

                locked = await self._lock_step(connection, invocation)
                if locked is None:
                    raise RuntimeError("完成工具调用时找不到已领取的租户步骤。")
                if locked.step_status != "RUNNING":
                    return self._result_from_call(call_row, locked.run_status)

                effective = self._effective_result(prepared_call, result)
                if (
                    effective.status == ToolExecutionStatus.SUCCEEDED
                    and effective.output_data is not None
                ):
                    try:
                        await self._validate_direct_final_output(
                            connection,
                            prepared_call,
                            effective.output_data,
                        )
                    except ToolPolicyError as exception:
                        effective = ToolExecutionResult(
                            ToolExecutionStatus.FAILED_TERMINAL,
                            None,
                            exception.failure_type,
                            exception.reason_code,
                        )
                await self._update_call_result(
                    connection,
                    prepared_call,
                    effective,
                    duration_ms,
                )
                run_status = await self._update_step_and_run(
                    connection,
                    prepared_call,
                    effective,
                )
                snapshot_type = f"STEP_{effective.status.value}"
                await self._record_state_snapshot(
                    connection,
                    invocation.tenant_id,
                    invocation.run_id,
                    invocation.step_no,
                    snapshot_type,
                    self._snapshot_id(
                        invocation.run_id,
                        invocation.step_no,
                        prepared_call.attempt_no,
                        effective.status.value,
                    ),
                )
                await self._complete_trace(
                    connection,
                    prepared_call,
                    effective,
                    duration_ms,
                )
                await self._record_audit(
                    connection,
                    invocation,
                    "tool.execute.finish",
                    "SUCCESS"
                    if effective.status == ToolExecutionStatus.SUCCEEDED
                    else "FAILED",
                    prepared_call.contract.risk_level,
                    {
                        "attemptNo": prepared_call.attempt_no,
                        "status": effective.status.value,
                        "failureType": effective.failure_type,
                    },
                )
                return ToolExecutionResult(
                    effective.status,
                    effective.output_data,
                    effective.failure_type,
                    effective.failure_reason,
                    run_status,
                )

    async def _validate_direct_final_output(
        self,
        connection,
        prepared_call: PreparedToolCall,
        output_data: dict[str, Any],
    ) -> None:
        """
        仅在当前工具是最后一个未完成步骤时检查 Agent Output Schema。

        如果后面还有 TOOL 或 SYNTHESIS，本次输出只是中间结果，不应误用最终业务契约校验。
        """
        rows = await self._load_step_states(
            connection,
            prepared_call.invocation.tenant_id,
            prepared_call.invocation.run_id,
        )
        if any(
            int(row["step_no"]) != prepared_call.invocation.step_no
            and row["status"] != "SUCCEEDED"
            for row in rows
        ):
            return

        schema_row = await connection.fetchrow(
            """
            SELECT a.output_schema_id, s.schema_json
            FROM agent_run r
            JOIN agent_config a
              ON a.tenant_id = r.tenant_id
             AND a.id = r.agent_id
             AND a.version = r.agent_version
            LEFT JOIN output_schema s
              ON s.tenant_id = a.tenant_id
             AND s.id = a.output_schema_id
            WHERE r.tenant_id = $1 AND r.run_id = $2
            """,
            prepared_call.invocation.tenant_id,
            prepared_call.invocation.run_id,
        )
        if schema_row is None:
            raise ToolPolicyError(
                "AGENT_CONFIG_MISSING_AT_COMPLETION",
                "schema_invalid",
            )
        if schema_row["output_schema_id"] is None:
            return
        if schema_row["schema_json"] is None:
            raise ToolPolicyError(
                "AGENT_OUTPUT_SCHEMA_MISSING",
                "schema_invalid",
            )
        schema = self._json_object(
            schema_row["schema_json"],
            "AGENT_OUTPUT_SCHEMA_INVALID",
        )
        self._policy.validate_business_output(schema, output_data)

    @staticmethod
    async def _lock_step(
        connection,
        invocation: ToolInvocation,
    ) -> _LockedStep | None:
        """始终按 tenant_id + run_id + step_no 锁定，不能依赖全局 run_id 假设。"""
        row = await connection.fetchrow(
            """
            SELECT r.status AS run_status, r.agent_id, r.user_id,
                   s.step_type, s.status AS step_status, s.tool_code,
                   s.input_json, s.retry_count
            FROM agent_run r
            JOIN agent_step s
              ON s.tenant_id = r.tenant_id
             AND s.run_id = r.run_id
            WHERE r.tenant_id = $1 AND r.run_id = $2 AND s.step_no = $3
            FOR UPDATE OF r, s
            """,
            invocation.tenant_id,
            invocation.run_id,
            invocation.step_no,
        )
        if row is None:
            return None
        return _LockedStep(
            run_status=row["run_status"],
            agent_id=int(row["agent_id"]),
            user_id=row["user_id"],
            step_type=row["step_type"],
            step_status=row["step_status"],
            tool_code=row["tool_code"],
            input_data=PostgresToolGatewayRepository._json_value(row["input_json"]),
            retry_count=int(row["retry_count"]),
        )

    @staticmethod
    async def _load_contract(
        connection,
        tenant_id: str,
        agent_id: int,
        tool_code: str | None,
    ) -> ToolContract | None:
        """
        只接受唯一的启用绑定。

        同一 Agent 如果同时绑定两个相同 tool_code 版本会产生执行歧义，因此必须失败关闭。
        """
        rows = await connection.fetch(
            """
            SELECT t.id, t.tool_code, t.version, t.tool_type, t.input_schema,
                   t.output_schema, t.risk_level, t.timeout_seconds,
                   t.retry_count, t.need_human_review, t.idempotent, t.side_effect
            FROM agent_tool_relation relation
            JOIN tool_config t
              ON t.tenant_id = relation.tenant_id
             AND t.id = relation.tool_id
            WHERE relation.tenant_id = $1
              AND relation.agent_id = $2
              AND relation.enabled = TRUE
              AND t.enabled = TRUE
              AND t.tool_code = $3
            ORDER BY t.id
            """,
            tenant_id,
            agent_id,
            tool_code,
        )
        if len(rows) != 1:
            return None
        row = rows[0]
        return ToolContract(
            tool_id=int(row["id"]),
            tool_code=row["tool_code"],
            tool_version=row["version"],
            tool_type=row["tool_type"],
            input_schema=PostgresToolGatewayRepository._json_value(
                row["input_schema"]
            ),
            output_schema=PostgresToolGatewayRepository._json_value(
                row["output_schema"]
            ),
            risk_level=row["risk_level"],
            timeout_seconds=int(row["timeout_seconds"]),
            retry_count=int(row["retry_count"]),
            need_human_review=bool(row["need_human_review"]),
            idempotent=bool(row["idempotent"]),
            side_effect=bool(row["side_effect"]),
        )

    @staticmethod
    async def _is_active_user(
        connection,
        tenant_id: str,
        user_id: str,
    ) -> bool:
        """
        校验发起 Run 的账户仍属于当前租户且处于 ACTIVE。

        当前阶段尚无完整 RBAC 权限表，因此这里实现账户存活权限基线，细粒度角色策略后续扩展。
        """
        row = await connection.fetchrow(
            """
            SELECT roles
            FROM user_account
            WHERE tenant_id = $1 AND user_id = $2 AND status = 'ACTIVE'
            """,
            tenant_id,
            user_id,
        )
        if row is None:
            return False
        roles = PostgresToolGatewayRepository._json_value(row["roles"])
        return (
            isinstance(roles, list)
            and bool(roles)
            and all(isinstance(role, str) and role for role in roles)
        )

    @staticmethod
    async def _load_call_by_key(
        connection,
        tenant_id: str,
        idempotency_key: str,
    ):
        """锁定同租户幂等键，供重复结果回放或过期租约恢复。"""
        return await connection.fetchrow(
            """
            SELECT id, tool_code, tool_version, input_json, risk_level,
                   status, output_json, error_message, attempt_no,
                   claim_token, lease_expires_at,
                   lease_expires_at IS NOT NULL AND lease_expires_at <= NOW()
                       AS lease_expired
            FROM tool_call_log
            WHERE tenant_id = $1 AND idempotency_key = $2
            FOR UPDATE
            """,
            tenant_id,
            idempotency_key,
        )

    async def _replay_or_reclaim(
        self,
        connection,
        invocation: ToolInvocation,
        locked: _LockedStep,
        contract: ToolContract,
        existing,
        claim_token: str,
    ) -> ToolPreparation | None:
        """回放结果、领取一次已批准调用；租约过期恢复仍只允许幂等工具。"""
        status = existing["status"]
        if status == "SUCCEEDED":
            return ToolPreparation(
                result=ToolExecutionResult(
                    ToolExecutionStatus.SUCCEEDED,
                    self._nullable_json_object(existing["output_json"]),
                    run_status=locked.run_status,
                )
            )
        if status == "REVIEW_REQUIRED":
            return ToolPreparation(
                result=self._result(
                    ToolExecutionStatus.WAITING_REVIEW,
                    None,
                    None,
                    "WAITING_REVIEW",
                )
            )
        if status == "REVIEW_APPROVED":
            if (
                existing["tool_code"] != contract.tool_code
                or existing["tool_version"] != contract.tool_version
                or self._json_value(existing["input_json"]) != locked.input_data
                or not await self._approved_review_matches(
                    connection,
                    invocation.tenant_id,
                    int(existing["id"]),
                    contract,
                    int(existing["attempt_no"]),
                )
            ):
                return await self._reject(
                    connection,
                    invocation,
                    locked,
                    "permission_denied",
                    "APPROVED_TOOL_GOVERNANCE_CHANGED",
                    contract,
                    int(existing["attempt_no"]),
                )
            updated = await connection.execute(
                """
                UPDATE tool_call_log
                SET status = 'EXECUTING',
                    claim_token = $3,
                    lease_expires_at = NOW() + make_interval(secs => $4),
                    updated_at = NOW()
                WHERE tenant_id = $1 AND id = $2
                  AND status = 'REVIEW_APPROVED'
                """,
                invocation.tenant_id,
                int(existing["id"]),
                claim_token,
                contract.timeout_seconds + 10,
            )
            if updated != "UPDATE 1":
                raise RuntimeError("领取已批准工具调用时发生并发冲突。")
            await self._mark_step_running(connection, invocation)
            await self._record_started_evidence(
                connection,
                invocation,
                contract,
                int(existing["id"]),
                int(existing["attempt_no"]),
            )
            return ToolPreparation(
                prepared_call=PreparedToolCall(
                    call_id=int(existing["id"]),
                    claim_token=claim_token,
                    attempt_no=int(existing["attempt_no"]),
                    invocation=invocation,
                    contract=contract,
                )
            )
        if status in {
            "FAILED_TERMINAL",
            "ARG_INVALID",
            "TIMEOUT",
            "REVIEW_REJECTED",
        }:
            return ToolPreparation(
                result=self._result(
                    ToolExecutionStatus.FAILED_TERMINAL,
                    "tool_execution_error",
                    existing["error_message"],
                    locked.run_status,
                )
            )
        if status == "FAILED_RETRYABLE":
            return None
        if status == "EXECUTING":
            if not bool(existing["lease_expired"]):
                return ToolPreparation(
                    result=self._result(
                        ToolExecutionStatus.IN_PROGRESS,
                        None,
                        "TOOL_CALL_LEASE_ACTIVE",
                        locked.run_status,
                    )
                )
            if not contract.idempotent:
                return await self._reject(
                    connection,
                    invocation,
                    locked,
                    "tool_execution_error",
                    "NON_IDEMPOTENT_TOOL_LEASE_EXPIRED",
                    contract,
                    int(existing["attempt_no"]),
                )
            updated = await connection.execute(
                """
                UPDATE tool_call_log
                SET claim_token = $3,
                    lease_expires_at = NOW() + make_interval(secs => $4),
                    updated_at = NOW()
                WHERE tenant_id = $1 AND id = $2 AND status = 'EXECUTING'
                """,
                invocation.tenant_id,
                int(existing["id"]),
                claim_token,
                contract.timeout_seconds + 10,
            )
            if updated != "UPDATE 1":
                raise RuntimeError("恢复工具调用租约时发生并发冲突。")
            await self._record_audit(
                connection,
                invocation,
                "tool.execute.reclaim",
                "SUCCESS",
                contract.risk_level,
                {"attemptNo": int(existing["attempt_no"])},
            )
            return ToolPreparation(
                prepared_call=PreparedToolCall(
                    call_id=int(existing["id"]),
                    claim_token=claim_token,
                    attempt_no=int(existing["attempt_no"]),
                    invocation=invocation,
                    contract=contract,
                )
            )
        return await self._reject(
            connection,
            invocation,
            locked,
            "tool_execution_error",
            "TOOL_CALL_STATUS_INVALID",
            contract,
            int(existing["attempt_no"]),
        )

    @staticmethod
    async def _approved_review_matches(
        connection,
        tenant_id: str,
        tool_call_id: int,
        contract: ToolContract,
        attempt_no: int,
    ) -> bool:
        """
        确认批准结论仍对应相同风险治理快照。

        Tool Config 当前仍允许同版本更新，因此不能只比较 version。这里同时比较审核时保存的风险、
        副作用和尝试次数；任一变化都失败关闭并要求创建新的执行事实，不能沿用旧批准。
        """
        row = await connection.fetchrow(
            """
            SELECT review_status, review_content
            FROM human_review
            WHERE tenant_id = $1 AND tool_call_id = $2
            """,
            tenant_id,
            tool_call_id,
        )
        if row is None or row["review_status"] != "APPROVED":
            return False
        content = PostgresToolGatewayRepository._json_value(row["review_content"])
        return isinstance(content, dict) and content == {
            "toolCode": contract.tool_code,
            "toolVersion": contract.tool_version,
            "riskLevel": contract.risk_level,
            "sideEffect": contract.side_effect,
            "attemptNo": attempt_no,
        }

    async def _hold_for_review(
        self,
        connection,
        invocation: ToolInvocation,
        locked: _LockedStep,
        contract: ToolContract,
        attempt_no: int,
    ) -> ToolPreparation:
        """持久化待审核调用和审核单，不创建执行 claim，也不调用适配器。"""
        call_id = await connection.fetchval(
            """
            INSERT INTO tool_call_log
            (tenant_id, run_id, step_no, tool_code, tool_version,
             idempotency_key, attempt_no, input_json, status, risk_level,
             review_required, created_at, updated_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8::jsonb,
                    'REVIEW_REQUIRED', $9, TRUE, NOW(), NOW())
            ON CONFLICT (tenant_id, idempotency_key) DO UPDATE
            SET updated_at = tool_call_log.updated_at
            RETURNING id
            """,
            invocation.tenant_id,
            invocation.run_id,
            invocation.step_no,
            contract.tool_code,
            contract.tool_version,
            invocation.idempotency_key,
            attempt_no,
            json.dumps(locked.input_data, ensure_ascii=False),
            contract.risk_level,
        )
        await connection.execute(
            """
            INSERT INTO human_review
            (tenant_id, run_id, step_no, tool_call_id, review_type,
             review_status, review_content, created_at, updated_at)
            VALUES ($1, $2, $3, $4, 'TOOL_CALL', 'PENDING', $5::jsonb,
                    NOW(), NOW())
            ON CONFLICT (tenant_id, tool_call_id) DO UPDATE
            SET updated_at = human_review.updated_at
            """,
            invocation.tenant_id,
            invocation.run_id,
            invocation.step_no,
            call_id,
            json.dumps(
                {
                    "toolCode": contract.tool_code,
                    "toolVersion": contract.tool_version,
                    "riskLevel": contract.risk_level,
                    "sideEffect": contract.side_effect,
                    "attemptNo": attempt_no,
                },
                ensure_ascii=False,
            ),
        )
        await connection.execute(
            """
            UPDATE agent_step
            SET status = 'WAITING_REVIEW', updated_at = NOW()
            WHERE tenant_id = $1 AND run_id = $2 AND step_no = $3
              AND status IN ('READY', 'FAILED_RETRYABLE')
            """,
            invocation.tenant_id,
            invocation.run_id,
            invocation.step_no,
        )
        await connection.execute(
            """
            UPDATE agent_run
            SET status = 'WAITING_REVIEW', current_step_no = $3, updated_at = NOW()
            WHERE tenant_id = $1 AND run_id = $2 AND status = 'RUNNING'
            """,
            invocation.tenant_id,
            invocation.run_id,
            invocation.step_no,
        )
        await self._record_state_snapshot(
            connection,
            invocation.tenant_id,
            invocation.run_id,
            invocation.step_no,
            "STEP_WAITING_REVIEW",
            self._snapshot_id(
                invocation.run_id,
                invocation.step_no,
                attempt_no,
                "WAITING_REVIEW",
            ),
        )
        await self._insert_trace(
            connection,
            invocation,
            attempt_no,
            call_id,
            "WAITING_REVIEW",
            None,
        )
        await self._record_audit(
            connection,
            invocation,
            "tool.execute.review_required",
            "SUCCESS",
            contract.risk_level,
            {"attemptNo": attempt_no, "reviewRequired": True},
        )
        return ToolPreparation(
            result=self._result(
                ToolExecutionStatus.WAITING_REVIEW,
                None,
                None,
                "WAITING_REVIEW",
            )
        )

    async def _reject(
        self,
        connection,
        invocation: ToolInvocation,
        locked: _LockedStep,
        failure_type: str,
        reason_code: str,
        contract: ToolContract | None,
        attempt_no: int | None,
    ) -> ToolPreparation:
        """在同一事务中拒绝调用并把 Run 收敛为 FAILED。"""
        resolved_attempt = attempt_no or locked.retry_count + 1
        status = (
            "ARG_INVALID"
            if failure_type == "invalid_tool_arguments"
            else "FAILED_TERMINAL"
        )
        trusted_idempotency_key = self._idempotency_key(
            invocation.run_id,
            invocation.step_no,
            resolved_attempt,
        )
        call_id = await connection.fetchval(
            """
            INSERT INTO tool_call_log
            (tenant_id, run_id, step_no, tool_code, tool_version,
             idempotency_key, attempt_no, input_json, status, risk_level,
             review_required, error_message, created_at, updated_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8::jsonb, $9, $10,
                    FALSE, $11, NOW(), NOW())
            ON CONFLICT (tenant_id, idempotency_key) DO UPDATE
            SET status = EXCLUDED.status,
                error_message = EXCLUDED.error_message,
                claim_token = NULL,
                lease_expires_at = NULL,
                updated_at = NOW()
            RETURNING id
            """,
            invocation.tenant_id,
            invocation.run_id,
            invocation.step_no,
            locked.tool_code or invocation.tool_code,
            None if contract is None else contract.tool_version,
            trusted_idempotency_key,
            resolved_attempt,
            json.dumps(locked.input_data, ensure_ascii=False),
            status,
            None if contract is None else contract.risk_level,
            reason_code,
        )
        await connection.execute(
            """
            UPDATE agent_step
            SET status = 'FAILED_TERMINAL', completed_at = NOW(),
                error_message = $4, updated_at = NOW()
            WHERE tenant_id = $1 AND run_id = $2 AND step_no = $3
              AND status IN ('READY', 'FAILED_RETRYABLE', 'RUNNING')
            """,
            invocation.tenant_id,
            invocation.run_id,
            invocation.step_no,
            reason_code,
        )
        await connection.execute(
            """
            UPDATE agent_run
            SET status = 'FAILED', current_step_no = $3,
                failure_type = $4, failure_reason = $5,
                completed_at = NOW(), updated_at = NOW()
            WHERE tenant_id = $1 AND run_id = $2
              AND status IN ('RUNNING', 'WAITING_REVIEW')
            """,
            invocation.tenant_id,
            invocation.run_id,
            invocation.step_no,
            failure_type,
            reason_code,
        )
        await self._record_state_snapshot(
            connection,
            invocation.tenant_id,
            invocation.run_id,
            invocation.step_no,
            "STEP_FAILED_TERMINAL",
            self._snapshot_id(
                invocation.run_id,
                invocation.step_no,
                resolved_attempt,
                "FAILED_TERMINAL",
            ),
        )
        await self._insert_trace(
            connection,
            invocation,
            resolved_attempt,
            call_id,
            "FAILED",
            reason_code,
        )
        await self._record_audit(
            connection,
            invocation,
            "tool.execute.reject",
            "FAILED",
            "MEDIUM" if contract is None else contract.risk_level,
            {
                "attemptNo": resolved_attempt,
                "failureType": failure_type,
                "reason": reason_code,
            },
        )
        return ToolPreparation(
            result=self._result(
                ToolExecutionStatus.FAILED_TERMINAL,
                failure_type,
                reason_code,
                "FAILED",
            )
        )

    @staticmethod
    async def _insert_executing_call(
        connection,
        invocation: ToolInvocation,
        contract: ToolContract,
        attempt_no: int,
        claim_token: str,
    ) -> int:
        """创建带唯一幂等键和有限租约的 EXECUTING 调用记录。"""
        call_id = await connection.fetchval(
            """
            INSERT INTO tool_call_log
            (tenant_id, run_id, step_no, tool_code, tool_version,
             idempotency_key, attempt_no, claim_token, lease_expires_at,
             input_json, status, risk_level, review_required,
             created_at, updated_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8,
                    NOW() + make_interval(secs => $9), $10::jsonb,
                    'EXECUTING', $11, FALSE, NOW(), NOW())
            RETURNING id
            """,
            invocation.tenant_id,
            invocation.run_id,
            invocation.step_no,
            contract.tool_code,
            contract.tool_version,
            invocation.idempotency_key,
            attempt_no,
            claim_token,
            contract.timeout_seconds + 10,
            json.dumps(invocation.input_data, ensure_ascii=False),
            contract.risk_level,
        )
        return int(call_id)

    @staticmethod
    async def _mark_step_running(connection, invocation: ToolInvocation) -> None:
        """只允许 READY 或可重试失败步骤进入 RUNNING。"""
        updated = await connection.execute(
            """
            UPDATE agent_step
            SET status = 'RUNNING',
                started_at = COALESCE(started_at, NOW()),
                error_message = NULL,
                updated_at = NOW()
            WHERE tenant_id = $1 AND run_id = $2 AND step_no = $3
              AND status IN ('READY', 'FAILED_RETRYABLE')
            """,
            invocation.tenant_id,
            invocation.run_id,
            invocation.step_no,
        )
        if updated != "UPDATE 1":
            raise RuntimeError("领取 READY 工具步骤时发生并发冲突。")

    async def _record_started_evidence(
        self,
        connection,
        invocation: ToolInvocation,
        contract: ToolContract,
        call_id: int,
        attempt_no: int,
    ) -> None:
        """在适配器运行前提交最小 AgentState、Trace 和 Audit 证据。"""
        await self._record_state_snapshot(
            connection,
            invocation.tenant_id,
            invocation.run_id,
            invocation.step_no,
            "STEP_STARTED",
            self._snapshot_id(
                invocation.run_id,
                invocation.step_no,
                attempt_no,
                "STARTED",
            ),
        )
        await self._insert_trace(
            connection,
            invocation,
            attempt_no,
            call_id,
            "RUNNING",
            None,
        )
        await self._record_audit(
            connection,
            invocation,
            "tool.execute.start",
            "SUCCESS",
            contract.risk_level,
            {"attemptNo": attempt_no, "toolVersion": contract.tool_version},
        )

    @staticmethod
    def _effective_result(
        prepared_call: PreparedToolCall,
        result: ToolExecutionResult,
    ) -> ToolExecutionResult:
        """超过 Tool Contract 重试次数后，将可重试结果稳定收敛为终态失败。"""
        if (
            result.status == ToolExecutionStatus.FAILED_RETRYABLE
            and prepared_call.attempt_no > prepared_call.contract.retry_count
        ):
            return ToolExecutionResult(
                ToolExecutionStatus.FAILED_TERMINAL,
                None,
                result.failure_type,
                "TOOL_RETRY_EXHAUSTED",
            )
        return result

    @staticmethod
    async def _update_call_result(
        connection,
        prepared_call: PreparedToolCall,
        result: ToolExecutionResult,
        duration_ms: int,
    ) -> None:
        """保存经过 Schema 校验的输出或稳定失败码，并立即清除调用租约。"""
        status = result.status.value
        updated = await connection.execute(
            """
            UPDATE tool_call_log
            SET status = $4,
                output_json = $5::jsonb,
                duration_ms = $6,
                error_message = $7,
                claim_token = NULL,
                lease_expires_at = NULL,
                updated_at = NOW()
            WHERE tenant_id = $1 AND id = $2 AND claim_token = $3
              AND status = 'EXECUTING'
            """,
            prepared_call.invocation.tenant_id,
            prepared_call.call_id,
            prepared_call.claim_token,
            status,
            None
            if result.output_data is None
            else json.dumps(result.output_data, ensure_ascii=False),
            duration_ms,
            result.failure_reason,
        )
        if updated != "UPDATE 1":
            raise RuntimeError("提交工具调用结果时丢失领取权。")

    async def _update_step_and_run(
        self,
        connection,
        prepared_call: PreparedToolCall,
        result: ToolExecutionResult,
    ) -> str:
        """根据工具结果推进步骤、依赖步骤和 Run，且不执行 SYNTHESIS。"""
        invocation = prepared_call.invocation
        if result.status == ToolExecutionStatus.SUCCEEDED:
            await connection.execute(
                """
                UPDATE agent_step
                SET status = 'SUCCEEDED', completed_at = NOW(),
                    error_message = NULL, updated_at = NOW()
                WHERE tenant_id = $1 AND run_id = $2 AND step_no = $3
                  AND status = 'RUNNING'
                """,
                invocation.tenant_id,
                invocation.run_id,
                invocation.step_no,
            )
            await self._promote_ready_steps(
                connection,
                invocation.tenant_id,
                invocation.run_id,
            )
            steps = await self._load_step_states(
                connection,
                invocation.tenant_id,
                invocation.run_id,
            )
            if steps and all(row["status"] == "SUCCEEDED" for row in steps):
                await connection.execute(
                    """
                    UPDATE agent_run
                    SET status = 'SUCCEEDED', current_step_no = NULL,
                        final_output = $3::jsonb, completed_at = NOW(), updated_at = NOW()
                    WHERE tenant_id = $1 AND run_id = $2 AND status = 'RUNNING'
                    """,
                    invocation.tenant_id,
                    invocation.run_id,
                    json.dumps(result.output_data, ensure_ascii=False),
                )
                return "SUCCEEDED"
            next_step = self._current_step_no(steps)
            await connection.execute(
                """
                UPDATE agent_run
                SET current_step_no = $3, updated_at = NOW()
                WHERE tenant_id = $1 AND run_id = $2 AND status = 'RUNNING'
                """,
                invocation.tenant_id,
                invocation.run_id,
                next_step,
            )
            return "RUNNING"

        if result.status == ToolExecutionStatus.FAILED_RETRYABLE:
            await connection.execute(
                """
                UPDATE agent_step
                SET status = 'FAILED_RETRYABLE', retry_count = $4,
                    error_message = $5, updated_at = NOW()
                WHERE tenant_id = $1 AND run_id = $2 AND step_no = $3
                  AND status = 'RUNNING'
                """,
                invocation.tenant_id,
                invocation.run_id,
                invocation.step_no,
                prepared_call.attempt_no,
                result.failure_reason,
            )
            return "RUNNING"

        await connection.execute(
            """
            UPDATE agent_step
            SET status = 'FAILED_TERMINAL', retry_count = $4,
                completed_at = NOW(), error_message = $5, updated_at = NOW()
            WHERE tenant_id = $1 AND run_id = $2 AND step_no = $3
              AND status = 'RUNNING'
            """,
            invocation.tenant_id,
            invocation.run_id,
            invocation.step_no,
            prepared_call.attempt_no,
            result.failure_reason,
        )
        await connection.execute(
            """
            UPDATE agent_run
            SET status = 'FAILED', current_step_no = $3,
                failure_type = $4, failure_reason = $5,
                completed_at = NOW(), updated_at = NOW()
            WHERE tenant_id = $1 AND run_id = $2 AND status = 'RUNNING'
            """,
            invocation.tenant_id,
            invocation.run_id,
            invocation.step_no,
            result.failure_type or "tool_execution_error",
            result.failure_reason,
        )
        return "FAILED"

    @classmethod
    async def _promote_ready_steps(
        cls,
        connection,
        tenant_id: str,
        run_id: str,
    ) -> None:
        """按已完成依赖计算新的 READY 步骤，不信任数据库外的内存状态。"""
        steps = await cls._load_step_states(connection, tenant_id, run_id)
        succeeded = {
            int(row["step_no"]) for row in steps if row["status"] == "SUCCEEDED"
        }
        ready = []
        for row in steps:
            if row["status"] != "PENDING":
                continue
            dependencies = cls._json_value(row["depends_on"])
            if (
                isinstance(dependencies, list)
                and all(
                    isinstance(item, int) and not isinstance(item, bool)
                    for item in dependencies
                )
                and set(dependencies).issubset(succeeded)
            ):
                ready.append(int(row["step_no"]))
        if ready:
            updated = await connection.execute(
                """
                UPDATE agent_step
                SET status = 'READY', updated_at = NOW()
                WHERE tenant_id = $1 AND run_id = $2
                  AND step_no = ANY($3::int[]) AND status = 'PENDING'
                """,
                tenant_id,
                run_id,
                ready,
            )
            if updated != f"UPDATE {len(ready)}":
                raise RuntimeError("推进依赖步骤 READY 状态时发生并发冲突。")

    @staticmethod
    async def _load_step_states(connection, tenant_id: str, run_id: str):
        """锁定并返回构建 AgentState 所需的全部步骤状态。"""
        return await connection.fetch(
            """
            SELECT step_no, status, depends_on
            FROM agent_step
            WHERE tenant_id = $1 AND run_id = $2
            ORDER BY step_no
            FOR UPDATE
            """,
            tenant_id,
            run_id,
        )

    async def _record_state_snapshot(
        self,
        connection,
        tenant_id: str,
        run_id: str,
        current_step_no: int,
        snapshot_type: str,
        snapshot_id: str,
    ) -> None:
        """从数据库事实重建最小 AgentState，并使用确定性 ID 保存不可变快照。"""
        run_row = await connection.fetchrow(
            """
            SELECT status, current_step_no
            FROM agent_run
            WHERE tenant_id = $1 AND run_id = $2
            """,
            tenant_id,
            run_id,
        )
        steps = await self._load_step_states(connection, tenant_id, run_id)
        by_status: dict[str, list[int]] = {}
        for row in steps:
            by_status.setdefault(row["status"], []).append(int(row["step_no"]))
        calls = await connection.fetch(
            """
            SELECT step_no, id, status
            FROM tool_call_log
            WHERE tenant_id = $1 AND run_id = $2 AND status = 'SUCCEEDED'
            ORDER BY step_no, attempt_no DESC
            """,
            tenant_id,
            run_id,
        )
        outputs: dict[str, object] = {}
        for row in calls:
            outputs.setdefault(
                str(row["step_no"]),
                {"toolCallId": int(row["id"]), "status": row["status"]},
            )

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
            current_step_no,
            snapshot_type,
            state.model_dump_json(by_alias=True),
        )
        if inserted != "INSERT 0 1":
            raise RuntimeError("Tool Gateway AgentState 快照发生幂等冲突。")

    async def _insert_trace(
        self,
        connection,
        invocation: ToolInvocation,
        attempt_no: int,
        call_id: int,
        status: str,
        error_message: str | None,
    ) -> None:
        """创建不含原始参数的 Tool Call Trace。"""
        await connection.execute(
            """
            INSERT INTO trace_span
            (tenant_id, run_id, span_id, parent_span_id, span_type, span_name,
             output_json, status, error_message)
            VALUES ($1, $2, $3, $4, 'TOOL_CALL', 'Tool Gateway',
                    $5::jsonb, $6, $7)
            ON CONFLICT (run_id, span_id) DO UPDATE
            SET output_json = EXCLUDED.output_json,
                status = EXCLUDED.status,
                error_message = EXCLUDED.error_message
            WHERE trace_span.tenant_id = EXCLUDED.tenant_id
              AND trace_span.status = 'REVIEW_APPROVED'
            """,
            invocation.tenant_id,
            invocation.run_id,
            self._span_id(invocation.run_id, invocation.step_no, attempt_no),
            self._bounded_identity(invocation.run_id, "EXECUTOR_START", 128),
            json.dumps(
                {
                    "toolCallId": call_id,
                    "stepNo": invocation.step_no,
                    "attemptNo": attempt_no,
                },
                ensure_ascii=False,
            ),
            status,
            error_message,
        )

    async def _complete_trace(
        self,
        connection,
        prepared_call: PreparedToolCall,
        result: ToolExecutionResult,
        duration_ms: int,
    ) -> None:
        """完成调用前创建的 Trace，仅保存状态和失败码。"""
        status = (
            "SUCCEEDED"
            if result.status == ToolExecutionStatus.SUCCEEDED
            else result.status.value
        )
        updated = await connection.execute(
            """
            UPDATE trace_span
            SET status = $4, duration_ms = $5, error_message = $6,
                output_json = $7::jsonb
            WHERE tenant_id = $1 AND run_id = $2 AND span_id = $3
            """,
            prepared_call.invocation.tenant_id,
            prepared_call.invocation.run_id,
            self._span_id(
                prepared_call.invocation.run_id,
                prepared_call.invocation.step_no,
                prepared_call.attempt_no,
            ),
            status,
            duration_ms,
            result.failure_reason,
            json.dumps(
                {
                    "toolCallId": prepared_call.call_id,
                    "stepNo": prepared_call.invocation.step_no,
                    "attemptNo": prepared_call.attempt_no,
                    "status": result.status.value,
                },
                ensure_ascii=False,
            ),
        )
        if updated != "UPDATE 1":
            raise RuntimeError("完成工具调用时缺少适配器前 Trace 证据。")

    @staticmethod
    async def _record_audit(
        connection,
        invocation: ToolInvocation,
        action: str,
        result: str,
        risk_level: str,
        request_params: dict[str, Any],
    ) -> None:
        """记录治理元数据，不保存输入、输出、凭据或异常原文。"""
        await connection.execute(
            """
            INSERT INTO audit_log
            (tenant_id, user_id, action, resource_type, resource_id,
             request_params, result, risk_level)
            VALUES ($1, 'agentflow-runtime', $2, 'TOOL_CALL', $3,
                    $4::jsonb, $5, $6)
            """,
            invocation.tenant_id,
            action,
            f"{invocation.run_id}:{invocation.step_no}",
            json.dumps(request_params, ensure_ascii=False),
            result,
            risk_level,
        )

    @staticmethod
    def _result(
        status: ToolExecutionStatus,
        failure_type: str | None,
        failure_reason: str | None,
        run_status: str | None,
    ) -> ToolExecutionResult:
        """创建不携带输出的稳定结果。"""
        return ToolExecutionResult(
            status,
            None,
            failure_type,
            failure_reason,
            run_status,
        )

    @classmethod
    def _result_from_call(cls, row, run_status: str) -> ToolExecutionResult:
        """在并发完成后从持久化调用状态回放结果。"""
        status = row["status"]
        if status == "SUCCEEDED":
            return ToolExecutionResult(
                ToolExecutionStatus.SUCCEEDED,
                cls._nullable_json_object(row["output_json"]),
                run_status=run_status,
            )
        if status == "FAILED_RETRYABLE":
            return cls._result(
                ToolExecutionStatus.FAILED_RETRYABLE,
                "tool_execution_error",
                "TOOL_CALL_ALREADY_FAILED_RETRYABLE",
                run_status,
            )
        return cls._result(
            ToolExecutionStatus.FAILED_TERMINAL,
            "tool_execution_error",
            "TOOL_CALL_ALREADY_FINISHED",
            run_status,
        )

    @staticmethod
    def _current_step_no(rows) -> int | None:
        """按执行优先级选择 Run 当前步骤。"""
        for status in ("RUNNING", "FAILED_RETRYABLE", "READY", "WAITING_REVIEW"):
            candidates = [
                int(row["step_no"]) for row in rows if row["status"] == status
            ]
            if candidates:
                return min(candidates)
        return None

    @staticmethod
    def _idempotency_key(run_id: str, step_no: int, attempt_no: int) -> str:
        """生成一次逻辑尝试的确定性幂等键。"""
        return f"{run_id}:{step_no}:{attempt_no}"

    @staticmethod
    def _snapshot_id(
        run_id: str,
        step_no: int,
        attempt_no: int,
        outcome: str,
    ) -> str:
        """生成 AgentState 快照的确定性业务标识。"""
        return f"{run_id}:STEP:{step_no}:ATTEMPT:{attempt_no}:{outcome}"

    @classmethod
    def _span_id(cls, run_id: str, step_no: int, attempt_no: int) -> str:
        """生成满足数据库长度限制的稳定 Tool Trace 标识。"""
        return cls._bounded_identity(
            run_id,
            f"TOOL:{step_no}:ATTEMPT:{attempt_no}",
            128,
        )

    @staticmethod
    def _bounded_identity(prefix: str, suffix: str, max_length: int) -> str:
        """超长业务标识使用 SHA-256 后缀，避免截断造成碰撞。"""
        value = f"{prefix}:{suffix}"
        if len(value) <= max_length:
            return value
        digest = hashlib.sha256(value.encode("utf-8")).hexdigest()
        retained = max_length - len(digest) - 1
        return f"{value[:retained]}:{digest}"

    @staticmethod
    def _json_value(value: Any) -> Any:
        """兼容 asyncpg JSONB 字符串和测试中的原生 JSON 值。"""
        if isinstance(value, str):
            try:
                return json.loads(value)
            except json.JSONDecodeError as exception:
                raise ToolPolicyError(
                    "TOOL_PERSISTED_JSON_INVALID",
                    "tool_contract_invalid",
                ) from exception
        return value

    @classmethod
    def _json_object(cls, value: Any, reason_code: str) -> dict[str, Any]:
        """读取必须为 JSON 对象的持久化字段。"""
        parsed = cls._json_value(value)
        if not isinstance(parsed, dict):
            raise ToolPolicyError(reason_code, "tool_contract_invalid")
        return parsed

    @classmethod
    def _nullable_json_object(cls, value: Any) -> dict[str, Any] | None:
        """读取允许为空的工具输出对象。"""
        if value is None:
            return None
        return cls._json_object(value, "TOOL_OUTPUT_PERSISTED_INVALID")
