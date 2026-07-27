package com.agentflow.api.run.control;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.validation.annotation.Validated;

/**
 * 定义 API 调用 Runtime 控制接口所需的固定连接配置。
 *
 * <p>内部令牌与用户 JWT 职责不同：JWT 证明用户身份，内部令牌只证明请求来自受信任服务。
 * 两者都不能通过 URL、请求体、响应或日志传播。</p>
 */
@Validated
@ConfigurationProperties(prefix = "agentflow.runtime")
public class RuntimeRunControlProperties {
    @NotBlank
    private String baseUrl;

    @NotBlank
    @Size(min = 32)
    private String internalToken;

    @Min(1)
    @Max(30)
    private int connectTimeoutSeconds = 3;

    @Min(1)
    @Max(30)
    private int requestTimeoutSeconds = 10;

    public String getBaseUrl() {
        return baseUrl;
    }

    public void setBaseUrl(String baseUrl) {
        this.baseUrl = baseUrl;
    }

    public String getInternalToken() {
        return internalToken;
    }

    public void setInternalToken(String internalToken) {
        this.internalToken = internalToken;
    }

    public int getConnectTimeoutSeconds() {
        return connectTimeoutSeconds;
    }

    public void setConnectTimeoutSeconds(int connectTimeoutSeconds) {
        this.connectTimeoutSeconds = connectTimeoutSeconds;
    }

    public int getRequestTimeoutSeconds() {
        return requestTimeoutSeconds;
    }

    public void setRequestTimeoutSeconds(int requestTimeoutSeconds) {
        this.requestTimeoutSeconds = requestTimeoutSeconds;
    }
}
