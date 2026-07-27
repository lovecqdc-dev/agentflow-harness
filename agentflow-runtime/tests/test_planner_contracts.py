import pytest
from pydantic import ValidationError

from app.planner.contracts import (
    PlannerPermanentError,
    PlannerTool,
    PlanningContext,
    ProposedPlan,
    validate_plan_policy,
)


def _context(max_steps: int = 3) -> PlanningContext:
    """创建仅暴露一个注册工具的规划上下文。"""
    return PlanningContext(
        tenant_id="default",
        run_id="run_contract_test",
        run_status="PLANNING",
        agent_id=1,
        agent_version="1.0.0",
        user_task="查询企业信息并汇总。",
        input_data={"companyId": "company_001"},
        system_prompt="只能使用已注册工具。",
        model_provider="deepseek",
        model_name="deepseek-chat",
        max_steps=max_steps,
        tools=(
            PlannerTool(
                tool_code="company_profile",
                tool_name="企业信息查询",
                description="按企业标识查询档案。",
                input_schema={"type": "object"},
                output_schema={"type": "object"},
                risk_level="LOW",
                need_human_review=False,
            ),
        ),
    )


def _valid_plan() -> ProposedPlan:
    """返回包含工具调用草稿和最终汇总的合法计划。"""
    return ProposedPlan.model_validate(
        {
            "steps": [
                {
                    "stepType": "TOOL",
                    "stepName": "查询企业档案",
                    "toolCode": "company_profile",
                    "input": {"companyId": "company_001"},
                    "inputSource": "Run input.companyId",
                    "expectedOutput": "企业档案",
                    "required": True,
                    "dependsOn": [],
                },
                {
                    "stepType": "SYNTHESIS",
                    "stepName": "汇总结果",
                    "toolCode": None,
                    "input": {},
                    "inputSource": "步骤 1 的输出",
                    "expectedOutput": "最终答复",
                    "required": True,
                    "dependsOn": [1],
                },
            ]
        }
    )


def test_valid_plan_uses_registered_tool_and_backward_dependencies():
    """合法计划只引用白名单工具，依赖也只指向更早步骤。"""
    validate_plan_policy(_valid_plan(), _context())


@pytest.mark.parametrize(
    ("mutator", "reason_code"),
    [
        (
            lambda payload: payload["steps"][0].update(
                {"toolCode": "unregistered_tool"}
            ),
            "PLANNER_TOOL_NOT_ALLOWED",
        ),
        (
            lambda payload: payload["steps"][0].update({"dependsOn": [1]}),
            "PLANNER_DEPENDENCY_INVALID",
        ),
        (
            lambda payload: payload["steps"].append(
                {
                    "stepType": "TOOL",
                    "stepName": "错误的后置步骤",
                    "toolCode": "company_profile",
                    "input": {},
                    "inputSource": "无",
                    "expectedOutput": "无",
                    "required": True,
                    "dependsOn": [],
                }
            ),
            "PLANNER_SYNTHESIS_NOT_LAST",
        ),
    ],
)
def test_policy_rejects_untrusted_plan_structure(mutator, reason_code):
    """白名单、依赖和最终汇总顺序均由后端校验，不能依赖 Prompt 自律。"""
    payload = _valid_plan().model_dump(by_alias=True)
    mutator(payload)
    plan = ProposedPlan.model_validate(payload)

    with pytest.raises(PlannerPermanentError) as error:
        validate_plan_policy(plan, _context())

    assert error.value.reason_code == reason_code


def test_contract_rejects_unknown_fields_and_ambiguous_step_types():
    """模型增加未知字段或给汇总步骤附带工具时，应在业务校验前直接失败。"""
    payload = _valid_plan().model_dump(by_alias=True)
    payload["unexpected"] = True
    with pytest.raises(ValidationError):
        ProposedPlan.model_validate(payload)

    ambiguous = _valid_plan().model_dump(by_alias=True)
    ambiguous["steps"][1]["toolCode"] = "company_profile"
    with pytest.raises(ValidationError):
        ProposedPlan.model_validate(ambiguous)
