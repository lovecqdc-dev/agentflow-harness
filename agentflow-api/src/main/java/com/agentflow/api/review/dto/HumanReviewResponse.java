package com.agentflow.api.review.dto;

import java.time.LocalDateTime;

/**
 * 对审批人公开的 Human Review 治理投影。
 *
 * <p>响应不包含 Tool 原始输入输出、幂等键、执行 claim、内部令牌或 review_content JSON。
 * Tool 编码、版本和风险来自关联 Tool Call 的不可变执行投影。</p>
 *
 * @param reviewId 审核单数据库标识
 * @param runId 所属 Agent Run 标识
 * @param stepNo 所属执行步骤编号
 * @param toolCallId 被审核的精确 Tool Call 标识
 * @param reviewType 审核类型，当前基础闭环固定为 TOOL_CALL
 * @param reviewStatus 当前审核状态
 * @param toolCode 精确 Tool 编码
 * @param toolVersion 审核时的 Tool Contract 版本
 * @param riskLevel 后端确定的风险等级
 * @param reviewerId 已提交结论的审批人，待审核时为空
 * @param reviewComment 长度受控的审批意见
 * @param createdAt 审核单创建时间
 * @param updatedAt 最近状态更新时间
 * @param reviewedAt 结论提交时间
 */
public record HumanReviewResponse(
        long reviewId,
        String runId,
        Integer stepNo,
        Long toolCallId,
        String reviewType,
        String reviewStatus,
        String toolCode,
        String toolVersion,
        String riskLevel,
        String reviewerId,
        String reviewComment,
        LocalDateTime createdAt,
        LocalDateTime updatedAt,
        LocalDateTime reviewedAt
) {
}
