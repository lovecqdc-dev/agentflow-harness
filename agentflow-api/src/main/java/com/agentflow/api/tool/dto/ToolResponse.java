package com.agentflow.api.tool.dto;

import com.agentflow.api.tool.model.ToolConfig;
import com.fasterxml.jackson.databind.JsonNode;

import java.time.LocalDateTime;

/**
 * Exposes a Tool Contract without leaking tenant persistence details into client-controlled payloads.
 */
public record ToolResponse(
        long id,
        String toolCode,
        String toolName,
        String description,
        String toolType,
        JsonNode inputSchema,
        JsonNode outputSchema,
        String riskLevel,
        int timeoutSeconds,
        int retryCount,
        boolean needHumanReview,
        boolean idempotent,
        boolean sideEffect,
        boolean enabled,
        String version,
        LocalDateTime createdAt,
        LocalDateTime updatedAt
) {
    /**
     * Converts the persistence model to the response contract while deriving tenant ownership from authentication.
     */
    public static ToolResponse from(ToolConfig tool) {
        return new ToolResponse(
                tool.id(),
                tool.toolCode(),
                tool.toolName(),
                tool.description(),
                tool.toolType().name(),
                tool.inputSchema(),
                tool.outputSchema(),
                tool.riskLevel().name(),
                tool.timeoutSeconds(),
                tool.retryCount(),
                tool.needHumanReview(),
                tool.idempotent(),
                tool.sideEffect(),
                tool.enabled(),
                tool.version(),
                tool.createdAt(),
                tool.updatedAt()
        );
    }
}
