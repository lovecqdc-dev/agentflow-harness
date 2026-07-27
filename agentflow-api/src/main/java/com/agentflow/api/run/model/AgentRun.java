package com.agentflow.api.run.model;

import com.agentflow.api.run.AgentRunStatus;
import com.fasterxml.jackson.databind.JsonNode;

import java.time.LocalDateTime;

/**
 * 保存一次异步 Agent 执行请求所属租户的不可变创建快照。
 * 在后续 Planner 和 Executor 推进状态机之前，Runtime 执行字段保持可空。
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
        Integer currentStepNo,
        AgentRunStatus status,
        LocalDateTime createdAt,
        LocalDateTime updatedAt
) {
}
