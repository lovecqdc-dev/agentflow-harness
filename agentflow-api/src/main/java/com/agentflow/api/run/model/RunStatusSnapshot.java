package com.agentflow.api.run.model;

import com.agentflow.api.run.AgentRunStatus;

import java.time.LocalDateTime;

/**
 * 表示 SSE 状态流读取的最小数据库快照。
 *
 * <p>该结构有意排除 user_task、input_json、final_output 和失败详情，
 * 防止高频状态通道逐步演变为敏感执行数据的旁路接口。</p>
 */
public record RunStatusSnapshot(
        String runId,
        AgentRunStatus status,
        Integer currentStepNo,
        LocalDateTime updatedAt
) {
}
