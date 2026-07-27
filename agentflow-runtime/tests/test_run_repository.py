import asyncio

from app.run.models import RunStartDecision
from app.run.repository import PostgresRunStartRepository


class FakeTransaction:
    """提供 asyncpg transaction 所需的最小异步上下文协议。"""

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_value, traceback):
        return False


class FakeConnection:
    """记录 SQL 调用，使测试能验证状态、Trace 和 Audit 是否处于同一事务路径。"""

    def __init__(self, status: str | None):
        self.status = status
        self.commands: list[tuple[str, tuple]] = []

    def transaction(self) -> FakeTransaction:
        return FakeTransaction()

    async def fetchrow(self, query: str, *arguments):
        self.commands.append((query, arguments))
        return None if self.status is None else {"status": self.status}

    async def execute(self, query: str, *arguments) -> str:
        self.commands.append((query, arguments))
        if "UPDATE agent_run" in query:
            return "UPDATE 1"
        return "INSERT 0 1"


class FakeAcquire:
    """模拟 asyncpg Pool.acquire 返回的连接上下文。"""

    def __init__(self, connection: FakeConnection):
        self.connection = connection

    async def __aenter__(self) -> FakeConnection:
        return self.connection

    async def __aexit__(self, exc_type, exc_value, traceback):
        return False


class FakePool:
    """让 Repository 测试无需真实 PostgreSQL 也能覆盖事务分支。"""

    def __init__(self, connection: FakeConnection):
        self.connection = connection

    def acquire(self) -> FakeAcquire:
        return FakeAcquire(self.connection)


def _start(status: str | None):
    connection = FakeConnection(status)
    repository = PostgresRunStartRepository(FakePool(connection))
    result = asyncio.run(repository.start("default", "run_repository_test", "REDIS_STREAM"))
    return result, connection


def test_queued_run_moves_to_planning_with_trace_and_audit():
    """QUEUED Run 必须在同一事务路径中更新状态并写入 Trace 与成功审计。"""
    result, connection = _start("QUEUED")

    assert result.decision == RunStartDecision.STARTED
    assert result.run_status == "PLANNING"
    executed_sql = "\n".join(query for query, _ in connection.commands)
    assert "UPDATE agent_run" in executed_sql
    assert "INSERT INTO trace_span" in executed_sql
    assert "INSERT INTO audit_log" in executed_sql


def test_planning_run_is_idempotently_accepted_without_duplicate_writes():
    """已进入 PLANNING 的重复消息应幂等成功，不能再次写状态、Trace 或审计。"""
    result, connection = _start("PLANNING")

    assert result.decision == RunStartDecision.ALREADY_ACCEPTED
    assert result.run_status == "PLANNING"
    assert len(connection.commands) == 1


def test_missing_and_created_runs_are_rejected_with_failed_audit():
    """缺失资源和不合法 CREATED 状态均被永久拒绝，并保留失败审计证据。"""
    missing_result, missing_connection = _start(None)
    created_result, created_connection = _start("CREATED")

    assert missing_result.decision == RunStartDecision.NOT_FOUND
    assert created_result.decision == RunStartDecision.INVALID_STATE
    assert any("INSERT INTO audit_log" in query for query, _ in missing_connection.commands)
    assert any("INSERT INTO audit_log" in query for query, _ in created_connection.commands)


def test_stream_tenant_rejection_is_persisted_before_acknowledgement():
    """消费者发现租户边界不匹配时，可以通过独立短事务保存失败审计。"""
    connection = FakeConnection("QUEUED")
    repository = PostgresRunStartRepository(FakePool(connection))

    asyncio.run(
        repository.record_rejection(
            "other",
            "run_repository_test",
            "REDIS_STREAM",
            "STREAM_TENANT_MISMATCH",
        )
    )

    assert len(connection.commands) == 1
    assert "INSERT INTO audit_log" in connection.commands[0][0]
    assert "STREAM_TENANT_MISMATCH" in connection.commands[0][1][2]
