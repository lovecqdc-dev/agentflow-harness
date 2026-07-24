package com.agentflow.api.tool.dto;

import java.util.List;

/**
 * Carries a stable page of Tool Contracts that belong to one authenticated tenant.
 */
public record ToolPageResponse(List<ToolResponse> items, int page, int size, long total) {
}
