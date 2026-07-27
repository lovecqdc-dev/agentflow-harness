import json
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class PlanStepType(StrEnum):
    """区分需要经过 Tool Gateway 的工具步骤和仅负责汇总结果的步骤。"""

    TOOL = "TOOL"
    SYNTHESIS = "SYNTHESIS"


class ProposedPlanStep(BaseModel):
    """
    定义模型可以返回的单个计划步骤。

    extra=forbid 用于拒绝未进入稳定契约的字段，防止模型自由扩展的内容被执行链路误解。
    """

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    step_type: PlanStepType = Field(alias="stepType")
    step_name: str = Field(alias="stepName", min_length=1, max_length=255)
    tool_code: str | None = Field(default=None, alias="toolCode", max_length=128)
    input: dict[str, Any] = Field(default_factory=dict)
    input_source: str = Field(alias="inputSource", min_length=1, max_length=4000)
    expected_output: str = Field(alias="expectedOutput", min_length=1, max_length=4000)
    required: bool = True
    depends_on: list[int] = Field(default_factory=list, alias="dependsOn", max_length=100)

    @model_validator(mode="after")
    def validate_step_type(self) -> "ProposedPlanStep":
        """确保工具步骤和汇总步骤的字段组合没有歧义。"""
        if self.step_type == PlanStepType.TOOL and not self.tool_code:
            raise ValueError("TOOL 步骤必须提供 toolCode。")
        if self.step_type == PlanStepType.SYNTHESIS:
            if self.tool_code is not None:
                raise ValueError("SYNTHESIS 步骤不能提供 toolCode。")
            if self.input:
                raise ValueError("SYNTHESIS 步骤不能包含工具入参。")
        return self


class ProposedPlan(BaseModel):
    """定义 Planner 的顶层稳定 JSON 契约。"""

    model_config = ConfigDict(extra="forbid")

    steps: list[ProposedPlanStep] = Field(min_length=1, max_length=100)


@dataclass(frozen=True)
class PlannerTool:
    """保存 Planner 可见的最小 Tool Contract，不包含执行端点或任何凭据。"""

    tool_code: str
    tool_name: str
    description: str | None
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    risk_level: str
    need_human_review: bool

    def to_prompt_value(self) -> dict[str, Any]:
        """生成可序列化的白名单描述，模型只能从这些 toolCode 中选择。"""
        return {
            "toolCode": self.tool_code,
            "toolName": self.tool_name,
            "description": self.description,
            "inputSchema": self.input_schema,
            "outputSchema": self.output_schema,
            "riskLevel": self.risk_level,
            "needHumanReview": self.need_human_review,
        }


@dataclass(frozen=True)
class PlanningContext:
    """汇总一次规划需要的租户内 Run、Agent 快照和可用工具。"""

    tenant_id: str
    run_id: str
    run_status: str
    agent_id: int
    agent_version: str
    user_task: str
    input_data: dict[str, Any] | None
    system_prompt: str
    model_provider: str
    model_name: str
    max_steps: int
    tools: tuple[PlannerTool, ...]

    def prompt_size(self) -> int:
        """估算进入模型的业务上下文字符数，用于在调用前阻断明显超限的请求。"""
        serializable_tools = [tool.to_prompt_value() for tool in self.tools]
        return (
            len(self.user_task)
            + len(self.system_prompt)
            + len(json.dumps(self.input_data, ensure_ascii=False, default=str))
            + len(json.dumps(serializable_tools, ensure_ascii=False))
        )


@dataclass(frozen=True)
class PlannerGeneration:
    """保存已通过结构校验的模型结果及可计量的调用元数据。"""

    plan: ProposedPlan
    model_name: str
    prompt_tokens: int
    completion_tokens: int
    duration_ms: int

    @property
    def total_tokens(self) -> int:
        """按模型返回的输入和输出 Token 计算本次规划消耗。"""
        return self.prompt_tokens + self.completion_tokens


class PlanningDecision(StrEnum):
    """描述 Planner 调用对 Run 最终产生的持久化结果。"""

    PLAN_READY = "PLAN_READY"
    ALREADY_COMPLETED = "ALREADY_COMPLETED"
    FAILED = "FAILED"
    NOT_FOUND = "NOT_FOUND"
    INVALID_STATE = "INVALID_STATE"


@dataclass(frozen=True)
class PlanningResult:
    """向 Redis 消费者返回可用于决定是否 ACK 的规划结果。"""

    decision: PlanningDecision
    run_status: str | None


class PlannerTemporaryError(RuntimeError):
    """表示模型限流、超时或服务端故障，Redis 消息必须保留等待重试。"""


class PlannerPermanentError(RuntimeError):
    """表示配置、鉴权或响应契约错误，本次 Run 应明确失败而不是无限重试。"""

    def __init__(self, reason_code: str, failure_type: str = "planner_error"):
        """保存可持久化的稳定错误分类，避免携带模型原始响应或业务上下文。"""
        super().__init__(reason_code)
        self.reason_code = reason_code
        self.failure_type = failure_type


def validate_plan_policy(plan: ProposedPlan, context: PlanningContext) -> None:
    """
    在模型输出之后执行不可绕过的业务校验。

    这里不信任模型声明的工具、步骤顺序或依赖关系；只有通过白名单和上限检查的计划才能入库。
    """
    if len(plan.steps) > context.max_steps:
        raise PlannerPermanentError("PLANNER_MAX_STEPS_EXCEEDED")

    allowed_tools = {tool.tool_code for tool in context.tools}
    synthesis_count = 0
    for index, step in enumerate(plan.steps, start=1):
        if step.step_type == PlanStepType.TOOL and step.tool_code not in allowed_tools:
            raise PlannerPermanentError("PLANNER_TOOL_NOT_ALLOWED")
        if step.step_type == PlanStepType.SYNTHESIS:
            synthesis_count += 1
            if index != len(plan.steps):
                raise PlannerPermanentError("PLANNER_SYNTHESIS_NOT_LAST")
        if len(set(step.depends_on)) != len(step.depends_on):
            raise PlannerPermanentError("PLANNER_DUPLICATE_DEPENDENCY")
        if any(dependency < 1 or dependency >= index for dependency in step.depends_on):
            raise PlannerPermanentError("PLANNER_DEPENDENCY_INVALID")

    if synthesis_count > 1:
        raise PlannerPermanentError("PLANNER_MULTIPLE_SYNTHESIS_STEPS")
