package com.agentflow.api.run.dto;

import java.time.LocalDateTime;

/**
 * 返回 Tool Call 治理和执行元数据，刻意省略输入、输出、幂等键、claim token 与租约。
 *
 * @param toolCallId 工具调用日志标识
 * @param stepNo 所属步骤编号
 * @param toolCode 精确注册工具编码
 * @param toolVersion 执行时使用的 Tool Contract 版本
 * @param attemptNo 当前步骤的调用尝试编号
 * @param status 工具调用状态
 * @param riskLevel 后端最终采用的风险等级
 * @param reviewRequired 是否被后端审核策略阻断
 * @param durationMs 适配器执行耗时，未执行或未完成时为 null
 * @param failureReason Runtime 写入的稳定失败原因码
 * @param createdAt 调用准备事务创建时间
 * @param updatedAt 最近一次状态更新时间
 */
public record ToolCallResponse(
        long toolCallId,
        Integer stepNo,
        String toolCode,
        String toolVersion,
        int attemptNo,
        String status,
        String riskLevel,
        boolean reviewRequired,
        Long durationMs,
        String failureReason,
        LocalDateTime createdAt,
        LocalDateTime updatedAt
) {
}
