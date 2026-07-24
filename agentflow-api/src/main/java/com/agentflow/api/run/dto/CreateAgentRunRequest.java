package com.agentflow.api.run.dto;

import com.fasterxml.jackson.databind.JsonNode;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Positive;
import jakarta.validation.constraints.Size;

/**
 * 校验调用方提交异步 Agent Run 时允许提供的字段。请求中刻意不包含租户和用户身份，
 * 因为这两项信息必须来自已经校验的 JWT 上下文。
 */
public record CreateAgentRunRequest(
        @Positive long agentId,
        @NotBlank @Size(max = 20_000) String userTask,
        @Size(max = 128) String taskType,
        JsonNode input
) {
}
