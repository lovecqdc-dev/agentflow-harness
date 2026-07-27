from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.run.models import RunStartDecision, RunStartResult

INTERNAL_TOKEN = "runtime-internal-test-token-at-least-32-characters"


class FakeRunStartService:
    """为内部接口测试提供可观察且不访问数据库的启动服务。"""

    def __init__(self, result: RunStartResult):
        self.result = result
        self.calls: list[tuple[str, str, str]] = []

    async def start(self, tenant_id: str, run_id: str, source: str) -> RunStartResult:
        self.calls.append((tenant_id, run_id, source))
        return self.result


def _client(result: RunStartResult) -> tuple[TestClient, FakeRunStartService]:
    settings = Settings(runtime_internal_token=INTERNAL_TOKEN, runtime_consumer_enabled=False)
    app = create_app(settings)
    service = FakeRunStartService(result)
    app.state.run_start_service = service
    return TestClient(app), service


def test_internal_start_requires_token_and_matching_run_id():
    """无服务令牌或路径与请求体 runId 不一致时，启动服务不能接触持久化层。"""
    client, service = _client(RunStartResult(RunStartDecision.STARTED, "PLANNING"))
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
    client, service = _client(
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


def test_unimplemented_controls_do_not_return_false_acceptance():
    """resume/cancel 在真正实现状态语义前必须返回 501，而不是伪造 ACCEPTED。"""
    client, _ = _client(RunStartResult(RunStartDecision.STARTED, "PLANNING"))
    headers = {"X-AgentFlow-Internal-Token": INTERNAL_TOKEN}

    assert client.post("/runs/run_api_test/resume", headers=headers).status_code == 501
    assert client.post("/runs/run_api_test/cancel", headers=headers).status_code == 501
