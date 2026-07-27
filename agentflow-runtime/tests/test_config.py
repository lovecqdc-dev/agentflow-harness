import pytest

from app.config import Settings


def test_enabled_consumer_requires_strong_internal_token():
    """生产消费者启用时必须同时保护内部 HTTP 接口，不能使用空令牌启动。"""
    settings = Settings(runtime_consumer_enabled=True, runtime_internal_token="")

    with pytest.raises(ValueError, match="RUNTIME_INTERNAL_TOKEN"):
        settings.validate_runtime()


def test_disabled_consumer_keeps_local_health_mode_dependency_free():
    """关闭消费者的本地模式不要求外部服务令牌，便于运行健康检查和纯单元测试。"""
    settings = Settings(runtime_consumer_enabled=False, runtime_internal_token="")

    settings.validate_runtime()


def test_enabled_consumer_requires_planner_provider_configuration():
    """消费者会继续执行 Planner，因此生产启动前必须同时校验模型地址和凭据。"""
    settings = Settings(
        runtime_consumer_enabled=True,
        runtime_internal_token="runtime-config-test-token-at-least-32-characters",
        llm_base_url=None,
        llm_api_key=None,
    )

    with pytest.raises(ValueError, match="LLM_BASE_URL"):
        settings.validate_runtime()


def test_claim_idle_must_exceed_planner_and_tool_timeout():
    """Pending 阈值必须覆盖模型、工具和租约缓冲，避免其他实例抢走仍在处理的消息。"""
    settings = Settings(
        runtime_consumer_enabled=True,
        runtime_internal_token="runtime-config-test-token-at-least-32-characters",
        llm_base_url="https://llm.example.test/v1",
        llm_api_key="test-api-key",
        planner_request_timeout_seconds=60,
        runtime_consumer_claim_idle_ms=60000,
    )

    with pytest.raises(ValueError, match="CLAIM_IDLE_MS"):
        settings.validate_runtime()
