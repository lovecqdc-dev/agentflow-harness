import pytest

from app.tools.models import ToolContract
from app.tools.policy import ToolGatewayPolicy, ToolPolicyError


def _contract(**overrides) -> ToolContract:
    """创建低风险、只读且可自动执行的测试 Tool Contract。"""
    values = {
        "tool_id": 1,
        "tool_code": "company_profile",
        "tool_version": "1.0.0",
        "tool_type": "RETRIEVAL",
        "input_schema": {
            "type": "object",
            "required": ["companyId"],
            "properties": {"companyId": {"type": "string"}},
            "additionalProperties": False,
        },
        "output_schema": {
            "type": "object",
            "required": ["name"],
            "properties": {"name": {"type": "string"}},
            "additionalProperties": False,
        },
        "risk_level": "LOW",
        "timeout_seconds": 10,
        "retry_count": 1,
        "need_human_review": False,
        "idempotent": True,
        "side_effect": False,
    }
    values.update(overrides)
    return ToolContract(**values)


def test_policy_validates_contract_input_and_output():
    """合法契约及其输入输出应通过同一套 JSON Schema 规则。"""
    policy = ToolGatewayPolicy(max_timeout_seconds=30)
    contract = _contract()

    policy.validate_contract(contract)
    policy.validate_input(contract, {"companyId": "company_001"})
    policy.validate_output(contract, {"name": "AgentFlow"})


def test_policy_rejects_invalid_schema_and_untrusted_values():
    """非法 Schema、非法参数和非法输出都必须返回稳定原因码。"""
    policy = ToolGatewayPolicy()

    with pytest.raises(ToolPolicyError) as schema_error:
        policy.validate_contract(_contract(input_schema={"type": "unknown"}))
    assert schema_error.value.failure_type == "tool_contract_invalid"

    with pytest.raises(ToolPolicyError) as input_error:
        policy.validate_input(_contract(), {"unexpected": True})
    assert input_error.value.reason_code == "TOOL_ARGUMENTS_SCHEMA_INVALID"
    assert input_error.value.failure_type == "invalid_tool_arguments"

    with pytest.raises(ToolPolicyError) as output_error:
        policy.validate_output(_contract(), {"name": 123})
    assert output_error.value.failure_type == "tool_output_invalid"


def test_policy_blocks_high_risk_and_non_idempotent_side_effects_for_review():
    """高风险或非幂等副作用工具不能进入当前自动执行路径。"""
    policy = ToolGatewayPolicy()

    assert policy.requires_review(_contract(risk_level="HIGH")) is True
    assert (
        policy.requires_review(
            _contract(
                risk_level="MEDIUM",
                idempotent=False,
                side_effect=True,
            )
        )
        is True
    )
    assert policy.requires_review(_contract()) is False


def test_direct_final_output_must_match_agent_business_schema():
    """最后一个 Tool 输出不能绕过 Agent 配置的业务 Output Schema。"""
    policy = ToolGatewayPolicy()
    schema = {
        "type": "object",
        "required": ["decision"],
        "properties": {"decision": {"type": "string"}},
    }

    policy.validate_business_output(schema, {"decision": "APPROVED"})
    with pytest.raises(ToolPolicyError) as error:
        policy.validate_business_output(schema, {"name": "AgentFlow"})

    assert error.value.failure_type == "schema_invalid"
