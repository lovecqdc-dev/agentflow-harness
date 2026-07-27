package com.agentflow.api.common;

/**
 * 表示 Run 状态流当前不可建立，例如部署环境主动关闭 SSE 或初始事件发送失败。
 */
public class RunStatusStreamUnavailableException extends RuntimeException {
    public RunStatusStreamUnavailableException(String message) {
        super(message);
    }
}
