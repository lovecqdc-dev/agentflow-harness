package com.agentflow.api.run;

import com.agentflow.api.common.RunStatusInvalidException;
import org.springframework.stereotype.Component;

import java.util.EnumMap;
import java.util.EnumSet;
import java.util.Map;
import java.util.Set;

/**
 * 集中定义 Agent Run 的全部合法状态流转。
 *
 * <p>将状态图固化在后端代码中，可以避免调用方、Runtime 回调和未来控制接口各自定义状态变化。
 * 状态机只负责校验规则；Repository 仍使用“预期当前状态”作为更新条件，
 * 防止并发工作线程同时推进同一个 Run。</p>
 */
@Component
public class AgentRunStateMachine {
    private static final Map<AgentRunStatus, Set<AgentRunStatus>> ALLOWED_TRANSITIONS = buildTransitions();

    /**
     * 在执行数据库更新之前拒绝文档未定义的状态流转。
     */
    public void requireTransition(AgentRunStatus current, AgentRunStatus target) {
        Set<AgentRunStatus> targets = ALLOWED_TRANSITIONS.getOrDefault(current, Set.of());
        if (!targets.contains(target)) {
            throw new RunStatusInvalidException(
                    "Run status cannot transition from " + current.name() + " to " + target.name() + "."
            );
        }
    }

    /**
     * 判断执行是否已经永久结束；终态 Run 不允许工作线程继续恢复执行。
     */
    public boolean isTerminal(AgentRunStatus status) {
        return status == AgentRunStatus.SUCCEEDED
                || status == AgentRunStatus.FAILED
                || status == AgentRunStatus.CANCELED
                || status == AgentRunStatus.TIMEOUT;
    }

    /**
     * 根据 docs/05-state-machine.md 构建合法状态图。使用枚举集合可以在评审时清楚发现
     * 遗漏或意外增加的流转，同时避免使用缺少类型约束的字符串比较。
     */
    private static Map<AgentRunStatus, Set<AgentRunStatus>> buildTransitions() {
        Map<AgentRunStatus, Set<AgentRunStatus>> transitions = new EnumMap<>(AgentRunStatus.class);
        transitions.put(AgentRunStatus.CREATED, EnumSet.of(AgentRunStatus.QUEUED));
        transitions.put(AgentRunStatus.QUEUED, EnumSet.of(AgentRunStatus.PLANNING));
        transitions.put(AgentRunStatus.PLANNING, EnumSet.of(AgentRunStatus.PLAN_READY, AgentRunStatus.FAILED));
        transitions.put(AgentRunStatus.PLAN_READY, EnumSet.of(AgentRunStatus.RUNNING));
        transitions.put(AgentRunStatus.RUNNING, EnumSet.of(
                AgentRunStatus.WAITING_INPUT,
                AgentRunStatus.WAITING_REVIEW,
                AgentRunStatus.PAUSED,
                AgentRunStatus.SUCCEEDED,
                AgentRunStatus.PARTIAL_SUCCEEDED,
                AgentRunStatus.FAILED,
                AgentRunStatus.CANCELING,
                AgentRunStatus.TIMEOUT
        ));
        transitions.put(AgentRunStatus.WAITING_INPUT, EnumSet.of(AgentRunStatus.RUNNING));
        transitions.put(AgentRunStatus.WAITING_REVIEW,
                EnumSet.of(AgentRunStatus.RUNNING, AgentRunStatus.FAILED, AgentRunStatus.CANCELING));
        transitions.put(AgentRunStatus.PAUSED, EnumSet.of(AgentRunStatus.RUNNING, AgentRunStatus.CANCELING));
        transitions.put(AgentRunStatus.CANCELING, EnumSet.of(AgentRunStatus.CANCELED));
        return Map.copyOf(transitions);
    }
}
