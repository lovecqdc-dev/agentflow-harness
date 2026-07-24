package com.agentflow.api.outputschema.dto;

import com.fasterxml.jackson.databind.JsonNode;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;

/**
 * Validates fields accepted when a tenant registers a reusable final-output schema.
 */
public record CreateOutputSchemaRequest(
        @NotBlank @Size(max = 128) @Pattern(regexp = "[A-Za-z][A-Za-z0-9_-]*") String schemaCode,
        @NotBlank @Size(max = 255) String schemaName,
        @Size(max = 4000) String description,
        @NotNull JsonNode schemaJson
) {
}
