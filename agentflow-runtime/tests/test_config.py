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


def test_enabled_policy_lookup_requires_fixed_https_url_and_service_token():
    """启用生产适配器时，启动校验必须拒绝缺失地址、明文传输和短令牌。"""
    missing_url = Settings(
        policy_lookup_enabled=True,
        policy_lookup_api_token="policy-test-token-at-least-32-characters",
    )
    with pytest.raises(ValueError, match="POLICY_LOOKUP_BASE_URL"):
        missing_url.validate_runtime()

    insecure_url = Settings(
        policy_lookup_enabled=True,
        policy_lookup_base_url="http://policy.example.test",
        policy_lookup_api_token="policy-test-token-at-least-32-characters",
    )
    with pytest.raises(ValueError, match="HTTPS"):
        insecure_url.validate_runtime()

    short_token = Settings(
        policy_lookup_enabled=True,
        policy_lookup_base_url="https://policy.example.test",
        policy_lookup_api_token="too-short",
    )
    with pytest.raises(ValueError, match="POLICY_LOOKUP_API_TOKEN"):
        short_token.validate_runtime()


def test_policy_lookup_allows_explicit_local_http_for_controlled_validation():
    """本地假上游可显式允许 HTTP，但该开关默认关闭且不改变生产默认值。"""
    settings = Settings(
        policy_lookup_enabled=True,
        policy_lookup_base_url="http://127.0.0.1:18080",
        policy_lookup_api_token="policy-test-token-at-least-32-characters",
        policy_lookup_allow_insecure_http=True,
    )

    settings.validate_runtime()
