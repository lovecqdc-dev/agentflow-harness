from dataclasses import dataclass
from enum import StrEnum


class ReviewDecision(StrEnum):
    """描述审批请求对持久化审核单产生的稳定结果。"""

    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    ALREADY_APPLIED = "ALREADY_APPLIED"
    NOT_FOUND = "NOT_FOUND"
    INVALID_STATE = "INVALID_STATE"
    REVIEWER_FORBIDDEN = "REVIEWER_FORBIDDEN"


@dataclass(frozen=True)
class ReviewDecisionResult:
    """向内部 HTTP 接口返回审批结论及事务提交后的 Run 状态。"""

    decision: ReviewDecision
    review_status: str | None
    run_status: str | None
