package com.agentflow.api.review.dto;

import jakarta.validation.constraints.Size;

/**
 * Human Review 通过或驳回请求。
 *
 * @param comment 可选审批意见，限制长度以避免把超大业务文本带入治理记录
 */
public record ReviewDecisionRequest(
        @Size(max = 2000) String comment
) {
}
