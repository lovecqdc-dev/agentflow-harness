from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.run.models import (
    RunControlDecision,
    RunControlResult,
    RunStartDecision,
    RunStartResult,
)
from app.review.models import ReviewDecision, ReviewDecisionResult

INTERNAL_TOKEN = "runtime-internal-test-token-at-least-32-characters"


class FakeRunStartService:
    """为内部接口测试提供可观察且不访问数据库的启动服务。"""

    def __init__(self, result: RunStartResult):
        self.result = result
        self.calls: list[tuple[str, str, str]] = []

    async def start(self, tenant_id: str, run_id: str, source: str) -> RunStartResult:
        self.calls.append((tenant_id, run_id, source))
        return self.result


class FakeRunControlService:
    """记录恢复和取消调用，并返回测试指定的稳定控制决策。"""

    def __init__(self, result: RunControlResult):
        self.result = result
        self.calls: list[tuple[str, str, str, str, str]] = []

    async def resume(
        self,
        tenant_id: str,
        run_id: str,
        requested_by: str,
        source: str,
    ) -> RunControlResult:
        self.calls.append(("resume", tenant_id, run_id, requested_by, source))
        return self.result

    async def cancel(
        self,
        tenant_id: str,
        run_id: str,
        requested_by: str,
        source: str,
    ) -> RunControlResult:
        self.calls.append(("cancel", tenant_id, run_id, requested_by, source))
        return self.result


class FakeHumanReviewService:
    """记录内部审批调用，并返回测试指定的稳定审批决策。"""

    def __init__(self, result: ReviewDecisionResult):
        self.result = result
        self.calls: list[tuple[str, str, int, str, str | None, str, str]] = []

    async def approve(
        self,
        tenant_id: str,
        run_id: str,
        review_id: int,
        reviewer_id: str,
        comment: str | None,
        source: str,
    ) -> ReviewDecisionResult:
        self.calls.append(
            ("approve", tenant_id, run_id, review_id, reviewer_id, comment, source)
        )
        return self.result

    async def reject(
        self,
        tenant_id: str,
        run_id: str,
        review_id: int,
        reviewer_id: str,
        comment: str | None,
        source: str,
    ) -> ReviewDecisionResult:
        self.calls.append(
            ("reject", tenant_id, run_id, review_id, reviewer_id, comment, source)
        )
        return self.result


def _client(
    result: RunStartResult,
    control_result: RunControlResult | None = None,
) -> tuple[
    TestClient,
    FakeRunStartService,
    FakeRunControlService,
    FakeHumanReviewService,
]:
    settings = Settings(runtime_internal_token=INTERNAL_TOKEN, runtime_consumer_enabled=False)
    app = create_app(settings)
    service = FakeRunStartService(result)
    control_service = FakeRunControlService(
        control_result
        or RunControlResult(RunControlDecision.RESUMED, "RUNNING")
    )
    app.state.run_start_service = service
    app.state.run_control_service = control_service
    review_service = FakeHumanReviewService(
        ReviewDecisionResult(ReviewDecision.APPROVED, "APPROVED", "RUNNING")
    )
    app.state.human_review_service = review_service
    return TestClient(app), service, control_service, review_service


def test_internal_start_requires_token_and_matching_run_id():
    """无服务令牌或路径与请求体 runId 不一致时，启动服务不能接触持久化层。"""
    client, service, _, _ = _client(
        RunStartResult(RunStartDecision.STARTED, "PLANNING")
    )
    body = {"tenantId": "default", "runId": "run_api_test"}

    unauthorized = client.post("/runs/run_api_test/start", json=body)
    mismatch = client.post(
        "/runs/run_other/start",
        headers={"X-AgentFlow-Internal-Token": INTERNAL_TOKEN},
        json=body,
    )

    assert unauthorized.status_code == 401
    assert mismatch.status_code == 400
    assert service.calls == []


def test_internal_start_returns_camel_case_id_and_is_idempotent():
    """已被其他消费者领取的 Run 仍返回接受结果，方便调用方安全重试。"""
    client, service, _, _ = _client(
        RunStartResult(RunStartDecision.ALREADY_ACCEPTED, "PLANNING")
    )

    response = client.post(
        "/runs/run_api_test/start",
        headers={"X-AgentFlow-Internal-Token": INTERNAL_TOKEN},
        json={"tenantId": "default", "runId": "run_api_test"},
    )

    assert response.status_code == 200
    assert response.json()["runId"] == "run_api_test"
    assert response.json()["status"] == "ACCEPTED"
    assert service.calls == [("default", "run_api_test", "INTERNAL_HTTP")]


def test_internal_controls_require_body_identity_and_return_persisted_status():
    """控制请求必须携带操作人，成功响应返回 Runtime 已提交的实际状态。"""
    client, _, control_service, _ = _client(
        RunStartResult(RunStartDecision.STARTED, "PLANNING")
    )
    headers = {"X-AgentFlow-Internal-Token": INTERNAL_TOKEN}
    body = {
        "tenantId": "default",
        "runId": "run_api_test",
        "requestedBy": "u001",
    }

    unauthorized = client.post("/runs/run_api_test/resume", json=body)
    mismatch = client.post(
        "/runs/run_other/resume",
        headers=headers,
        json=body,
    )
    resumed = client.post(
        "/runs/run_api_test/resume",
        headers=headers,
        json=body,
    )

    assert unauthorized.status_code == 401
    assert mismatch.status_code == 400
    assert resumed.status_code == 200
    assert resumed.json()["status"] == "RUNNING"
    assert control_service.calls == [
        ("resume", "default", "run_api_test", "u001", "INTERNAL_HTTP")
    ]


def test_internal_cancel_is_idempotent_and_control_errors_are_stable():
    """重复取消返回 CANCELED，非法状态和失活操作人映射为稳定 HTTP 状态。"""
    start_result = RunStartResult(RunStartDecision.STARTED, "PLANNING")
    headers = {"X-AgentFlow-Internal-Token": INTERNAL_TOKEN}
    body = {
        "tenantId": "default",
        "runId": "run_api_test",
        "requestedBy": "u001",
    }
    canceled_client, _, _, _ = _client(
        start_result,
        RunControlResult(RunControlDecision.ALREADY_APPLIED, "CANCELED"),
    )
    invalid_client, _, _, _ = _client(
        start_result,
        RunControlResult(RunControlDecision.INVALID_STATE, "SUCCEEDED"),
    )
    inactive_client, _, _, _ = _client(
        start_result,
        RunControlResult(RunControlDecision.REQUESTER_INACTIVE, "RUNNING"),
    )

    canceled = canceled_client.post(
        "/runs/run_api_test/cancel",
        headers=headers,
        json=body,
    )
    invalid = invalid_client.post(
        "/runs/run_api_test/cancel",
        headers=headers,
        json=body,
    )
    inactive = inactive_client.post(
        "/runs/run_api_test/cancel",
        headers=headers,
        json=body,
    )

    assert canceled.status_code == 200
    assert canceled.json()["status"] == "CANCELED"
    assert invalid.status_code == 409
    assert inactive.status_code == 403


def test_internal_review_requires_token_matching_identity_and_reviewer():
    """审批接口必须同时校验服务令牌、路径标识和请求体中的已认证审批人。"""
    client, _, _, review_service = _client(
        RunStartResult(RunStartDecision.STARTED, "PLANNING")
    )
    body = {
        "tenantId": "default",
        "runId": "run_api_test",
        "requestedBy": "u-reviewer",
        "reviewId": 100,
        "comment": "确认允许执行",
    }
    headers = {"X-AgentFlow-Internal-Token": INTERNAL_TOKEN}

    unauthorized = client.post(
        "/runs/run_api_test/reviews/100/approve",
        json=body,
    )
    mismatch = client.post(
        "/runs/run_api_test/reviews/101/approve",
        headers=headers,
        json=body,
    )
    approved = client.post(
        "/runs/run_api_test/reviews/100/approve",
        headers=headers,
        json=body,
    )

    assert unauthorized.status_code == 401
    assert mismatch.status_code == 400
    assert approved.status_code == 200
    assert approved.json()["reviewStatus"] == "APPROVED"
    assert review_service.calls == [
        (
            "approve",
            "default",
            "run_api_test",
            100,
            "u-reviewer",
            "确认允许执行",
            "INTERNAL_HTTP",
        )
    ]


def test_internal_review_maps_forbidden_and_state_conflict():
    """Runtime 审批角色拒绝和状态冲突必须映射为稳定 403/409。"""
    start_result = RunStartResult(RunStartDecision.STARTED, "PLANNING")
    forbidden_client, _, _, _ = _client(start_result)
    forbidden_client.app.state.human_review_service = FakeHumanReviewService(
        ReviewDecisionResult(
            ReviewDecision.REVIEWER_FORBIDDEN,
            "PENDING",
            "WAITING_REVIEW",
        )
    )
    conflict_client, _, _, _ = _client(start_result)
    conflict_client.app.state.human_review_service = FakeHumanReviewService(
        ReviewDecisionResult(
            ReviewDecision.INVALID_STATE,
            "REJECTED",
            "FAILED",
        )
    )
    headers = {"X-AgentFlow-Internal-Token": INTERNAL_TOKEN}
    body = {
        "tenantId": "default",
        "runId": "run_api_test",
        "requestedBy": "u001",
        "reviewId": 100,
    }

    forbidden = forbidden_client.post(
        "/runs/run_api_test/reviews/100/approve",
        headers=headers,
        json=body,
    )
    conflict = conflict_client.post(
        "/runs/run_api_test/reviews/100/reject",
        headers=headers,
        json=body,
    )

    assert forbidden.status_code == 403
    assert conflict.status_code == 409
