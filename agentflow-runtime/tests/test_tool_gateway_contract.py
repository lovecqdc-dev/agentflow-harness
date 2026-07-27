from app.tools.gateway import (
    ToolExecutionResult,
    ToolExecutionStatus,
    ToolInvocation,
)


def test_tool_gateway_contract_keeps_governance_context_and_explicit_status():
    """工具意图必须携带租户、Run、步骤和幂等键，结果状态不能使用任意字符串。"""
    invocation = ToolInvocation(
        tenant_id="default",
        run_id="run_gateway_contract",
        step_no=1,
        tool_code="company_profile",
        input_data={"companyId": "company_001"},
        idempotency_key="run_gateway_contract:1:1",
    )
    result = ToolExecutionResult(
        status=ToolExecutionStatus.WAITING_REVIEW,
        output_data=None,
    )

    assert invocation.tenant_id == "default"
    assert invocation.idempotency_key == "run_gateway_contract:1:1"
    assert result.status == ToolExecutionStatus.WAITING_REVIEW
