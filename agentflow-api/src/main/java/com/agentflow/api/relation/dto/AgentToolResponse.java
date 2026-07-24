package com.agentflow.api.relation.dto;

import java.time.LocalDateTime;

/**
 * Exposes relationship state plus safe Tool Contract identity fields needed to configure an Agent.
 */
public record AgentToolResponse(
        long id,
        long agentId,
        long toolId,
        String toolCode,
        String toolName,
        String toolType,
        String riskLevel,
        boolean toolEnabled,
        boolean enabled,
        LocalDateTime createdAt,
        LocalDateTime updatedAt
) {
}
