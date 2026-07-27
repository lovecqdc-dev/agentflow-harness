import asyncio
import json
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from pydantic import SecretStr

from app.main import create_tool_adapter_registry
from app.config import Settings
from app.tools.adapters.policy_lookup import (
    POLICY_LOOKUP_TOOL_CODE,
    PolicyLookupAdapter,
    build_policy_lookup_endpoint,
)
from app.tools.models import ToolAdapterRequest
from app.tools.registry import ToolAdapterPermanentError, ToolAdapterTemporaryError

TEST_TOKEN = "policy-adapter-test-token-at-least-32-characters"


def _request(
    input_data: dict[str, object] | None = None,
    tool_code: str = POLICY_LOOKUP_TOOL_CODE,
) -> ToolAdapterRequest:
    """构造 Tool Gateway 已治理通过的最小适配器请求。"""
    return ToolAdapterRequest(
        tenant_id="default",
        run_id="run_policy_adapter",
        step_no=1,
        tool_code=tool_code,
        tool_version="1.0.0",
        input_data=input_data
        or {
            "regionCode": "CQ",
            "industryCodes": ["I65"],
            "keywords": ["人工智能"],
            "effectiveOn": "2026-07-27",
            "limit": 10,
        },
        idempotency_key="run_policy_adapter:1:1",
        timeout_seconds=5,
    )


def _valid_response() -> dict[str, object]:
    """提供符合首个政策查询 Tool Contract 的结构化上游响应。"""
    return {
        "policies": [
            {
                "policyId": "policy_001",
                "title": "人工智能企业扶持政策",
                "level": "MUNICIPAL",
                "regionCode": "CQ",
                "effectiveFrom": "2026-01-01",
                "effectiveTo": "2026-12-31",
                "sourceUrl": "https://policy.example.test/policies/001",
                "matchReasons": ["行业匹配", "地区匹配"],
            }
        ],
        "total": 1,
        "truncated": False,
    }


@contextmanager
def _local_policy_server():
    """
    启动仅绑定 127.0.0.1 随机端口的受控假上游。

    该服务只用于验证真实 HTTP 编解码、固定路径和请求头，不接收或使用任何生产凭据。
    """
    captured: list[dict[str, object]] = []
    response_body = json.dumps(_valid_response(), ensure_ascii=False).encode("utf-8")

    class Handler(BaseHTTPRequestHandler):
        """记录单次 POST 并返回固定 JSON，关闭默认访问日志。"""

        def do_POST(self):
            content_length = int(self.headers.get("Content-Length", "0"))
            request_body = self.rfile.read(content_length)
            captured.append(
                {
                    "path": self.path,
                    "headers": dict(self.headers.items()),
                    "body": json.loads(request_body.decode("utf-8")),
                }
            )
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response_body)))
            self.end_headers()
            self.wfile.write(response_body)

        def log_message(self, format, *args):
            """禁止测试 HTTP 服务把 Authorization 等请求上下文写入控制台。"""

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1], captured
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_policy_lookup_calls_only_fixed_local_endpoint_and_normalizes_output():
    """真实本地 HTTP 验证固定路径、租户头、Bearer 令牌和窄请求正文。"""
    with _local_policy_server() as (port, captured):

        async def execute():
            async with httpx.AsyncClient() as client:
                adapter = PolicyLookupAdapter(
                    client,
                    f"http://127.0.0.1:{port}/policy-service",
                    SecretStr(TEST_TOKEN),
                    allow_insecure_http=True,
                )
                return await adapter.execute(_request())

        result = asyncio.run(execute())

    assert result["total"] == 1
    assert result["policies"][0]["policyId"] == "policy_001"
    assert len(captured) == 1
    assert captured[0]["path"] == "/policy-service/v1/policies/lookup"
    assert captured[0]["headers"]["Authorization"] == f"Bearer {TEST_TOKEN}"
    assert captured[0]["headers"]["X-AgentFlow-Tenant-Id"] == "default"
    assert captured[0]["body"] == {
        "regionCode": "CQ",
        "industryCodes": ["I65"],
        "keywords": ["人工智能"],
        "effectiveOn": "2026-07-27",
        "limit": 10,
    }


@pytest.mark.parametrize("status_code", [408, 429, 500, 503, 504])
def test_policy_lookup_maps_transient_statuses_to_retryable(status_code):
    """限流、超时和典型 5xx 必须交给 Tool Gateway 的有限重试预算。"""

    async def execute():
        transport = httpx.MockTransport(
            lambda request: httpx.Response(status_code, request=request)
        )
        async with httpx.AsyncClient(transport=transport) as client:
            adapter = _mock_adapter(client)
            await adapter.execute(_request())

    with pytest.raises(ToolAdapterTemporaryError):
        asyncio.run(execute())


@pytest.mark.parametrize("status_code", [301, 400, 401, 403, 404, 422])
def test_policy_lookup_rejects_redirects_and_permanent_statuses(status_code):
    """重定向和业务拒绝不能换目标重试，且不得读取或返回上游错误正文。"""

    async def execute():
        transport = httpx.MockTransport(
            lambda request: httpx.Response(
                status_code,
                headers={"Location": "https://unexpected.example.test"},
                content=b"sensitive-upstream-error",
                request=request,
            )
        )
        async with httpx.AsyncClient(transport=transport) as client:
            adapter = _mock_adapter(client)
            await adapter.execute(_request())

    with pytest.raises(ToolAdapterPermanentError) as raised:
        asyncio.run(execute())
    assert "sensitive-upstream-error" not in str(raised.value)


def test_policy_lookup_enforces_actual_response_byte_limit():
    """即使 Content-Length 不可信，流式累计读取也必须在硬上限处失败。"""

    async def execute():
        transport = httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                headers={"Content-Type": "application/json"},
                content=b"{" + b"x" * 256 + b"}",
                request=request,
            )
        )
        async with httpx.AsyncClient(transport=transport) as client:
            adapter = _mock_adapter(client, max_response_bytes=64)
            await adapter.execute(_request())

    with pytest.raises(ToolAdapterPermanentError, match="大小限制"):
        asyncio.run(execute())


@pytest.mark.parametrize(
    "response_body",
    [
        b"[]",
        b'{"policies":[],"total":0,"truncated":false,"unexpected":true}',
        b'{"policies":[],"total":0,"total":1,"truncated":false}',
        b'{"policies":[{"policyId":"p1"}],"total":1,"truncated":false}',
    ],
)
def test_policy_lookup_rejects_malformed_or_contract_invalid_json(response_body):
    """数组、额外字段、重复键和缺失政策字段都不能作为可信 Tool 输出。"""

    async def execute():
        transport = httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                headers={"Content-Type": "application/json"},
                content=response_body,
                request=request,
            )
        )
        async with httpx.AsyncClient(transport=transport) as client:
            adapter = _mock_adapter(client)
            await adapter.execute(_request())

    with pytest.raises(ToolAdapterPermanentError, match="结构契约"):
        asyncio.run(execute())


def test_policy_lookup_rejects_unexpected_input_before_http_call():
    """适配器再次校验输入，Tool Contract 被误配置时也不会发出宽泛外部请求。"""
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=_valid_response(), request=request)

    async def execute():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler)
        ) as client:
            adapter = _mock_adapter(client)
            await adapter.execute(
                _request(
                    {
                        "regionCode": "CQ",
                        "industryCodes": [],
                        "keywords": [],
                        "targetUrl": "https://attacker.example.test",
                    }
                )
            )

    with pytest.raises(ToolAdapterPermanentError, match="输入"):
        asyncio.run(execute())
    assert calls == 0


def test_policy_lookup_maps_network_failure_to_retryable_without_token_leak():
    """连接失败可有限重试，异常文本和对象表示都不能暴露服务令牌。"""

    def handler(request):
        raise httpx.ConnectError("connection unavailable", request=request)

    async def execute():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler)
        ) as client:
            adapter = _mock_adapter(client)
            assert TEST_TOKEN not in repr(adapter)
            await adapter.execute(_request())

    with pytest.raises(ToolAdapterTemporaryError) as raised:
        asyncio.run(execute())
    assert TEST_TOKEN not in str(raised.value)


def test_policy_lookup_endpoint_requires_https_by_default():
    """HTTP 只能由部署者显式开启，默认配置不允许明文传输服务令牌。"""
    with pytest.raises(ValueError, match="HTTPS"):
        build_policy_lookup_endpoint("http://policy.example.test")

    endpoint = build_policy_lookup_endpoint(
        "https://policy.example.test/root/",
    )
    assert endpoint == "https://policy.example.test/root/v1/policies/lookup"


def test_registry_registers_only_explicitly_enabled_policy_adapter():
    """关闭开关时保持失败关闭，开启后只出现 API 可创建的精确编码。"""

    async def inspect():
        async with httpx.AsyncClient() as client:
            disabled_registry = create_tool_adapter_registry(client, Settings())
            enabled_registry = create_tool_adapter_registry(
                client,
                Settings(
                    policy_lookup_enabled=True,
                    policy_lookup_base_url="https://policy.example.test",
                    policy_lookup_api_token=TEST_TOKEN,
                ),
            )
            return disabled_registry, enabled_registry

    disabled, enabled = asyncio.run(inspect())
    assert disabled.resolve(POLICY_LOOKUP_TOOL_CODE) is None
    assert enabled.resolve(POLICY_LOOKUP_TOOL_CODE) is not None
    assert POLICY_LOOKUP_TOOL_CODE.replace("_", "").isalnum()
    assert enabled.resolve("http.request") is None


def _mock_adapter(
    client: httpx.AsyncClient,
    max_response_bytes: int = 262_144,
) -> PolicyLookupAdapter:
    """为 MockTransport 测试构造 HTTPS 适配器，避免放宽生产传输策略。"""
    return PolicyLookupAdapter(
        client,
        "https://policy.example.test",
        SecretStr(TEST_TOKEN),
        max_response_bytes=max_response_bytes,
    )
