import asyncio

from app.tools.gateway import GovernedToolGateway
from app.tools.models import (
    PreparedToolCall,
    ToolContract,
    ToolExecutionResult,
    ToolExecutionStatus,
    ToolInvocation,
    ToolPreparation,
)
from app.tools.policy import ToolGatewayPolicy
from app.tools.registry import (
    ToolAdapterRegistry,
    ToolAdapterTemporaryError,
)


def _invocation() -> ToolInvocation:
    """创建包含完整治理定位字段的测试调用意图。"""
    return ToolInvocation(
        tenant_id="default",
        run_id="run_gateway_service",
        step_no=1,
        tool_code="company_profile",
        input_data={"companyId": "company_001"},
        idempotency_key="run_gateway_service:1:1",
    )


def _contract(retry_count: int = 1) -> ToolContract:
    """创建可自动执行的只读 Tool Contract。"""
    return ToolContract(
        tool_id=1,
        tool_code="company_profile",
        tool_version="1.0.0",
        tool_type="RETRIEVAL",
        input_schema={"type": "object"},
        output_schema={
            "type": "object",
            "required": ["name"],
            "properties": {"name": {"type": "string"}},
        },
        risk_level="LOW",
        timeout_seconds=5,
        retry_count=retry_count,
        need_human_review=False,
        idempotent=True,
        side_effect=False,
    )


class FakeGatewayRepository:
    """模拟已经在适配器前提交准备证据的两段式 Gateway Repository。"""

    def __init__(self, contract: ToolContract | None = None):
        invocation = _invocation()
        self.prepared = PreparedToolCall(
            call_id=10,
            claim_token="claim-token",
            attempt_no=1,
            invocation=invocation,
            contract=contract or _contract(),
        )
        self.events: list[str] = []
        self.finished_result: ToolExecutionResult | None = None

    async def prepare(self, invocation, claim_token):
        assert invocation == self.prepared.invocation
        self.events.append("prepared")
        return ToolPreparation(prepared_call=self.prepared)

    async def finish(self, prepared_call, result, duration_ms):
        assert prepared_call == self.prepared
        assert duration_ms >= 0
        self.events.append("finished")
        self.finished_result = result
        return ToolExecutionResult(
            result.status,
            result.output_data,
            result.failure_type,
            result.failure_reason,
            "SUCCEEDED" if result.status == ToolExecutionStatus.SUCCEEDED else "FAILED",
        )


class SuccessfulAdapter:
    """记录适配器收到的最小请求，并返回符合输出 Schema 的对象。"""

    def __init__(self, events: list[str]):
        self.events = events
        self.request = None

    async def execute(self, request):
        self.events.append("adapter")
        self.request = request
        return {"name": "AgentFlow"}


class TemporaryFailureAdapter:
    """模拟限流或临时网络故障。"""

    async def execute(self, request):
        raise ToolAdapterTemporaryError("provider unavailable")


def test_gateway_calls_adapter_only_after_prepare_and_validates_output():
    """适配器必须晚于准备事务执行，幂等键和超时应原样进入适配器。"""
    repository = FakeGatewayRepository()
    registry = ToolAdapterRegistry()
    adapter = SuccessfulAdapter(repository.events)
    registry.register("company_profile", adapter)
    gateway = GovernedToolGateway(
        repository,
        ToolGatewayPolicy(),
        registry,
    )

    result = asyncio.run(gateway.execute(_invocation()))

    assert result.status == ToolExecutionStatus.SUCCEEDED
    assert result.output_data == {"name": "AgentFlow"}
    assert repository.events == ["prepared", "adapter", "finished"]
    assert adapter.request.idempotency_key == "run_gateway_service:1:1"
    assert adapter.request.timeout_seconds == 5


def test_gateway_missing_adapter_fails_closed_without_fabricated_execution():
    """生产注册表没有精确适配器时必须明确失败，不能回退到通用 HTTP 或 Shell。"""
    repository = FakeGatewayRepository()
    gateway = GovernedToolGateway(
        repository,
        ToolGatewayPolicy(),
        ToolAdapterRegistry(),
    )

    result = asyncio.run(gateway.execute(_invocation()))

    assert result.status == ToolExecutionStatus.FAILED_TERMINAL
    assert result.failure_reason == "TOOL_ADAPTER_NOT_REGISTERED"
    assert repository.finished_result is not None


def test_gateway_temporary_adapter_failure_remains_retryable_with_budget():
    """适配器临时故障应交给 Repository 按 Tool Contract 重试预算收敛。"""
    repository = FakeGatewayRepository(_contract(retry_count=1))
    registry = ToolAdapterRegistry()
    registry.register("company_profile", TemporaryFailureAdapter())
    gateway = GovernedToolGateway(
        repository,
        ToolGatewayPolicy(),
        registry,
    )

    result = asyncio.run(gateway.execute(_invocation()))

    assert result.status == ToolExecutionStatus.FAILED_RETRYABLE
    assert result.failure_reason == "TOOL_ADAPTER_TEMPORARY_ERROR"


def test_gateway_invalid_adapter_output_is_terminal_and_not_returned():
    """不符合输出 Schema 的外部数据不能进入 AgentState 或业务结果。"""
    repository = FakeGatewayRepository()
    registry = ToolAdapterRegistry()

    class InvalidOutputAdapter:
        async def execute(self, request):
            return {"name": 123}

    registry.register("company_profile", InvalidOutputAdapter())
    gateway = GovernedToolGateway(
        repository,
        ToolGatewayPolicy(),
        registry,
    )

    result = asyncio.run(gateway.execute(_invocation()))

    assert result.status == ToolExecutionStatus.FAILED_TERMINAL
    assert result.output_data is None
    assert result.failure_type == "tool_output_invalid"
