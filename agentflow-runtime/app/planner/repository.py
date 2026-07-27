import json
from typing import Any, Protocol

from asyncpg import Pool

from app.planner.contracts import (
    PlannerGeneration,
    PlannerPermanentError,
    PlannerTool,
    PlanningContext,
    PlanningDecision,
    PlanningResult,
)


class PlannerRepository(Protocol):
    """定义 Planner 读取上下文和提交结果所需的最小持久化边界。"""

    async def load_context(self, tenant_id: str, run_id: str) -> PlanningContext | None:
        """读取同租户 Run、固定版本 Agent 配置和当前可用工具白名单。"""

    async def save_plan(
        self,
        context: PlanningContext,
        generation: PlannerGeneration,
    ) -> PlanningResult:
        """原子写入步骤并推进 PLANNING → PLAN_READY。"""

    async def fail_plan(
        self,
        tenant_id: str,
        run_id: str,
        failure_type: str,
        reason_code: str,
    ) -> PlanningResult:
        """原子记录不可恢复的规划失败。"""


class PostgresPlannerRepository:
    """
    使用 PostgreSQL 保存 Planner 的事实状态。

    模型调用在事务外执行，避免等待外部网络期间长期持有数据库连接和行锁；最终提交时再次锁定并
    检查 PLANNING 状态，从而阻止重复消息覆盖已经生成的计划。
    """

    _COMPLETED_STATUSES = frozenset(
        {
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
        """保存共享 asyncpg 连接池，连接和事务只在单次 Repository 操作中持有。"""
        self._pool = pool

    async def load_context(self, tenant_id: str, run_id: str) -> PlanningContext | None:
        """
        使用显式 tenant_id 连接所有配置表。

        即使 run_id 当前全局唯一，也不能省略租户条件；Tool 只有关系和配置都启用时才进入白名单。
        """
        async with self._pool.acquire() as connection:
            run_row = await connection.fetchrow(
                """
                SELECT r.status, r.agent_id, r.agent_version, r.user_task, r.input_json,
                       a.id AS config_id, a.system_prompt, a.model_provider, a.model_name, a.max_steps
                FROM agent_run r
                LEFT JOIN agent_config a
                  ON a.tenant_id = r.tenant_id
                 AND a.id = r.agent_id
                 AND a.version = r.agent_version
                WHERE r.tenant_id = $1 AND r.run_id = $2
                """,
                tenant_id,
                run_id,
            )
            if run_row is None:
                return None
            if run_row["config_id"] is None:
                raise PlannerPermanentError("PLANNER_AGENT_CONFIG_MISSING")

            max_steps = int(run_row["max_steps"])
            if max_steps < 1 or max_steps > 100:
                raise PlannerPermanentError("PLANNER_MAX_STEPS_INVALID")

            tool_rows = await connection.fetch(
                """
                SELECT t.tool_code, t.tool_name, t.description, t.input_schema, t.output_schema,
                       t.risk_level, t.need_human_review
                FROM agent_tool_relation relation
                JOIN tool_config t
                  ON t.tenant_id = relation.tenant_id
                 AND t.id = relation.tool_id
                WHERE relation.tenant_id = $1
                  AND relation.agent_id = $2
                  AND relation.enabled = TRUE
                  AND t.enabled = TRUE
                ORDER BY t.tool_code
                """,
                tenant_id,
                run_row["agent_id"],
            )

        tools = tuple(self._map_tool(row) for row in tool_rows)
        return PlanningContext(
            tenant_id=tenant_id,
            run_id=run_id,
            run_status=run_row["status"],
            agent_id=int(run_row["agent_id"]),
            agent_version=run_row["agent_version"],
            user_task=run_row["user_task"],
            input_data=self._json_object(run_row["input_json"], "PLANNER_RUN_INPUT_INVALID"),
            system_prompt=run_row["system_prompt"],
            model_provider=run_row["model_provider"],
            model_name=run_row["model_name"],
            max_steps=max_steps,
            tools=tools,
        )

    async def save_plan(
        self,
        context: PlanningContext,
        generation: PlannerGeneration,
    ) -> PlanningResult:
        """
        在一个事务内写入全部步骤、两个 Trace、审计和 Run 状态。

        任何一项写入失败都会回滚，Redis 消息随后保持 Pending，避免出现 PLAN_READY 但步骤不完整。
        """
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                current_status = await self._lock_run(
                    connection, context.tenant_id, context.run_id
                )
                if current_status is None:
                    return PlanningResult(PlanningDecision.NOT_FOUND, None)
                if current_status in self._COMPLETED_STATUSES:
                    return PlanningResult(
                        PlanningDecision.ALREADY_COMPLETED, current_status
                    )
                if current_status != "PLANNING":
                    return PlanningResult(
                        PlanningDecision.INVALID_STATE, current_status
                    )

                update_result = await connection.execute(
                    """
                    UPDATE agent_run
                    SET status = 'PLAN_READY',
                        total_tokens = COALESCE(total_tokens, 0) + $3,
                        total_duration_ms = COALESCE(total_duration_ms, 0) + $4,
                        updated_at = NOW()
                    WHERE tenant_id = $1 AND run_id = $2 AND status = 'PLANNING'
                    """,
                    context.tenant_id,
                    context.run_id,
                    generation.total_tokens,
                    generation.duration_ms,
                )
                if update_result != "UPDATE 1":
                    raise RuntimeError("Planner 提交计划时发生状态并发冲突。")

                await connection.executemany(
                    """
                    INSERT INTO agent_step
                    (tenant_id, run_id, step_no, step_type, step_name, tool_code, input_json,
                     input_source, expected_output, depends_on, required, status, retry_count,
                     created_at, updated_at)
                    VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb, $8, $9, $10::jsonb,
                            $11, 'PENDING', 0, NOW(), NOW())
                    """,
                    [
                        (
                            context.tenant_id,
                            context.run_id,
                            step_no,
                            step.step_type.value,
                            step.step_name,
                            step.tool_code,
                            json.dumps(step.input, ensure_ascii=False),
                            step.input_source,
                            step.expected_output,
                            json.dumps(step.depends_on),
                            step.required,
                        )
                        for step_no, step in enumerate(
                            generation.plan.steps, start=1
                        )
                    ],
                )
                await self._record_success_trace(
                    connection, context, generation
                )
                await self._record_audit(
                    connection,
                    context.tenant_id,
                    context.run_id,
                    "SUCCESS",
                    {
                        "stepCount": len(generation.plan.steps),
                        "modelProvider": context.model_provider,
                        "modelName": generation.model_name,
                    },
                )
                return PlanningResult(
                    PlanningDecision.PLAN_READY, "PLAN_READY"
                )

    async def fail_plan(
        self,
        tenant_id: str,
        run_id: str,
        failure_type: str,
        reason_code: str,
    ) -> PlanningResult:
        """只保存经过枚举化的失败类型和原因码，不持久化模型原始响应或供应商错误正文。"""
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                current_status = await self._lock_run(connection, tenant_id, run_id)
                if current_status is None:
                    return PlanningResult(PlanningDecision.NOT_FOUND, None)
                if current_status in self._COMPLETED_STATUSES:
                    return PlanningResult(
                        PlanningDecision.ALREADY_COMPLETED, current_status
                    )
                if current_status != "PLANNING":
                    return PlanningResult(
                        PlanningDecision.INVALID_STATE, current_status
                    )

                update_result = await connection.execute(
                    """
                    UPDATE agent_run
                    SET status = 'FAILED',
                        failure_type = $3,
                        failure_reason = $4,
                        completed_at = NOW(),
                        updated_at = NOW()
                    WHERE tenant_id = $1 AND run_id = $2 AND status = 'PLANNING'
                    """,
                    tenant_id,
                    run_id,
                    failure_type,
                    reason_code,
                )
                if update_result != "UPDATE 1":
                    raise RuntimeError("Planner 记录失败时发生状态并发冲突。")

                await self._record_failure_trace(
                    connection, tenant_id, run_id, failure_type, reason_code
                )
                await self._record_audit(
                    connection,
                    tenant_id,
                    run_id,
                    "FAILED",
                    {"failureType": failure_type, "reason": reason_code},
                )
                return PlanningResult(PlanningDecision.FAILED, "FAILED")

    @staticmethod
    async def _lock_run(connection, tenant_id: str, run_id: str) -> str | None:
        """锁定租户内 Run，使计划成功、失败和其他状态迁移只能有一个提交者。"""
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

    @staticmethod
    async def _record_success_trace(
        connection,
        context: PlanningContext,
        generation: PlannerGeneration,
    ) -> None:
        """Trace 只记录计划摘要和状态，不复制 Prompt、任务输入或完整参数草稿。"""
        tool_codes = sorted(
            {
                step.tool_code
                for step in generation.plan.steps
                if step.tool_code is not None
            }
        )
        await connection.execute(
            """
            INSERT INTO trace_span
            (tenant_id, run_id, span_id, span_type, span_name, output_json,
             status, duration_ms)
            VALUES ($1, $2, $3, 'PLANNER', 'Planner 生成计划', $4::jsonb,
                    'SUCCEEDED', $5)
            ON CONFLICT (run_id, span_id) DO NOTHING
            """,
            context.tenant_id,
            context.run_id,
            f"{context.run_id}:PLANNER",
            json.dumps(
                {
                    "stepCount": len(generation.plan.steps),
                    "toolCodes": tool_codes,
                    "totalTokens": generation.total_tokens,
                },
                ensure_ascii=False,
            ),
            generation.duration_ms,
        )
        await connection.execute(
            """
            INSERT INTO trace_span
            (tenant_id, run_id, span_id, parent_span_id, span_type, span_name,
             output_json, status)
            VALUES ($1, $2, $3, $4, 'RUN_STATE', 'PLAN_READY', $5::jsonb,
                    'PLAN_READY')
            ON CONFLICT (run_id, span_id) DO NOTHING
            """,
            context.tenant_id,
            context.run_id,
            f"{context.run_id}:PLAN_READY",
            f"{context.run_id}:PLANNER",
            json.dumps({"runStatus": "PLAN_READY"}, ensure_ascii=False),
        )

    @staticmethod
    async def _record_failure_trace(
        connection,
        tenant_id: str,
        run_id: str,
        failure_type: str,
        reason_code: str,
    ) -> None:
        """失败 Trace 使用稳定原因码，避免把供应商响应或敏感业务内容带入日志链路。"""
        await connection.execute(
            """
            INSERT INTO trace_span
            (tenant_id, run_id, span_id, span_type, span_name, status, error_message)
            VALUES ($1, $2, $3, 'PLANNER', 'Planner 生成计划', 'FAILED', $4)
            ON CONFLICT (run_id, span_id) DO NOTHING
            """,
            tenant_id,
            run_id,
            f"{run_id}:PLANNER",
            reason_code,
        )
        await connection.execute(
            """
            INSERT INTO trace_span
            (tenant_id, run_id, span_id, parent_span_id, span_type, span_name,
             output_json, status, error_message)
            VALUES ($1, $2, $3, $4, 'RUN_STATE', 'FAILED', $5::jsonb, 'FAILED', $6)
            ON CONFLICT (run_id, span_id) DO NOTHING
            """,
            tenant_id,
            run_id,
            f"{run_id}:FAILED",
            f"{run_id}:PLANNER",
            json.dumps(
                {"runStatus": "FAILED", "failureType": failure_type},
                ensure_ascii=False,
            ),
            reason_code,
        )

    @staticmethod
    async def _record_audit(
        connection,
        tenant_id: str,
        run_id: str,
        result: str,
        request_params: dict[str, Any],
    ) -> None:
        """记录 Planner 治理结果，不保存系统 Prompt、用户任务或模型完整输出。"""
        await connection.execute(
            """
            INSERT INTO audit_log
            (tenant_id, user_id, action, resource_type, resource_id,
             request_params, result, risk_level)
            VALUES ($1, 'agentflow-runtime', 'run.plan', 'AGENT_RUN', $2,
                    $3::jsonb, $4, 'LOW')
            """,
            tenant_id,
            run_id,
            json.dumps(request_params, ensure_ascii=False),
            result,
        )

    @classmethod
    def _map_tool(cls, row) -> PlannerTool:
        """将数据库 JSONB 安全转换为对象，损坏的 Tool Contract 会阻断规划。"""
        return PlannerTool(
            tool_code=row["tool_code"],
            tool_name=row["tool_name"],
            description=row["description"],
            input_schema=cls._json_object(
                row["input_schema"], "PLANNER_TOOL_INPUT_SCHEMA_INVALID"
            )
            or {},
            output_schema=cls._json_object(
                row["output_schema"], "PLANNER_TOOL_OUTPUT_SCHEMA_INVALID"
            )
            or {},
            risk_level=row["risk_level"],
            need_human_review=bool(row["need_human_review"]),
        )

    @staticmethod
    def _json_object(value: Any, reason_code: str) -> dict[str, Any] | None:
        """兼容 asyncpg 的字符串 JSONB 与测试中的原生对象，并拒绝非对象结构。"""
        if value is None:
            return None
        try:
            parsed = json.loads(value) if isinstance(value, str) else value
        except (TypeError, json.JSONDecodeError) as exception:
            raise PlannerPermanentError(reason_code) from exception
        if not isinstance(parsed, dict):
            raise PlannerPermanentError(reason_code)
        return parsed
