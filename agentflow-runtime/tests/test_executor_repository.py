import asyncio
import json

from app.executor.models import ExecutorStartDecision
from app.executor.repository import PostgresExecutorRepository


class FakeTransaction:
    """提供 asyncpg transaction 的最小异步上下文。"""

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_value, traceback):
        return False


class FakeConnection:
    """记录 Executor Repository 的锁、更新、快照、Trace 和 Audit SQL。"""

    def __init__(self, status: str | None = "PLAN_READY", steps=None):
        self.status = status
        self.steps = steps if steps is not None else [
            {
                "step_no": 1,
                "step_type": "TOOL",
                "status": "PENDING",
                "tool_code": "company_profile",
                "depends_on": "[]",
            },
            {
                "step_no": 2,
                "step_type": "SYNTHESIS",
                "status": "PENDING",
                "tool_code": None,
                "depends_on": "[1]",
            },
        ]
        self.commands: list[tuple[str, tuple]] = []

    def transaction(self) -> FakeTransaction:
        return FakeTransaction()

    async def fetchrow(self, query: str, *arguments):
        self.commands.append((query, arguments))
        return None if self.status is None else {"status": self.status}

    async def fetch(self, query: str, *arguments):
        self.commands.append((query, arguments))
        return self.steps

    async def execute(self, query: str, *arguments) -> str:
        self.commands.append((query, arguments))
        if "UPDATE agent_step" in query:
            return f"UPDATE {len(arguments[2])}"
        if "UPDATE agent_run" in query:
            return "UPDATE 1"
        return "INSERT 0 1"


class FakeAcquire:
    """模拟 Pool.acquire 返回的异步连接上下文。"""

    def __init__(self, connection: FakeConnection):
        self.connection = connection

    async def __aenter__(self) -> FakeConnection:
        return self.connection

    async def __aexit__(self, exc_type, exc_value, traceback):
        return False


class FakePool:
    """让 Executor 事务测试不依赖真实 PostgreSQL。"""

    def __init__(self, connection: FakeConnection):
        self.connection = connection

    def acquire(self) -> FakeAcquire:
        return FakeAcquire(self.connection)


def _start(connection: FakeConnection):
    repository = PostgresExecutorRepository(FakePool(connection))
    return asyncio.run(repository.start("default", "run_executor_test"))


def test_executor_start_is_tenant_scoped_and_transactionally_complete():
    """RUNNING、READY、首次快照、Trace 和 Audit 必须在同一事务路径提交。"""
    connection = FakeConnection()

    result = _start(connection)

    assert result.decision == ExecutorStartDecision.STARTED
    assert result.run_status == "RUNNING"
    sql = "\n".join(query for query, _ in connection.commands)
    assert "WHERE tenant_id = $1 AND run_id = $2" in sql
    assert "SET status = 'READY'" in sql
    assert "SET status = 'RUNNING'" in sql
    assert "INSERT INTO agent_state_snapshot" in sql
    assert sql.count("INSERT INTO trace_span") == 2
    assert "INSERT INTO audit_log" in sql

    snapshot_command = next(
        command
        for command in connection.commands
        if "INSERT INTO agent_state_snapshot" in command[0]
    )
    snapshot_state = json.loads(snapshot_command[1][4])
    assert snapshot_state["readyStepNos"] == [1]
    assert snapshot_state["pendingStepNos"] == [2]
    assert "userTask" not in snapshot_state


def test_running_run_is_idempotent_without_duplicate_writes():
    """重复消息看到 RUNNING 后不能重复更新步骤、快照、Trace 或 Audit。"""
    connection = FakeConnection(status="RUNNING")

    result = _start(connection)

    assert result.decision == ExecutorStartDecision.ALREADY_STARTED
    assert result.run_status == "RUNNING"
    assert len(connection.commands) == 1


def test_empty_or_corrupt_plan_fails_run_with_durable_evidence():
    """空计划和依赖损坏必须明确失败，不能把无可执行步骤的 Run 标记为 RUNNING。"""
    empty_connection = FakeConnection(steps=[])
    empty_result = _start(empty_connection)

    corrupt_connection = FakeConnection(
        steps=[
            {
                "step_no": 1,
                "step_type": "TOOL",
                "status": "PENDING",
                "tool_code": "company_profile",
                "depends_on": "[2]",
            }
        ]
    )
    corrupt_result = _start(corrupt_connection)

    for result, connection, reason in (
        (empty_result, empty_connection, "EXECUTOR_PLAN_EMPTY"),
        (
            corrupt_result,
            corrupt_connection,
            "EXECUTOR_DEPENDENCY_INVALID",
        ),
    ):
        assert result.decision == ExecutorStartDecision.FAILED
        sql = "\n".join(query for query, _ in connection.commands)
        assert "failure_type = 'executor_error'" in sql
        assert sql.count("INSERT INTO trace_span") == 2
        assert "INSERT INTO audit_log" in sql
        assert any(reason in arguments for _, arguments in connection.commands)


def test_non_plan_ready_status_is_rejected_without_writes():
    """PLANNING 等非预期状态不能被 Executor 越级推进。"""
    connection = FakeConnection(status="PLANNING")

    result = _start(connection)

    assert result.decision == ExecutorStartDecision.INVALID_STATE
    assert result.run_status == "PLANNING"
    assert len(connection.commands) == 1
