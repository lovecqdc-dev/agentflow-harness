package com.agentflow.api.run;

import com.agentflow.api.run.stream.RunStatusStreamService;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;

import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.asyncDispatch;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.request;

/**
 * 使用真实 JWT、H2 租户数据和 Spring MVC 异步响应验证 Run 状态 SSE 边界。
 *
 * <p>测试不会连接 Redis 或 Runtime。状态流只负责读取 PostgreSQL 事实，
 * 因此直接更新测试库可以稳定模拟 Runtime 提交状态变化后的广播行为。</p>
 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
@AutoConfigureMockMvc
@ActiveProfiles("test")
class RunStatusStreamApiIntegrationTests {
    private static final String ADMIN_PASSWORD_HASH =
            "$2a$10$YjVMvr8FKCSXBonMDcekoOJm28/AveNFHTfleYzWS/lBSkJkBmefC";

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private ObjectMapper objectMapper;

    @Autowired
    private JdbcTemplate jdbcTemplate;

    @Autowired
    private RunStatusStreamService runStatusStreamService;

    /**
     * 验证建立连接时立即返回最小状态快照，随后数据库进入终态时发送 run-terminal 并关闭。
     * 响应正文不能出现创建 Run 时提交的任务文本和 input_json 内容。
     */
    @Test
    void streamsLatestTenantRunStateAndCompletesAfterTerminalEvent() throws Exception {
        String token = login("admin", "Admin@123456");
        long agentId = createAndPublishAgent(token, "sse_terminal_agent");
        String runId = createRun(token, agentId, "sse-sensitive-company");

        MvcResult stream = mockMvc.perform(get("/api/runs/{runId}/events", runId)
                        .header("Authorization", "Bearer " + token)
                        .accept(MediaType.TEXT_EVENT_STREAM, MediaType.APPLICATION_JSON))
                .andExpect(request().asyncStarted())
                .andReturn();

        assertThat(stream.getResponse().getContentType()).startsWith(MediaType.TEXT_EVENT_STREAM_VALUE);
        assertThat(stream.getResponse().getContentAsString())
                .contains("event:run-status")
                .contains("\"runId\":\"" + runId + "\"")
                .contains("\"status\":\"QUEUED\"")
                .doesNotContain("sse-sensitive-company")
                .doesNotContain("userTask")
                .doesNotContain("input");

        jdbcTemplate.update(
                """
                UPDATE agent_run
                SET status = 'SUCCEEDED', current_step_no = NULL, updated_at = CURRENT_TIMESTAMP
                WHERE tenant_id = 'default' AND run_id = ?
                """,
                runId
        );
        runStatusStreamService.refreshStreams();

        MvcResult completed = mockMvc.perform(asyncDispatch(stream)).andReturn();
        assertThat(completed.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        assertThat(completed.getResponse().getContentAsString())
                .contains("event:run-terminal")
                .contains("\"status\":\"SUCCEEDED\"")
                .contains("\"terminal\":true")
                .doesNotContain("sse-sensitive-company");
    }

    /**
     * 验证 SSE 与普通 Run 查询使用完全相同的认证和租户隐藏规则。
     * 未登录返回 401；其他租户即使知道 runId 也只得到统一 404，并留下失败审计。
     */
    @Test
    void rejectsUnauthenticatedAndCrossTenantSubscriptions() throws Exception {
        String defaultToken = login("admin", "Admin@123456");
        long agentId = createAndPublishAgent(defaultToken, "sse_tenant_agent");
        String runId = createRun(defaultToken, agentId, "tenant-hidden-input");

        MvcResult unauthenticated = mockMvc.perform(
                get("/api/runs/{runId}/events", runId)
                        .accept(MediaType.TEXT_EVENT_STREAM, MediaType.APPLICATION_JSON)
        ).andReturn();
        assertThat(unauthenticated.getResponse().getStatus()).isEqualTo(HttpStatus.UNAUTHORIZED.value());
        assertThat(body(unauthenticated).path("code").asText()).isEqualTo("UNAUTHORIZED");

        jdbcTemplate.update(
                """
                INSERT INTO user_account (tenant_id, user_id, username, password_hash, roles, status)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                "tenant-sse-other",
                "u-sse-other",
                "other_sse_admin",
                ADMIN_PASSWORD_HASH,
                "[\"SYSTEM_ADMIN\"]",
                "ACTIVE"
        );
        String otherToken = login("other_sse_admin", "Admin@123456");
        MvcResult foreign = mockMvc.perform(get("/api/runs/{runId}/events", runId)
                        .header("Authorization", "Bearer " + otherToken)
                        .accept(MediaType.TEXT_EVENT_STREAM, MediaType.APPLICATION_JSON))
                .andReturn();

        assertThat(foreign.getResponse().getStatus()).isEqualTo(HttpStatus.NOT_FOUND.value());
        assertThat(body(foreign).path("code").asText()).isEqualTo("NOT_FOUND");
        assertThat(jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM audit_log WHERE action = 'run.events.subscribe' AND result = 'FAILED'",
                Integer.class
        )).isGreaterThanOrEqualTo(1);
    }

    /**
     * 测试配置把单用户上限设为 2。第三条活动连接必须同步返回 429，
     * 使前端能够立即退回轮询而不是继续消耗 Servlet 异步资源。
     */
    @Test
    void boundsConcurrentStreamsPerAuthenticatedUser() throws Exception {
        String token = login("admin", "Admin@123456");
        long agentId = createAndPublishAgent(token, "sse_capacity_agent");
        String runId = createRun(token, agentId, "capacity-input");

        MvcResult first = openActiveStream(token, runId);
        MvcResult second = openActiveStream(token, runId);
        try {
            MvcResult rejected = mockMvc.perform(get("/api/runs/{runId}/events", runId)
                            .header("Authorization", "Bearer " + token)
                            .accept(MediaType.TEXT_EVENT_STREAM, MediaType.APPLICATION_JSON))
                    .andReturn();
            assertThat(rejected.getResponse().getStatus()).isEqualTo(HttpStatus.TOO_MANY_REQUESTS.value());
            assertThat(body(rejected).path("code").asText()).isEqualTo("SSE_CAPACITY_EXCEEDED");
        } finally {
            // 模拟浏览器关闭两个标签页，触发异步完成回调并释放下一测试可使用的连接配额。
            first.getRequest().getAsyncContext().complete();
            second.getRequest().getAsyncContext().complete();
        }
    }

    /**
     * 验证 Last-Event-ID 与当前数据库快照一致时不会重复发送业务 data，
     * 并且无状态变化时仍会发送不携带业务内容的注释心跳保持代理连接。
     */
    @Test
    void suppressesDuplicateReconnectEventAndSendsHeartbeatComment() throws Exception {
        String token = login("admin", "Admin@123456");
        long agentId = createAndPublishAgent(token, "sse_reconnect_agent");
        String runId = createRun(token, agentId, "reconnect-input");

        MvcResult first = openActiveStream(token, runId);
        String initialBody = first.getResponse().getContentAsString();
        Matcher eventIdMatcher = Pattern.compile("(?m)^id:([^\\r\\n]+)$").matcher(initialBody);
        assertThat(eventIdMatcher.find()).isTrue();
        String eventId = eventIdMatcher.group(1);
        first.getRequest().getAsyncContext().complete();

        MvcResult reconnected = mockMvc.perform(get("/api/runs/{runId}/events", runId)
                        .header("Authorization", "Bearer " + token)
                        .header("Last-Event-ID", eventId)
                        .accept(MediaType.TEXT_EVENT_STREAM, MediaType.APPLICATION_JSON))
                .andExpect(request().asyncStarted())
                .andReturn();
        try {
            assertThat(reconnected.getResponse().getContentAsString())
                    .contains(":connected")
                    .doesNotContain("event:run-status")
                    .doesNotContain("\"runId\"");

            Thread.sleep(1100);
            runStatusStreamService.refreshStreams();
            assertThat(reconnected.getResponse().getContentAsString())
                    .contains(":heartbeat")
                    .doesNotContain("reconnect-input");
        } finally {
            reconnected.getRequest().getAsyncContext().complete();
        }
    }

    /** 建立一条保持 QUEUED 状态的活动流，并断言请求已经进入 Servlet 异步模式。 */
    private MvcResult openActiveStream(String token, String runId) throws Exception {
        return mockMvc.perform(get("/api/runs/{runId}/events", runId)
                        .header("Authorization", "Bearer " + token)
                        .accept(MediaType.TEXT_EVENT_STREAM, MediaType.APPLICATION_JSON))
                .andExpect(request().asyncStarted())
                .andReturn();
    }

    /** 通过正式认证入口生成 JWT，确保测试不会绕过 ACTIVE 用户复查和租户上下文建立。 */
    private String login(String username, String password) throws Exception {
        MvcResult response = mockMvc.perform(post("/api/auth/login")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of(
                                "username", username,
                                "password", password
                        ))))
                .andReturn();
        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        return body(response).path("data").path("token").asText();
    }

    /** 创建并发布测试 Agent，Run 创建入口只接受已发布配置。 */
    private long createAndPublishAgent(String token, String agentCode) throws Exception {
        MvcResult created = mockMvc.perform(post("/api/agents")
                        .header("Authorization", "Bearer " + token)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of(
                                "agentCode", agentCode,
                                "agentName", "SSE Integration Agent",
                                "description", "SSE integration test",
                                "systemPrompt", "Use only governed tools.",
                                "modelProvider", "test-provider",
                                "modelName", "test-model",
                                "memoryEnabled", false,
                                "humanReviewEnabled", false,
                                "maxSteps", 8
                        ))))
                .andReturn();
        assertThat(created.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        long agentId = body(created).path("data").path("id").asLong();

        MvcResult published = mockMvc.perform(post("/api/agents/{id}/publish", agentId)
                        .header("Authorization", "Bearer " + token))
                .andReturn();
        assertThat(published.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        return agentId;
    }

    /** 创建包含唯一敏感标记的 Run，便于直接断言 SSE 没有回显任务或输入。 */
    private String createRun(String token, long agentId, String sensitiveMarker) throws Exception {
        MvcResult created = mockMvc.perform(post("/api/runs")
                        .header("Authorization", "Bearer " + token)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of(
                                "agentId", agentId,
                                "userTask", "Evaluate " + sensitiveMarker,
                                "taskType", "POLICY_ANALYSIS",
                                "input", Map.of("companyId", sensitiveMarker)
                        ))))
                .andReturn();
        assertThat(created.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        return body(created).path("data").path("runId").asText();
    }

    /** 解析普通 JSON 错误响应；成功 SSE 正文使用文本断言，不经过该方法。 */
    private JsonNode body(MvcResult result) throws Exception {
        return objectMapper.readTree(result.getResponse().getContentAsString());
    }
}
