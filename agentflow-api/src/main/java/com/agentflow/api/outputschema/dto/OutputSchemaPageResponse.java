package com.agentflow.api.outputschema.dto;

import java.util.List;

/** Carries a stable page of schemas visible to one tenant. */
public record OutputSchemaPageResponse(List<OutputSchemaResponse> items, int page, int size, long total) {
}
