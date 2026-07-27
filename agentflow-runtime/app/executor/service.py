from app.executor.models import (
    ExecutorStartResult,
    StepExecutionDecision,
    StepExecutionResult,
    StepSelectionDecision,
)
from app.executor.repository import ExecutorRepository
from app.synthesis.contracts import SynthesisDecision
from app.synthesis.service import SynthesisService
from app.tools.gateway import ToolGateway
from app.tools.models import ToolExecutionStatus


class ExecutorService:
    """向 Redis 消费链路提供唯一的 Executor 启动入口。"""

    def __init__(
        self,
        repository: ExecutorRepository,
        tool_gateway: ToolGateway | None = None,
        synthesis_service: SynthesisService | None = None,
    ):
        """注入状态 Repository、唯一工具 Gateway 和无工具合成服务。"""
        self._repository = repository
        self._tool_gateway = tool_gateway
        self._synthesis_service = synthesis_service

    async def start(self, tenant_id: str, run_id: str) -> ExecutorStartResult:
        """
        启动 Run 的执行状态，但不执行任何具体步骤。

        工具步骤将在后续任务中通过 Tool Gateway 协议调用；本方法不能直接执行 HTTP、SQL、文件、
        Shell 或其他有副作用的动作。
        """
        return await self._repository.start(tenant_id, run_id)

    async def execute_next_step(
        self,
        tenant_id: str,
        run_id: str,
    ) -> StepExecutionResult:
        """
        一次最多推进一个执行步骤。

        步骤选择本身不授予权限；TOOL 调用必须由 Tool Gateway 重新校验并持久化。当前阶段遇到
        SYNTHESIS 时返回明确决策，由合成服务处理，不能把它伪装成工具调用。
        """
        selection = await self._repository.select_next_tool_step(
            tenant_id,
            run_id,
        )
        selection_decisions = {
            StepSelectionDecision.NO_READY_STEP: StepExecutionDecision.NO_READY_STEP,
            StepSelectionDecision.SYNTHESIS_READY: StepExecutionDecision.SYNTHESIS_READY,
            StepSelectionDecision.IN_PROGRESS: StepExecutionDecision.IN_PROGRESS,
            StepSelectionDecision.NOT_FOUND: StepExecutionDecision.NOT_FOUND,
            StepSelectionDecision.INVALID_STATE: StepExecutionDecision.INVALID_STATE,
        }
        if selection.decision != StepSelectionDecision.READY:
            if selection.decision == StepSelectionDecision.SYNTHESIS_READY:
                if self._synthesis_service is None:
                    raise RuntimeError("Executor 未配置 Synthesis Service。")
                synthesis_result = await self._synthesis_service.synthesize(
                    tenant_id,
                    run_id,
                )
                synthesis_decisions = {
                    SynthesisDecision.SUCCEEDED: StepExecutionDecision.SUCCEEDED,
                    SynthesisDecision.FAILED_RETRYABLE: (
                        StepExecutionDecision.FAILED_RETRYABLE
                    ),
                    SynthesisDecision.FAILED_TERMINAL: (
                        StepExecutionDecision.FAILED_TERMINAL
                    ),
                    SynthesisDecision.IN_PROGRESS: StepExecutionDecision.IN_PROGRESS,
                    SynthesisDecision.NOT_FOUND: StepExecutionDecision.NOT_FOUND,
                    SynthesisDecision.INVALID_STATE: (
                        StepExecutionDecision.INVALID_STATE
                    ),
                }
                return StepExecutionResult(
                    synthesis_decisions[synthesis_result.decision],
                    synthesis_result.run_status,
                )
            return StepExecutionResult(
                selection_decisions[selection.decision],
                selection.run_status,
            )
        if self._tool_gateway is None:
            raise RuntimeError("Executor 未配置 Tool Gateway。")
        if selection.invocation is None:
            raise RuntimeError("READY 步骤缺少 ToolInvocation。")

        gateway_result = await self._tool_gateway.execute(selection.invocation)
        decisions = {
            ToolExecutionStatus.SUCCEEDED: StepExecutionDecision.SUCCEEDED,
            ToolExecutionStatus.FAILED_RETRYABLE: StepExecutionDecision.FAILED_RETRYABLE,
            ToolExecutionStatus.FAILED_TERMINAL: StepExecutionDecision.FAILED_TERMINAL,
            ToolExecutionStatus.WAITING_REVIEW: StepExecutionDecision.WAITING_REVIEW,
            ToolExecutionStatus.IN_PROGRESS: StepExecutionDecision.IN_PROGRESS,
        }
        return StepExecutionResult(
            decisions[gateway_result.status],
            gateway_result.run_status,
        )

    async def execute_next_tool_step(
        self,
        tenant_id: str,
        run_id: str,
    ) -> StepExecutionResult:
        """
        保留旧的单步方法名，供现有内部调用和测试平滑迁移。

        新代码应调用 execute_next_step，因为该入口会在后续接入 SYNTHESIS，方法名不再暗示所有
        执行步骤都是工具。
        """
        return await self.execute_next_step(tenant_id, run_id)
