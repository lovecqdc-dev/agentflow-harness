package com.agentflow.api.run.dispatch;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.validation.annotation.Validated;

/**
 * 配置有边界的 outbox 轮询和重试行为，避免在代码中硬编码部署环境相关时间参数。
 */
@Validated
@ConfigurationProperties(prefix = "agentflow.dispatch")
public class RunDispatchProperties {
    private boolean enabled = true;

    @Min(100)
    private long fixedDelayMs = 1000;

    @Min(1)
    @Max(100)
    private int batchSize = 20;

    @Min(1)
    private long retryDelaySeconds = 10;

    @Min(10)
    private long claimTimeoutSeconds = 60;

    @NotBlank
    private String streamPrefix = "agentflow:tenant";

    public boolean isEnabled() {
        return enabled;
    }

    public void setEnabled(boolean enabled) {
        this.enabled = enabled;
    }

    public long getFixedDelayMs() {
        return fixedDelayMs;
    }

    public void setFixedDelayMs(long fixedDelayMs) {
        this.fixedDelayMs = fixedDelayMs;
    }

    public int getBatchSize() {
        return batchSize;
    }

    public void setBatchSize(int batchSize) {
        this.batchSize = batchSize;
    }

    public long getRetryDelaySeconds() {
        return retryDelaySeconds;
    }

    public void setRetryDelaySeconds(long retryDelaySeconds) {
        this.retryDelaySeconds = retryDelaySeconds;
    }

    public long getClaimTimeoutSeconds() {
        return claimTimeoutSeconds;
    }

    public void setClaimTimeoutSeconds(long claimTimeoutSeconds) {
        this.claimTimeoutSeconds = claimTimeoutSeconds;
    }

    public String getStreamPrefix() {
        return streamPrefix;
    }

    public void setStreamPrefix(String streamPrefix) {
        this.streamPrefix = streamPrefix;
    }
}
