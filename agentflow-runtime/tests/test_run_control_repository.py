import asyncio

from app.run.models import RunControlDecision
from app.run.repository import PostgresRunControlRepository


class FakeTransaction:
    """提供 asyncpg transaction 的最小异步上下文。"""

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_value, traceback):
        return False


class FakeControlConnection:
    """
    模拟控制事务需要的数据库事实。

    该对象会随 UPDATE 改变 Run 和步骤状态，使第二个 AgentState 快照读取到取消后的真实集合。
    """

    def __init__(
        self,
        status: str | None,
        steps: list[dict] | None = None,
        requester_active: bool = True,
    ):
        self.status = status
        self.current_step_no = 1
        self.steps = steps or []
        self.requester_active = requester_active
        self.commands: list[tuple[str, tuple]] = []

    def transaction(self) -> FakeTransaction:
        return FakeTransaction()

    async def fetchrow(self, query: str, *arguments):
        self.commands.append((query, arguments))
        if "COUNT(*) AS resume_count" in query:
            return {"resume_count": 0}
        if "FROM user_account" in query:
            return {"user_id": arguments[1]} if self.requester_active else None
        if "FROM agent_run" in query:
            if self.status is None:
                return None
            return {
                "status": self.status,
                "current_step_no": self.current_step_no,
            }
        raise AssertionError(f"未处理的 fetchrow SQL: {query}")

    async def fetch(self, query: str, *arguments):
        self.commands.append((query, arguments))
        if "SELECT id" in query and "FROM tool_call_log" in query:
            return []
        if "SELECT step_no, status" in query and "FROM agent_step" in query:
            return [dict(row) for row in self.steps]
        if "SELECT DISTINCT ON (step_no)" in query:
            return []
        raise AssertionError(f"未处理的 fetch SQL: {query}")

    async def execute(self, query: str, *arguments) -> str:
        self.commands.append((query, arguments))
        if "UPDATE agent_run" in query:
            if "SET status = 'RUNNING'" in query:
                self.status = "RUNNING"
                self.current_step_no = int(arguments[2])
            elif "SET status = 'CANCELING'" in query:
                self.status = "CANCELING"
            elif "SET status = 'CANCELED'" in query:
                self.status = "CANCELED"
                self.current_step_no = None
            return "UPDATE 1"
        if "UPDATE agent_step" in query:
            for row in self.steps:
                if row["status"] in {
                    "PENDING",
                    "READY",
                    "RUNNING",
                    "WAITING_REVIEW",
                    "FAILED_RETRYABLE",
                }:
                    row["status"] = "CANCELED"
            return f"UPDATE {len(self.steps)}"
        if "INSERT INTO" in query:
            return "INSERT 0 1"
        if "UPDATE" in query:
            return "UPDATE 1"
        raise AssertionError(f"未处理的 execute SQL: {query}")


class FakeAcquire:
    """模拟连接池 acquire 上下文。"""

    def __init__(self, connection: FakeControlConnection):
        self.connection = connection

    async def __aenter__(self) -> FakeControlConnection:
        return self.connection

    async def __aexit__(self, exc_type, exc_value, traceback):
        return False


class FakePool:
    """向 Repository 提供单个可观察连接。"""

    def __init__(self, connection: FakeControlConnection):
        self.connection = connection

    def acquire(self) -> FakeAcquire:
        return FakeAcquire(self.connection)


def _repository(connection: FakeControlConnection) -> PostgresRunControlRepository:
    return PostgresRunControlRepository(FakePool(connection))


def test_resume_moves_paused_run_to_running_with_state_trace_and_audit():
    """恢复事务必须选择可执行步骤，并同时保存快照、Trace 和操作人审计。"""
    connection = FakeControlConnection(
        "PAUSED",
        steps=[
            {"step_no": 1, "status": "READY"},
            {"step_no": 2, "status": "PENDING"},
        ],
    )

    result = asyncio.run(
        _repository(connection).resume(
            "default",
            "run_control_resume",
            "u001",
            "INTERNAL_HTTP",
        )
    )

    assert result.decision == RunControlDecision.RESUMED
    assert result.run_status == "RUNNING"
    executed_sql = "\n".join(query for query, _ in connection.commands)
    assert "SET status = 'RUNNING'" in executed_sql
    assert "INSERT INTO agent_state_snapshot" in executed_sql
    assert "INSERT INTO trace_span" in executed_sql
    assert "INSERT INTO audit_log" in executed_sql


def test_resume_rejects_review_wait_without_changing_run():
    """普通恢复不能把 WAITING_REVIEW 步骤当成已审核步骤继续执行。"""
    connection = FakeControlConnection(
        "PAUSED",
        steps=[{"step_no": 1, "status": "WAITING_REVIEW"}],
    )

    result = asyncio.run(
        _repository(connection).resume(
            "default",
            "run_control_review",
            "u001",
            "INTERNAL_HTTP",
        )
    )

    assert result.decision == RunControlDecision.INVALID_STATE
    assert connection.status == "PAUSED"
    assert not any(
        "SET status = 'RUNNING'" in query for query, _ in connection.commands
    )


def test_cancel_closes_unfinished_execution_and_persists_both_transitions():
    """取消必须经过 CANCELING/CANCELED，并关闭步骤、调用、审核和运行中 Trace。"""
    connection = FakeControlConnection(
        "RUNNING",
        steps=[
            {"step_no": 1, "status": "SUCCEEDED"},
            {"step_no": 2, "status": "RUNNING"},
            {"step_no": 3, "status": "PENDING"},
        ],
    )

    result = asyncio.run(
        _repository(connection).cancel(
            "default",
            "run_control_cancel",
            "u001",
            "INTERNAL_HTTP",
        )
    )

    assert result.decision == RunControlDecision.CANCELED
    assert result.run_status == "CANCELED"
    assert connection.status == "CANCELED"
    assert [row["status"] for row in connection.steps] == [
        "SUCCEEDED",
        "CANCELED",
        "CANCELED",
    ]
    executed_sql = "\n".join(query for query, _ in connection.commands)
    assert "SET status = 'CANCELING'" in executed_sql
    assert "SET status = 'CANCELED'" in executed_sql
    assert "UPDATE tool_call_log" in executed_sql
    assert "UPDATE human_review" in executed_sql
    assert "span_type IN ('TOOL_CALL', 'SYNTHESIS')" in executed_sql
    assert executed_sql.count("INSERT INTO agent_state_snapshot") == 2


def test_cancel_is_idempotent_and_inactive_requester_is_rejected():
    """已取消 Run 不重复写证据，失活操作人不能利用内部接口改变状态。"""
    canceled = FakeControlConnection("CANCELED")
    inactive = FakeControlConnection(
        "RUNNING",
        steps=[{"step_no": 1, "status": "READY"}],
        requester_active=False,
    )

    canceled_result = asyncio.run(
        _repository(canceled).cancel(
            "default",
            "run_control_done",
            "u001",
            "INTERNAL_HTTP",
        )
    )
    inactive_result = asyncio.run(
        _repository(inactive).cancel(
            "default",
            "run_control_inactive",
            "u-disabled",
            "INTERNAL_HTTP",
        )
    )

    assert canceled_result.decision == RunControlDecision.ALREADY_APPLIED
    assert not any(
        "INSERT INTO agent_state_snapshot" in query
        for query, _ in canceled.commands
    )
    assert inactive_result.decision == RunControlDecision.REQUESTER_INACTIVE
    assert inactive.status == "RUNNING"
