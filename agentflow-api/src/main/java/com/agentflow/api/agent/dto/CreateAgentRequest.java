package com.agentflow.api.agent.dto;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Positive;
import jakarta.validation.constraints.Size;

/**
 * Validates fields allowed when a tenant creates a new Agent configuration.
 */
public record CreateAgentRequest(
        @NotBlank @Size(max = 128) @Pattern(regexp = "[A-Za-z][A-Za-z0-9_-]*") String agentCode,
        @NotBlank @Size(max = 255) String agentName,
        @Size(max = 4000) String description,
        @NotBlank @Size(max = 20000) String systemPrompt,
        @NotBlank @Size(max = 64) String modelProvider,
        @NotBlank @Size(max = 128) String modelName,
        @Positive Long outputSchemaId,
        Boolean memoryEnabled,
        Boolean humanReviewEnabled,
        @Min(1) @Max(100) Integer maxSteps
) {
    /**
     * Applies the documented default when memory behavior is not configured explicitly.
     */
    public boolean memoryEnabledOrDefault() {
        return Boolean.TRUE.equals(memoryEnabled);
    }

    /**
     * Applies the documented default when human review behavior is not configured explicitly.
     */
    public boolean humanReviewEnabledOrDefault() {
        return Boolean.TRUE.equals(humanReviewEnabled);
    }

    /**
     * Applies the database default while keeping the maximum step count bounded by validation.
     */
    public int maxStepsOrDefault() {
        return maxSteps == null ? 8 : maxSteps;
    }
}
