from app.review.models import ReviewDecisionResult
from app.review.repository import HumanReviewRepository


class HumanReviewService:
    """为受保护内部接口提供唯一的 Human Review 决策入口。"""

    def __init__(self, repository: HumanReviewRepository):
        """注入事务化审批持久化边界，Service 本身不直接调用 Tool Adapter。"""
        self._repository = repository

    async def approve(
        self,
        tenant_id: str,
        run_id: str,
        review_id: int,
        reviewer_id: str,
        comment: str | None,
        source: str,
    ) -> ReviewDecisionResult:
        """批准精确的待审核 Tool Call，使其重新进入异步 Run 执行链。"""
        return await self._repository.decide(
            tenant_id,
            run_id,
            review_id,
            reviewer_id,
            comment,
            approved=True,
            source=source,
        )

    async def reject(
        self,
        tenant_id: str,
        run_id: str,
        review_id: int,
        reviewer_id: str,
        comment: str | None,
        source: str,
    ) -> ReviewDecisionResult:
        """驳回精确的待审核 Tool Call，并在不调用适配器的情况下终止 Run。"""
        return await self._repository.decide(
            tenant_id,
            run_id,
            review_id,
            reviewer_id,
            comment,
            approved=False,
            source=source,
        )
