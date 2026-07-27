package com.agentflow.api.common;

/**
 * 表示 API 无法安全确认 Runtime 控制事务是否已经完成。
 */
public class RuntimeControlUnavailableException extends RuntimeException {
    public RuntimeControlUnavailableException(String message) {
        super(message);
    }
}
