package com.agentflow.api.tool.dto;

import com.agentflow.api.tool.ToolRiskLevel;
import com.agentflow.api.tool.ToolType;
import com.fasterxml.jackson.databind.JsonNode;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;

/**
 * Validates the fields accepted when a tenant registers an initial Tool Contract.
 */
public record CreateToolRequest(
        @NotBlank @Size(max = 128) @Pattern(regexp = "[A-Za-z][A-Za-z0-9_-]*") String toolCode,
        @NotBlank @Size(max = 255) String toolName,
        @Size(max = 4000) String description,
        @NotNull ToolType toolType,
        @NotNull JsonNode inputSchema,
        @NotNull JsonNode outputSchema,
        @NotNull ToolRiskLevel riskLevel,
        @Min(1) @Max(600) Integer timeoutSeconds,
        @Min(0) @Max(5) Integer retryCount,
        Boolean needHumanReview,
        Boolean idempotent,
        Boolean sideEffect
) {
    /**
     * Uses the Tool Contract database default when an API client omits the timeout.
     */
    public int timeoutSecondsOrDefault() {
        return timeoutSeconds == null ? 30 : timeoutSeconds;
    }

    /**
     * Uses a no-retry default until a caller explicitly configures retry behavior.
     */
    public int retryCountOrDefault() {
        return retryCount == null ? 0 : retryCount;
    }

    /**
     * Treats an unspecified review flag as false before the service applies mandatory risk policy.
     */
    public boolean needHumanReviewOrDefault() {
        return Boolean.TRUE.equals(needHumanReview);
    }

    /**
     * Marks read-only-style Tool Contracts idempotent unless their owner states otherwise.
     */
    public boolean idempotentOrDefault() {
        return idempotent == null || idempotent;
    }

    /**
     * Requires clients to state side effects explicitly because this field influences risk governance.
     */
    public boolean sideEffectOrDefault() {
        return Boolean.TRUE.equals(sideEffect);
    }
}
