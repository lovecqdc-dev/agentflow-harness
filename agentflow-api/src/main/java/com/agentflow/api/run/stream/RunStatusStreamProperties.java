package com.agentflow.api.run.stream;

import jakarta.validation.constraints.AssertTrue;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.validation.annotation.Validated;

/**
 * 定义 Run 状态流的轮询频率、连接寿命和容量边界。
 *
 * <p>所有限制都可由部署环境覆盖，默认值适用于单实例起步阶段。
 * 横向扩容后每个实例仍独立执行相同的硬上限，PostgreSQL 继续作为状态事实源。</p>
 */
@Validated
@ConfigurationProperties(prefix = "agentflow.sse")
public class RunStatusStreamProperties {
    private boolean enabled = true;

    @Min(250)
    @Max(60_000)
    private long pollIntervalMs = 1000;

    @Min(1000)
    @Max(120_000)
    private long heartbeatIntervalMs = 15_000;

    @Min(10_000)
    @Max(3_600_000)
    private long connectionTimeoutMs = 600_000;

    @Min(1)
    @Max(10_000)
    private int maxConnections = 200;

    @Min(1)
    @Max(100)
    private int maxConnectionsPerUser = 5;

    @Min(1000)
    @Max(60_000)
    private long clientReconnectMs = 3000;

    /**
     * 心跳必须早于连接超时，否则代理或 Servlet 容器可能在首次心跳前关闭连接。
     */
    @AssertTrue(message = "agentflow.sse.heartbeat-interval-ms must be less than connection-timeout-ms")
    public boolean isHeartbeatBeforeTimeout() {
        return heartbeatIntervalMs < connectionTimeoutMs;
    }

    public boolean isEnabled() {
        return enabled;
    }

    public void setEnabled(boolean enabled) {
        this.enabled = enabled;
    }

    public long getPollIntervalMs() {
        return pollIntervalMs;
    }

    public void setPollIntervalMs(long pollIntervalMs) {
        this.pollIntervalMs = pollIntervalMs;
    }

    public long getHeartbeatIntervalMs() {
        return heartbeatIntervalMs;
    }

    public void setHeartbeatIntervalMs(long heartbeatIntervalMs) {
        this.heartbeatIntervalMs = heartbeatIntervalMs;
    }

    public long getConnectionTimeoutMs() {
        return connectionTimeoutMs;
    }

    public void setConnectionTimeoutMs(long connectionTimeoutMs) {
        this.connectionTimeoutMs = connectionTimeoutMs;
    }

    public int getMaxConnections() {
        return maxConnections;
    }

    public void setMaxConnections(int maxConnections) {
        this.maxConnections = maxConnections;
    }

    public int getMaxConnectionsPerUser() {
        return maxConnectionsPerUser;
    }

    public void setMaxConnectionsPerUser(int maxConnectionsPerUser) {
        this.maxConnectionsPerUser = maxConnectionsPerUser;
    }

    public long getClientReconnectMs() {
        return clientReconnectMs;
    }

    public void setClientReconnectMs(long clientReconnectMs) {
        this.clientReconnectMs = clientReconnectMs;
    }
}
