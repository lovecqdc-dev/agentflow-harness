package com.agentflow.api.agent.model;

import com.agentflow.api.agent.AgentStatus;

import java.time.LocalDateTime;

/**
 * Represents the tenant-owned Agent configuration persisted in PostgreSQL.
 */
public record AgentConfig(
        long id,
        String tenantId,
        String agentCode,
        String agentName,
        String description,
        String systemPrompt,
        String modelProvider,
        String modelName,
        Long outputSchemaId,
        boolean memoryEnabled,
        boolean humanReviewEnabled,
        int maxSteps,
        AgentStatus status,
        String version,
        String createdBy,
        LocalDateTime createdAt,
        String updatedBy,
        LocalDateTime updatedAt
) {
}
