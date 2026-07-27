import asyncio

from app.tools.models import ToolContract
from app.tools.repository import PostgresToolGatewayRepository


class FakeReviewConnection:
    """返回受控审批快照，供 Gateway 再领取前比较治理字段。"""

    def __init__(self, content: dict):
        self.content = content

    async def fetchrow(self, query: str, *arguments):
        assert "FROM human_review" in query
        assert arguments == ("default", 10)
        return {"review_status": "APPROVED", "review_content": self.content}


def _contract(side_effect: bool = True) -> ToolContract:
    """创建与审核快照对应的高风险 Tool Contract。"""
    return ToolContract(
        tool_id=1,
        tool_code="reviewed_tool",
        tool_version="1.0.0",
        tool_type="HTTP_CALL",
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        risk_level="HIGH",
        timeout_seconds=10,
        retry_count=0,
        need_human_review=True,
        idempotent=True,
        side_effect=side_effect,
    )


def test_approved_review_must_match_current_governance_snapshot():
    """审批后风险或副作用变化时，旧批准不能被用于领取新的执行租约。"""
    content = {
        "toolCode": "reviewed_tool",
        "toolVersion": "1.0.0",
        "riskLevel": "HIGH",
        "sideEffect": True,
        "attemptNo": 1,
    }

    matching = asyncio.run(
        PostgresToolGatewayRepository._approved_review_matches(
            FakeReviewConnection(content),
            "default",
            10,
            _contract(side_effect=True),
            1,
        )
    )
    changed = asyncio.run(
        PostgresToolGatewayRepository._approved_review_matches(
            FakeReviewConnection(content),
            "default",
            10,
            _contract(side_effect=False),
            1,
        )
    )

    assert matching is True
    assert changed is False
