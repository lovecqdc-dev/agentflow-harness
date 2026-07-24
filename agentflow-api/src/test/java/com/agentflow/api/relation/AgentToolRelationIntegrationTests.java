package com.agentflow.api.relation;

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

import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

/**
 * Exercises Agent Tool bindings through authentication to verify tenant isolation, lifecycle boundaries, and audits.
 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
@AutoConfigureMockMvc
@ActiveProfiles("test")
class AgentToolRelationIntegrationTests {
    private static final String ADMIN_PASSWORD_HASH = "$2a$10$YjVMvr8FKCSXBonMDcekoOJm28/AveNFHTfleYzWS/lBSkJkBmefC";

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private ObjectMapper objectMapper;

    @Autowired
    private JdbcTemplate jdbcTemplate;

    /**
     * Verifies normal binding lifecycle and prevents published Agents from receiving contract changes.
     */
    @Test
    void managesBindingLifecycleAndWritesAuditRecords() throws Exception {
        String token = login("admin", "Admin@123456");
        long agentId = createAgent(token, "relation_learning_agent");
        long toolId = createTool(token, "relation_learning_tool");

        MvcResult bind = authenticatedPost("/api/agents/" + agentId + "/tools", token,
                Map.of("toolId", toolId));
        assertThat(bind.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        assertThat(body(bind).path("data").path("enabled").asBoolean()).isTrue();
        assertThat(body(bind).path("data").path("toolCode").asText()).isEqualTo("relation_learning_tool");

        MvcResult duplicate = authenticatedPost("/api/agents/" + agentId + "/tools", token,
                Map.of("toolId", toolId));
        assertThat(duplicate.getResponse().getStatus()).isEqualTo(HttpStatus.BAD_REQUEST.value());

        MvcResult disable = authenticatedPost("/api/agents/" + agentId + "/tools/" + toolId + "/disable", token, null);
        assertThat(body(disable).path("data").path("enabled").asBoolean()).isFalse();
        MvcResult enable = authenticatedPost("/api/agents/" + agentId + "/tools/" + toolId + "/enable", token, null);
        assertThat(body(enable).path("data").path("enabled").asBoolean()).isTrue();

        MvcResult publish = authenticatedPost("/api/agents/" + agentId + "/publish", token, null);
        assertThat(body(publish).path("data").path("status").asText()).isEqualTo("PUBLISHED");
        MvcResult publishedDisable = authenticatedPost("/api/agents/" + agentId + "/tools/" + toolId + "/disable", token, null);
        assertThat(publishedDisable.getResponse().getStatus()).isEqualTo(HttpStatus.BAD_REQUEST.value());

        MvcResult list = mockMvc.perform(get("/api/agents/{id}/tools", agentId)
                        .header("Authorization", "Bearer " + token))
                .andReturn();
        assertThat(list.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        assertThat(body(list).path("data").size()).isEqualTo(1);
        assertThat(auditCount("agent.tool.bind", "SUCCESS")).isGreaterThanOrEqualTo(1);
        assertThat(auditCount("agent.tool.disable", "SUCCESS")).isGreaterThanOrEqualTo(1);
        assertThat(auditCount("agent.tool.enable", "SUCCESS")).isGreaterThanOrEqualTo(1);
    }

    /**
     * Verifies a globally disabled Tool Contract cannot be bound even before a Tool Gateway exists.
     */
    @Test
    void rejectsBindingDisabledTool() throws Exception {
        String token = login("admin", "Admin@123456");
        long agentId = createAgent(token, "disabled_tool_agent");
        long toolId = createTool(token, "disabled_global_tool");
        authenticatedPost("/api/tools/" + toolId + "/disable", token, null);

        MvcResult response = authenticatedPost("/api/agents/" + agentId + "/tools", token, Map.of("toolId", toolId));
        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.BAD_REQUEST.value());
        assertThat(body(response).path("code").asText()).isEqualTo("VALIDATION_ERROR");
        assertThat(auditCount("agent.tool.bind", "FAILED")).isGreaterThanOrEqualTo(1);
    }

    /**
     * Verifies an Agent owned by another tenant is not visible through nested binding endpoints.
     */
    @Test
    void crossTenantAgentIsHidden() throws Exception {
        jdbcTemplate.update(
                "INSERT INTO user_account (tenant_id, user_id, username, password_hash, roles, status) VALUES (?, ?, ?, ?, ?, ?)",
                "tenant-other", "u-other-relation", "other_relation_admin", ADMIN_PASSWORD_HASH, "[\"SYSTEM_ADMIN\"]", "ACTIVE"
        );
        String otherToken = login("other_relation_admin", "Admin@123456");
        long otherAgentId = createAgent(otherToken, "other_relation_agent");
        String defaultToken = login("admin", "Admin@123456");

        MvcResult response = mockMvc.perform(get("/api/agents/{id}/tools", otherAgentId)
                        .header("Authorization", "Bearer " + defaultToken))
                .andReturn();
        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.NOT_FOUND.value());
        assertThat(body(response).path("code").asText()).isEqualTo("NOT_FOUND");
        assertThat(auditCount("agent.tool.list", "FAILED")).isGreaterThanOrEqualTo(1);
    }

    /**
     * Uses the production login endpoint to populate the same JWT tenant context used by all relation operations.
     */
    private String login(String username, String password) throws Exception {
        MvcResult response = mockMvc.perform(post("/api/auth/login")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of("username", username, "password", password))))
                .andReturn();
        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        return body(response).path("data").path("token").asText();
    }

    /**
     * Creates a DRAFT Agent because bindings are intentionally mutable only before publication.
     */
    private long createAgent(String token, String code) throws Exception {
        Map<String, Object> request = Map.ofEntries(
                Map.entry("agentCode", code), Map.entry("agentName", code), Map.entry("description", "Relation test Agent"),
                Map.entry("systemPrompt", "Use only registered tools."), Map.entry("modelProvider", "test"),
                Map.entry("modelName", "test-model"), Map.entry("memoryEnabled", false),
                Map.entry("humanReviewEnabled", false), Map.entry("maxSteps", 4)
        );
        MvcResult response = authenticatedPost("/api/agents", token, request);
        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        return body(response).path("data").path("id").asLong();
    }

    /**
     * Creates a low-risk read Tool Contract without an executable endpoint or sensitive configuration value.
     */
    private long createTool(String token, String code) throws Exception {
        Map<String, Object> request = Map.ofEntries(
                Map.entry("toolCode", code), Map.entry("toolName", code), Map.entry("description", "Relation test Tool"),
                Map.entry("toolType", "READ_DB"), Map.entry("inputSchema", Map.of("type", "object")),
                Map.entry("outputSchema", Map.of("type", "object")), Map.entry("riskLevel", "LOW"),
                Map.entry("timeoutSeconds", 10), Map.entry("retryCount", 0), Map.entry("needHumanReview", false),
                Map.entry("idempotent", true), Map.entry("sideEffect", false)
        );
        MvcResult response = authenticatedPost("/api/tools", token, request);
        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        return body(response).path("data").path("id").asLong();
    }

    /**
     * Sends either a JSON body or an empty lifecycle request without bypassing Bearer authentication.
     */
    private MvcResult authenticatedPost(String path, String token, Object request) throws Exception {
        var builder = post(path).header("Authorization", "Bearer " + token);
        if (request != null) {
            builder.contentType(MediaType.APPLICATION_JSON).content(objectMapper.writeValueAsString(request));
        }
        return mockMvc.perform(builder).andReturn();
    }

    /**
     * Parses the unified response envelope for assertions without depending on controller implementation types.
     */
    private JsonNode body(MvcResult result) throws Exception {
        return objectMapper.readTree(result.getResponse().getContentAsString());
    }

    /**
     * Counts persisted relation audit events to verify the database contract rather than application logs.
     */
    private Integer auditCount(String action, String result) {
        return jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM audit_log WHERE action = ? AND result = ?", Integer.class, action, result
        );
    }
}
