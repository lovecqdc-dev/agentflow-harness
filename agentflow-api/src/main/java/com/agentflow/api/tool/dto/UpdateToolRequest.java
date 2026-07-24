package com.agentflow.api.tool.dto;

import com.agentflow.api.tool.ToolRiskLevel;
import com.agentflow.api.tool.ToolType;
import com.fasterxml.jackson.databind.JsonNode;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;

/**
 * Validates mutable Tool Contract fields while keeping its code and version immutable.
 */
public record UpdateToolRequest(
        @NotBlank @Size(max = 255) String toolName,
        @Size(max = 4000) String description,
        @NotNull ToolType toolType,
        @NotNull JsonNode inputSchema,
        @NotNull JsonNode outputSchema,
        @NotNull ToolRiskLevel riskLevel,
        @NotNull @Min(1) @Max(600) Integer timeoutSeconds,
        @NotNull @Min(0) @Max(5) Integer retryCount,
        @NotNull Boolean needHumanReview,
        @NotNull Boolean idempotent,
        @NotNull Boolean sideEffect
) {
}
