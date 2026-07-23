package com.agentflow.api.agent;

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
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put;

/**
 * Exercises the Agent API through Spring Security to verify tenant propagation, lifecycle controls, and audit writes.
 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
@AutoConfigureMockMvc
@ActiveProfiles("test")
class AgentApiIntegrationTests {
    private static final String ADMIN_PASSWORD_HASH = "$2a$10$YjVMvr8FKCSXBonMDcekoOJm28/AveNFHTfleYzWS/lBSkJkBmefC";

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private ObjectMapper objectMapper;

    @Autowired
    private JdbcTemplate jdbcTemplate;

    /**
     * Verifies the supported CRUD and lifecycle path while confirming unsafe published edits are rejected.
     */
    @Test
    void managesAgentWithinTenantAndWritesAuditRecords() throws Exception {
        String token = login("admin", "Admin@123456");
        long id = createAgent(token, "policy_agent_learning", "Policy Agent");

        MvcResult listResponse = mockMvc.perform(get("/api/agents?page=0&size=20")
                        .header("Authorization", "Bearer " + token))
                .andReturn();
        JsonNode listBody = body(listResponse);
        assertThat(listResponse.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        assertThat(listBody.path("data").path("total").asLong()).isGreaterThanOrEqualTo(1);

        MvcResult updateResponse = mockMvc.perform(put("/api/agents/{id}", id)
                        .header("Authorization", "Bearer " + token)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(updateRequest("Policy Agent Updated"))))
                .andReturn();
        assertThat(updateResponse.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        assertThat(body(updateResponse).path("data").path("agentName").asText()).isEqualTo("Policy Agent Updated");

        MvcResult publishResponse = authenticatedPost("/api/agents/" + id + "/publish", token);
        assertThat(publishResponse.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        assertThat(body(publishResponse).path("data").path("status").asText()).isEqualTo("PUBLISHED");

        MvcResult publishedUpdate = mockMvc.perform(put("/api/agents/{id}", id)
                        .header("Authorization", "Bearer " + token)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(updateRequest("Should Be Rejected"))))
                .andReturn();
        assertThat(publishedUpdate.getResponse().getStatus()).isEqualTo(HttpStatus.BAD_REQUEST.value());
        assertThat(body(publishedUpdate).path("code").asText()).isEqualTo("VALIDATION_ERROR");

        MvcResult disableResponse = authenticatedPost("/api/agents/" + id + "/disable", token);
        assertThat(body(disableResponse).path("data").path("status").asText()).isEqualTo("DISABLED");

        MvcResult archiveResponse = authenticatedPost("/api/agents/" + id + "/archive", token);
        assertThat(body(archiveResponse).path("data").path("status").asText()).isEqualTo("ARCHIVED");

        MvcResult versionsResponse = mockMvc.perform(get("/api/agents/{id}/versions", id)
                        .header("Authorization", "Bearer " + token))
                .andReturn();
        assertThat(versionsResponse.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        assertThat(body(versionsResponse).path("data").size()).isEqualTo(1);
        assertThat(auditCount("agent.create", "SUCCESS")).isGreaterThanOrEqualTo(1);
        assertThat(auditCount("agent.update", "SUCCESS")).isGreaterThanOrEqualTo(1);
        assertThat(auditCount("agent.publish", "SUCCESS")).isGreaterThanOrEqualTo(1);
        assertThat(auditCount("agent.disable", "SUCCESS")).isGreaterThanOrEqualTo(1);
        assertThat(auditCount("agent.archive", "SUCCESS")).isGreaterThanOrEqualTo(1);
    }

    /**
     * Confirms Spring Security blocks Agent writes before they can create a tenant-owned record.
     */
    @Test
    void createRejectsMissingToken() throws Exception {
        MvcResult response = mockMvc.perform(post("/api/agents")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(createRequest("unauthenticated_agent", "Unauthenticated"))))
                .andReturn();
        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.UNAUTHORIZED.value());
        assertThat(body(response).path("code").asText()).isEqualTo("UNAUTHORIZED");
    }

    /**
     * Creates another tenant's Agent and verifies the default tenant receives only a not-found result plus a failed audit event.
     */
    @Test
    void crossTenantAgentIsHiddenAndFailedLookupIsAudited() throws Exception {
        jdbcTemplate.update(
                """
                INSERT INTO user_account (tenant_id, user_id, username, password_hash, roles, status)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                "tenant-other", "u-other", "other_admin", ADMIN_PASSWORD_HASH, "[\"SYSTEM_ADMIN\"]", "ACTIVE"
        );
        String otherToken = login("other_admin", "Admin@123456");
        long otherAgentId = createAgent(otherToken, "other_tenant_agent", "Other Tenant Agent");
        String defaultToken = login("admin", "Admin@123456");

        MvcResult response = mockMvc.perform(get("/api/agents/{id}", otherAgentId)
                        .header("Authorization", "Bearer " + defaultToken))
                .andReturn();
        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.NOT_FOUND.value());
        assertThat(body(response).path("code").asText()).isEqualTo("NOT_FOUND");
        assertThat(auditCount("agent.read", "FAILED")).isGreaterThanOrEqualTo(1);
    }

    /**
     * Logs in through the real authentication endpoint so each Agent request uses an authenticated tenant context.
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
     * Creates a complete request payload without tenant or tool-relation fields that are outside this task's scope.
     */
    private long createAgent(String token, String agentCode, String agentName) throws Exception {
        MvcResult response = mockMvc.perform(post("/api/agents")
                        .header("Authorization", "Bearer " + token)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(createRequest(agentCode, agentName))))
                .andReturn();
        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        JsonNode responseBody = body(response);
        assertThat(responseBody.path("data").path("status").asText()).isEqualTo("DRAFT");
        assertThat(responseBody.path("data").path("createdAt").isNull()).isFalse();
        assertThat(responseBody.path("data").path("updatedAt").isNull()).isFalse();
        assertThat(responseBody.path("data").path("tenantId").isMissingNode()).isTrue();
        return responseBody.path("data").path("id").asLong();
    }

    /**
     * Supplies the creation fields supported before Agent-Tool relation and output-schema management exist.
     */
    private Map<String, Object> createRequest(String agentCode, String agentName) {
        return Map.of(
                "agentCode", agentCode,
                "agentName", agentName,
                "description", "Integration-test configuration",
                "systemPrompt", "Use registered tools and return evidence-backed answers.",
                "modelProvider", "test-provider",
                "modelName", "test-model",
                "memoryEnabled", false,
                "humanReviewEnabled", false,
                "maxSteps", 8
        );
    }

    /**
     * Supplies all mutable fields because update requests intentionally omit the immutable Agent code and lifecycle status.
     */
    private Map<String, Object> updateRequest(String agentName) {
        return Map.of(
                "agentName", agentName,
                "description", "Updated integration-test configuration",
                "systemPrompt", "Use registered tools, validate structured output, and cite evidence.",
                "modelProvider", "test-provider",
                "modelName", "test-model-v2",
                "memoryEnabled", true,
                "humanReviewEnabled", true,
                "maxSteps", 12
        );
    }

    /**
     * Sends an empty lifecycle command body while preserving Bearer authentication.
     */
    private MvcResult authenticatedPost(String path, String token) throws Exception {
        return mockMvc.perform(post(path).header("Authorization", "Bearer " + token)).andReturn();
    }

    /**
     * Parses the common response envelope into a navigable JSON structure for assertions.
     */
    private JsonNode body(MvcResult result) throws Exception {
        return objectMapper.readTree(result.getResponse().getContentAsString());
    }

    /**
     * Counts matching audit events so behavior is verified through the persistence contract rather than logs.
     */
    private Integer auditCount(String action, String result) {
        return jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM audit_log WHERE action = ? AND result = ?",
                Integer.class,
                action,
                result
        );
    }
}
