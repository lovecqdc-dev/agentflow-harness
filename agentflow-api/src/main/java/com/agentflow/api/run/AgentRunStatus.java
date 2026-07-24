package com.agentflow.api.run;

/**
 * 定义平台状态机中需要持久化的 Agent Run 状态。显式枚举每个状态可以避免使用松散字符串，
 * 从而防止产生 Planner、Executor 或审核代码无法治理的状态流转。
 */
public enum AgentRunStatus {
    CREATED,
    QUEUED,
    PLANNING,
    PLAN_READY,
    RUNNING,
    WAITING_INPUT,
    WAITING_REVIEW,
    PAUSED,
    SUCCEEDED,
    PARTIAL_SUCCEEDED,
    FAILED,
    CANCELING,
    CANCELED,
    TIMEOUT
}
