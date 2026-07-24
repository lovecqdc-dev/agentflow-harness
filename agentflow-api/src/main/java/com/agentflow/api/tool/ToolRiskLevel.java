package com.agentflow.api.tool;

/**
 * Defines the persisted risk classification used by Tool Contract governance.
 */
public enum ToolRiskLevel {
    LOW,
    MEDIUM,
    HIGH,
    CRITICAL;

    /**
     * Keeps the documented review baseline in backend code so a client cannot silently lower it.
     */
    public boolean requiresHumanReview() {
        return this == HIGH || this == CRITICAL;
    }
}
