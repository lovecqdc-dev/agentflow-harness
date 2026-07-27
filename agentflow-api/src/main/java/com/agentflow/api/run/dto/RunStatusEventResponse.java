package com.agentflow.api.run.dto;

import com.agentflow.api.run.model.RunStatusSnapshot;

import java.time.LocalDateTime;

/**
 * SSE 事件公开的稳定数据契约。terminal 由服务端状态机计算，
 * 前端不需要复制一份可能漂移的终态判断规则。
 */
public record RunStatusEventResponse(
        String runId,
        String status,
        Integer currentStepNo,
        LocalDateTime updatedAt,
        boolean terminal
) {
    /** 将最小持久化快照转换为不含敏感字段的公开事件。 */
    public static RunStatusEventResponse from(RunStatusSnapshot snapshot, boolean terminal) {
        return new RunStatusEventResponse(
                snapshot.runId(),
                snapshot.status().name(),
                snapshot.currentStepNo(),
                snapshot.updatedAt(),
                terminal
        );
    }
}
