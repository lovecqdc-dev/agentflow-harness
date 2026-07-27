from app.run.models import RunControlResult, RunStartResult
from app.run.repository import RunControlRepository, RunStartRepository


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


class RunControlService:
    """为受保护内部接口提供唯一的恢复和取消入口。"""

    def __init__(self, repository: RunControlRepository):
        """注入事务化控制持久化边界，不在 Service 中直接修改步骤或调用外部工具。"""
        self._repository = repository

    async def resume(
        self,
        tenant_id: str,
        run_id: str,
        requested_by: str,
        source: str,
    ) -> RunControlResult:
        """恢复 PAUSED Run；重复看到 RUNNING 时返回幂等成功。"""
        return await self._repository.resume(
            tenant_id,
            run_id,
            requested_by,
            source,
        )

    async def cancel(
        self,
        tenant_id: str,
        run_id: str,
        requested_by: str,
        source: str,
    ) -> RunControlResult:
        """取消允许状态下的 Run，并使全部未完成执行事实失效。"""
        return await self._repository.cancel(
            tenant_id,
            run_id,
            requested_by,
            source,
        )
