package com.agentflow.api.agent.dto;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Positive;
import jakarta.validation.constraints.Size;

/**
 * Validates mutable Agent configuration fields while keeping the Agent code immutable.
 */
public record UpdateAgentRequest(
        @NotBlank @Size(max = 255) String agentName,
        @Size(max = 4000) String description,
        @NotBlank @Size(max = 20000) String systemPrompt,
        @NotBlank @Size(max = 64) String modelProvider,
        @NotBlank @Size(max = 128) String modelName,
        @Positive Long outputSchemaId,
        boolean memoryEnabled,
        boolean humanReviewEnabled,
        @Min(1) @Max(100) int maxSteps
) {
}
