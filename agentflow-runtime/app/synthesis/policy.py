from typing import Any

from jsonschema import ValidationError
from jsonschema.exceptions import SchemaError
from jsonschema.validators import validator_for

from app.synthesis.contracts import SynthesisPermanentError


class SynthesisOutputPolicy:
    """集中校验 Agent 最终输出 Schema 和模型返回对象。"""

    @classmethod
    def validate(
        cls,
        output_schema: dict[str, Any] | None,
        output_data: dict[str, Any],
    ) -> None:
        """
        校验最终业务输出。

        未配置 Output Schema 时仍要求对象类型；配置后同时检查 Schema 文档本身和实例，且只向上层
        暴露稳定原因码，不泄漏业务值或具体校验路径。
        """
        if not isinstance(output_data, dict):
            raise SynthesisPermanentError("SYNTHESIS_OUTPUT_NOT_OBJECT")
        if output_schema is None:
            return
        if not isinstance(output_schema, dict):
            raise SynthesisPermanentError("AGENT_OUTPUT_SCHEMA_INVALID")
        try:
            validator_class = validator_for(output_schema)
            validator_class.check_schema(output_schema)
            validator = validator_class(output_schema)
        except (SchemaError, TypeError, ValueError) as exception:
            raise SynthesisPermanentError(
                "AGENT_OUTPUT_SCHEMA_INVALID",
                "schema_invalid",
            ) from exception
        try:
            validator.validate(output_data)
        except ValidationError as exception:
            raise SynthesisPermanentError(
                "AGENT_OUTPUT_SCHEMA_MISMATCH",
                "schema_invalid",
            ) from exception
        except Exception as exception:
            # 无法解析的外部 $ref 等运行期 Schema 问题也必须失败关闭，不能无限保留 Redis 消息。
            raise SynthesisPermanentError(
                "AGENT_OUTPUT_SCHEMA_INVALID",
                "schema_invalid",
            ) from exception
