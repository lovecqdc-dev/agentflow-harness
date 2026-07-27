from app.run.models import RunStartResult
from app.run.repository import RunStartRepository


class RunStartService:
    """为 Redis 消费和内部 HTTP 接口提供唯一的 Run 启动入口。"""

    def __init__(self, repository: RunStartRepository):
        """注入唯一的 Run 启动持久化边界，HTTP 与 Redis 消费入口共同复用。"""
        self._repository = repository

    async def start(self, tenant_id: str, run_id: str, source: str) -> RunStartResult:
        """
        将启动请求交给持久化边界。

        该层暂不调用 Planner；当前任务只负责可靠地把 Run 领取到 PLANNING。
        """
        return await self._repository.start(tenant_id, run_id, source)

    async def record_rejection(
        self,
        tenant_id: str,
        run_id: str,
        source: str,
        reason: str,
    ) -> None:
        """持久化消费者在状态领取前发现的租户边界拒绝。"""
        await self._repository.record_rejection(tenant_id, run_id, source, reason)
