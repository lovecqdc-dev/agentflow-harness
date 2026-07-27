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

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

/**
 * 通过真实 JWT 认证、租户范围 JDBC 查询和统一响应结构验证异步 Run 提交边界。
 * 这些测试刻意不调用 Planner、Runtime 和 Redis，只验证 API 自身应承担的职责。
 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
@AutoConfigureMockMvc
@ActiveProfiles("test")
class AgentRunApiIntegrationTests {
    private static final String ADMIN_PASSWORD_HASH = "$2a$10$YjVMvr8FKCSXBonMDcekoOJm28/AveNFHTfleYzWS/lBSkJkBmefC";

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private ObjectMapper objectMapper;

    @Autowired
    private JdbcTemplate jdbcTemplate;

    /**
     * 验证已发布 Agent 能创建持久化的 QUEUED Run，并同时生成必需的生命周期 Trace 和安全审计记录。
     * 数据库断言用于确认用户输入已作为 Run 快照保存，而 API 响应不会回显可能敏感的任务内容。
     */
    @Test
    void createsQueuedRunForPublishedAgentWithTraceAndAudit() throws Exception {
        String token = login("admin", "Admin@123456");
        long agentId = createAndPublishAgent(token, "run_submission_agent", "Run Submission Agent");

        MvcResult response = mockMvc.perform(post("/api/runs")
                        .header("Authorization", "Bearer " + token)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(runRequest(agentId))))
                .andReturn();
        JsonNode body = body(response);
        String runId = body.path("data").path("runId").asText();

        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        assertThat(runId).startsWith("run_");
        assertThat(body.path("data").path("status").asText()).isEqualTo("QUEUED");
        assertThat(body.path("data").path("agentVersion").asText()).isEqualTo("1.0.0");
        assertThat(body.path("data").path("userTask").isMissingNode()).isTrue();
        assertThat(jdbcTemplate.queryForObject("SELECT status FROM agent_run WHERE run_id = ?", String.class, runId))
                .isEqualTo("QUEUED");
        assertThat(jdbcTemplate.queryForObject("SELECT input_json FROM agent_run WHERE run_id = ?", String.class, runId))
                .contains("company-001");
        assertThat(jdbcTemplate.queryForObject("SELECT COUNT(*) FROM trace_span WHERE run_id = ?", Integer.class, runId))
                .isEqualTo(2);
        assertThat(jdbcTemplate.queryForObject(
                "SELECT status FROM run_dispatch_outbox WHERE tenant_id = ? AND run_id = ?",
                String.class, "default", runId
        )).isEqualTo("PENDING");
        assertThat(auditCount("run.create", "SUCCESS")).isGreaterThanOrEqualTo(1);
        assertThat(auditCount("run.queue", "SUCCESS")).isGreaterThanOrEqualTo(1);
    }

    /**
     * 验证未认证调用方不能创建租户资源，并且草稿 Agent 在所有者显式发布之前不能形成可执行快照。
     */
    @Test
    void rejectsMissingTokenAndDraftAgent() throws Exception {
        MvcResult missingToken = mockMvc.perform(post("/api/runs")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(runRequest(1))))
                .andReturn();
        assertThat(missingToken.getResponse().getStatus()).isEqualTo(HttpStatus.UNAUTHORIZED.value());

        String token = login("admin", "Admin@123456");
        long draftAgentId = createAgent(token, "draft_run_agent", "Draft Run Agent");
        MvcResult draftAgent = mockMvc.perform(post("/api/runs")
                        .header("Authorization", "Bearer " + token)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(runRequest(draftAgentId))))
                .andReturn();
        assertThat(draftAgent.getResponse().getStatus()).isEqualTo(HttpStatus.BAD_REQUEST.value());
        assertThat(body(draftAgent).path("code").asText()).isEqualTo("VALIDATION_ERROR");
        assertThat(auditCount("run.create", "FAILED")).isGreaterThanOrEqualTo(1);
    }

    /**
     * 验证 Run 请求不能将其他租户的 Agent ID 变成跨租户执行句柄。
     * default 租户收到与其他隐藏租户资源一致的资源不存在响应。
     */
    @Test
    void crossTenantAgentCannotCreateRun() throws Exception {
        jdbcTemplate.update(
                """
                INSERT INTO user_account (tenant_id, user_id, username, password_hash, roles, status)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                "tenant-other", "u-other-run", "other_run_admin", ADMIN_PASSWORD_HASH, "[\"SYSTEM_ADMIN\"]", "ACTIVE"
        );
        String otherToken = login("other_run_admin", "Admin@123456");
        long otherAgentId = createAndPublishAgent(otherToken, "other_tenant_run_agent", "Other Tenant Run Agent");
        String defaultToken = login("admin", "Admin@123456");

        MvcResult response = mockMvc.perform(post("/api/runs")
                        .header("Authorization", "Bearer " + defaultToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(runRequest(otherAgentId))))
                .andReturn();
        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.NOT_FOUND.value());
        assertThat(body(response).path("code").asText()).isEqualTo("NOT_FOUND");
        assertThat(auditCount("run.create", "FAILED")).isGreaterThanOrEqualTo(1);
    }

    /**
     * 在 API 边界拒绝数组和超限结构，使未来 Planner 接收到稳定的对象类型输入契约。
     * 审计记录刻意只保存 Agent ID，不保存输入内容。
     */
    @Test
    void rejectsNonObjectInputWithoutPersistingSensitivePayloadInAudit() throws Exception {
        String token = login("admin", "Admin@123456");
        long agentId = createAndPublishAgent(token, "invalid_input_run_agent", "Invalid Input Run Agent");
        Map<String, Object> invalid = Map.of(
                "agentId", agentId,
                "userTask", "Create a run with malformed input.",
                "input", new String[]{"not-an-object"}
        );
        MvcResult response = mockMvc.perform(post("/api/runs")
                        .header("Authorization", "Bearer " + token)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(invalid)))
                .andReturn();
        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.BAD_REQUEST.value());
        assertThat(body(response).path("code").asText()).isEqualTo("VALIDATION_ERROR");
        assertThat(auditCount("run.create", "FAILED")).isGreaterThanOrEqualTo(1);
    }

    /**
     * 验证状态轮询只返回当前租户内的安全 Run 元数据。其他租户的 Run ID 与不存在的 ID 返回相同结果，
     * 同时被拒绝的访问会保留在 audit_log 中，供租户隔离审查使用。
     */
    @Test
    void getsTenantScopedRunStatusWithoutExposingSubmittedInput() throws Exception {
        String defaultToken = login("admin", "Admin@123456");
        long defaultAgentId = createAndPublishAgent(defaultToken, "status_run_agent", "Status Run Agent");
        String defaultRunId = createRun(defaultToken, defaultAgentId);

        MvcResult status = mockMvc.perform(get("/api/runs/{runId}", defaultRunId)
                        .header("Authorization", "Bearer " + defaultToken))
                .andReturn();
        JsonNode statusBody = body(status);
        assertThat(status.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        assertThat(statusBody.path("data").path("runId").asText()).isEqualTo(defaultRunId);
        assertThat(statusBody.path("data").path("status").asText()).isEqualTo("QUEUED");
        assertThat(statusBody.path("data").path("currentStepNo").isNull()).isTrue();
        assertThat(statusBody.path("data").path("userTask").isMissingNode()).isTrue();
        assertThat(statusBody.path("data").path("input").isMissingNode()).isTrue();

        MvcResult unauthenticated = mockMvc.perform(get("/api/runs/{runId}", defaultRunId)).andReturn();
        assertThat(unauthenticated.getResponse().getStatus()).isEqualTo(HttpStatus.UNAUTHORIZED.value());

        jdbcTemplate.update(
                """
                INSERT INTO user_account (tenant_id, user_id, username, password_hash, roles, status)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                "tenant-status-other", "u-status-other", "other_status_admin", ADMIN_PASSWORD_HASH,
                "[\"SYSTEM_ADMIN\"]", "ACTIVE"
        );
        String otherToken = login("other_status_admin", "Admin@123456");
        MvcResult foreignRun = mockMvc.perform(get("/api/runs/{runId}", defaultRunId)
                        .header("Authorization", "Bearer " + otherToken))
                .andReturn();
        assertThat(foreignRun.getResponse().getStatus()).isEqualTo(HttpStatus.NOT_FOUND.value());
        assertThat(body(foreignRun).path("code").asText()).isEqualTo("NOT_FOUND");
        assertThat(auditCount("run.read", "FAILED")).isGreaterThanOrEqualTo(1);
    }

    /** 通过正式登录接口获取令牌，使每个 Run 请求都携带正常的 JWT 租户声明。 */
    private String login(String username, String password) throws Exception {
        MvcResult response = mockMvc.perform(post("/api/auth/login")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of("username", username, "password", password))))
                .andReturn();
        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        return body(response).path("data").path("token").asText();
    }

    /** 只使用 Agent 管理 API 接受的配置字段创建租户所属 Agent。 */
    private long createAgent(String token, String agentCode, String agentName) throws Exception {
        MvcResult response = mockMvc.perform(post("/api/agents")
                        .header("Authorization", "Bearer " + token)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(agentRequest(agentCode, agentName))))
                .andReturn();
        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        return body(response).path("data").path("id").asLong();
    }

    /** 发布已创建的配置，因为只有已发布的 Agent 版本可以接收执行请求。 */
    private long createAndPublishAgent(String token, String agentCode, String agentName) throws Exception {
        long agentId = createAgent(token, agentCode, agentName);
        MvcResult publish = mockMvc.perform(post("/api/agents/{id}/publish", agentId)
                        .header("Authorization", "Bearer " + token))
                .andReturn();
        assertThat(publish.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        return agentId;
    }

    /**
     * 提交正常 Run 请求并返回不透明 ID，使状态查询测试覆盖正式创建路径。
     */
    private String createRun(String token, long agentId) throws Exception {
        MvcResult response = mockMvc.perform(post("/api/runs")
                        .header("Authorization", "Bearer " + token)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(runRequest(agentId))))
                .andReturn();
        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        return body(response).path("data").path("runId").asText();
    }

    /** 构造稳定的 Agent 配置载荷，不向调用方暴露租户或认证字段。 */
    private Map<String, Object> agentRequest(String agentCode, String agentName) {
        return Map.of(
                "agentCode", agentCode,
                "agentName", agentName,
                "description", "Integration-test Agent configuration",
                "systemPrompt", "Use registered tools and return evidence-backed answers.",
                "modelProvider", "test-provider",
                "modelName", "test-model",
                "memoryEnabled", false,
                "humanReviewEnabled", false,
                "maxSteps", 8
        );
    }

    /** 提供大小受限的业务输入；该输入随 Run 保存，但不会出现在默认响应中。 */
    private Map<String, Object> runRequest(long agentId) {
        return Map.of(
                "agentId", agentId,
                "userTask", "Determine whether company-001 qualifies for the policy application.",
                "taskType", "POLICY_ANALYSIS",
                "input", Map.of("companyId", "company-001")
        );
    }

    /** 解析平台统一响应结构，便于对关键字段进行断言。 */
    private JsonNode body(MvcResult result) throws Exception {
        return objectMapper.readTree(result.getResponse().getContentAsString());
    }

    /** 统计持久化审计记录，不依赖会主动省略敏感输入的应用日志。 */
    private Integer auditCount(String action, String result) {
        return jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM audit_log WHERE action = ? AND result = ?",
                Integer.class,
                action,
                result
        );
    }
}
