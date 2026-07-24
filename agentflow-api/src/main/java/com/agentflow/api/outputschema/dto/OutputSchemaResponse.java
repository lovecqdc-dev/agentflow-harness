package com.agentflow.api.outputschema.dto;

import com.agentflow.api.outputschema.model.OutputSchema;
import com.fasterxml.jackson.databind.JsonNode;

import java.time.LocalDateTime;

/**
 * Exposes a schema contract without returning its persisted tenant identifier to the client.
 */
public record OutputSchemaResponse(long id, String schemaCode, String schemaName, String description,
                                   JsonNode schemaJson, boolean enabled, String version,
                                   LocalDateTime createdAt, LocalDateTime updatedAt) {
    /** Converts the tenant-scoped persistence record to the public API contract. */
    public static OutputSchemaResponse from(OutputSchema schema) {
        return new OutputSchemaResponse(schema.id(), schema.schemaCode(), schema.schemaName(), schema.description(),
                schema.schemaJson(), schema.enabled(), schema.version(), schema.createdAt(), schema.updatedAt());
    }
}
