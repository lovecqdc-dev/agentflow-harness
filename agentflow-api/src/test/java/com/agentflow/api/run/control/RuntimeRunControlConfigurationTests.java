package com.agentflow.api.run.control;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.concurrent.atomic.AtomicReference;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * 使用 JDK 本地 HTTP 服务验证生产内部客户端的真实传输行为。
 *
 * <p>普通 MockRestServiceServer 只验证 Spring 请求模型，不会执行 JDK HttpClient 的协议协商，
 * 因此无法发现明文 HTTP 下默认 h2c 升级与 Uvicorn 不兼容的问题。</p>
 */
class RuntimeRunControlConfigurationTests {
    private static final String INTERNAL_TOKEN =
            "runtime-control-configuration-token-at-least-32-characters";

    private HttpServer server;

    /** 每个用例结束后释放随机监听端口，避免影响后续测试。 */
    @AfterEach
    void tearDown() {
        if (server != null) {
            server.stop(0);
        }
    }

    /**
     * 确认生产配置固定使用 HTTP/1.1，并仍然发送完整的最小控制请求。
     */
    @Test
    void usesHttp11WithoutH2cUpgradeForRuntimeRequests() throws IOException {
        AtomicReference<String> protocol = new AtomicReference<>();
        AtomicReference<List<String>> upgradeHeaders = new AtomicReference<>();
        AtomicReference<JsonNode> requestBody = new AtomicReference<>();
        ObjectMapper objectMapper = new ObjectMapper();

        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/runs/run_http11_test/resume", exchange -> {
            protocol.set(exchange.getProtocol());
            upgradeHeaders.set(exchange.getRequestHeaders().get("Upgrade"));
            requestBody.set(objectMapper.readTree(exchange.getRequestBody()));

            byte[] response = """
                    {
                      "runId": "run_http11_test",
                      "status": "RUNNING",
                      "message": "resumed"
                    }
                    """.getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().set("Content-Type", "application/json");
            exchange.sendResponseHeaders(200, response.length);
            exchange.getResponseBody().write(response);
            exchange.close();
        });
        server.start();

        RuntimeRunControlProperties properties = new RuntimeRunControlProperties();
        properties.setBaseUrl("http://127.0.0.1:" + server.getAddress().getPort());
        properties.setInternalToken(INTERNAL_TOKEN);
        RuntimeRunControlConfiguration configuration =
                new RuntimeRunControlConfiguration();
        RuntimeRunControlClient client = new RuntimeRunControlClient(
                configuration.runtimeRunControlRestClient(properties),
                properties
        );

        client.resume("default", "run_http11_test", "u001");

        assertThat(protocol.get()).isEqualTo("HTTP/1.1");
        assertThat(upgradeHeaders.get()).isNullOrEmpty();
        assertThat(requestBody.get().path("tenantId").asText()).isEqualTo("default");
        assertThat(requestBody.get().path("runId").asText()).isEqualTo("run_http11_test");
        assertThat(requestBody.get().path("requestedBy").asText()).isEqualTo("u001");
        assertThat(requestBody.get().size()).isEqualTo(3);
    }
}
