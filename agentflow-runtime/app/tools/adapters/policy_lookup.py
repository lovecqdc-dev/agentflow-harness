import json
from datetime import date
from typing import Annotated, Any
from urllib.parse import urlparse, urlunparse

import httpx
from pydantic import (
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StrictBool,
    StrictInt,
    StringConstraints,
    ValidationError,
    model_validator,
)

from app.tools.models import ToolAdapterRequest
from app.tools.registry import ToolAdapterPermanentError, ToolAdapterTemporaryError

POLICY_LOOKUP_TOOL_CODE = "policy_lookup"
POLICY_LOOKUP_PATH = "/v1/policies/lookup"
TEMPORARY_HTTP_STATUSES = {408, 425, 429, 500, 502, 503, 504}

RegionCode = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=2,
        max_length=32,
        pattern=r"^[A-Za-z0-9_-]+$",
    ),
]
IndustryCode = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=32,
        pattern=r"^[A-Za-z0-9_.-]+$",
    ),
]
Keyword = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=64,
        pattern=r"^[^\x00-\x1f\x7f]+$",
    ),
]
ShortText = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=512,
        pattern=r"^[^\x00-\x1f\x7f]+$",
    ),
]


class PolicyLookupInput(BaseModel):
    """定义 policy_lookup 唯一允许发送给政策服务的窄输入。"""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    region_code: RegionCode = Field(alias="regionCode")
    industry_codes: list[IndustryCode] = Field(
        default_factory=list,
        alias="industryCodes",
        max_length=20,
    )
    keywords: list[Keyword] = Field(default_factory=list, max_length=20)
    effective_on: date | None = Field(default=None, alias="effectiveOn")
    limit: StrictInt = Field(default=20, ge=1, le=50)

    @model_validator(mode="after")
    def validate_lookup_filters(self) -> "PolicyLookupInput":
        """拒绝重复筛选值和完全无检索条件的宽泛请求。"""
        if len(set(self.industry_codes)) != len(self.industry_codes):
            raise ValueError("industryCodes 不能包含重复值。")
        normalized_keywords = [keyword.casefold() for keyword in self.keywords]
        if len(set(normalized_keywords)) != len(normalized_keywords):
            raise ValueError("keywords 不能包含重复值。")
        if not self.industry_codes and not self.keywords:
            raise ValueError("industryCodes 和 keywords 至少需要提供一项。")
        return self


class PolicyLookupItem(BaseModel):
    """定义政策服务单条结果允许进入 Tool Gateway 的字段。"""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    policy_id: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=128),
    ] = Field(alias="policyId")
    title: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=500),
    ]
    level: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True,
            pattern=r"^(NATIONAL|PROVINCIAL|MUNICIPAL|DISTRICT|OTHER)$",
        ),
    ]
    region_code: RegionCode = Field(alias="regionCode")
    effective_from: date = Field(alias="effectiveFrom")
    effective_to: date | None = Field(default=None, alias="effectiveTo")
    source_url: AnyHttpUrl = Field(alias="sourceUrl", max_length=2048)
    match_reasons: list[ShortText] = Field(
        default_factory=list,
        alias="matchReasons",
        max_length=20,
    )

    @model_validator(mode="after")
    def validate_effective_range(self) -> "PolicyLookupItem":
        """政策失效日期不能早于生效日期，避免把损坏的外部数据作为证据。"""
        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValueError("effectiveTo 不能早于 effectiveFrom。")
        return self


class PolicyLookupOutput(BaseModel):
    """定义政策服务响应的完整结构和结果数量关系。"""

    model_config = ConfigDict(extra="forbid")

    policies: list[PolicyLookupItem] = Field(max_length=50)
    total: StrictInt = Field(ge=0)
    truncated: StrictBool

    @model_validator(mode="after")
    def validate_total(self) -> "PolicyLookupOutput":
        """总数不能小于当前响应中的结果数。"""
        if self.total < len(self.policies):
            raise ValueError("total 不能小于 policies 数量。")
        return self


class PolicyLookupAdapter:
    """
    通过固定政策服务端点实现只读 policy_lookup。

    上游地址只能来自进程配置，不能由 Planner 或工具参数覆盖。适配器不跟随重定向，不返回上游
    错误正文，并在完整读取前限制 Content-Length 和实际响应字节数。
    """

    def __init__(
        self,
        http_client: httpx.AsyncClient,
        base_url: str,
        api_token: SecretStr,
        max_response_bytes: int = 262_144,
        connect_timeout_seconds: float = 5.0,
        allow_insecure_http: bool = False,
    ):
        """校验固定端点和资源上限，并只在内存中保存 SecretStr 服务令牌。"""
        if max_response_bytes < 1 or max_response_bytes > 2_097_152:
            raise ValueError("policy_lookup 响应字节上限必须位于 1 到 2097152 之间。")
        if connect_timeout_seconds <= 0 or connect_timeout_seconds > 30:
            raise ValueError("policy_lookup 连接超时必须位于 0 到 30 秒之间。")
        if not api_token.get_secret_value().strip():
            raise ValueError("policy_lookup 服务令牌不能为空。")

        self._http_client = http_client
        self._endpoint = build_policy_lookup_endpoint(
            base_url,
            allow_insecure_http=allow_insecure_http,
        )
        self._api_token = api_token
        self._max_response_bytes = max_response_bytes
        self._connect_timeout_seconds = connect_timeout_seconds

    async def execute(self, request: ToolAdapterRequest) -> dict[str, object]:
        """
        校验治理后的输入，调用固定只读端点，并返回经过严格模型归一化的 JSON 对象。
        """
        if request.tool_code != POLICY_LOOKUP_TOOL_CODE:
            raise ToolAdapterPermanentError("policy_lookup 收到不匹配的 tool_code。")
        try:
            payload = PolicyLookupInput.model_validate(request.input_data)
        except ValidationError as exception:
            raise ToolAdapterPermanentError("policy_lookup 输入不符合适配器契约。") from exception

        timeout_seconds = max(1.0, min(float(request.timeout_seconds), 300.0))
        timeout = httpx.Timeout(
            timeout_seconds,
            connect=min(timeout_seconds, self._connect_timeout_seconds),
        )
        headers = {
            "Accept": "application/json",
            "Authorization": (
                f"Bearer {self._api_token.get_secret_value().strip()}"
            ),
            "Content-Type": "application/json",
            "X-AgentFlow-Tenant-Id": request.tenant_id,
        }

        try:
            async with self._http_client.stream(
                "POST",
                self._endpoint,
                headers=headers,
                json=payload.model_dump(
                    mode="json",
                    by_alias=True,
                    exclude_none=True,
                ),
                timeout=timeout,
                follow_redirects=False,
            ) as response:
                self._validate_status(response.status_code)
                self._validate_content_type(response.headers.get("content-type"))
                raw_response = await self._read_bounded_response(response)
        except ToolAdapterPermanentError:
            raise
        except (
            httpx.TimeoutException,
            httpx.NetworkError,
            httpx.RemoteProtocolError,
        ) as exception:
            raise ToolAdapterTemporaryError(
                "policy_lookup 上游暂时不可用。"
            ) from exception

        try:
            parsed = _load_unique_json_object(raw_response)
            output = PolicyLookupOutput.model_validate(parsed)
        except (UnicodeDecodeError, json.JSONDecodeError, ValidationError, ValueError) as exception:
            raise ToolAdapterPermanentError(
                "policy_lookup 上游响应不符合结构契约。"
            ) from exception
        return output.model_dump(mode="json", by_alias=True)

    @staticmethod
    def _validate_status(status_code: int) -> None:
        """将限流和基础设施错误标记为可重试，其余非 2xx 响应永久失败。"""
        if 200 <= status_code < 300:
            return
        if status_code in TEMPORARY_HTTP_STATUSES:
            raise ToolAdapterTemporaryError("policy_lookup 上游暂时不可用。")
        raise ToolAdapterPermanentError("policy_lookup 上游拒绝请求。")

    @staticmethod
    def _validate_content_type(content_type: str | None) -> None:
        """成功响应必须声明 JSON 媒体类型，拒绝 HTML 错误页或任意二进制内容。"""
        media_type = (content_type or "").split(";", 1)[0].strip().lower()
        if media_type != "application/json" and not media_type.endswith("+json"):
            raise ToolAdapterPermanentError("policy_lookup 上游未返回 JSON。")

    async def _read_bounded_response(self, response: httpx.Response) -> bytes:
        """在累计读取过程中执行硬字节上限，不能只信任 Content-Length。"""
        content_length = response.headers.get("content-length")
        if content_length is not None:
            try:
                declared_length = int(content_length)
            except ValueError as exception:
                raise ToolAdapterPermanentError(
                    "policy_lookup 上游 Content-Length 非法。"
                ) from exception
            if declared_length < 0 or declared_length > self._max_response_bytes:
                raise ToolAdapterPermanentError("policy_lookup 上游响应超过大小限制。")

        chunks = bytearray()
        async for chunk in response.aiter_bytes():
            if len(chunks) + len(chunk) > self._max_response_bytes:
                raise ToolAdapterPermanentError("policy_lookup 上游响应超过大小限制。")
            chunks.extend(chunk)
        return bytes(chunks)


def build_policy_lookup_endpoint(
    base_url: str,
    allow_insecure_http: bool = False,
) -> str:
    """
    从受信任进程配置构造唯一端点。

    禁止 URL 用户信息、查询参数和片段，防止令牌被错误发送到不透明地址；HTTP 需要显式开启，
    默认只允许 HTTPS。
    """
    parsed = urlparse(base_url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("POLICY_LOOKUP_BASE_URL 必须是有效 HTTP 或 HTTPS 地址。")
    if parsed.scheme == "http" and not allow_insecure_http:
        raise ValueError("POLICY_LOOKUP_BASE_URL 默认必须使用 HTTPS。")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("POLICY_LOOKUP_BASE_URL 不能包含用户信息、查询参数或片段。")

    base_path = parsed.path.rstrip("/")
    endpoint_path = f"{base_path}{POLICY_LOOKUP_PATH}"
    return urlunparse(
        (
            parsed.scheme,
            parsed.netloc,
            endpoint_path,
            "",
            "",
            "",
        )
    )


def _load_unique_json_object(payload: bytes) -> dict[str, Any]:
    """解析 UTF-8 JSON 对象，并拒绝重复键造成的字段覆盖歧义。"""

    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("JSON 对象包含重复键。")
            result[key] = value
        return result

    parsed = json.loads(payload.decode("utf-8"), object_pairs_hook=unique_object)
    if not isinstance(parsed, dict):
        raise ValueError("policy_lookup 上游响应必须是 JSON 对象。")
    return parsed
