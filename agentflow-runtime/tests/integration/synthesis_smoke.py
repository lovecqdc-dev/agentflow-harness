import asyncio
import json
import os

import asyncpg

from app.config import Settings
from app.synthesis.contracts import (
    SynthesisDecision,
    SynthesisGeneration,
    SynthesisTemporaryError,
)
from app.synthesis.policy import SynthesisOutputPolicy
from app.synthesis.repository import PostgresSynthesisRepository
from app.synthesis.service import SynthesisService


class SequenceSynthesisClient:
    """按顺序返回结果或异常，用真实数据库验证 Service 的两阶段状态推进。"""

    def __init__(self, outcomes):
        self._outcomes = list(outcomes)
        self.calls = 0

    async def generate(self, context):
        """每次调用消费一个预设结果，不访问真实模型供应商。"""
        self.calls += 1
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _generation(answer: str = "AgentFlow") -> SynthesisGeneration:
    """创建符合冒烟 Output Schema 的确定性模型结果。"""
    return SynthesisGeneration(
        output_data={"answer": answer},
        model_name="smoke-model",
        prompt_tokens=10,
        completion_tokens=5,
        duration_ms=25,
    )


async def _insert_agent(connection, code: str) -> int:
    """创建带最终输出契约的隔离 Agent。"""
    schema_id = int(
        await connection.fetchval(
            """
            INSERT INTO output_schema
            (tenant_id, schema_code, schema_name, schema_json, enabled, version,
             created_at, updated_at)
            VALUES ('default', $1, $1, $2::jsonb, TRUE, '1.0.0', NOW(), NOW())
            RETURNING id
            """,
            f"{code}_schema",
            json.dumps(
                {
                    "type": "object",
                    "required": ["answer"],
                    "properties": {"answer": {"type": "string"}},
                    "additionalProperties": False,
                }
            ),
        )
    )
    return int(
        await connection.fetchval(
            """
            INSERT INTO agent_config
            (tenant_id, agent_code, agent_name, system_prompt, model_provider,
             model_name, output_schema_id, max_steps, status, version,
             created_at, updated_at)
            VALUES ('default', $1, $1, '只根据证据返回答案', 'deepseek',
                    'smoke-model', $2, 3, 'PUBLISHED', '1.0.0', NOW(), NOW())
            RETURNING id
            """,
            code,
            schema_id,
        )
    )


async def _insert_run(connection, agent_id: int, run_id: str) -> None:
    """创建一个工具步骤已成功、SYNTHESIS 已 READY 的 Run。"""
    await connection.execute(
        """
        INSERT INTO agent_run
        (tenant_id, run_id, agent_id, agent_version, user_id, user_task,
         input_json, status, current_step_no, created_at, updated_at)
        VALUES ('default', $1, $2, '1.0.0', 'u001', '汇总企业名称',
                '{"companyId":"company_001"}'::jsonb,
                'RUNNING', 2, NOW(), NOW())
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
        VALUES
        ('default', $1, 1, 'TOOL', '查询企业', 'smoke_profile',
         '{"companyId":"company_001"}'::jsonb, 'Run input', '企业资料',
         '[]'::jsonb, TRUE, 'SUCCEEDED', 1, NOW(), NOW()),
        ('default', $1, 2, 'SYNTHESIS', '汇总结果', NULL,
         '{}'::jsonb, 'Tool evidence', '最终结果',
         '[1]'::jsonb, TRUE, 'READY', 0, NOW(), NOW())
        """,
        run_id,
    )
    await connection.execute(
        """
        INSERT INTO tool_call_log
        (tenant_id, run_id, step_no, tool_code, tool_version, idempotency_key,
         attempt_no, input_json, output_json, status, risk_level,
         review_required, duration_ms, created_at, updated_at)
        VALUES ('default', $1, 1, 'smoke_profile', '1.0.0', $2, 1,
                '{"companyId":"company_001"}'::jsonb,
                '{"companyName":"AgentFlow"}'::jsonb,
                'SUCCEEDED', 'LOW', FALSE, 5, NOW(), NOW())
        """,
        run_id,
        f"{run_id}:1:1",
    )


def _service(repository, outcomes) -> tuple[SynthesisService, SequenceSynthesisClient]:
    """创建使用真实 Repository 和确定性模型客户端的合成服务。"""
    client = SequenceSynthesisClient(outcomes)
    settings = Settings(synthesis_max_context_chars=100000)
    return (
        SynthesisService(
            repository,
            client,
            SynthesisOutputPolicy(),
            settings,
        ),
        client,
    )


async def main() -> None:
    """在隔离 PostgreSQL 中验证成功、重试、旧 claim 和 Schema 失败路径。"""
    pool = await asyncpg.create_pool(os.environ["DATABASE_URL"])
    repository = PostgresSynthesisRepository(
        pool,
        max_attempts=3,
        lease_seconds=10,
    )

    async with pool.acquire() as connection:
        success_agent = await _insert_agent(connection, "synthesis_success_agent")
        retry_agent = await _insert_agent(connection, "synthesis_retry_agent")
        stale_agent = await _insert_agent(connection, "synthesis_stale_agent")
        invalid_agent = await _insert_agent(connection, "synthesis_invalid_agent")
        await _insert_run(connection, success_agent, "run_synthesis_success")
        await _insert_run(connection, retry_agent, "run_synthesis_retry")
        await _insert_run(connection, stale_agent, "run_synthesis_stale")
        await _insert_run(connection, invalid_agent, "run_synthesis_invalid")

    success_service, _ = _service(repository, [_generation()])
    success_result = await success_service.synthesize(
        "default",
        "run_synthesis_success",
    )

    retry_service, retry_client = _service(
        repository,
        [
            SynthesisTemporaryError("SYNTHESIS_PROVIDER_UNAVAILABLE"),
            _generation("retry-ok"),
        ],
    )
    retry_first = await retry_service.synthesize(
        "default",
        "run_synthesis_retry",
    )
    retry_second = await retry_service.synthesize(
        "default",
        "run_synthesis_retry",
    )

    stale_first = await repository.prepare(
        "default",
        "run_synthesis_stale",
        "stale-first-claim",
    )
    assert stale_first.context is not None
    async with pool.acquire() as connection:
        await connection.execute(
            """
            UPDATE agent_step
            SET lease_expires_at = NOW() - INTERVAL '1 second'
            WHERE tenant_id = 'default' AND run_id = 'run_synthesis_stale'
              AND step_no = 2
            """
        )
    stale_second = await repository.prepare(
        "default",
        "run_synthesis_stale",
        "stale-second-claim",
    )
    assert stale_second.context is not None
    stale_old_result = await repository.finish(
        stale_first.context,
        _generation("must-not-win"),
    )
    stale_new_result = await repository.finish(
        stale_second.context,
        _generation("new-claim-wins"),
    )

    invalid_service, _ = _service(
        repository,
        [
            SynthesisGeneration(
                output_data={"answer": 123},
                model_name="smoke-model",
                prompt_tokens=1,
                completion_tokens=1,
                duration_ms=5,
            )
        ],
    )
    invalid_result = await invalid_service.synthesize(
        "default",
        "run_synthesis_invalid",
    )

    async with pool.acquire() as connection:
        run_rows = await connection.fetch(
            """
            SELECT run_id, status, final_output, failure_reason
            FROM agent_run
            WHERE run_id LIKE 'run_synthesis_%'
            ORDER BY run_id
            """
        )
        retry_attempts = int(
            await connection.fetchval(
                """
                SELECT retry_count
                FROM agent_step
                WHERE tenant_id = 'default' AND run_id = 'run_synthesis_retry'
                  AND step_no = 2
                """
            )
        )
        trace_count = int(
            await connection.fetchval(
                """
                SELECT COUNT(*)
                FROM trace_span
                WHERE run_id LIKE 'run_synthesis_%' AND span_type = 'SYNTHESIS'
                """
            )
        )
        snapshot_count = int(
            await connection.fetchval(
                """
                SELECT COUNT(*)
                FROM agent_state_snapshot
                WHERE run_id LIKE 'run_synthesis_%'
                """
            )
        )
        audit_count = int(
            await connection.fetchval(
                """
                SELECT COUNT(*)
                FROM audit_log
                WHERE resource_type = 'AGENT_RUN'
                  AND resource_id LIKE 'run_synthesis_%'
                  AND action LIKE 'run.synthesis.%'
                """
            )
        )

    statuses = {row["run_id"]: row["status"] for row in run_rows}
    outputs = {
        row["run_id"]: (
            json.loads(row["final_output"])
            if isinstance(row["final_output"], str)
            else row["final_output"]
        )
        for row in run_rows
    }
    assert success_result.decision == SynthesisDecision.SUCCEEDED
    assert retry_first.decision == SynthesisDecision.FAILED_RETRYABLE
    assert retry_second.decision == SynthesisDecision.SUCCEEDED
    assert retry_client.calls == 2
    assert stale_old_result.decision == SynthesisDecision.IN_PROGRESS
    assert stale_new_result.decision == SynthesisDecision.SUCCEEDED
    assert invalid_result.decision == SynthesisDecision.FAILED_TERMINAL
    assert statuses == {
        "run_synthesis_invalid": "FAILED",
        "run_synthesis_retry": "SUCCEEDED",
        "run_synthesis_stale": "SUCCEEDED",
        "run_synthesis_success": "SUCCEEDED",
    }
    assert outputs["run_synthesis_success"] == {"answer": "AgentFlow"}
    assert outputs["run_synthesis_retry"] == {"answer": "retry-ok"}
    assert outputs["run_synthesis_stale"] == {"answer": "new-claim-wins"}
    assert outputs["run_synthesis_invalid"] is None
    assert retry_attempts == 2
    assert trace_count == 6
    assert snapshot_count == 11
    assert audit_count == 11

    print("SYNTHESIS_SUCCESS=SUCCEEDED")
    print("SYNTHESIS_RETRY=SUCCEEDED_AFTER_RETRY")
    print("SYNTHESIS_STALE_CLAIM=REJECTED")
    print("SYNTHESIS_SCHEMA_INVALID=FAILED_TERMINAL")
    print(f"SYNTHESIS_TRACE_COUNT={trace_count}")
    print(f"SYNTHESIS_SNAPSHOT_COUNT={snapshot_count}")
    print(f"SYNTHESIS_AUDIT_COUNT={audit_count}")
    await pool.close()


if __name__ == "__main__":
    asyncio.run(main())
