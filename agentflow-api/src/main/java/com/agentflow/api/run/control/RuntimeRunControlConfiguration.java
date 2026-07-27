package com.agentflow.api.run.control;

import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.client.JdkClientHttpRequestFactory;
import org.springframework.web.client.RestClient;

import java.net.URI;
import java.net.http.HttpClient;
import java.time.Duration;

/**
 * 创建不跟随重定向的固定 Runtime HTTP 客户端。
 */
@Configuration
@EnableConfigurationProperties(RuntimeRunControlProperties.class)
public class RuntimeRunControlConfiguration {

    /**
     * 验证基地址后创建共享客户端。禁用重定向可以避免内部令牌被转发到配置之外的主机。
     */
    @Bean
    public RestClient runtimeRunControlRestClient(RuntimeRunControlProperties properties) {
        URI baseUri = URI.create(properties.getBaseUrl().trim());
        if (baseUri.getScheme() == null
                || (!baseUri.getScheme().equalsIgnoreCase("http")
                && !baseUri.getScheme().equalsIgnoreCase("https"))
                || baseUri.getHost() == null
                || baseUri.getUserInfo() != null
                || baseUri.getQuery() != null
                || baseUri.getFragment() != null
                || (baseUri.getPath() != null
                && !baseUri.getPath().isBlank()
                && !baseUri.getPath().equals("/"))) {
            throw new IllegalStateException("RUNTIME_BASE_URL must be a fixed HTTP(S) origin.");
        }

        HttpClient httpClient = HttpClient.newBuilder()
                .connectTimeout(Duration.ofSeconds(properties.getConnectTimeoutSeconds()))
                // Uvicorn 的 HTTP/1.1 服务不接受 JDK 客户端默认发起的明文 h2c 升级；
                // 固定协议可以避免升级探测破坏紧随其后的 JSON 请求体。
                .version(HttpClient.Version.HTTP_1_1)
                .followRedirects(HttpClient.Redirect.NEVER)
                .build();
        JdkClientHttpRequestFactory requestFactory = new JdkClientHttpRequestFactory(httpClient);
        requestFactory.setReadTimeout(Duration.ofSeconds(properties.getRequestTimeoutSeconds()));

        String baseUrl = properties.getBaseUrl().trim().replaceAll("/+$", "");
        return RestClient.builder()
                .baseUrl(baseUrl)
                .requestFactory(requestFactory)
                .build();
    }
}
