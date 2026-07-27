import hashlib
import json
from typing import Protocol

from asyncpg import Pool

from app.review.models import ReviewDecision, ReviewDecisionResult
from app.state.models import AgentState


class HumanReviewRepository(Protocol):
    """定义审批结论必须原子修改的运行事实边界。"""

    async def decide(
        self,
        tenant_id: str,
        run_id: str,
        review_id: int,
        reviewer_id: str,
        comment: str | None,
        approved: bool,
        source: str,
    ) -> ReviewDecisionResult:
        """批准或驳回同租户待审核 Tool Call。"""


class PostgresHumanReviewRepository:
    """
    使用 PostgreSQL 行锁完成审批结论、执行状态和治理证据的原子提交。

    审批事务只把已批准调用恢复为可领取状态，真正的副作用仍由 Redis 异步 Run 链通过
    Tool Gateway 执行。驳回事务不会创建 claim，也不会接触任何 Tool Adapter。
    """

    _REVIEWER_ROLES = frozenset({"SYSTEM_ADMIN", "TENANT_ADMIN", "REVIEWER"})

    def __init__(self, pool: Pool):
        """保存共享连接池，所有审批状态和证据使用同一个短事务。"""
        self._pool = pool

    async def decide(
        self,
        tenant_id: str,
        run_id: str,
        review_id: int,
        reviewer_id: str,
        comment: str | None,
        approved: bool,
        source: str,
    ) -> ReviewDecisionResult:
        """
        在固定加锁顺序下处理审批，防止并发通过、驳回或取消产生部分提交。

        先无锁读取审核单定位字段，再依次锁定 Run、Step、Tool Call 和 Human Review。无锁读取
        仅用于确定加锁对象，之后所有业务判断都基于锁内重新读取的事实。
        """
        target_status = "APPROVED" if approved else "REJECTED"
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                identity = await connection.fetchrow(
                    """
                    SELECT run_id, step_no, tool_call_id
                    FROM human_review
                    WHERE tenant_id = $1 AND id = $2
                    """,
                    tenant_id,
                    review_id,
                )
                if identity is None or identity["run_id"] != run_id:
                    await self._record_audit(
                        connection,
                        tenant_id,
                        run_id,
                        review_id,
                        reviewer_id,
                        target_status,
                        source,
                        "FAILED",
                        "REVIEW_NOT_FOUND",
                    )
                    return ReviewDecisionResult(
                        ReviewDecision.NOT_FOUND,
                        None,
                        None,
                    )

                run_row = await connection.fetchrow(
                    """
                    SELECT status, current_step_no
                    FROM agent_run
                    WHERE tenant_id = $1 AND run_id = $2
                    FOR UPDATE
                    """,
                    tenant_id,
                    run_id,
                )
                step_row = await connection.fetchrow(
                    """
                    SELECT step_no, status
                    FROM agent_step
                    WHERE tenant_id = $1 AND run_id = $2 AND step_no = $3
                    FOR UPDATE
                    """,
                    tenant_id,
                    run_id,
                    int(identity["step_no"]),
                )
                call_row = await connection.fetchrow(
                    """
                    SELECT id, status, attempt_no
                    FROM tool_call_log
                    WHERE tenant_id = $1 AND run_id = $2 AND id = $3
                    FOR UPDATE
                    """,
                    tenant_id,
                    run_id,
                    int(identity["tool_call_id"]),
                )
                review_row = await connection.fetchrow(
                    """
                    SELECT id, step_no, tool_call_id, review_status
                    FROM human_review
                    WHERE tenant_id = $1 AND run_id = $2 AND id = $3
                    FOR UPDATE
                    """,
                    tenant_id,
                    run_id,
                    review_id,
                )

                if run_row is None or step_row is None or call_row is None or review_row is None:
                    await self._record_audit(
                        connection,
                        tenant_id,
                        run_id,
                        review_id,
                        reviewer_id,
                        target_status,
                        source,
                        "FAILED",
                        "REVIEW_EXECUTION_FACT_MISSING",
                    )
                    return ReviewDecisionResult(
                        ReviewDecision.INVALID_STATE,
                        None if review_row is None else review_row["review_status"],
                        None if run_row is None else run_row["status"],
                    )

                if not await self._is_authorized_reviewer(
                    connection,
                    tenant_id,
                    reviewer_id,
                ):
                    await self._record_audit(
                        connection,
                        tenant_id,
                        run_id,
                        review_id,
                        reviewer_id,
                        target_status,
                        source,
                        "FAILED",
                        "REVIEWER_FORBIDDEN",
                    )
                    return ReviewDecisionResult(
                        ReviewDecision.REVIEWER_FORBIDDEN,
                        review_row["review_status"],
                        run_row["status"],
                    )

                current_review_status = review_row["review_status"]
                if current_review_status == target_status:
                    return ReviewDecisionResult(
                        ReviewDecision.ALREADY_APPLIED,
                        current_review_status,
                        run_row["status"],
                    )
                if current_review_status != "PENDING":
                    await self._record_audit(
                        connection,
                        tenant_id,
                        run_id,
                        review_id,
                        reviewer_id,
                        target_status,
                        source,
                        "FAILED",
                        "REVIEW_STATUS_INVALID",
                    )
                    return ReviewDecisionResult(
                        ReviewDecision.INVALID_STATE,
                        current_review_status,
                        run_row["status"],
                    )

                expected_step_no = int(review_row["step_no"])
                expected_call_id = int(review_row["tool_call_id"])
                facts_match = (
                    run_row["status"] == "WAITING_REVIEW"
                    and int(step_row["step_no"]) == expected_step_no
                    and step_row["status"] == "WAITING_REVIEW"
                    and int(call_row["id"]) == expected_call_id
                    and call_row["status"] == "REVIEW_REQUIRED"
                )
                if not facts_match:
                    await self._record_audit(
                        connection,
                        tenant_id,
                        run_id,
                        review_id,
                        reviewer_id,
                        target_status,
                        source,
                        "FAILED",
                        "REVIEW_EXECUTION_STATE_INVALID",
                    )
                    return ReviewDecisionResult(
                        ReviewDecision.INVALID_STATE,
                        current_review_status,
                        run_row["status"],
                    )

                normalized_comment = self._normalize_comment(comment)
                if approved:
                    await self._approve(
                        connection,
                        tenant_id,
                        run_id,
                        review_id,
                        reviewer_id,
                        normalized_comment,
                        expected_step_no,
                        expected_call_id,
                        int(call_row["attempt_no"]),
                        source,
                    )
                    return ReviewDecisionResult(
                        ReviewDecision.APPROVED,
                        "APPROVED",
                        "RUNNING",
                    )

                await self._reject(
                    connection,
                    tenant_id,
                    run_id,
                    review_id,
                    reviewer_id,
                    normalized_comment,
                    expected_step_no,
                    expected_call_id,
                    int(call_row["attempt_no"]),
                    source,
                )
                return ReviewDecisionResult(
                    ReviewDecision.REJECTED,
                    "REJECTED",
                    "FAILED",
                )

    async def _approve(
        self,
        connection,
        tenant_id: str,
        run_id: str,
        review_id: int,
        reviewer_id: str,
        comment: str | None,
        step_no: int,
        tool_call_id: int,
        attempt_no: int,
        source: str,
    ) -> None:
        """提交批准事实，但把适配器执行留给后续异步 Tool Gateway 领取。"""
        await self._update_review(
            connection,
            tenant_id,
            review_id,
            reviewer_id,
            comment,
            "APPROVED",
        )
        updated_call = await connection.execute(
            """
            UPDATE tool_call_log
            SET status = 'REVIEW_APPROVED', error_message = NULL, updated_at = NOW()
            WHERE tenant_id = $1 AND run_id = $2 AND id = $3
              AND status = 'REVIEW_REQUIRED'
            """,
            tenant_id,
            run_id,
            tool_call_id,
        )
        updated_step = await connection.execute(
            """
            UPDATE agent_step
            SET status = 'READY', error_message = NULL, updated_at = NOW()
            WHERE tenant_id = $1 AND run_id = $2 AND step_no = $3
              AND status = 'WAITING_REVIEW'
            """,
            tenant_id,
            run_id,
            step_no,
        )
        updated_run = await connection.execute(
            """
            UPDATE agent_run
            SET status = 'RUNNING', current_step_no = $3, updated_at = NOW()
            WHERE tenant_id = $1 AND run_id = $2 AND status = 'WAITING_REVIEW'
            """,
            tenant_id,
            run_id,
            step_no,
        )
        self._require_single_updates(updated_call, updated_step, updated_run)
        await self._update_tool_trace(
            connection,
            tenant_id,
            run_id,
            step_no,
            attempt_no,
            tool_call_id,
            review_id,
            "REVIEW_APPROVED",
            None,
        )
        await self._record_state_snapshot(
            connection,
            tenant_id,
            run_id,
            step_no,
            review_id,
            "REVIEW_APPROVED",
        )
        await self._record_audit(
            connection,
            tenant_id,
            run_id,
            review_id,
            reviewer_id,
            "APPROVED",
            source,
            "SUCCESS",
            None,
        )

    async def _reject(
        self,
        connection,
        tenant_id: str,
        run_id: str,
        review_id: int,
        reviewer_id: str,
        comment: str | None,
        step_no: int,
        tool_call_id: int,
        attempt_no: int,
        source: str,
    ) -> None:
        """提交驳回事实并终止 Run，全程不创建执行 claim 或调用外部适配器。"""
        await self._update_review(
            connection,
            tenant_id,
            review_id,
            reviewer_id,
            comment,
            "REJECTED",
        )
        updated_call = await connection.execute(
            """
            UPDATE tool_call_log
            SET status = 'REVIEW_REJECTED',
                error_message = 'HUMAN_REVIEW_REJECTED',
                claim_token = NULL,
                lease_expires_at = NULL,
                updated_at = NOW()
            WHERE tenant_id = $1 AND run_id = $2 AND id = $3
              AND status = 'REVIEW_REQUIRED'
            """,
            tenant_id,
            run_id,
            tool_call_id,
        )
        updated_step = await connection.execute(
            """
            UPDATE agent_step
            SET status = 'FAILED_TERMINAL',
                error_message = 'HUMAN_REVIEW_REJECTED',
                completed_at = NOW(),
                updated_at = NOW()
            WHERE tenant_id = $1 AND run_id = $2 AND step_no = $3
              AND status = 'WAITING_REVIEW'
            """,
            tenant_id,
            run_id,
            step_no,
        )
        updated_run = await connection.execute(
            """
            UPDATE agent_run
            SET status = 'FAILED',
                current_step_no = $3,
                failure_type = 'human_review_rejected',
                failure_reason = 'HUMAN_REVIEW_REJECTED',
                completed_at = NOW(),
                updated_at = NOW()
            WHERE tenant_id = $1 AND run_id = $2 AND status = 'WAITING_REVIEW'
            """,
            tenant_id,
            run_id,
            step_no,
        )
        self._require_single_updates(updated_call, updated_step, updated_run)
        await self._update_tool_trace(
            connection,
            tenant_id,
            run_id,
            step_no,
            attempt_no,
            tool_call_id,
            review_id,
            "REVIEW_REJECTED",
            "HUMAN_REVIEW_REJECTED",
        )
        await self._record_state_snapshot(
            connection,
            tenant_id,
            run_id,
            step_no,
            review_id,
            "REVIEW_REJECTED",
        )
        await self._record_audit(
            connection,
            tenant_id,
            run_id,
            review_id,
            reviewer_id,
            "REJECTED",
            source,
            "SUCCESS",
            None,
        )

    @staticmethod
    async def _update_review(
        connection,
        tenant_id: str,
        review_id: int,
        reviewer_id: str,
        comment: str | None,
        status: str,
    ) -> None:
        """保存不可变审批结论和操作人，不把 Tool 输入复制到 review_result。"""
        result_json = json.dumps({"decision": status}, ensure_ascii=False)
        updated = await connection.execute(
            """
            UPDATE human_review
            SET review_status = $3,
                review_result = $4::jsonb,
                reviewer_id = $5,
                review_comment = $6,
                reviewed_at = NOW(),
                updated_at = NOW()
            WHERE tenant_id = $1 AND id = $2 AND review_status = 'PENDING'
            """,
            tenant_id,
            review_id,
            status,
            result_json,
            reviewer_id,
            comment,
        )
        if updated != "UPDATE 1":
            raise RuntimeError("提交 Human Review 结论时发生并发冲突。")

    @classmethod
    async def _is_authorized_reviewer(
        cls,
        connection,
        tenant_id: str,
        reviewer_id: str,
    ) -> bool:
        """重新校验审批人仍属于当前租户、账户为 ACTIVE 且具备受控审批角色。"""
        row = await connection.fetchrow(
            """
            SELECT roles
            FROM user_account
            WHERE tenant_id = $1 AND user_id = $2 AND status = 'ACTIVE'
            """,
            tenant_id,
            reviewer_id,
        )
        if row is None:
            return False
        roles = cls._json_value(row["roles"])
        return isinstance(roles, list) and bool(cls._REVIEWER_ROLES.intersection(roles))

    @staticmethod
    async def _update_tool_trace(
        connection,
        tenant_id: str,
        run_id: str,
        step_no: int,
        attempt_no: int,
        tool_call_id: int,
        review_id: int,
        status: str,
        error_message: str | None,
    ) -> None:
        """更新适配器前已创建的 Tool Trace，只保存审批定位字段和稳定状态。"""
        updated = await connection.execute(
            """
            UPDATE trace_span
            SET status = $4,
                output_json = $5::jsonb,
                error_message = $6
            WHERE tenant_id = $1 AND run_id = $2 AND span_id = $3
              AND status = 'WAITING_REVIEW'
            """,
            tenant_id,
            run_id,
            PostgresHumanReviewRepository._tool_span_id(
                run_id,
                step_no,
                attempt_no,
            ),
            status,
            json.dumps(
                {
                    "toolCallId": tool_call_id,
                    "stepNo": step_no,
                    "attemptNo": attempt_no,
                    "reviewId": review_id,
                    "reviewStatus": status,
                },
                ensure_ascii=False,
            ),
            error_message,
        )
        if updated != "UPDATE 1":
            raise RuntimeError("提交 Human Review 时缺少待审核 Tool Trace。")

    @staticmethod
    async def _record_state_snapshot(
        connection,
        tenant_id: str,
        run_id: str,
        step_no: int,
        review_id: int,
        snapshot_type: str,
    ) -> None:
        """从事务内数据库事实重建审批后的最小 AgentState 快照。"""
        run_row = await connection.fetchrow(
            """
            SELECT status, current_step_no
            FROM agent_run
            WHERE tenant_id = $1 AND run_id = $2
            """,
            tenant_id,
            run_id,
        )
        steps = await connection.fetch(
            """
            SELECT step_no, status
            FROM agent_step
            WHERE tenant_id = $1 AND run_id = $2
            ORDER BY step_no
            """,
            tenant_id,
            run_id,
        )
        by_status: dict[str, list[int]] = {}
        for row in steps:
            by_status.setdefault(row["status"], []).append(int(row["step_no"]))
        calls = await connection.fetch(
            """
            SELECT DISTINCT ON (step_no) step_no, id, status
            FROM tool_call_log
            WHERE tenant_id = $1 AND run_id = $2 AND status = 'SUCCEEDED'
            ORDER BY step_no, attempt_no DESC
            """,
            tenant_id,
            run_id,
        )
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
        snapshot_id = PostgresHumanReviewRepository._identity(
            run_id,
            "HUMAN_REVIEW",
            review_id,
            snapshot_type,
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
        if inserted != "INSERT 0 1":
            raise RuntimeError("Human Review AgentState 快照发生幂等冲突。")

    @staticmethod
    async def _record_audit(
        connection,
        tenant_id: str,
        run_id: str,
        review_id: int,
        reviewer_id: str,
        decision: str,
        source: str,
        result: str,
        reason: str | None,
    ) -> None:
        """保存审批决策元数据，不记录评论、Tool 参数或其他敏感业务内容。"""
        await connection.execute(
            """
            INSERT INTO audit_log
            (tenant_id, user_id, action, resource_type, resource_id,
             request_params, result, risk_level)
            VALUES ($1, $2, $3, 'HUMAN_REVIEW', $4, $5::jsonb, $6, 'HIGH')
            """,
            tenant_id,
            reviewer_id,
            (
                "review.approve"
                if decision == "APPROVED"
                else "review.reject"
                if decision == "REJECTED"
                else f"review.{decision.lower()}"
            ),
            str(review_id),
            json.dumps(
                {
                    "runId": run_id,
                    "decision": decision,
                    "source": source,
                    "reason": reason,
                },
                ensure_ascii=False,
            ),
            result,
        )

    @staticmethod
    def _require_single_updates(*results: str) -> None:
        """确保审核结论、步骤和 Run 三个状态没有被并发请求部分修改。"""
        if any(result != "UPDATE 1" for result in results):
            raise RuntimeError("提交 Human Review 执行状态时发生并发冲突。")

    @staticmethod
    def _normalize_comment(comment: str | None) -> str | None:
        """把纯空白评论收敛为 NULL；长度上限由内部请求模型再次强制。"""
        if comment is None:
            return None
        normalized = comment.strip()
        return normalized or None

    @staticmethod
    def _json_value(value):
        """兼容 asyncpg 已解码对象和 JSON 文本两种返回形式。"""
        if isinstance(value, str):
            try:
                return json.loads(value)
            except json.JSONDecodeError:
                return None
        return value

    @staticmethod
    def _identity(*parts: object, limit: int = 192) -> str:
        """生成长度受控且确定性的治理证据标识。"""
        value = ":".join(str(part) for part in parts)
        if len(value) <= limit:
            return value
        digest = hashlib.sha256(value.encode("utf-8")).hexdigest()
        return f"{value[: limit - len(digest) - 1]}:{digest}"

    @staticmethod
    def _tool_span_id(run_id: str, step_no: int, attempt_no: int) -> str:
        """复用 Tool Gateway 的确定性 Trace 标识算法。"""
        return PostgresHumanReviewRepository._bounded_identity(
            run_id,
            f"TOOL:{step_no}:ATTEMPT:{attempt_no}",
            128,
        )

    @staticmethod
    def _bounded_identity(prefix: str, suffix: str, max_length: int) -> str:
        """与 Tool Gateway 一致地生成带 SHA-256 后缀的长度受控标识。"""
        value = f"{prefix}:{suffix}"
        if len(value) <= max_length:
            return value
        digest = hashlib.sha256(value.encode("utf-8")).hexdigest()
        retained = max_length - len(digest) - 1
        return f"{value[:retained]}:{digest}"
