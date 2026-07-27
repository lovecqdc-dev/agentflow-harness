from app.config import Settings
from app.planner.client import PlannerClient
from app.planner.contracts import (
    PlannerPermanentError,
    PlanningDecision,
    PlanningResult,
    validate_plan_policy,
)
from app.planner.repository import PlannerRepository


class PlannerService:
    """编排上下文加载、模型生成、后端策略校验和最终事务提交。"""

    def __init__(
        self,
        repository: PlannerRepository,
        client: PlannerClient,
        settings: Settings,
    ):
        """注入上下文持久化、无工具模型客户端和 Planner 的部署级限制。"""
        self._repository = repository
        self._client = client
        self._settings = settings

    async def plan(self, tenant_id: str, run_id: str) -> PlanningResult:
        """
        为 PLANNING Run 生成并持久化计划。

        临时模型或网络故障会原样向消费者抛出，使 Redis 消息保持 Pending；配置、上下文和模型契约
        错误会被收敛为 FAILED，并在同一事务中留下 Trace 与 Audit。
        """
        try:
            context = await self._repository.load_context(tenant_id, run_id)
        except PlannerPermanentError as exception:
            return await self._repository.fail_plan(
                tenant_id,
                run_id,
                exception.failure_type,
                exception.reason_code,
            )

        if context is None:
            return PlanningResult(PlanningDecision.NOT_FOUND, None)
        if context.run_status != "PLANNING":
            if context.run_status in PostPlanningStatuses.ALL:
                return PlanningResult(
                    PlanningDecision.ALREADY_COMPLETED, context.run_status
                )
            return PlanningResult(
                PlanningDecision.INVALID_STATE, context.run_status
            )
        if context.prompt_size() > self._settings.planner_max_context_chars:
            return await self._repository.fail_plan(
                tenant_id,
                run_id,
                "context_overflow",
                "PLANNER_CONTEXT_TOO_LARGE",
            )

        try:
            generation = await self._client.generate(context)
            validate_plan_policy(generation.plan, context)
        except PlannerPermanentError as exception:
            return await self._repository.fail_plan(
                tenant_id,
                run_id,
                exception.failure_type,
                exception.reason_code,
            )

        return await self._repository.save_plan(context, generation)


class PostPlanningStatuses:
    """集中列出已离开 PLANNING 的状态，供重复消息做幂等判断。"""

    ALL = frozenset(
        {
            "PLAN_READY",
            "RUNNING",
            "WAITING_INPUT",
            "WAITING_REVIEW",
            "PAUSED",
            "SUCCEEDED",
            "PARTIAL_SUCCEEDED",
            "FAILED",
            "CANCELING",
            "CANCELED",
            "TIMEOUT",
        }
    )
