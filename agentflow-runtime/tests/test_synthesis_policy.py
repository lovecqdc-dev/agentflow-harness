import pytest

from app.synthesis.contracts import SynthesisPermanentError
from app.synthesis.policy import SynthesisOutputPolicy


def test_output_matching_agent_schema_is_accepted():
    """最终输出满足 Agent Output Schema 时可以提交。"""
    schema = {
        "type": "object",
        "required": ["answer"],
        "properties": {"answer": {"type": "string"}},
        "additionalProperties": False,
    }

    SynthesisOutputPolicy.validate(schema, {"answer": "ok"})


def test_output_schema_mismatch_returns_stable_reason():
    """校验失败只能暴露稳定原因码，不能把业务值或 JSON 路径带到日志。"""
    schema = {
        "type": "object",
        "required": ["answer"],
        "properties": {"answer": {"type": "string"}},
    }

    with pytest.raises(SynthesisPermanentError) as error:
        SynthesisOutputPolicy.validate(schema, {"answer": 123})

    assert error.value.reason_code == "AGENT_OUTPUT_SCHEMA_MISMATCH"
    assert error.value.failure_type == "schema_invalid"


def test_invalid_output_schema_is_rejected_defensively():
    """Runtime 必须重新校验持久化 Schema，不能信任 API 或历史数据库内容。"""
    with pytest.raises(SynthesisPermanentError) as error:
        SynthesisOutputPolicy.validate(
            {"type": "unknown-json-schema-type"},
            {"answer": "ok"},
        )

    assert error.value.reason_code == "AGENT_OUTPUT_SCHEMA_INVALID"


def test_unresolvable_external_reference_fails_closed():
    """无法解析的外部引用属于非法契约，不能变成 Redis 中无限重试的未分类异常。"""
    with pytest.raises(SynthesisPermanentError) as error:
        SynthesisOutputPolicy.validate(
            {"$ref": "https://schema.invalid.example/not-found.json"},
            {"answer": "ok"},
        )

    assert error.value.reason_code == "AGENT_OUTPUT_SCHEMA_INVALID"
