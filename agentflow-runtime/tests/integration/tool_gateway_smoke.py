import asyncio
import json
import os

import asyncpg

from app.executor.models import StepExecutionDecision
from app.executor.repository import PostgresExecutorRepository
from app.executor.service import ExecutorService
from app.tools.gateway import GovernedToolGateway
from app.tools.models import ToolExecutionStatus, ToolInvocation
from app.tools.policy import ToolGatewayPolicy
from app.tools.registry import ToolAdapterRegistry
from app.tools.repository import PostgresToolGatewayRepository


class RecordingAdapter:
    """返回确定性公司信息，并记录是否真正越过了 Gateway 治理边界。"""

    def __init__(self):
        self.calls = 0

    async def execute(self, request):
        self.calls += 1
        return {"name": "AgentFlow"}


async def _insert_agent(connection, agent_code: str) -> int:
    """创建用于隔离冒烟验证的已发布 Agent 配置。"""
    return int(
        await connection.fetchval(
            """
            INSERT INTO agent_config
            (tenant_id, agent_code, agent_name, system_prompt, model_provider,
             model_name, max_steps, status, version, created_at, updated_at)
            VALUES ('default', $1, $1, 'smoke', 'openai_compatible',
                    'smoke-model', 3, 'PUBLISHED', '1.0.0', NOW(), NOW())
            RETURNING id
            """,
            agent_code,
        )
    )


async def _insert_tool(
    connection,
    tool_code: str,
    risk_level: str,
    need_human_review: bool,
) -> int:
    """创建带严格输入输出 Schema 的 Tool Contract。"""
    return int(
        await connection.fetchval(
            """
            INSERT INTO tool_config
            (tenant_id, tool_code, tool_name, tool_type, input_schema,
             output_schema, risk_level, timeout_seconds, retry_count,
             need_human_review, idempotent, side_effect, enabled, version,
             created_at, updated_at)
            VALUES ('default', $1, $1, 'RETRIEVAL', $2::jsonb, $3::jsonb,
                    $4, 5, 1, $5, TRUE, FALSE, TRUE, '1.0.0', NOW(), NOW())
            RETURNING id
            """,
            tool_code,
            json.dumps(
                {
                    "type": "object",
                    "required": ["companyId"],
                    "properties": {"companyId": {"type": "string"}},
                    "additionalProperties": False,
                }
            ),
            json.dumps(
                {
                    "type": "object",
                    "required": ["name"],
                    "properties": {"name": {"type": "string"}},
                    "additionalProperties": False,
                }
            ),
            risk_level,
            need_human_review,
        )
    )


async def _insert_run(
    connection,
    agent_id: int,
    run_id: str,
    tool_code: str,
    input_data: dict,
) -> None:
    """创建已经进入 RUNNING 且只有一个 READY TOOL 步骤的测试 Run。"""
    await connection.execute(
        """
        INSERT INTO agent_run
        (tenant_id, run_id, agent_id, agent_version, user_id, user_task,
         input_json, status, current_step_no, created_at, updated_at)
        VALUES ('default', $1, $2, '1.0.0', 'u001', 'smoke', '{}'::jsonb,
                'RUNNING', 1, NOW(), NOW())
        """,
        run_id,
        agent_id,
    )
    await connection.execute(
        """
        INSERT INTO agent_step
        (tenant_id, run_id, step_no, step_type, step_name, tool_code,
         input_json, input_source, expected_output, depends_on, required,
         status, retry_count, created_at, updated_at)
        VALUES ('default', $1, 1, 'TOOL', 'smoke step', $2, $3::jsonb,
                'smoke', 'smoke output', '[]'::jsonb, TRUE, 'READY', 0,
                NOW(), NOW())
        """,
        run_id,
        tool_code,
        json.dumps(input_data),
    )


async def main() -> None:
    """执行真实 PostgreSQL Tool Gateway 冒烟验证并输出无敏感信息的计数。"""
    pool = await asyncpg.create_pool(os.environ["DATABASE_URL"])
    policy = ToolGatewayPolicy(max_timeout_seconds=30)
    registry = ToolAdapterRegistry()
    adapter = RecordingAdapter()
    registry.register("smoke_low_tool", adapter)
    registry.register("smoke_high_tool", adapter)
    gateway = GovernedToolGateway(
        PostgresToolGatewayRepository(pool, policy),
        policy,
        registry,
    )
    executor = ExecutorService(PostgresExecutorRepository(pool), gateway)

    async with pool.acquire() as connection:
        low_agent = await _insert_agent(connection, "smoke_low_agent")
        low_tool = await _insert_tool(connection, "smoke_low_tool", "LOW", False)
        await connection.execute(
            """
            INSERT INTO agent_tool_relation
            (tenant_id, agent_id, tool_id, enabled, created_at, updated_at)
            VALUES ('default', $1, $2, TRUE, NOW(), NOW())
            """,
            low_agent,
            low_tool,
        )
        await _insert_run(
            connection,
            low_agent,
            "run_gateway_low",
            "smoke_low_tool",
            {"companyId": "company_001"},
        )
        await _insert_run(
            connection,
            low_agent,
            "run_gateway_forged",
            "smoke_low_tool",
            {"companyId": "company_003"},
        )

        high_agent = await _insert_agent(connection, "smoke_high_agent")
        high_tool = await _insert_tool(
            connection,
            "smoke_high_tool",
            "HIGH",
            True,
        )
        await connection.execute(
            """
            INSERT INTO agent_tool_relation
            (tenant_id, agent_id, tool_id, enabled, created_at, updated_at)
            VALUES ('default', $1, $2, TRUE, NOW(), NOW())
            """,
            high_agent,
            high_tool,
        )
        await _insert_run(
            connection,
            high_agent,
            "run_gateway_high",
            "smoke_high_tool",
            {"companyId": "company_002"},
        )

        invalid_agent = await _insert_agent(connection, "smoke_invalid_agent")
        invalid_tool = await _insert_tool(
            connection,
            "smoke_invalid_tool",
            "LOW",
            False,
        )
        await connection.execute(
            """
            INSERT INTO agent_tool_relation
            (tenant_id, agent_id, tool_id, enabled, created_at, updated_at)
            VALUES ('default', $1, $2, TRUE, NOW(), NOW())
            """,
            invalid_agent,
            invalid_tool,
        )
        await _insert_run(
            connection,
            invalid_agent,
            "run_gateway_invalid",
            "smoke_invalid_tool",
            {},
        )

    low_result = await executor.execute_next_tool_step("default", "run_gateway_low")
    forged_result = await gateway.execute(
        ToolInvocation(
            tenant_id="default",
            run_id="run_gateway_forged",
            step_no=1,
            tool_code="smoke_low_tool",
            input_data={"companyId": "company_003"},
            idempotency_key="run_gateway_low:1:1",
        )
    )
    duplicate_result = await executor.execute_next_tool_step(
        "default",
        "run_gateway_low",
    )
    high_result = await executor.execute_next_tool_step(
        "default",
        "run_gateway_high",
    )
    invalid_result = await executor.execute_next_tool_step(
        "default",
        "run_gateway_invalid",
    )

    async with pool.acquire() as connection:
        rows = await connection.fetch(
            """
            SELECT run_id, status
            FROM agent_run
            WHERE run_id LIKE 'run_gateway_%'
            ORDER BY run_id
            """
        )
        call_count = int(
            await connection.fetchval(
                """
                SELECT COUNT(*)
                FROM tool_call_log
                WHERE run_id LIKE 'run_gateway_%'
                """
            )
        )
        snapshot_count = int(
            await connection.fetchval(
                """
                SELECT COUNT(*)
                FROM agent_state_snapshot
                WHERE run_id LIKE 'run_gateway_%'
                """
            )
        )
        trace_count = int(
            await connection.fetchval(
                """
                SELECT COUNT(*)
                FROM trace_span
                WHERE run_id LIKE 'run_gateway_%' AND span_type = 'TOOL_CALL'
                """
            )
        )
        audit_count = int(
            await connection.fetchval(
                """
                SELECT COUNT(*)
                FROM audit_log
                WHERE resource_type = 'TOOL_CALL'
                  AND resource_id LIKE 'run_gateway_%'
                """
            )
        )
        forged_key = await connection.fetchval(
            """
            SELECT idempotency_key
            FROM tool_call_log
            WHERE tenant_id = 'default' AND run_id = 'run_gateway_forged'
            """
        )
        low_call_status = await connection.fetchval(
            """
            SELECT status
            FROM tool_call_log
            WHERE tenant_id = 'default' AND run_id = 'run_gateway_low'
            """
        )

    assert low_result.decision == StepExecutionDecision.SUCCEEDED
    assert forged_result.status == ToolExecutionStatus.FAILED_TERMINAL
    assert duplicate_result.decision == StepExecutionDecision.INVALID_STATE
    assert high_result.decision == StepExecutionDecision.WAITING_REVIEW
    assert invalid_result.decision == StepExecutionDecision.FAILED_TERMINAL
    assert adapter.calls == 1
    assert {row["run_id"]: row["status"] for row in rows} == {
        "run_gateway_forged": "FAILED",
        "run_gateway_high": "WAITING_REVIEW",
        "run_gateway_invalid": "FAILED",
        "run_gateway_low": "SUCCEEDED",
    }
    assert call_count == 4
    assert snapshot_count == 5
    assert trace_count == 4
    assert audit_count == 5
    assert forged_key == "run_gateway_forged:1:1"
    assert low_call_status == "SUCCEEDED"

    print("LOW_RESULT=SUCCEEDED")
    print("FORGED_IDEMPOTENCY=REJECTED")
    print("DUPLICATE_RESULT=INVALID_STATE")
    print("HIGH_RESULT=WAITING_REVIEW")
    print("INVALID_RESULT=FAILED_TERMINAL")
    print(f"ADAPTER_CALLS={adapter.calls}")
    print(f"TOOL_CALL_COUNT={call_count}")
    print(f"SNAPSHOT_COUNT={snapshot_count}")
    print(f"TRACE_COUNT={trace_count}")
    print(f"AUDIT_COUNT={audit_count}")
    await pool.close()


if __name__ == "__main__":
    asyncio.run(main())
