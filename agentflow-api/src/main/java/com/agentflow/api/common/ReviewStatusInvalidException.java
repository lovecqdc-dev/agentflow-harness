package com.agentflow.api.common;

/**
 * 表示 Human Review 已经终结，或其关联 Run、Step、Tool Call 不再处于合法待审核状态。
 */
public class ReviewStatusInvalidException extends RuntimeException {
    public ReviewStatusInvalidException(String message) {
        super(message);
    }
}
