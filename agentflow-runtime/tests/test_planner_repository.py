import asyncio
import json

from app.planner.contracts import (
    PlannerGeneration,
    PlanningContext,
    PlanningDecision,
    ProposedPlan,
)
from app.planner.repository import PostgresPlannerRepository


class FakeTransaction:
    """提供 asyncpg transaction 的最小异步上下文。"""

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_value, traceback):
        return False


class FakeConnection:
    """记录 Repository 的 SQL 和批量步骤参数，验证事务路径是否完整。"""

    def __init__(self, status: str | None = "PLANNING"):
        self.status = status
        self.commands: list[tuple[str, tuple]] = []
        self.batch_commands: list[tuple[str, list[tuple]]] = []

    def transaction(self) -> FakeTransaction:
        return FakeTransaction()

    async def fetchrow(self, query: str, *arguments):
        self.commands.append((query, arguments))
        if "FOR UPDATE" in query:
            return None if self.status is None else {"status": self.status}
        return {
            "status": self.status,
            "agent_id": 1,
            "agent_version": "1.0.0",
            "user_task": "查询企业。",
            "input_json": json.dumps({"companyId": "company_001"}),
            "config_id": 1,
            "system_prompt": "只能使用注册工具。",
            "model_provider": "deepseek",
            "model_name": "deepseek-chat",
            "max_steps": 2,
        }

    async def fetch(self, query: str, *arguments):
        self.commands.append((query, arguments))
        return [
            {
                "tool_code": "company_profile",
                "tool_name": "企业档案",
                "description": "查询企业档案。",
                "input_schema": json.dumps({"type": "object"}),
                "output_schema": json.dumps({"type": "object"}),
                "risk_level": "LOW",
                "need_human_review": False,
            }
        ]

    async def execute(self, query: str, *arguments) -> str:
        self.commands.append((query, arguments))
        if "UPDATE agent_run" in query:
            return "UPDATE 1"
        return "INSERT 0 1"

    async def executemany(self, query: str, arguments):
        values = list(arguments)
        self.batch_commands.append((query, values))


class FakeAcquire:
    """模拟 Pool.acquire 返回的连接上下文。"""

    def __init__(self, connection: FakeConnection):
        self.connection = connection

    async def __aenter__(self) -> FakeConnection:
        return self.connection

    async def __aexit__(self, exc_type, exc_value, traceback):
        return False


class FakePool:
    """让 Repository 测试不依赖真实 PostgreSQL。"""

    def __init__(self, connection: FakeConnection):
        self.connection = connection

    def acquire(self) -> FakeAcquire:
        return FakeAcquire(self.connection)


def _generation() -> PlannerGeneration:
    plan = ProposedPlan.model_validate(
        {
            "steps": [
                {
                    "stepType": "TOOL",
                    "stepName": "查询企业",
                    "toolCode": "company_profile",
                    "input": {"companyId": "company_001"},
                    "inputSource": "Run input.companyId",
                    "expectedOutput": "企业档案",
                    "required": True,
                    "dependsOn": [],
                }
            ]
        }
    )
    return PlannerGeneration(plan, "deepseek-chat", 10, 5, 120)


def test_context_query_filters_run_agent_relation_and_tool_by_tenant():
    """上下文和工具查询必须使用调用方 tenant_id，不能只依赖全局 runId。"""
    connection = FakeConnection()
    repository = PostgresPlannerRepository(FakePool(connection))

    context = asyncio.run(repository.load_context("default", "run_repository_plan"))

    assert context is not None
    assert context.tools[0].tool_code == "company_profile"
    assert all(arguments[0] == "default" for _, arguments in connection.commands)
    sql = "\n".join(query for query, _ in connection.commands)
    assert "a.tenant_id = r.tenant_id" in sql
    assert "t.tenant_id = relation.tenant_id" in sql


def test_successful_plan_persists_steps_state_trace_and_audit_together():
    """计划步骤、PLAN_READY、Trace 和 Audit 必须位于同一事务调用路径。"""
    connection = FakeConnection("PLANNING")
    repository = PostgresPlannerRepository(FakePool(connection))
    context = asyncio.run(repository.load_context("default", "run_repository_plan"))
    assert context is not None
    connection.commands.clear()

    result = asyncio.run(repository.save_plan(context, _generation()))

    assert result.decision == PlanningDecision.PLAN_READY
    assert len(connection.batch_commands) == 1
    step_sql, step_values = connection.batch_commands[0]
    assert "INSERT INTO agent_step" in step_sql
    assert step_values[0][0:4] == (
        "default",
        "run_repository_plan",
        1,
        "TOOL",
    )
    executed_sql = "\n".join(query for query, _ in connection.commands)
    assert "SET status = 'PLAN_READY'" in executed_sql
    assert executed_sql.count("INSERT INTO trace_span") == 2
    assert "INSERT INTO audit_log" in executed_sql


def test_duplicate_plan_and_failure_are_idempotent():
    """已经离开 PLANNING 的 Run 不得重复插入步骤或覆盖终态。"""
    ready_connection = FakeConnection("PLAN_READY")
    ready_repository = PostgresPlannerRepository(FakePool(ready_connection))
    context = PlanningContext(
        tenant_id="default",
        run_id="run_repository_plan",
        run_status="PLANNING",
        agent_id=1,
        agent_version="1.0.0",
        user_task="任务",
        input_data=None,
        system_prompt="规则",
        model_provider="deepseek",
        model_name="deepseek-chat",
        max_steps=2,
        tools=(),
    )

    save_result = asyncio.run(ready_repository.save_plan(context, _generation()))
    fail_result = asyncio.run(
        ready_repository.fail_plan(
            "default",
            "run_repository_plan",
            "planner_error",
            "PLANNER_RESPONSE_INVALID",
        )
    )

    assert save_result.decision == PlanningDecision.ALREADY_COMPLETED
    assert fail_result.decision == PlanningDecision.ALREADY_COMPLETED
    assert ready_connection.batch_commands == []
    assert not any(
        "UPDATE agent_run" in query for query, _ in ready_connection.commands
    )
