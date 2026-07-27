import uuid

from app.config import Settings
from app.synthesis.client import SynthesisClient
from app.synthesis.contracts import (
    SynthesisDecision,
    SynthesisExecutionResult,
    SynthesisPermanentError,
    SynthesisTemporaryError,
)
from app.synthesis.policy import SynthesisOutputPolicy
from app.synthesis.repository import SynthesisRepository


class SynthesisService:
    """编排合成步骤领取、模型调用、输出校验和最终事务提交。"""

    def __init__(
        self,
        repository: SynthesisRepository,
        client: SynthesisClient,
        policy: SynthesisOutputPolicy,
        settings: Settings,
    ):
        """注入两阶段 Repository、无工具模型客户端、输出策略和部署限制。"""
        self._repository = repository
        self._client = client
        self._policy = policy
        self._settings = settings

    async def synthesize(
        self,
        tenant_id: str,
        run_id: str,
    ) -> SynthesisExecutionResult:
        """
        推进一个 READY、可重试或租约已过期的 SYNTHESIS 步骤。

        准备事务先写入 claim_token、AgentState、Trace 和 Audit，再在事务外调用模型。供应商临时
        故障会持久化为有限重试，契约错误会原子终止 Run，成功结果只有通过 Output Schema 后才能
        进入 agent_run.final_output。
        """
        preparation = await self._repository.prepare(
            tenant_id,
            run_id,
            uuid.uuid4().hex,
        )
        if preparation.result is not None:
            return preparation.result
        context = preparation.context
        if context is None:
            raise RuntimeError("SYNTHESIS 准备结果缺少已领取上下文。")

        if context.prompt_size() > self._settings.synthesis_max_context_chars:
            return await self._repository.fail(
                context,
                "context_overflow",
                "SYNTHESIS_CONTEXT_TOO_LARGE",
                retryable=False,
            )

        try:
            generation = await self._client.generate(context)
            self._policy.validate(context.output_schema, generation.output_data)
        except SynthesisTemporaryError as exception:
            return await self._repository.fail(
                context,
                "executor_error",
                str(exception),
                retryable=True,
            )
        except SynthesisPermanentError as exception:
            return await self._repository.fail(
                context,
                exception.failure_type,
                exception.reason_code,
                retryable=False,
            )

        result = await self._repository.finish(context, generation)
        if result.decision != SynthesisDecision.SUCCEEDED:
            return result
        return result
