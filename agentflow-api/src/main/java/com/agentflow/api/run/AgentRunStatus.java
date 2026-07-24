package com.agentflow.api.run;

/**
 * Defines the persisted Agent Run states from the platform state machine. Keeping every state explicit
 * prevents loosely typed status strings from creating transitions that Planner, Executor, or review code
 * cannot govern later.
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
