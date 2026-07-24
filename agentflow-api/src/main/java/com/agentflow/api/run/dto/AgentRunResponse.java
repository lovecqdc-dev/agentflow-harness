package com.agentflow.api.run.dto;

import com.agentflow.api.run.model.AgentRun;

import java.time.LocalDateTime;

/**
 * Returns safe Run metadata without echoing the submitted task or input, which may contain business-sensitive data.
 */
public record AgentRunResponse(
        String runId,
        long agentId,
        String agentVersion,
        String status,
        LocalDateTime createdAt,
        LocalDateTime updatedAt
) {
    /** Maps the persistence record to the API response while withholding tenant and user-owned task content. */
    public static AgentRunResponse from(AgentRun run) {
        return new AgentRunResponse(
                run.runId(),
                run.agentId(),
                run.agentVersion(),
                run.status().name(),
                run.createdAt(),
                run.updatedAt()
        );
    }
}
