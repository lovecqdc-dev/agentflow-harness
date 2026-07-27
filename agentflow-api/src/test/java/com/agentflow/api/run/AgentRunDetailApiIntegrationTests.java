package com.agentflow.api.run;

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
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

/**
 * 验证 Run 执行明细接口的认证、租户隔离、分页和敏感字段裁剪。
 *
 * <p>测试直接写入 Runtime 产出的持久化记录，可以精确放置不应公开的值。如果查询误选了
 * input_json、output_json、幂等键或 claim token，响应全文断言会立即失败。</p>
 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
@AutoConfigureMockMvc
@ActiveProfiles("test")
class AgentRunDetailApiIntegrationTests {
    private static final String ADMIN_PASSWORD_HASH =
            "$2a$10$YjVMvr8FKCSXBonMDcekoOJm28/AveNFHTfleYzWS/lBSkJkBmefC";
    private static final String PASSWORD = "Admin@123456";
    private static final String SENSITIVE_MARKER = "must-not-appear-in-run-detail";

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private ObjectMapper objectMapper;

    @Autowired
    private JdbcTemplate jdbcTemplate;

    /**
     * 四类详情都使用统一分页结构，并且只返回管理端排障所需的安全投影。
     * 额外写入其他租户的同 Run ID 数据，用于证明 total 和 items 都受 tenant_id 约束。
     */
    @Test
    void returnsTenantScopedSafeExecutionDetails() throws Exception {
        String runId = uniqueId("run_detail");
        insertRun("default", runId);
        insertExecutionDetails("default", runId);
        insertCrossTenantNoise(runId);
        String token = login("admin");

        JsonNode steps = successfulData(getDetail(token, runId, "steps", 0, 20));
        assertPage(steps, 2, 0, 20);
        assertThat(steps.path("items").path(0).path("stepNo").asInt()).isEqualTo(1);
        assertThat(steps.path("items").path(0).path("dependsOn").isArray()).isTrue();
        assertThat(steps.path("items").path(0).has("inputJson")).isFalse();
        assertThat(steps.path("items").path(0).has("inputSource")).isFalse();
        assertThat(steps.path("items").path(0).has("expectedOutput")).isFalse();

        JsonNode toolCalls = successfulData(getDetail(token, runId, "tool-calls", 0, 20));
        assertPage(toolCalls, 1, 0, 20);
        assertThat(toolCalls.path("items").path(0).path("toolCode").asText()).isEqualTo("policy.lookup");
        assertThat(toolCalls.path("items").path(0).has("inputJson")).isFalse();
        assertThat(toolCalls.path("items").path(0).has("outputJson")).isFalse();
        assertThat(toolCalls.path("items").path(0).has("idempotencyKey")).isFalse();
        assertThat(toolCalls.path("items").path(0).has("claimToken")).isFalse();
        assertThat(toolCalls.path("items").path(0).has("leaseExpiresAt")).isFalse();

        JsonNode snapshots = successfulData(getDetail(token, runId, "state-snapshots", 0, 20));
        assertPage(snapshots, 1, 0, 20);
        assertThat(snapshots.path("items").path(0).path("state").isObject()).isTrue();
        assertThat(snapshots.path("items").path(0).path("state").path("status").asText())
                .isEqualTo("RUNNING");

        JsonNode traces = successfulData(getDetail(token, runId, "traces", 0, 20));
        assertPage(traces, 1, 0, 20);
        assertThat(traces.path("items").path(0).has("inputJson")).isFalse();
        assertThat(traces.path("items").path(0).path("metadata").path("attemptNo").asInt()).isEqualTo(1);

        String allResponses = steps + toolCalls.toString() + snapshots + traces;
        assertThat(allResponses).doesNotContain(SENSITIVE_MARKER);
        assertThat(allResponses).doesNotContain("cross-tenant-noise");
    }

    /** 验证页号从 0 开始，排序稳定，并且 total 表示当前租户 Run 下的完整记录数。 */
    @Test
    void paginatesStepsWithStableTotal() throws Exception {
        String runId = uniqueId("run_page");
        insertRun("default", runId);
        insertExecutionDetails("default", runId);
        String token = login("admin");

        JsonNode firstPage = successfulData(getDetail(token, runId, "steps", 0, 1));
        JsonNode secondPage = successfulData(getDetail(token, runId, "steps", 1, 1));

        assertPage(firstPage, 2, 0, 1);
        assertPage(secondPage, 2, 1, 1);
        assertThat(firstPage.path("items").path(0).path("stepNo").asInt()).isEqualTo(1);
        assertThat(secondPage.path("items").path(0).path("stepNo").asInt()).isEqualTo(2);
    }

    /**
     * 未登录请求必须返回 401；其他租户与不存在 Run 返回相同 404，防止通过状态差异枚举资源。
     */
    @Test
    void rejectsUnauthenticatedAndCrossTenantReads() throws Exception {
        String runId = uniqueId("run_isolation");
        insertRun("default", runId);
        insertExecutionDetails("default", runId);

        MvcResult unauthenticated = mockMvc.perform(
                get("/api/runs/{runId}/steps", runId)
        ).andReturn();
        assertThat(unauthenticated.getResponse().getStatus()).isEqualTo(HttpStatus.UNAUTHORIZED.value());

        String suffix = UUID.randomUUID().toString().replace("-", "");
        String username = "detail_other_" + suffix;
        String userId = "u_detail_" + suffix;
        String tenantId = "tenant_detail_" + suffix;
        jdbcTemplate.update(
                """
                INSERT INTO user_account (tenant_id, user_id, username, password_hash, roles, status)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                tenantId, userId, username, ADMIN_PASSWORD_HASH, "[\"SYSTEM_ADMIN\"]", "ACTIVE"
        );
        String otherTenantToken = login(username);

        MvcResult foreign = getDetail(otherTenantToken, runId, "steps", 0, 20);
        MvcResult missing = getDetail(otherTenantToken, uniqueId("missing_run"), "steps", 0, 20);

        assertNotFound(foreign);
        assertNotFound(missing);
        assertThat(jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM audit_log WHERE tenant_id = ? AND action = ? AND result = ?",
                Integer.class,
                tenantId,
                "run.steps.read",
                "FAILED"
        )).isGreaterThanOrEqualTo(2);
    }

    /** 非法页大小和会造成 JDBC OFFSET 溢出的页号都应返回统一参数错误，而不是服务端异常。 */
    @Test
    void validatesPaginationBoundsAndOffsetOverflow() throws Exception {
        String runId = uniqueId("run_validation");
        insertRun("default", runId);
        String token = login("admin");

        MvcResult oversized = getDetail(token, runId, "steps", 0, 101);
        MvcResult overflow = getDetail(token, runId, "steps", Integer.MAX_VALUE, 100);

        assertValidationError(oversized);
        assertValidationError(overflow);
    }

    /**
     * 损坏的历史 JSON 需要导致受控 500，但底层字段名、SQL 和持久化内容不能进入响应。
     */
    @Test
    void masksPersistenceDetailsWhenStoredJsonIsInvalid() throws Exception {
        String runId = uniqueId("run_invalid_json");
        insertRun("default", runId);
        jdbcTemplate.update(
                """
                INSERT INTO agent_state_snapshot
                    (tenant_id, run_id, snapshot_id, snapshot_version, step_no, snapshot_type, state_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                "default", runId, uniqueId("snapshot"), 1, 1, "STEP_STARTED",
                "invalid-json-" + SENSITIVE_MARKER
        );
        String token = login("admin");

        MvcResult response = getDetail(token, runId, "state-snapshots", 0, 20);
        JsonNode body = body(response);

        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.INTERNAL_SERVER_ERROR.value());
        assertThat(body.path("code").asText()).isEqualTo("INTERNAL_ERROR");
        assertThat(body.path("message").asText()).isEqualTo("An internal error occurred.");
        assertThat(response.getResponse().getContentAsString())
                .doesNotContain(SENSITIVE_MARKER)
                .doesNotContain("state_json")
                .doesNotContain("SELECT");
    }

    /** 写入一个属于指定租户的最小 Run，作为所有明细资源的父级访问边界。 */
    private void insertRun(String tenantId, String runId) {
        jdbcTemplate.update(
                """
                INSERT INTO agent_run
                    (tenant_id, run_id, agent_id, agent_version, user_id, user_task,
                     task_type, input_json, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                tenantId, runId, 1L, "1.0.0", "u001", "Sensitive task " + SENSITIVE_MARKER,
                "INTEGRATION_TEST", "{\"secret\":\"" + SENSITIVE_MARKER + "\"}", "RUNNING"
        );
    }

    /**
     * 写入两步计划、一次 Tool Call、一个 AgentState 和一个 Trace，覆盖四个接口的映射分支。
     */
    private void insertExecutionDetails(String tenantId, String runId) {
        jdbcTemplate.update(
                """
                INSERT INTO agent_step
                    (tenant_id, run_id, step_no, step_type, step_name, tool_code,
                     input_json, input_source, expected_output, depends_on, required,
                     status, retry_count, claim_token)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                tenantId, runId, 1, "TOOL", "Lookup policy", "policy.lookup",
                "{\"secret\":\"" + SENSITIVE_MARKER + "\"}", SENSITIVE_MARKER,
                SENSITIVE_MARKER, "[]", true, "SUCCEEDED", 1, SENSITIVE_MARKER
        );
        jdbcTemplate.update(
                """
                INSERT INTO agent_step
                    (tenant_id, run_id, step_no, step_type, step_name, input_json,
                     input_source, expected_output, depends_on, required, status, retry_count)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                tenantId, runId, 2, "SYNTHESIS", "Synthesize answer",
                "{\"secret\":\"" + SENSITIVE_MARKER + "\"}", SENSITIVE_MARKER,
                SENSITIVE_MARKER, "[1]", true, "PENDING", 0
        );
        jdbcTemplate.update(
                """
                INSERT INTO tool_call_log
                    (tenant_id, run_id, step_no, tool_code, tool_version, idempotency_key,
                     attempt_no, claim_token, input_json, output_json, status, risk_level,
                     review_required, duration_ms)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                tenantId, runId, 1, "policy.lookup", "1.0.0", uniqueId("idempotency"),
                1, SENSITIVE_MARKER, "{\"secret\":\"" + SENSITIVE_MARKER + "\"}",
                "{\"secret\":\"" + SENSITIVE_MARKER + "\"}", "SUCCEEDED", "LOW", false, 18L
        );
        jdbcTemplate.update(
                """
                INSERT INTO agent_state_snapshot
                    (tenant_id, run_id, snapshot_id, snapshot_version, step_no, snapshot_type, state_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                tenantId, runId, uniqueId("snapshot"), 1, 1, "STEP_SUCCEEDED",
                "{\"status\":\"RUNNING\",\"completedSteps\":[1],\"toolCallIds\":[1]}"
        );
        jdbcTemplate.update(
                """
                INSERT INTO trace_span
                    (tenant_id, run_id, span_id, span_type, span_name, input_json,
                     output_json, status, duration_ms)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                tenantId, runId, uniqueId("span"), "TOOL_CALL", "Tool call completed",
                "{\"secret\":\"" + SENSITIVE_MARKER + "\"}", "{\"attemptNo\":1}",
                "SUCCEEDED", 18L
        );
    }

    /**
     * 在明细表中放入同 Run ID、不同 tenant_id 的噪声记录。父 Run 不需要跨租户重复，
     * 因为详情查询必须先校验父 Run，再在每条 SQL 中重复 tenant_id 过滤。
     */
    private void insertCrossTenantNoise(String runId) {
        String tenantId = uniqueId("tenant_noise");
        jdbcTemplate.update(
                """
                INSERT INTO agent_step
                    (tenant_id, run_id, step_no, step_type, step_name, input_json,
                     depends_on, required, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                tenantId, runId, 99, "TOOL", "cross-tenant-noise",
                "{\"value\":\"cross-tenant-noise\"}", "[]", true, "PENDING"
        );
        jdbcTemplate.update(
                """
                INSERT INTO tool_call_log
                    (tenant_id, run_id, step_no, tool_code, idempotency_key, attempt_no,
                     status, review_required)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                tenantId, runId, 99, "cross-tenant-noise", uniqueId("noise_idempotency"),
                1, "PENDING", false
        );
        jdbcTemplate.update(
                """
                INSERT INTO agent_state_snapshot
                    (tenant_id, run_id, snapshot_id, snapshot_version, step_no, snapshot_type, state_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                tenantId, runId, uniqueId("noise_snapshot"), 1, 99,
                "cross-tenant-noise", "{\"status\":\"cross-tenant-noise\"}"
        );
        jdbcTemplate.update(
                """
                INSERT INTO trace_span
                    (tenant_id, run_id, span_id, span_type, span_name, output_json, status)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                tenantId, runId, uniqueId("noise_span"), "TOOL_CALL",
                "cross-tenant-noise", "{\"value\":\"cross-tenant-noise\"}", "SUCCEEDED"
        );
    }

    /** 使用正式登录接口获取携带 userId、tenantId 和 roles 的 JWT。 */
    private String login(String username) throws Exception {
        MvcResult response = mockMvc.perform(post("/api/auth/login")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(
                                Map.of("username", username, "password", PASSWORD)
                        )))
                .andReturn();
        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        return body(response).path("data").path("token").asText();
    }

    /** 调用一个 Run 明细子资源，统一设置 JWT 和分页参数。 */
    private MvcResult getDetail(
            String token, String runId, String resource, int page, int size) throws Exception {
        return mockMvc.perform(get("/api/runs/{runId}/{resource}", runId, resource)
                        .header("Authorization", "Bearer " + token)
                        .queryParam("page", Integer.toString(page))
                        .queryParam("size", Integer.toString(size)))
                .andReturn();
    }

    /** 验证响应成功并返回统一响应中的 data 节点。 */
    private JsonNode successfulData(MvcResult response) throws Exception {
        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        JsonNode body = body(response);
        assertThat(body.path("code").asText()).isEqualTo("0");
        return body.path("data");
    }

    /** 验证四类资源共同遵守的 0 基分页字段。 */
    private void assertPage(JsonNode data, long total, int page, int size) {
        assertThat(data.path("items").isArray()).isTrue();
        assertThat(data.path("total").asLong()).isEqualTo(total);
        assertThat(data.path("page").asInt()).isEqualTo(page);
        assertThat(data.path("size").asInt()).isEqualTo(size);
    }

    /** 验证资源不可见时使用统一 404，不通过消息暴露资源属于其他租户。 */
    private void assertNotFound(MvcResult response) throws Exception {
        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.NOT_FOUND.value());
        assertThat(body(response).path("code").asText()).isEqualTo("NOT_FOUND");
    }

    /** 验证 Controller 约束和 Service 溢出检查使用相同的统一参数错误。 */
    private void assertValidationError(MvcResult response) throws Exception {
        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.BAD_REQUEST.value());
        assertThat(body(response).path("code").asText()).isEqualTo("VALIDATION_ERROR");
    }

    /** 解析平台统一响应，所有接口断言都通过结构化 JSON 完成。 */
    private JsonNode body(MvcResult result) throws Exception {
        return objectMapper.readTree(result.getResponse().getContentAsString());
    }

    /** 生成不会与其他集成测试数据冲突的数据库标识。 */
    private String uniqueId(String prefix) {
        return prefix + "_" + UUID.randomUUID().toString().replace("-", "");
    }
}
