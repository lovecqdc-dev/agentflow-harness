package com.agentflow.api.relation.dto;

import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Positive;

/**
 * Identifies an existing Tool Contract to bind to an existing Agent configuration.
 */
public record BindToolRequest(@NotNull @Positive Long toolId) {
}
