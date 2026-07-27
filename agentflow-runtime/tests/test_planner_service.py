import asyncio

import pytest

from app.config import Settings
from app.planner.contracts import (
    PlannerGeneration,
    PlannerPermanentError,
    PlannerTemporaryError,
    PlannerTool,
    PlanningContext,
    PlanningDecision,
    PlanningResult,
    ProposedPlan,
)
from app.planner.service import PlannerService


class FakePlannerRepository:
    """记录 Planner Service 的读取、成功提交和失败提交调用。"""

    def __init__(self, context: PlanningContext | None):
        self.context = context
        self.saved: list[tuple[PlanningContext, PlannerGeneration]] = []
        self.failed: list[tuple[str, str, str, str]] = []

    async def load_context(
        self, tenant_id: str, run_id: str
    ) -> PlanningContext | None:
        return self.context

    async def save_plan(
        self,
        context: PlanningContext,
        generation: PlannerGeneration,
    ) -> PlanningResult:
        self.saved.append((context, generation))
        return PlanningResult(PlanningDecision.PLAN_READY, "PLAN_READY")

    async def fail_plan(
        self,
        tenant_id: str,
        run_id: str,
        failure_type: str,
        reason_code: str,
    ) -> PlanningResult:
        self.failed.append((tenant_id, run_id, failure_type, reason_code))
        return PlanningResult(PlanningDecision.FAILED, "FAILED")


class FakePlannerClient:
    """返回预设计划，或模拟供应商临时及永久异常。"""

    def __init__(
        self,
        generation: PlannerGeneration | None = None,
        failure: Exception | None = None,
    ):
        self.generation = generation
        self.failure = failure
        self.calls = 0

    async def generate(self, context: PlanningContext) -> PlannerGeneration:
        self.calls += 1
        if self.failure is not None:
            raise self.failure
        assert self.generation is not None
        return self.generation


def _context(status: str = "PLANNING", user_task: str = "查询企业信息。") -> PlanningContext:
    """创建只允许 company_profile 工具的租户内上下文。"""
    return PlanningContext(
        tenant_id="default",
        run_id="run_service_test",
        run_status=status,
        agent_id=1,
        agent_version="1.0.0",
        user_task=user_task,
        input_data={"companyId": "company_001"},
        system_prompt="只能使用注册工具。",
        model_provider="deepseek",
        model_name="deepseek-chat",
        max_steps=2,
        tools=(
            PlannerTool(
                tool_code="company_profile",
                tool_name="企业档案",
                description=None,
                input_schema={"type": "object"},
                output_schema={"type": "object"},
                risk_level="LOW",
                need_human_review=False,
            ),
        ),
    )


def _generation(tool_code: str = "company_profile") -> PlannerGeneration:
    """生成包含一个工具步骤的已解析模型结果。"""
    plan = ProposedPlan.model_validate(
        {
            "steps": [
                {
                    "stepType": "TOOL",
                    "stepName": "查询企业档案",
                    "toolCode": tool_code,
                    "input": {"companyId": "company_001"},
                    "inputSource": "Run input.companyId",
                    "expectedOutput": "企业档案",
                    "required": True,
                    "dependsOn": [],
                }
            ]
        }
    )
    return PlannerGeneration(plan, "deepseek-chat", 20, 10, 100)


def _service(
    repository: FakePlannerRepository,
    client: FakePlannerClient,
    max_context_chars: int = 100000,
) -> PlannerService:
    return PlannerService(
        repository,
        client,
        Settings(planner_max_context_chars=max_context_chars),
    )


def test_valid_plan_is_saved_after_backend_policy_validation():
    """通过 Tool 白名单和步骤上限校验后，计划才可以交给事务层提交。"""
    repository = FakePlannerRepository(_context())
    client = FakePlannerClient(_generation())

    result = asyncio.run(_service(repository, client).plan("default", "run_service_test"))

    assert result.decision == PlanningDecision.PLAN_READY
    assert len(repository.saved) == 1
    assert repository.failed == []


def test_unregistered_tool_marks_run_failed_with_stable_reason():
    """模型选择未绑定工具时必须由后端拒绝，并记录稳定失败码。"""
    repository = FakePlannerRepository(_context())
    client = FakePlannerClient(_generation("unknown_tool"))

    result = asyncio.run(_service(repository, client).plan("default", "run_service_test"))

    assert result.decision == PlanningDecision.FAILED
    assert repository.saved == []
    assert repository.failed == [
        (
            "default",
            "run_service_test",
            "planner_error",
            "PLANNER_TOOL_NOT_ALLOWED",
        )
    ]


def test_provider_configuration_failure_is_persisted_but_temporary_failure_propagates():
    """永久配置错误终结 Run，限流和网络异常则交回消费者保留 Pending。"""
    permanent_repository = FakePlannerRepository(_context())
    permanent_client = FakePlannerClient(
        failure=PlannerPermanentError("PLANNER_PROVIDER_REJECTED")
    )
    permanent_result = asyncio.run(
        _service(permanent_repository, permanent_client).plan(
            "default", "run_service_test"
        )
    )

    temporary_repository = FakePlannerRepository(_context())
    temporary_client = FakePlannerClient(
        failure=PlannerTemporaryError("PLANNER_PROVIDER_UNAVAILABLE")
    )
    with pytest.raises(PlannerTemporaryError):
        asyncio.run(
            _service(temporary_repository, temporary_client).plan(
                "default", "run_service_test"
            )
        )

    assert permanent_result.decision == PlanningDecision.FAILED
    assert permanent_repository.failed[0][3] == "PLANNER_PROVIDER_REJECTED"
    assert temporary_repository.failed == []


def test_oversized_context_fails_before_calling_model():
    """超出配置上限的 Prompt 上下文应在网络调用前以 context_overflow 失败。"""
    repository = FakePlannerRepository(_context(user_task="任" * 20000))
    client = FakePlannerClient(_generation())

    result = asyncio.run(
        _service(repository, client, max_context_chars=10000).plan(
            "default", "run_service_test"
        )
    )

    assert result.decision == PlanningDecision.FAILED
    assert client.calls == 0
    assert repository.failed[0][2:] == (
        "context_overflow",
        "PLANNER_CONTEXT_TOO_LARGE",
    )


def test_already_completed_run_does_not_call_model_again():
    """重复消息观察到 PLAN_READY 后直接幂等返回，避免重复消耗模型 Token。"""
    repository = FakePlannerRepository(_context(status="PLAN_READY"))
    client = FakePlannerClient(_generation())

    result = asyncio.run(_service(repository, client).plan("default", "run_service_test"))

    assert result.decision == PlanningDecision.ALREADY_COMPLETED
    assert client.calls == 0
    assert repository.saved == []
