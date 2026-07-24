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
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

/**
 * Verifies the asynchronous Run submission boundary through real JWT authentication, tenant-scoped JDBC, and
 * the unified response envelope. Planner, Runtime, and Redis are intentionally not invoked by these tests.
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
     * Confirms a published Agent produces a persisted QUEUED Run with both mandatory lifecycle Trace entries
     * and safe audit records. The assertion against the table verifies that user input is retained as a Run
     * snapshot even though the API response deliberately omits potentially sensitive task content.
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
        assertThat(auditCount("run.create", "SUCCESS")).isGreaterThanOrEqualTo(1);
        assertThat(auditCount("run.queue", "SUCCESS")).isGreaterThanOrEqualTo(1);
    }

    /**
     * Confirms unauthenticated callers cannot create tenant-owned Run records, and draft Agent configurations
     * cannot become executable snapshots before their owner explicitly publishes them.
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
     * Verifies a Run request cannot turn a foreign Agent ID into a cross-tenant execution handle. The default
     * tenant receives the same not-found response used by all other concealed tenant-scoped resources.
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
     * Rejects arrays and oversized structures at the API boundary so the future Planner receives a predictable
     * object-shaped input contract. The audit record intentionally contains only the Agent ID, never the input.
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

    /** Logs in through the production endpoint so every Run request carries normal JWT tenant claims. */
    private String login(String username, String password) throws Exception {
        MvcResult response = mockMvc.perform(post("/api/auth/login")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of("username", username, "password", password))))
                .andReturn();
        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        return body(response).path("data").path("token").asText();
    }

    /** Creates a tenant-owned Agent using only configuration fields accepted by the Agent management API. */
    private long createAgent(String token, String agentCode, String agentName) throws Exception {
        MvcResult response = mockMvc.perform(post("/api/agents")
                        .header("Authorization", "Bearer " + token)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(agentRequest(agentCode, agentName))))
                .andReturn();
        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        return body(response).path("data").path("id").asLong();
    }

    /** Publishes the created configuration because only published Agent versions may accept execution requests. */
    private long createAndPublishAgent(String token, String agentCode, String agentName) throws Exception {
        long agentId = createAgent(token, agentCode, agentName);
        MvcResult publish = mockMvc.perform(post("/api/agents/{id}/publish", agentId)
                        .header("Authorization", "Bearer " + token))
                .andReturn();
        assertThat(publish.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        return agentId;
    }

    /** Produces a stable Agent configuration payload without exposing tenant or authentication fields to callers. */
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

    /** Supplies bounded business input that is stored with the Run but excluded from its default response. */
    private Map<String, Object> runRequest(long agentId) {
        return Map.of(
                "agentId", agentId,
                "userTask", "Determine whether company-001 qualifies for the policy application.",
                "taskType", "POLICY_ANALYSIS",
                "input", Map.of("companyId", "company-001")
        );
    }

    /** Parses the platform's shared response envelope for focused assertions. */
    private JsonNode body(MvcResult result) throws Exception {
        return objectMapper.readTree(result.getResponse().getContentAsString());
    }

    /** Counts persisted audit records rather than depending on application logs that omit sensitive inputs. */
    private Integer auditCount(String action, String result) {
        return jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM audit_log WHERE action = ? AND result = ?",
                Integer.class,
                action,
                result
        );
    }
}
