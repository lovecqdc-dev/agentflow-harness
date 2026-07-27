from dataclasses import dataclass
from enum import StrEnum
from app.tools.models import ToolInvocation


class ExecutorStartDecision(StrEnum):
    """描述 Executor 启动事务对 Run 产生的结果。"""

    STARTED = "STARTED"
    ALREADY_STARTED = "ALREADY_STARTED"
    FAILED = "FAILED"
    NOT_FOUND = "NOT_FOUND"
    INVALID_STATE = "INVALID_STATE"


@dataclass(frozen=True)
class ExecutorStartResult:
    """返回 Executor 启动决策和数据库中最终可见的 Run 状态。"""

    decision: ExecutorStartDecision
    run_status: str | None


@dataclass(frozen=True)
class PersistedStep:
    """保存 Executor 启动时需要检查的最小步骤字段。"""

    step_no: int
    step_type: str
    status: str
    tool_code: str | None
    depends_on: tuple[int, ...]


class StepSelectionDecision(StrEnum):
    """描述 Executor 查询下一工具步骤时的稳定结果。"""

    READY = "READY"
    NO_READY_STEP = "NO_READY_STEP"
    SYNTHESIS_READY = "SYNTHESIS_READY"
    IN_PROGRESS = "IN_PROGRESS"
    NOT_FOUND = "NOT_FOUND"
    INVALID_STATE = "INVALID_STATE"


@dataclass(frozen=True)
class StepSelectionResult:
    """返回下一 Tool 调用意图，或说明当前为什么不能执行。"""

    decision: StepSelectionDecision
    invocation: ToolInvocation | None = None
    run_status: str | None = None


class StepExecutionDecision(StrEnum):
    """描述单个 READY TOOL 步骤经过 Gateway 后的结果。"""

    SUCCEEDED = "SUCCEEDED"
    FAILED_RETRYABLE = "FAILED_RETRYABLE"
    FAILED_TERMINAL = "FAILED_TERMINAL"
    WAITING_REVIEW = "WAITING_REVIEW"
    IN_PROGRESS = "IN_PROGRESS"
    NO_READY_STEP = "NO_READY_STEP"
    SYNTHESIS_READY = "SYNTHESIS_READY"
    NOT_FOUND = "NOT_FOUND"
    INVALID_STATE = "INVALID_STATE"


@dataclass(frozen=True)
class StepExecutionResult:
    """向消费者返回单步执行结果和数据库中的 Run 状态。"""

    decision: StepExecutionDecision
    run_status: str | None
