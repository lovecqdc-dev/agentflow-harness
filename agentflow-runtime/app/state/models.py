from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class AgentState(BaseModel):
    """
    定义可持久化的 AgentState 基础结构。

    快照只记录调度状态、步骤编号和工具调用引用，不复制用户任务、Prompt、工具参数、原始输出或
    凭据。外部工具返回值保存在受控工具日志中，不能被 AgentState 当作新的执行指令。
    """

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    schema_version: Literal["1.1"] = Field(default="1.1", alias="schemaVersion")
    run_status: Literal[
        "RUNNING",
        "WAITING_REVIEW",
        "SUCCEEDED",
        "PARTIAL_SUCCEEDED",
        "FAILED",
        "CANCELING",
        "CANCELED",
        "TIMEOUT",
    ] = Field(default="RUNNING", alias="runStatus")
    current_step_no: int | None = Field(default=None, alias="currentStepNo", ge=1)
    ready_step_nos: list[int] = Field(alias="readyStepNos")
    running_step_nos: list[int] = Field(
        default_factory=list, alias="runningStepNos"
    )
    pending_step_nos: list[int] = Field(alias="pendingStepNos")
    waiting_review_step_nos: list[int] = Field(
        default_factory=list, alias="waitingReviewStepNos"
    )
    retryable_step_nos: list[int] = Field(
        default_factory=list, alias="retryableStepNos"
    )
    completed_step_nos: list[int] = Field(
        default_factory=list, alias="completedStepNos"
    )
    failed_step_nos: list[int] = Field(
        default_factory=list, alias="failedStepNos"
    )
    canceled_step_nos: list[int] = Field(
        default_factory=list, alias="canceledStepNos"
    )
    outputs: dict[str, object] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_step_sets(self) -> "AgentState":
        """保证步骤集合互斥，并让当前步骤与 Run 状态保持一致。"""
        groups = (
            self.ready_step_nos,
            self.running_step_nos,
            self.pending_step_nos,
            self.waiting_review_step_nos,
            self.retryable_step_nos,
            self.completed_step_nos,
            self.failed_step_nos,
            self.canceled_step_nos,
        )
        if any(
            any(step_no < 1 for step_no in group)
            or len(group) != len(set(group))
            for group in groups
        ):
            raise ValueError("AgentState 步骤编号必须为不重复的正整数。")
        all_steps = [step_no for group in groups for step_no in group]
        if len(all_steps) != len(set(all_steps)):
            raise ValueError("同一个步骤不能同时属于多个 AgentState 状态集合。")
        active_steps = {
            *self.ready_step_nos,
            *self.running_step_nos,
            *self.waiting_review_step_nos,
            *self.retryable_step_nos,
        }
        if self.run_status == "RUNNING" and active_steps:
            if self.current_step_no not in active_steps:
                raise ValueError("RUNNING 的 currentStepNo 必须属于可执行或执行中步骤。")
        if self.run_status == "WAITING_REVIEW":
            if self.current_step_no not in self.waiting_review_step_nos:
                raise ValueError(
                    "WAITING_REVIEW 的 currentStepNo 必须属于 waitingReviewStepNos。"
                )
        if self.run_status in {
            "SUCCEEDED",
            "PARTIAL_SUCCEEDED",
            "CANCELED",
            "TIMEOUT",
        } and self.current_step_no is not None:
            raise ValueError("终态 AgentState 不应保留 currentStepNo。")
        if self.run_status == "FAILED" and self.current_step_no is not None:
            if self.current_step_no not in self.failed_step_nos:
                raise ValueError("FAILED 的 currentStepNo 必须属于 failedStepNos。")
        return self
