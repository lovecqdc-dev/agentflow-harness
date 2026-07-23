package com.agentflow.api.agent;

/**
 * Defines the persisted lifecycle states for an Agent configuration.
 */
public enum AgentStatus {
    DRAFT,
    TESTING,
    PUBLISHED,
    DISABLED,
    ARCHIVED
}
