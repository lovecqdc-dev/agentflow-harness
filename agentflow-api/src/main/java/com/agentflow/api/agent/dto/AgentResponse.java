package com.agentflow.api.agent.dto;

import com.agentflow.api.agent.model.AgentConfig;

import java.time.LocalDateTime;

/**
 * Exposes a tenant-scoped Agent configuration through the unified API response envelope.
 */
public record AgentResponse(
        long id,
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
        String status,
        String version,
        String createdBy,
        LocalDateTime createdAt,
        String updatedBy,
        LocalDateTime updatedAt
) {
    /**
     * Removes tenant persistence details because the tenant is derived from the authenticated request context.
     */
    public static AgentResponse from(AgentConfig agent) {
        return new AgentResponse(
                agent.id(),
                agent.agentCode(),
                agent.agentName(),
                agent.description(),
                agent.systemPrompt(),
                agent.modelProvider(),
                agent.modelName(),
                agent.outputSchemaId(),
                agent.memoryEnabled(),
                agent.humanReviewEnabled(),
                agent.maxSteps(),
                agent.status().name(),
                agent.version(),
                agent.createdBy(),
                agent.createdAt(),
                agent.updatedBy(),
                agent.updatedAt()
        );
    }
}
