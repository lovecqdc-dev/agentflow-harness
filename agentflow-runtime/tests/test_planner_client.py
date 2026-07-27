import asyncio
import json

import httpx
import pytest

from app.config import Settings
from app.planner.client import OpenAICompatiblePlannerClient
from app.planner.contracts import (
    PlannerPermanentError,
    PlannerTemporaryError,
    PlanningContext,
)


def _context() -> PlanningContext:
    """构造无工具的最小上下文，模型只能返回最终汇总步骤。"""
    return PlanningContext(
        tenant_id="default",
        run_id="run_client_test",
        run_status="PLANNING",
        agent_id=1,
        agent_version="1.0.0",
        user_task="汇总输入。",
        input_data={"value": 1},
        system_prompt="返回可靠结论。",
        model_provider="deepseek",
        model_name="deepseek-chat",
        max_steps=1,
        tools=(),
    )


def _settings() -> Settings:
    return Settings(
        llm_base_url="https://llm.example.test/v1",
        llm_api_key="secret-test-key",
        planner_request_timeout_seconds=5,
    )


def test_openai_compatible_response_is_parsed_without_exposing_raw_content():
    """客户端应读取标准 usage 和 JSON 内容，并保留 Agent 配置指定的模型。"""
    async def handler(request: httpx.Request) -> httpx.Response:
        request_json = json.loads(request.content)
        assert request.url == "https://llm.example.test/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer secret-test-key"
        assert request_json["model"] == "deepseek-chat"
        return httpx.Response(
            200,
            json={
                "model": "deepseek-chat",
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": json.dumps(
                                {
                                    "steps": [
                                        {
                                            "stepType": "SYNTHESIS",
                                            "stepName": "汇总",
                                            "toolCode": None,
                                            "input": {},
                                            "inputSource": "Run input",
                                            "expectedOutput": "最终答复",
                                            "required": True,
                                            "dependsOn": [],
                                        }
                                    ]
                                },
                                ensure_ascii=False,
                            )
                        },
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            },
        )

    async def execute():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler)
        ) as http_client:
            client = OpenAICompatiblePlannerClient(http_client, _settings())
            return await client.generate(_context())

    generation = asyncio.run(execute())

    assert generation.total_tokens == 15
    assert generation.plan.steps[0].step_type.value == "SYNTHESIS"


@pytest.mark.parametrize("status_code", [429, 500, 503])
def test_retryable_provider_statuses_remain_temporary(status_code):
    """限流和供应商服务端错误必须保留 Redis Pending，而不是直接终结 Run。"""
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, json={"error": "not persisted"})

    async def execute():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler)
        ) as http_client:
            client = OpenAICompatiblePlannerClient(http_client, _settings())
            await client.generate(_context())

    with pytest.raises(PlannerTemporaryError):
        asyncio.run(execute())


def test_invalid_model_content_is_a_permanent_contract_failure():
    """成功 HTTP 响应中的非 JSON 计划属于模型契约错误，不能作为步骤持久化。"""
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": "not-json"},
                    }
                ]
            },
        )

    async def execute():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler)
        ) as http_client:
            client = OpenAICompatiblePlannerClient(http_client, _settings())
            await client.generate(_context())

    with pytest.raises(PlannerPermanentError) as error:
        asyncio.run(execute())

    assert error.value.reason_code == "PLANNER_RESPONSE_INVALID"
