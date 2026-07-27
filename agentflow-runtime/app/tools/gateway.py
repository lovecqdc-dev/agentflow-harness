import asyncio
import time
import uuid
from typing import Protocol

from app.tools.models import (
    PreparedToolCall,
    ToolAdapterRequest,
    ToolExecutionResult,
    ToolExecutionStatus,
    ToolInvocation,
)
from app.tools.policy import ToolGatewayPolicy, ToolPolicyError
from app.tools.registry import (
    ToolAdapterPermanentError,
    ToolAdapterRegistry,
    ToolAdapterTemporaryError,
)


class ToolGatewayRepository(Protocol):
    """定义工具调用准备和完成阶段所需的事务持久化边界。"""

    async def prepare(
        self,
        invocation: ToolInvocation,
        claim_token: str,
    ):
        """校验并领取调用，或者返回已经持久化的受控结果。"""

    async def finish(
        self,
        prepared_call: PreparedToolCall,
        result: ToolExecutionResult,
        duration_ms: int,
    ) -> ToolExecutionResult:
        """原子提交工具日志、步骤、Run、快照、Trace 和 Audit。"""


class ToolGateway(Protocol):
    """所有真实工具执行器必须实现的唯一治理入口。"""

    async def execute(self, invocation: ToolInvocation) -> ToolExecutionResult:
        """校验租户、绑定、Schema、权限、风险和审核策略后执行工具。"""


class GovernedToolGateway:
    """
    执行 Tool Gateway 的固定治理流程。

    数据库准备事务先于适配器调用；适配器在事务外运行；最终结果再由完成事务统一持久化。任何具体
    工具都只能通过注册表进入这里，Executor 不持有 HTTP、SQL、文件或 Shell 执行能力。
    """

    def __init__(
        self,
        repository: ToolGatewayRepository,
        policy: ToolGatewayPolicy,
        registry: ToolAdapterRegistry,
    ):
        """注入两段事务 Repository、纯治理策略和精确工具注册表。"""
        self._repository = repository
        self._policy = policy
        self._registry = registry

    async def execute(self, invocation: ToolInvocation) -> ToolExecutionResult:
        """执行一次已持久化 TOOL 步骤，并把所有异常转换为稳定结果码。"""
        preparation = await self._repository.prepare(
            invocation,
            uuid.uuid4().hex,
        )
        if preparation.result is not None:
            return preparation.result

        prepared = preparation.prepared_call
        if prepared is None:
            raise RuntimeError("Tool Gateway 准备结果缺少可执行调用。")

        adapter = self._registry.resolve(prepared.contract.tool_code)
        started_at = time.monotonic()
        result = await self._invoke_adapter(prepared, adapter)
        duration_ms = max(0, int((time.monotonic() - started_at) * 1000))
        return await self._repository.finish(prepared, result, duration_ms)

    async def _invoke_adapter(
        self,
        prepared: PreparedToolCall,
        adapter,
    ) -> ToolExecutionResult:
        """在超时边界内调用适配器，并在返回数据库前完成输出 Schema 校验。"""
        if adapter is None:
            return ToolExecutionResult(
                ToolExecutionStatus.FAILED_TERMINAL,
                None,
                "tool_execution_error",
                "TOOL_ADAPTER_NOT_REGISTERED",
            )

        request = ToolAdapterRequest(
            tenant_id=prepared.invocation.tenant_id,
            run_id=prepared.invocation.run_id,
            step_no=prepared.invocation.step_no,
            tool_code=prepared.contract.tool_code,
            tool_version=prepared.contract.tool_version,
            input_data=prepared.invocation.input_data,
            idempotency_key=prepared.invocation.idempotency_key,
            timeout_seconds=prepared.contract.timeout_seconds,
        )
        try:
            async with asyncio.timeout(prepared.contract.timeout_seconds):
                output_data = await adapter.execute(request)
            if not isinstance(output_data, dict):
                raise ToolPolicyError(
                    "TOOL_OUTPUT_NOT_OBJECT",
                    "tool_output_invalid",
                )
            self._policy.validate_output(prepared.contract, output_data)
            return ToolExecutionResult(
                ToolExecutionStatus.SUCCEEDED,
                output_data,
            )
        except TimeoutError:
            return ToolExecutionResult(
                ToolExecutionStatus.FAILED_RETRYABLE,
                None,
                "timeout",
                "TOOL_EXECUTION_TIMEOUT",
            )
        except ToolAdapterTemporaryError:
            return ToolExecutionResult(
                ToolExecutionStatus.FAILED_RETRYABLE,
                None,
                "tool_execution_error",
                "TOOL_ADAPTER_TEMPORARY_ERROR",
            )
        except ToolAdapterPermanentError:
            return ToolExecutionResult(
                ToolExecutionStatus.FAILED_TERMINAL,
                None,
                "tool_execution_error",
                "TOOL_ADAPTER_PERMANENT_ERROR",
            )
        except ToolPolicyError as exception:
            return ToolExecutionResult(
                ToolExecutionStatus.FAILED_TERMINAL,
                None,
                exception.failure_type,
                exception.reason_code,
            )
        except Exception:
            return ToolExecutionResult(
                ToolExecutionStatus.FAILED_TERMINAL,
                None,
                "tool_execution_error",
                "TOOL_ADAPTER_UNEXPECTED_ERROR",
            )


__all__ = [
    "GovernedToolGateway",
    "ToolExecutionResult",
    "ToolExecutionStatus",
    "ToolGateway",
    "ToolInvocation",
]
