package com.agentflow.api.outputschema.model;

import com.fasterxml.jackson.databind.JsonNode;

import java.time.LocalDateTime;

/**
 * Represents a tenant-owned JSON Schema that can be selected as an Agent's expected final-output contract.
 */
public record OutputSchema(long id, String tenantId, String schemaCode, String schemaName, String description,
                           JsonNode schemaJson, boolean enabled, String version,
                           LocalDateTime createdAt, LocalDateTime updatedAt) {
}
