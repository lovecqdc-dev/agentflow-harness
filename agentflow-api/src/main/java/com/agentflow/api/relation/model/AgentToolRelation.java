package com.agentflow.api.relation.model;

import java.time.LocalDateTime;

/**
 * Represents one tenant-owned availability binding between an Agent configuration and a Tool Contract.
 */
public record AgentToolRelation(
        long id,
        String tenantId,
        long agentId,
        long toolId,
        boolean enabled,
        LocalDateTime createdAt,
        LocalDateTime updatedAt
) {
}
