package com.agentflow.api.common;

/**
 * 表示请求的 Run 状态变更不属于平台状态机允许的流转路径。
 */
public class RunStatusInvalidException extends RuntimeException {
    public RunStatusInvalidException(String message) {
        super(message);
    }
}
