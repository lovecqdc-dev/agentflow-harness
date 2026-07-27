package com.agentflow.api.run.dto;

import com.agentflow.api.run.model.AgentRun;

import java.time.LocalDateTime;

/**
 * 返回安全的 Run 元数据，不回显可能包含业务敏感信息的任务文本或输入数据。
 */
public record AgentRunResponse(
        String runId,
        long agentId,
        String agentVersion,
        String status,
        Integer currentStepNo,
        LocalDateTime createdAt,
        LocalDateTime updatedAt
) {
    /** 将持久化记录转换为 API 响应，同时隐藏租户字段和用户提交的任务内容。 */
    public static AgentRunResponse from(AgentRun run) {
        return new AgentRunResponse(
                run.runId(),
                run.agentId(),
                run.agentVersion(),
                run.status().name(),
                run.currentStepNo(),
                run.createdAt(),
                run.updatedAt()
        );
    }
}
