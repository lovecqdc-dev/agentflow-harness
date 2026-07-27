import asyncio

from app.config import Settings
from app.synthesis.contracts import (
    SynthesisContext,
    SynthesisDecision,
    SynthesisExecutionResult,
    SynthesisGeneration,
    SynthesisPreparation,
    SynthesisTemporaryError,
)
from app.synthesis.policy import SynthesisOutputPolicy
from app.synthesis.service import SynthesisService


class FakeSynthesisRepository:
    """记录合成服务的准备、成功和失败事务调用。"""

    def __init__(
        self,
        context: SynthesisContext | None = None,
        preparation_result: SynthesisExecutionResult | None = None,
    ):
        self.context = context
        self.preparation_result = preparation_result
        self.prepared: list[tuple[str, str, str]] = []
        self.finished: list[tuple[SynthesisContext, SynthesisGeneration]] = []
        self.failed: list[tuple[SynthesisContext, str, str, bool]] = []

    async def prepare(
        self,
        tenant_id: str,
        run_id: str,
        claim_token: str,
    ) -> SynthesisPreparation:
        self.prepared.append((tenant_id, run_id, claim_token))
        if self.preparation_result is not None:
            return SynthesisPreparation(result=self.preparation_result)
        assert self.context is not None
        return SynthesisPreparation(context=self.context)

    async def finish(
        self,
        context: SynthesisContext,
        generation: SynthesisGeneration,
    ) -> SynthesisExecutionResult:
        self.finished.append((context, generation))
        return SynthesisExecutionResult(
            SynthesisDecision.SUCCEEDED,
            "SUCCEEDED",
        )

    async def fail(
        self,
        context: SynthesisContext,
        failure_type: str,
        reason_code: str,
        retryable: bool,
    ) -> SynthesisExecutionResult:
        self.failed.append((context, failure_type, reason_code, retryable))
        return SynthesisExecutionResult(
            (
                SynthesisDecision.FAILED_RETRYABLE
                if retryable
                else SynthesisDecision.FAILED_TERMINAL
            ),
            "RUNNING" if retryable else "FAILED",
            failure_type,
            reason_code,
        )


class FakeSynthesisClient:
    """返回预设 JSON 结果，或模拟供应商临时故障。"""

    def __init__(
        self,
        generation: SynthesisGeneration | None = None,
        failure: Exception | None = None,
    ):
        self.generation = generation
        self.failure = failure
        self.calls = 0

    async def generate(self, context: SynthesisContext) -> SynthesisGeneration:
        self.calls += 1
        if self.failure is not None:
            raise self.failure
        assert self.generation is not None
        return self.generation


def _context(user_task: str = "返回最终结论。") -> SynthesisContext:
    """创建带严格输出契约的已领取上下文。"""
    return SynthesisContext(
        tenant_id="default",
        run_id="run_synthesis_service",
        step_no=2,
        attempt_no=1,
        claim_token="claim-service",
        user_task=user_task,
        input_data=None,
        system_prompt="只根据证据回答。",
        model_provider="deepseek",
        model_name="deepseek-chat",
        output_schema={
            "type": "object",
            "required": ["answer"],
            "properties": {"answer": {"type": "string"}},
        },
        evidence=(),
    )


def _service(
    repository: FakeSynthesisRepository,
    client: FakeSynthesisClient,
    max_context_chars: int = 100000,
) -> SynthesisService:
    """创建不访问数据库和网络的合成服务。"""
    return SynthesisService(
        repository,
        client,
        SynthesisOutputPolicy(),
        Settings(synthesis_max_context_chars=max_context_chars),
    )


def test_valid_output_is_committed_after_schema_validation():
    """只有通过 Output Schema 的对象才可以进入完成事务。"""
    repository = FakeSynthesisRepository(_context())
    client = FakeSynthesisClient(
        SynthesisGeneration(
            {"answer": "ok"},
            "deepseek-chat",
            10,
            5,
            100,
        )
    )

    result = asyncio.run(
        _service(repository, client).synthesize(
            "default",
            "run_synthesis_service",
        )
    )

    assert result.decision == SynthesisDecision.SUCCEEDED
    assert len(repository.finished) == 1
    assert repository.failed == []


def test_schema_mismatch_is_persisted_as_terminal_failure():
    """模型返回对象不满足最终契约时必须终止 Run，不能保存未经校验的结果。"""
    repository = FakeSynthesisRepository(_context())
    client = FakeSynthesisClient(
        SynthesisGeneration(
            {"answer": 123},
            "deepseek-chat",
            10,
            5,
            100,
        )
    )

    result = asyncio.run(
        _service(repository, client).synthesize(
            "default",
            "run_synthesis_service",
        )
    )

    assert result.decision == SynthesisDecision.FAILED_TERMINAL
    assert repository.finished == []
    assert repository.failed[0][1:] == (
        "schema_invalid",
        "AGENT_OUTPUT_SCHEMA_MISMATCH",
        False,
    )


def test_temporary_provider_failure_is_persisted_for_finite_retry():
    """临时供应商错误应落为 FAILED_RETRYABLE，由数据库尝试预算限制后续重试。"""
    repository = FakeSynthesisRepository(_context())
    client = FakeSynthesisClient(
        failure=SynthesisTemporaryError("SYNTHESIS_PROVIDER_UNAVAILABLE")
    )

    result = asyncio.run(
        _service(repository, client).synthesize(
            "default",
            "run_synthesis_service",
        )
    )

    assert result.decision == SynthesisDecision.FAILED_RETRYABLE
    assert repository.failed[0][1:] == (
        "executor_error",
        "SYNTHESIS_PROVIDER_UNAVAILABLE",
        True,
    )


def test_oversized_context_fails_before_model_call():
    """超出部署上限的合成上下文应在网络调用前终止。"""
    repository = FakeSynthesisRepository(_context(user_task="任" * 20000))
    client = FakeSynthesisClient(
        SynthesisGeneration({}, "deepseek-chat", 0, 0, 0)
    )

    result = asyncio.run(
        _service(repository, client, max_context_chars=10000).synthesize(
            "default",
            "run_synthesis_service",
        )
    )

    assert result.decision == SynthesisDecision.FAILED_TERMINAL
    assert client.calls == 0
    assert repository.failed[0][1:] == (
        "context_overflow",
        "SYNTHESIS_CONTEXT_TOO_LARGE",
        False,
    )
