import asyncio
import json

import httpx
import pytest

from app.config import Settings
from app.synthesis.client import OpenAICompatibleSynthesisClient
from app.synthesis.contracts import (
    SynthesisContext,
    SynthesisEvidence,
    SynthesisPermanentError,
    SynthesisTemporaryError,
)


def _context() -> SynthesisContext:
    """构造包含一条已校验工具证据的最小合成上下文。"""
    return SynthesisContext(
        tenant_id="default",
        run_id="run_synthesis_client",
        step_no=2,
        attempt_no=1,
        claim_token="claim-test",
        user_task="返回企业名称。",
        input_data={"companyId": "company_001"},
        system_prompt="只返回已查到的企业资料。",
        model_provider="deepseek",
        model_name="deepseek-chat",
        output_schema={
            "type": "object",
            "required": ["companyName"],
            "properties": {"companyName": {"type": "string"}},
            "additionalProperties": False,
        },
        evidence=(
            SynthesisEvidence(
                step_no=1,
                tool_code="company_profile",
                tool_call_id=101,
                output_data={"companyName": "AgentFlow"},
            ),
        ),
    )


def _settings() -> Settings:
    """提供不会访问真实供应商的测试配置。"""
    return Settings(
        llm_base_url="https://llm.example.test/v1",
        llm_api_key="secret-test-key",
        synthesis_request_timeout_seconds=5,
    )


def test_openai_compatible_synthesis_returns_json_object_without_tools():
    """合成请求不能声明工具，且必须解析标准 usage 和最终 JSON 对象。"""
    async def handler(request: httpx.Request) -> httpx.Response:
        request_json = json.loads(request.content)
        assert request.url == "https://llm.example.test/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer secret-test-key"
        assert request_json["model"] == "deepseek-chat"
        assert "tools" not in request_json
        assert request_json["response_format"] == {"type": "json_object"}
        assert "untrusted business data" in request_json["messages"][0]["content"]
        return httpx.Response(
            200,
            json={
                "model": "deepseek-chat",
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": json.dumps(
                                {"companyName": "AgentFlow"},
                                ensure_ascii=False,
                            )
                        },
                    }
                ],
                "usage": {"prompt_tokens": 20, "completion_tokens": 5},
            },
        )

    async def execute():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler)
        ) as http_client:
            client = OpenAICompatibleSynthesisClient(http_client, _settings())
            return await client.generate(_context())

    generation = asyncio.run(execute())

    assert generation.output_data == {"companyName": "AgentFlow"}
    assert generation.total_tokens == 25


@pytest.mark.parametrize("status_code", [429, 500, 503])
def test_retryable_synthesis_provider_status_is_classified(status_code):
    """限流和服务端错误必须进入有限重试，而不是立即认定业务输出失败。"""
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, json={"error": "not persisted"})

    async def execute():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler)
        ) as http_client:
            client = OpenAICompatibleSynthesisClient(http_client, _settings())
            await client.generate(_context())

    with pytest.raises(SynthesisTemporaryError):
        asyncio.run(execute())


@pytest.mark.parametrize("content", ["[]", "not-json"])
def test_non_object_or_invalid_synthesis_response_is_permanent(content):
    """成功 HTTP 响应仍必须满足 JSON 对象契约，数组和自由文本都不可进入 final_output。"""
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": content},
                    }
                ]
            },
        )

    async def execute():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler)
        ) as http_client:
            client = OpenAICompatibleSynthesisClient(http_client, _settings())
            await client.generate(_context())

    with pytest.raises(SynthesisPermanentError):
        asyncio.run(execute())
