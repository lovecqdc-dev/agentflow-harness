package com.agentflow.api.common;

/**
 * 表示 SSE 长连接数量已经达到服务端配置上限。
 *
 * <p>该异常与普通系统故障分开处理，调用方收到 429 后应退回状态轮询，
 * 而不是持续快速重建长连接。</p>
 */
public class RunStatusStreamCapacityException extends RuntimeException {
    public RunStatusStreamCapacityException(String message) {
        super(message);
    }
}
