package com.agentflow.api.run;

import com.agentflow.api.common.RunStatusInvalidException;
import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatCode;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

/**
 * 验证代码中的可执行状态图与 docs/05-state-machine.md 保持一致。
 */
class AgentRunStateMachineTests {
    private final AgentRunStateMachine stateMachine = new AgentRunStateMachine();

    /**
     * 验证典型生命周期路径和文档定义的全部终态。
     */
    @Test
    void acceptsDocumentedTransitionsAndRecognizesTerminalStates() {
        assertThatCode(() -> stateMachine.requireTransition(AgentRunStatus.CREATED, AgentRunStatus.QUEUED))
                .doesNotThrowAnyException();
        assertThatCode(() -> stateMachine.requireTransition(AgentRunStatus.QUEUED, AgentRunStatus.PLANNING))
                .doesNotThrowAnyException();
        assertThatCode(() -> stateMachine.requireTransition(AgentRunStatus.RUNNING, AgentRunStatus.WAITING_REVIEW))
                .doesNotThrowAnyException();
        assertThatCode(() -> stateMachine.requireTransition(AgentRunStatus.CANCELING, AgentRunStatus.CANCELED))
                .doesNotThrowAnyException();

        assertThat(stateMachine.isTerminal(AgentRunStatus.SUCCEEDED)).isTrue();
        assertThat(stateMachine.isTerminal(AgentRunStatus.FAILED)).isTrue();
        assertThat(stateMachine.isTerminal(AgentRunStatus.CANCELED)).isTrue();
        assertThat(stateMachine.isTerminal(AgentRunStatus.TIMEOUT)).isTrue();
        assertThat(stateMachine.isTerminal(AgentRunStatus.RUNNING)).isFalse();
    }

    /**
     * 验证跨级状态流转和从终态继续流转都会被拒绝。
     */
    @Test
    void rejectsUndocumentedAndTerminalTransitions() {
        assertThatThrownBy(() -> stateMachine.requireTransition(
                AgentRunStatus.QUEUED, AgentRunStatus.RUNNING
        )).isInstanceOf(RunStatusInvalidException.class)
                .hasMessageContaining("QUEUED")
                .hasMessageContaining("RUNNING");
        assertThatThrownBy(() -> stateMachine.requireTransition(
                AgentRunStatus.SUCCEEDED, AgentRunStatus.RUNNING
        )).isInstanceOf(RunStatusInvalidException.class);
    }
}
