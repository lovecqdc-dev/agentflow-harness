package com.agentflow.api.run.dto;

import com.fasterxml.jackson.databind.JsonNode;

import java.time.LocalDateTime;

/**
 * 返回不可变 AgentState 快照。Runtime 契约保证 state 只含调度集合和 Tool Call 引用，
 * 不复制用户任务、Prompt、工具原始输入输出或凭据。
 *
 * @param snapshotId 一次状态转换的确定性快照标识
 * @param snapshotVersion AgentState JSON 契约版本
 * @param stepNo 产生该快照的步骤编号，没有具体步骤时为 null
 * @param snapshotType 快照对应的稳定生命周期类型
 * @param state 经过结构化解析的安全 AgentState
 * @param createdAt 快照创建时间
 */
public record AgentStateSnapshotResponse(
        String snapshotId,
        int snapshotVersion,
        Integer stepNo,
        String snapshotType,
        JsonNode state,
        LocalDateTime createdAt
) {
}
