package com.agentflow.api.run.model;

import com.agentflow.api.run.AgentRunStatus;
import com.fasterxml.jackson.databind.JsonNode;

import java.time.LocalDateTime;

/**
 * Captures the tenant-owned, immutable creation snapshot for one asynchronous Agent execution request.
 * Runtime execution fields remain nullable until later Planner and Executor tasks advance the state machine.
 */
public record AgentRun(
        long id,
        String tenantId,
        String runId,
        long agentId,
        String agentVersion,
        String userId,
        String userTask,
        String taskType,
        JsonNode input,
        AgentRunStatus status,
        LocalDateTime createdAt,
        LocalDateTime updatedAt
) {
}
