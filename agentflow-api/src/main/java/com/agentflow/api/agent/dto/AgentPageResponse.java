package com.agentflow.api.agent.dto;

import java.util.List;

/**
 * Carries a stable page of tenant-filtered Agent configurations.
 */
public record AgentPageResponse(List<AgentResponse> items, int page, int size, long total) {
}
