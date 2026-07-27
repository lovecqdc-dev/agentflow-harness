package com.agentflow.api.run.dto;

import com.fasterxml.jackson.databind.JsonNode;

import java.time.LocalDateTime;

/**
 * 返回步骤调度元数据，不公开 Planner 生成的原始工具参数。
 *
 * @param stepNo 一次 Run 内从 1 开始的稳定步骤编号
 * @param stepType TOOL 或 SYNTHESIS
 * @param stepName 用于管理端识别步骤的短名称
 * @param toolCode TOOL 步骤引用的注册工具，SYNTHESIS 为 null
 * @param dependsOn 只包含更早步骤编号的依赖数组
 * @param required 该步骤是否为计划要求的步骤
 * @param status 当前持久化步骤状态
 * @param retryCount 已经领取或执行的尝试次数
 * @param failureReason Runtime 写入的稳定失败原因码
 * @param startedAt 首次开始执行时间
 * @param completedAt 进入终态的时间
 * @param createdAt 计划步骤创建时间
 * @param updatedAt 最近一次持久化更新时间
 */
public record AgentStepResponse(
        int stepNo,
        String stepType,
        String stepName,
        String toolCode,
        JsonNode dependsOn,
        boolean required,
        String status,
        int retryCount,
        String failureReason,
        LocalDateTime startedAt,
        LocalDateTime completedAt,
        LocalDateTime createdAt,
        LocalDateTime updatedAt
) {
}
