package com.agentflow.api.run.dto;

import com.fasterxml.jackson.databind.JsonNode;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Positive;
import jakarta.validation.constraints.Size;

/**
 * Validates fields a caller may supply when submitting an asynchronous Agent Run. Tenant and user identity
 * are deliberately omitted because both must come from the validated JWT context rather than the request.
 */
public record CreateAgentRunRequest(
        @Positive long agentId,
        @NotBlank @Size(max = 20_000) String userTask,
        @Size(max = 128) String taskType,
        JsonNode input
) {
}
