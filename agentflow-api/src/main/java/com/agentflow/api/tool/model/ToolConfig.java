package com.agentflow.api.tool.model;

import com.agentflow.api.tool.ToolRiskLevel;
import com.agentflow.api.tool.ToolType;
import com.fasterxml.jackson.databind.JsonNode;

import java.time.LocalDateTime;

/**
 * Represents the tenant-owned Tool Contract persisted in PostgreSQL.
 */
public record ToolConfig(
        long id,
        String tenantId,
        String toolCode,
        String toolName,
        String description,
        ToolType toolType,
        JsonNode inputSchema,
        JsonNode outputSchema,
        ToolRiskLevel riskLevel,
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
}
