package com.agentflow.api.run.dto;

import com.fasterxml.jackson.databind.JsonNode;

import java.time.LocalDateTime;

/**
 * 返回 Trace 时间线元数据，不公开 trace_span.input_json。
 *
 * @param spanId Run 内稳定 Span 标识
 * @param parentSpanId 父 Span 标识，没有父节点时为 null
 * @param spanType RUN_STATE、PLANNER、EXECUTOR、TOOL_CALL 或 SYNTHESIS
 * @param spanName 管理端可显示的短名称
 * @param status Span 当前状态
 * @param durationMs 已完成操作的耗时
 * @param failureReason 稳定失败原因码
 * @param metadata Runtime 写入的受控状态和计量元数据，不包含原始业务输入输出
 * @param createdAt Span 创建时间
 */
public record TraceSpanResponse(
        String spanId,
        String parentSpanId,
        String spanType,
        String spanName,
        String status,
        Long durationMs,
        String failureReason,
        JsonNode metadata,
        LocalDateTime createdAt
) {
}
