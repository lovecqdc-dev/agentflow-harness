package com.agentflow.api.outputschema.dto;

import com.fasterxml.jackson.databind.JsonNode;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;

/**
 * Updates mutable schema content while preserving its tenant identity, code, and version.
 */
public record UpdateOutputSchemaRequest(
        @NotBlank @Size(max = 255) String schemaName,
        @Size(max = 4000) String description,
        @NotNull JsonNode schemaJson
) {
}
