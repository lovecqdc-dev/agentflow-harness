from urllib.parse import urlparse

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """集中管理 Runtime 配置，所有敏感值都由环境变量注入。"""

    model_config = SettingsConfigDict(case_sensitive=False)

    db_host: str = "localhost"
    db_port: int = Field(default=5432, ge=1, le=65535)
    db_name: str = "agentflow"
    db_user: str = "agentflow"
    db_password: SecretStr = SecretStr("change_me")
    db_pool_min_size: int = Field(default=1, ge=1, le=20)
    db_pool_max_size: int = Field(default=5, ge=1, le=50)

    redis_host: str = "localhost"
    redis_port: int = Field(default=6379, ge=1, le=65535)
    redis_password: SecretStr = SecretStr("change_me")

    llm_provider: str = "openai_compatible"
    llm_base_url: str | None = None
    llm_api_key: SecretStr | None = None
    llm_model: str | None = None
    planner_request_timeout_seconds: float = Field(default=30.0, ge=1.0, le=300.0)
    planner_max_output_tokens: int = Field(default=4096, ge=256, le=32768)
    planner_max_context_chars: int = Field(default=100000, ge=10000, le=1000000)
    synthesis_request_timeout_seconds: float = Field(
        default=30.0,
        ge=1.0,
        le=300.0,
    )
    synthesis_max_output_tokens: int = Field(default=4096, ge=256, le=32768)
    synthesis_max_context_chars: int = Field(
        default=100000,
        ge=10000,
        le=1000000,
    )
    synthesis_retry_count: int = Field(default=2, ge=0, le=10)
    tool_gateway_max_timeout_seconds: int = Field(default=60, ge=1, le=300)
    policy_lookup_enabled: bool = False
    policy_lookup_base_url: str | None = None
    policy_lookup_api_token: SecretStr | None = None
    policy_lookup_connect_timeout_seconds: float = Field(
        default=5.0,
        gt=0,
        le=30,
    )
    policy_lookup_max_response_bytes: int = Field(
        default=262_144,
        ge=1,
        le=2_097_152,
    )
    policy_lookup_allow_insecure_http: bool = False

    runtime_internal_token: SecretStr = SecretStr("")
    runtime_consumer_enabled: bool = False
    runtime_consumer_group: str = Field(default="agentflow-runtime", min_length=1, max_length=128)
    runtime_consumer_name: str | None = Field(default=None, min_length=1, max_length=128)
    runtime_consumer_batch_size: int = Field(default=20, ge=1, le=100)
    runtime_consumer_concurrency: int = Field(default=4, ge=1, le=50)
    runtime_consumer_block_ms: int = Field(default=1000, ge=100, le=30000)
    runtime_consumer_claim_idle_ms: int = Field(default=120000, ge=1000)
    runtime_consumer_scan_interval_seconds: float = Field(default=2.0, ge=0.1, le=60)
    runtime_consumer_error_delay_seconds: float = Field(default=2.0, ge=0.1, le=60)
    runtime_consumer_retry_delay_seconds: float = Field(default=2.0, ge=0.1, le=60)
    runtime_consumer_max_operations_per_message: int = Field(
        default=1200,
        ge=1,
        le=2000,
    )
    run_dispatch_stream_prefix: str = Field(
        default="agentflow:tenant", min_length=1, max_length=128
    )

    def validate_runtime(self) -> None:
        """
        在启用消费者时执行生产运行前置校验。

        内部令牌至少 32 个字符，防止部署者遗漏配置后意外开放可改变 Run 状态的接口。
        数据库连接池上下界也在这里做关联校验，因为单字段范围无法表达两者关系。
        """
        if self.db_pool_min_size > self.db_pool_max_size:
            raise ValueError("DB_POOL_MIN_SIZE 不能大于 DB_POOL_MAX_SIZE。")
        if self.runtime_consumer_enabled and len(self.runtime_internal_token.get_secret_value()) < 32:
            raise ValueError("启用 Runtime 消费者时必须提供至少 32 个字符的 RUNTIME_INTERNAL_TOKEN。")
        if not self.run_dispatch_stream_prefix.strip():
            raise ValueError("RUN_DISPATCH_STREAM_PREFIX 不能为空。")
        if self.policy_lookup_enabled:
            self._validate_policy_lookup()
        if self.runtime_consumer_enabled:
            if self.llm_provider != "openai_compatible":
                raise ValueError("当前 Planner 只支持 LLM_PROVIDER=openai_compatible。")
            if self.llm_base_url is None:
                raise ValueError("启用 Runtime 消费者时必须配置 LLM_BASE_URL。")
            parsed_base_url = urlparse(self.llm_base_url)
            if parsed_base_url.scheme not in {"http", "https"} or not parsed_base_url.netloc:
                raise ValueError("LLM_BASE_URL 必须是有效的 HTTP 或 HTTPS 地址。")
            if self.llm_api_key is None or not self.llm_api_key.get_secret_value().strip():
                raise ValueError("启用 Runtime 消费者时必须配置 LLM_API_KEY。")
            minimum_claim_idle_ms = (
                max(
                    self.planner_request_timeout_seconds,
                    self.synthesis_request_timeout_seconds,
                    self.tool_gateway_max_timeout_seconds,
                )
                + 10
            ) * 1000
            if self.runtime_consumer_claim_idle_ms <= minimum_claim_idle_ms:
                raise ValueError(
                    "RUNTIME_CONSUMER_CLAIM_IDLE_MS 必须大于单次 Planner、SYNTHESIS、"
                    "Tool Gateway 最大超时和租约缓冲，避免续租异常时消息被过早重复领取。"
                )

    def _validate_policy_lookup(self) -> None:
        """验证首个生产适配器的固定地址、传输策略和独立服务令牌。"""
        if self.policy_lookup_base_url is None:
            raise ValueError("启用 policy_lookup 时必须配置 POLICY_LOOKUP_BASE_URL。")
        parsed_base_url = urlparse(self.policy_lookup_base_url.strip())
        if parsed_base_url.scheme not in {"http", "https"} or not parsed_base_url.hostname:
            raise ValueError("POLICY_LOOKUP_BASE_URL 必须是有效 HTTP 或 HTTPS 地址。")
        if (
            parsed_base_url.username
            or parsed_base_url.password
            or parsed_base_url.query
            or parsed_base_url.fragment
        ):
            raise ValueError(
                "POLICY_LOOKUP_BASE_URL 不能包含用户信息、查询参数或片段。"
            )
        if (
            parsed_base_url.scheme == "http"
            and not self.policy_lookup_allow_insecure_http
        ):
            raise ValueError("policy_lookup 默认要求 HTTPS。")
        if (
            self.policy_lookup_api_token is None
            or len(self.policy_lookup_api_token.get_secret_value().strip()) < 32
        ):
            raise ValueError(
                "启用 policy_lookup 时必须配置至少 32 个字符的 POLICY_LOOKUP_API_TOKEN。"
            )


settings = Settings()
