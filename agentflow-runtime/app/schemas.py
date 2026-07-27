from typing import Literal, Mapping

from pydantic import BaseModel, ConfigDict, Field


class RuntimeRunResponse(BaseModel):
    """Runtime 内部 Run 接口的稳定响应契约。"""

    model_config = ConfigDict(populate_by_name=True)

    run_id: str = Field(alias="runId")
    status: str
    message: str


class RuntimeRunRequest(BaseModel):
    """内部启动请求必须同时携带租户和 Run 标识，不能依赖用户 JWT。"""

    model_config = ConfigDict(populate_by_name=True)

    tenant_id: str = Field(alias="tenantId", min_length=1, max_length=64)
    run_id: str = Field(
        alias="runId",
        min_length=5,
        max_length=128,
        pattern=r"^run_[A-Za-z0-9_-]+$",
    )


class RuntimeRunControlRequest(RuntimeRunRequest):
    """
    控制请求额外携带已认证操作人。

    Runtime 不解析普通用户 JWT，但会重新确认该用户仍是当前租户的 ACTIVE 账户，并将其写入审计。
    """

    requested_by: str = Field(
        alias="requestedBy",
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9_.@-]+$",
    )


class RunDispatchMessage(BaseModel):
    """
    Redis Stream 中允许出现的最小消息。

    该模型刻意不定义任务文本、Prompt 或输入字段，从类型层面避免消费者依赖敏感业务载荷。
    """

    event_type: Literal["RUN_QUEUED"] = Field(alias="eventType")
    tenant_id: str = Field(alias="tenantId", min_length=1, max_length=64)
    run_id: str = Field(
        alias="runId",
        min_length=5,
        max_length=128,
        pattern=r"^run_[A-Za-z0-9_-]+$",
    )
    attempt: int = Field(ge=1)

    @classmethod
    def from_redis(cls, fields: Mapping[str, str]) -> "RunDispatchMessage":
        """将 Redis 字段映射交给 Pydantic 做类型、长度和事件类型校验。"""
        return cls.model_validate(dict(fields))
