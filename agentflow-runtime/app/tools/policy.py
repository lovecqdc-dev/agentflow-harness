from typing import Any

from jsonschema import ValidationError
from jsonschema.exceptions import SchemaError
from jsonschema.validators import validator_for

from app.tools.models import ToolContract


class ToolPolicyError(RuntimeError):
    """表示 Tool Gateway 可以安全持久化的治理拒绝。"""

    def __init__(self, reason_code: str, failure_type: str):
        """保存可持久化的失败分类和原因码，不保留可能包含业务值的校验异常正文。"""
        super().__init__(reason_code)
        self.reason_code = reason_code
        self.failure_type = failure_type


class ToolGatewayPolicy:
    """集中执行不依赖具体适配器的 Tool Contract 和 JSON Schema 策略。"""

    _TOOL_TYPES = frozenset(
        {
            "RETRIEVAL",
            "READ_DB",
            "RULE_CHECK",
            "FILE_GENERATE",
            "HTTP_CALL",
            "WRITE_DB",
            "EMAIL_SEND",
            "DELETE_ACTION",
            "HUMAN_REVIEW",
        }
    )
    _RISK_LEVELS = frozenset({"LOW", "MEDIUM", "HIGH", "CRITICAL"})

    def __init__(self, max_timeout_seconds: int = 60):
        """设置部署级工具超时上限，防止单个 Tool Contract 无限扩大执行窗口。"""
        self._max_timeout_seconds = max_timeout_seconds

    def validate_contract(self, contract: ToolContract) -> None:
        """
        防御性检查数据库中的 Tool Contract。

        API 创建时已经校验过一次，但 Runtime 不能信任历史数据、人工 SQL 修改或旧版本写入。
        """
        if contract.tool_type not in self._TOOL_TYPES:
            raise ToolPolicyError("TOOL_TYPE_INVALID", "tool_contract_invalid")
        if contract.risk_level not in self._RISK_LEVELS:
            raise ToolPolicyError("TOOL_RISK_LEVEL_INVALID", "tool_contract_invalid")
        if not 1 <= contract.timeout_seconds <= self._max_timeout_seconds:
            raise ToolPolicyError("TOOL_TIMEOUT_INVALID", "tool_contract_invalid")
        if not 0 <= contract.retry_count <= 10:
            raise ToolPolicyError("TOOL_RETRY_COUNT_INVALID", "tool_contract_invalid")
        if contract.risk_level == "LOW" and contract.side_effect:
            raise ToolPolicyError(
                "LOW_RISK_SIDE_EFFECT_FORBIDDEN",
                "tool_contract_invalid",
            )
        self._validator(contract.input_schema, "TOOL_INPUT_SCHEMA_INVALID")
        self._validator(contract.output_schema, "TOOL_OUTPUT_SCHEMA_INVALID")

    def validate_input(
        self,
        contract: ToolContract,
        input_data: dict[str, Any],
    ) -> None:
        """在任何适配器执行前，使用 Tool Contract 校验持久化参数草稿。"""
        self._validate_instance(
            contract.input_schema,
            input_data,
            "TOOL_ARGUMENTS_SCHEMA_INVALID",
            "invalid_tool_arguments",
        )

    def validate_output(
        self,
        contract: ToolContract,
        output_data: dict[str, Any],
    ) -> None:
        """在结果进入步骤状态和 AgentState 前校验工具输出。"""
        self._validate_instance(
            contract.output_schema,
            output_data,
            "TOOL_OUTPUT_SCHEMA_MISMATCH",
            "tool_output_invalid",
        )

    def validate_business_output(
        self,
        output_schema: dict[str, Any],
        output_data: dict[str, Any],
    ) -> None:
        """
        当工具步骤将直接结束 Run 时，额外校验 Agent 配置声明的业务输出契约。

        这不是 SYNTHESIS 实现，只用于防止最后一个工具输出绕过已配置的 Output Schema。
        """
        self._validate_instance(
            output_schema,
            output_data,
            "AGENT_OUTPUT_SCHEMA_MISMATCH",
            "schema_invalid",
        )

    @staticmethod
    def requires_review(contract: ToolContract) -> bool:
        """
        根据后端策略决定是否阻断自动执行。

        HIGH、CRITICAL、显式要求审核以及非幂等副作用调用都不能在当前自动执行链路中运行。
        """
        return (
            contract.need_human_review
            or contract.risk_level in {"HIGH", "CRITICAL"}
            or (contract.side_effect and not contract.idempotent)
            or contract.tool_type == "HUMAN_REVIEW"
        )

    @staticmethod
    def _validator(schema: dict[str, Any], reason_code: str):
        """选择 Schema 声明对应的 validator，并拒绝非法 Schema 文档。"""
        if not isinstance(schema, dict):
            raise ToolPolicyError(reason_code, "tool_contract_invalid")
        try:
            validator_class = validator_for(schema)
            validator_class.check_schema(schema)
            return validator_class(schema)
        except (SchemaError, TypeError, ValueError) as exception:
            raise ToolPolicyError(
                reason_code,
                "tool_contract_invalid",
            ) from exception

    @classmethod
    def _validate_instance(
        cls,
        schema: dict[str, Any],
        value: dict[str, Any],
        reason_code: str,
        failure_type: str,
    ) -> None:
        """只向上层返回稳定原因码，避免把业务值或 Schema 路径写入日志。"""
        try:
            cls._validator(schema, reason_code).validate(value)
        except ValidationError as exception:
            raise ToolPolicyError(reason_code, failure_type) from exception
