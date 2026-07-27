from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class ToolExecutionStatus(StrEnum):
    """定义 Tool Gateway 返回给 Executor 的受控结果。"""

    SUCCEEDED = "SUCCEEDED"
    FAILED_RETRYABLE = "FAILED_RETRYABLE"
    FAILED_TERMINAL = "FAILED_TERMINAL"
    WAITING_REVIEW = "WAITING_REVIEW"
    IN_PROGRESS = "IN_PROGRESS"


@dataclass(frozen=True)
class ToolInvocation:
    """
    定义 Executor 交给 Tool Gateway 的调用意图。

    这些字段只能用于定位持久化步骤。Gateway 会重新读取数据库中的 Agent、Tool Contract 和参数，
    不能把调用意图本身视为授权凭据。
    """

    tenant_id: str
    run_id: str
    step_no: int
    tool_code: str
    input_data: dict[str, Any]
    idempotency_key: str


@dataclass(frozen=True)
class ToolContract:
    """保存一次受控执行所需的不可变 Tool Contract 快照。"""

    tool_id: int
    tool_code: str
    tool_version: str
    tool_type: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    risk_level: str
    timeout_seconds: int
    retry_count: int
    need_human_review: bool
    idempotent: bool
    side_effect: bool


@dataclass(frozen=True)
class PreparedToolCall:
    """
    表示已完成治理校验并在数据库中领取的工具调用。

    claim_token 用于阻止租约过期后的旧执行者覆盖新执行者结果，adapter 只能获得最小执行字段。
    """

    call_id: int
    claim_token: str
    attempt_no: int
    invocation: ToolInvocation
    contract: ToolContract


@dataclass(frozen=True)
class ToolExecutionResult:
    """定义 Tool Gateway 的稳定结果，不暴露适配器内部对象或异常。"""

    status: ToolExecutionStatus
    output_data: dict[str, Any] | None
    failure_type: str | None = None
    failure_reason: str | None = None
    run_status: str | None = None


@dataclass(frozen=True)
class ToolPreparation:
    """返回准备阶段产生的可执行调用或已持久化结果。"""

    prepared_call: PreparedToolCall | None = None
    result: ToolExecutionResult | None = None

    def __post_init__(self) -> None:
        """保证准备结果在“执行”和“直接返回”之间恰好选择一种。"""
        if (self.prepared_call is None) == (self.result is None):
            raise ValueError("ToolPreparation 必须且只能包含 prepared_call 或 result。")


@dataclass(frozen=True)
class ToolAdapterRequest:
    """传给具体适配器的最小请求，不包含数据库连接、用户密码或模型上下文。"""

    tenant_id: str
    run_id: str
    step_no: int
    tool_code: str
    tool_version: str
    input_data: dict[str, Any]
    idempotency_key: str
    timeout_seconds: int
