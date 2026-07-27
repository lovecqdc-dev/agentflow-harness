import asyncio

from app.executor.models import (
    ExecutorStartDecision,
    ExecutorStartResult,
    StepExecutionDecision,
    StepSelectionDecision,
    StepSelectionResult,
)
from app.executor.service import ExecutorService
from app.synthesis.contracts import (
    SynthesisDecision,
    SynthesisExecutionResult,
)
from app.tools.models import (
    ToolExecutionResult,
    ToolExecutionStatus,
    ToolInvocation,
)


class FakeExecutorRepository:
    """记录 Service 传入的租户和 Run 标识。"""

    def __init__(self, selection: StepSelectionResult | None = None):
        self.calls: list[tuple[str, str]] = []
        self.selection = selection

    async def start(self, tenant_id: str, run_id: str) -> ExecutorStartResult:
        self.calls.append((tenant_id, run_id))
        return ExecutorStartResult(ExecutorStartDecision.STARTED, "RUNNING")

    async def select_next_tool_step(
        self,
        tenant_id: str,
        run_id: str,
    ) -> StepSelectionResult:
        """返回一个等待 Gateway 重新治理的测试步骤。"""
        self.calls.append((tenant_id, run_id))
        if self.selection is not None:
            return self.selection
        return StepSelectionResult(
            StepSelectionDecision.READY,
            ToolInvocation(
                tenant_id=tenant_id,
                run_id=run_id,
                step_no=1,
                tool_code="company_profile",
                input_data={"companyId": "company_001"},
                idempotency_key=f"{run_id}:1:1",
            ),
            "RUNNING",
        )


class FakeToolGateway:
    """记录 Executor 是否通过 Gateway 调用，而不是直接执行工具。"""

    def __init__(self):
        self.invocations: list[ToolInvocation] = []

    async def execute(self, invocation: ToolInvocation) -> ToolExecutionResult:
        self.invocations.append(invocation)
        return ToolExecutionResult(
            ToolExecutionStatus.SUCCEEDED,
            {"name": "AgentFlow"},
            run_status="SUCCEEDED",
        )


class FakeSynthesisService:
    """记录 Executor 是否把 SYNTHESIS 交给无工具合成边界。"""

    def __init__(self):
        self.calls: list[tuple[str, str]] = []

    async def synthesize(
        self,
        tenant_id: str,
        run_id: str,
    ) -> SynthesisExecutionResult:
        self.calls.append((tenant_id, run_id))
        return SynthesisExecutionResult(
            SynthesisDecision.SUCCEEDED,
            "SUCCEEDED",
        )


def test_executor_service_delegates_to_single_transaction_boundary():
    """Service 不应自行执行工具，只把启动请求交给事务 Repository。"""
    repository = FakeExecutorRepository()
    service = ExecutorService(repository)

    result = asyncio.run(service.start("default", "run_executor_service"))

    assert result.decision == ExecutorStartDecision.STARTED
    assert repository.calls == [("default", "run_executor_service")]


def test_executor_executes_one_selected_step_only_through_gateway():
    """Executor 只负责选择一步并委托 Gateway，不直接持有适配器。"""
    repository = FakeExecutorRepository()
    gateway = FakeToolGateway()
    service = ExecutorService(repository, gateway)

    result = asyncio.run(
        service.execute_next_tool_step("default", "run_executor_step")
    )

    assert result.decision == StepExecutionDecision.SUCCEEDED
    assert result.run_status == "SUCCEEDED"
    assert len(gateway.invocations) == 1
    assert gateway.invocations[0].tool_code == "company_profile"


def test_executor_delegates_synthesis_without_invoking_tool_gateway():
    """SYNTHESIS 必须进入独立模型边界，不能伪造 ToolInvocation 绕过治理语义。"""
    repository = FakeExecutorRepository(
        StepSelectionResult(
            StepSelectionDecision.SYNTHESIS_READY,
            run_status="RUNNING",
        )
    )
    gateway = FakeToolGateway()
    synthesis_service = FakeSynthesisService()
    service = ExecutorService(repository, gateway, synthesis_service)

    result = asyncio.run(
        service.execute_next_step("default", "run_executor_synthesis")
    )

    assert result.decision == StepExecutionDecision.SUCCEEDED
    assert result.run_status == "SUCCEEDED"
    assert synthesis_service.calls == [
        ("default", "run_executor_synthesis")
    ]
    assert gateway.invocations == []
