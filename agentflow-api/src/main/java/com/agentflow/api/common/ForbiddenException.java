package com.agentflow.api.common;

/**
 * 表示用户已经通过认证，但不具备执行当前高风险业务动作的角色。
 */
public class ForbiddenException extends RuntimeException {
    public ForbiddenException(String message) {
        super(message);
    }
}
