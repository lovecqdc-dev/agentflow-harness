import asyncio

from app.review.models import ReviewDecision
from app.review.repository import PostgresHumanReviewRepository


class FakeTransaction:
    """提供 asyncpg transaction 所需的最小异步上下文。"""

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_value, traceback):
        return False


class FakeReviewConnection:
    """模拟审批事务关联的 Run、Step、Tool Call、审核单和审批账户事实。"""

    def __init__(
        self,
        review_status: str = "PENDING",
        reviewer_roles: list[str] | None = None,
    ):
        self.run_status = "WAITING_REVIEW"
        self.step_status = "WAITING_REVIEW"
        self.call_status = "REVIEW_REQUIRED"
        self.review_status = review_status
        self.reviewer_roles = reviewer_roles or ["REVIEWER"]
        self.commands: list[tuple[str, tuple]] = []

    def transaction(self) -> FakeTransaction:
        return FakeTransaction()

    async def fetchrow(self, query: str, *arguments):
        self.commands.append((query, arguments))
        if "FROM human_review" in query and "FOR UPDATE" not in query:
            return {"run_id": "run_review_test", "step_no": 1, "tool_call_id": 10}
        if "FROM human_review" in query:
            return {
                "id": 100,
                "step_no": 1,
                "tool_call_id": 10,
                "review_status": self.review_status,
            }
        if "FROM user_account" in query:
            return {"roles": self.reviewer_roles}
        if "FROM agent_run" in query:
            return {"status": self.run_status, "current_step_no": 1}
        if "FROM agent_step" in query:
            return {"step_no": 1, "status": self.step_status}
        if "FROM tool_call_log" in query:
            return {"id": 10, "status": self.call_status, "attempt_no": 1}
        raise AssertionError(f"未处理的 fetchrow SQL: {query}")

    async def fetch(self, query: str, *arguments):
        self.commands.append((query, arguments))
        if "FROM agent_step" in query:
            return [{"step_no": 1, "status": self.step_status}]
        if "FROM tool_call_log" in query:
            return []
        raise AssertionError(f"未处理的 fetch SQL: {query}")

    async def execute(self, query: str, *arguments) -> str:
        self.commands.append((query, arguments))
        if "UPDATE human_review" in query:
            self.review_status = arguments[2]
            return "UPDATE 1"
        if "UPDATE tool_call_log" in query:
            self.call_status = (
                "REVIEW_APPROVED"
                if "REVIEW_APPROVED" in query
                else "REVIEW_REJECTED"
            )
            return "UPDATE 1"
        if "UPDATE agent_step" in query:
            self.step_status = (
                "READY" if "SET status = 'READY'" in query else "FAILED_TERMINAL"
            )
            return "UPDATE 1"
        if "UPDATE agent_run" in query:
            self.run_status = (
                "RUNNING" if "SET status = 'RUNNING'" in query else "FAILED"
            )
            return "UPDATE 1"
        if "UPDATE trace_span" in query:
            return "UPDATE 1"
        if "INSERT INTO" in query:
            return "INSERT 0 1"
        raise AssertionError(f"未处理的 execute SQL: {query}")


class FakeAcquire:
    """模拟连接池 acquire 上下文。"""

    def __init__(self, connection: FakeReviewConnection):
        self.connection = connection

    async def __aenter__(self) -> FakeReviewConnection:
        return self.connection

    async def __aexit__(self, exc_type, exc_value, traceback):
        return False


class FakePool:
    """向 Repository 提供单个可观察连接。"""

    def __init__(self, connection: FakeReviewConnection):
        self.connection = connection

    def acquire(self) -> FakeAcquire:
        return FakeAcquire(self.connection)


def _repository(connection: FakeReviewConnection) -> PostgresHumanReviewRepository:
    return PostgresHumanReviewRepository(FakePool(connection))


def test_approve_restores_ready_run_and_writes_transactional_evidence():
    """批准必须生成 REVIEW_APPROVED 事实和 READY 步骤，但不能直接创建执行租约。"""
    connection = FakeReviewConnection()

    result = asyncio.run(
        _repository(connection).decide(
            "default",
            "run_review_test",
            100,
            "u-reviewer",
            "允许执行",
            approved=True,
            source="INTERNAL_HTTP",
        )
    )

    assert result.decision == ReviewDecision.APPROVED
    assert connection.review_status == "APPROVED"
    assert connection.call_status == "REVIEW_APPROVED"
    assert connection.step_status == "READY"
    assert connection.run_status == "RUNNING"
    executed_sql = "\n".join(query for query, _ in connection.commands)
    assert "INSERT INTO agent_state_snapshot" in executed_sql
    assert "UPDATE trace_span" in executed_sql
    assert "INSERT INTO audit_log" in executed_sql
    assert "claim_token =" not in executed_sql


def test_reject_fails_run_without_creating_tool_execution_claim():
    """驳回必须保存终态失败和治理证据，且 SQL 中不能出现领取执行租约的动作。"""
    connection = FakeReviewConnection()

    result = asyncio.run(
        _repository(connection).decide(
            "default",
            "run_review_test",
            100,
            "u-reviewer",
            "不允许执行",
            approved=False,
            source="INTERNAL_HTTP",
        )
    )

    assert result.decision == ReviewDecision.REJECTED
    assert connection.review_status == "REJECTED"
    assert connection.call_status == "REVIEW_REJECTED"
    assert connection.step_status == "FAILED_TERMINAL"
    assert connection.run_status == "FAILED"
    executed_sql = "\n".join(query for query, _ in connection.commands)
    assert "HUMAN_REVIEW_REJECTED" in executed_sql
    assert "lease_expires_at = NOW()" not in executed_sql


def test_same_decision_is_idempotent_and_opposite_decision_is_rejected():
    """相同结论可安全重试，相反结论不能覆盖已提交的第一份审批事实。"""
    approved = FakeReviewConnection(review_status="APPROVED")
    approved.run_status = "RUNNING"
    approved.step_status = "READY"
    approved.call_status = "REVIEW_APPROVED"

    repeated = asyncio.run(
        _repository(approved).decide(
            "default",
            "run_review_test",
            100,
            "u-reviewer",
            None,
            approved=True,
            source="INTERNAL_HTTP",
        )
    )
    opposite = asyncio.run(
        _repository(approved).decide(
            "default",
            "run_review_test",
            100,
            "u-reviewer",
            None,
            approved=False,
            source="INTERNAL_HTTP",
        )
    )

    assert repeated.decision == ReviewDecision.ALREADY_APPLIED
    assert opposite.decision == ReviewDecision.INVALID_STATE
    assert approved.review_status == "APPROVED"


def test_inactive_or_unprivileged_reviewer_cannot_change_facts():
    """Runtime 必须独立复核数据库角色，不能只信任 API 传来的 requestedBy。"""
    connection = FakeReviewConnection(reviewer_roles=["BUSINESS_USER"])

    result = asyncio.run(
        _repository(connection).decide(
            "default",
            "run_review_test",
            100,
            "u-business",
            None,
            approved=True,
            source="INTERNAL_HTTP",
        )
    )

    assert result.decision == ReviewDecision.REVIEWER_FORBIDDEN
    assert connection.review_status == "PENDING"
    assert connection.call_status == "REVIEW_REQUIRED"
    assert connection.run_status == "WAITING_REVIEW"
