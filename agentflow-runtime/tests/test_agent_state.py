import pytest
from pydantic import ValidationError

from app.state.models import AgentState


def test_initial_agent_state_uses_stable_camel_case_contract():
    """首次快照应只包含执行调度信息，并以稳定 camelCase JSON 持久化。"""
    state = AgentState(
        currentStepNo=1,
        readyStepNos=[1, 2],
        pendingStepNos=[3],
    )

    assert state.model_dump(by_alias=True) == {
        "schemaVersion": "1.0",
        "runStatus": "RUNNING",
        "currentStepNo": 1,
        "readyStepNos": [1, 2],
        "runningStepNos": [],
        "pendingStepNos": [3],
        "waitingReviewStepNos": [],
        "retryableStepNos": [],
        "completedStepNos": [],
        "failedStepNos": [],
        "outputs": {},
    }


def test_agent_state_rejects_unknown_fields_and_invalid_current_step():
    """快照不能静默接受未知状态字段或无效步骤编号。"""
    with pytest.raises(ValidationError):
        AgentState(
            currentStepNo=0,
            readyStepNos=[],
            pendingStepNos=[],
            untrustedField=True,
        )


def test_agent_state_rejects_overlapping_or_duplicate_step_sets():
    """同一步骤不能同时处于 READY 和 PENDING，也不能在单个集合中重复。"""
    with pytest.raises(ValidationError):
        AgentState(
            currentStepNo=1,
            readyStepNos=[1, 1],
            pendingStepNos=[],
        )

    with pytest.raises(ValidationError):
        AgentState(
            currentStepNo=1,
            readyStepNos=[1],
            pendingStepNos=[1],
        )
