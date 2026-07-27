from dataclasses import dataclass
from enum import StrEnum


class RunStartDecision(StrEnum):
    """描述一次启动尝试对持久化 Run 产生的结果。"""

    STARTED = "STARTED"
    ALREADY_ACCEPTED = "ALREADY_ACCEPTED"
    NOT_FOUND = "NOT_FOUND"
    INVALID_STATE = "INVALID_STATE"


@dataclass(frozen=True)
class RunStartResult:
    """把状态决策和数据库中观察到的状态一起返回给 HTTP 与 Redis 两种调用方。"""

    decision: RunStartDecision
    run_status: str | None
