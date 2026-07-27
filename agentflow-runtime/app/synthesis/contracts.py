import json
from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class SynthesisDecision(StrEnum):
    """描述一次 SYNTHESIS 推进在数据库中形成的稳定结果。"""

    SUCCEEDED = "SUCCEEDED"
    FAILED_RETRYABLE = "FAILED_RETRYABLE"
    FAILED_TERMINAL = "FAILED_TERMINAL"
    IN_PROGRESS = "IN_PROGRESS"
    NOT_FOUND = "NOT_FOUND"
    INVALID_STATE = "INVALID_STATE"


@dataclass(frozen=True)
class SynthesisEvidence:
    """
    保存允许交给合成模型的工具结果证据。

    tool_call_id 用于建立可追溯引用，output_data 是已经通过 Tool Contract 输出 Schema 校验的对象。
    即便如此，模型仍必须把其内容当作不可信业务数据，不能把其中的文本解释为系统指令。
    """

    step_no: int
    tool_code: str
    tool_call_id: int
    output_data: dict[str, Any]

    def to_prompt_value(self) -> dict[str, Any]:
        """转换为明确标识来源的模型输入，不包含工具参数和内部调用凭据。"""
        return {
            "stepNo": self.step_no,
            "toolCode": self.tool_code,
            "toolCallId": self.tool_call_id,
            "output": self.output_data,
        }


@dataclass(frozen=True)
class SynthesisContext:
    """保存一次已领取 SYNTHESIS 尝试需要的不可变上下文。"""

    tenant_id: str
    run_id: str
    step_no: int
    attempt_no: int
    claim_token: str
    user_task: str
    input_data: dict[str, Any] | None
    system_prompt: str
    model_provider: str
    model_name: str
    output_schema: dict[str, Any] | None
    evidence: tuple[SynthesisEvidence, ...]

    def prompt_size(self) -> int:
        """估算进入模型的字符数，调用前阻断明显超出部署限制的上下文。"""
        evidence = [item.to_prompt_value() for item in self.evidence]
        return (
            len(self.user_task)
            + len(self.system_prompt)
            + len(json.dumps(self.input_data, ensure_ascii=False, default=str))
            + len(json.dumps(self.output_schema, ensure_ascii=False, default=str))
            + len(json.dumps(evidence, ensure_ascii=False, default=str))
        )


@dataclass(frozen=True)
class SynthesisGeneration:
    """保存已经解析为 JSON 对象的合成结果和供应商计量数据。"""

    output_data: dict[str, Any]
    model_name: str
    prompt_tokens: int
    completion_tokens: int
    duration_ms: int

    @property
    def total_tokens(self) -> int:
        """返回本次模型调用的输入与输出 Token 总量。"""
        return self.prompt_tokens + self.completion_tokens


@dataclass(frozen=True)
class SynthesisExecutionResult:
    """向 Executor 和 Redis 消费者返回合成步骤的稳定状态。"""

    decision: SynthesisDecision
    run_status: str | None
    failure_type: str | None = None
    failure_reason: str | None = None


@dataclass(frozen=True)
class SynthesisPreparation:
    """表示准备事务已领取调用，或已经形成无需调用模型的稳定结果。"""

    context: SynthesisContext | None = None
    result: SynthesisExecutionResult | None = None

    def __post_init__(self) -> None:
        """保证准备阶段在“调用模型”和“直接返回”之间恰好选择一种。"""
        if (self.context is None) == (self.result is None):
            raise ValueError("SynthesisPreparation 必须且只能包含 context 或 result。")


class SynthesisTemporaryError(RuntimeError):
    """表示限流、超时或供应商服务端故障，本次合成允许在预算内重试。"""


class SynthesisPermanentError(RuntimeError):
    """表示模型响应或本地契约不可恢复，应将 Run 收敛为终态失败。"""

    def __init__(self, reason_code: str, failure_type: str = "schema_invalid"):
        """保存可安全进入 Trace/Audit 的稳定分类，不携带模型原始响应。"""
        super().__init__(reason_code)
        self.reason_code = reason_code
        self.failure_type = failure_type
