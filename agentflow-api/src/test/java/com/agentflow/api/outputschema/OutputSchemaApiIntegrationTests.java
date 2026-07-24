package com.agentflow.api.outputschema;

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
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put;

/**
 * Exercises reusable Output Schema contracts through the secured HTTP layer. These tests intentionally use
 * the login endpoint rather than injecting authentication, because tenant propagation and audit behavior are
 * part of the contract being verified.
 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
@AutoConfigureMockMvc
@ActiveProfiles("test")
class OutputSchemaApiIntegrationTests {
    private static final String ADMIN_PASSWORD_HASH = "$2a$10$YjVMvr8FKCSXBonMDcekoOJm28/AveNFHTfleYzWS/lBSkJkBmefC";

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private ObjectMapper objectMapper;

    @Autowired
    private JdbcTemplate jdbcTemplate;

    /**
     * Verifies the normal lifecycle: create, list, update, and logical disable. A disabled contract remains
     * readable for configuration history, but cannot be modified because a changed disabled contract would
     * make previous Agent executions difficult to explain during audit or incident review.
     */
    @Test
    void managesOutputSchemaWithinTenantAndWritesAuditRecords() throws Exception {
        String token = login("admin", "Admin@123456");
        long id = createSchema(token, "policy_result_contract", "Policy Result Contract");

        MvcResult list = mockMvc.perform(get("/api/output-schemas?page=0&size=20")
                        .header("Authorization", "Bearer " + token))
                .andReturn();
        assertThat(list.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        assertThat(body(list).path("data").path("total").asLong()).isGreaterThanOrEqualTo(1);

        MvcResult update = mockMvc.perform(put("/api/output-schemas/{id}", id)
                        .header("Authorization", "Bearer " + token)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(updateRequest("Updated Policy Result Contract"))))
                .andReturn();
        assertThat(update.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        assertThat(body(update).path("data").path("schemaName").asText()).isEqualTo("Updated Policy Result Contract");
        assertThat(body(update).path("data").path("schemaJson").isObject()).isTrue();

        MvcResult disable = authenticatedPost("/api/output-schemas/" + id + "/disable", token);
        assertThat(disable.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        assertThat(body(disable).path("data").path("enabled").asBoolean()).isFalse();

        MvcResult disabledUpdate = mockMvc.perform(put("/api/output-schemas/{id}", id)
                        .header("Authorization", "Bearer " + token)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(updateRequest("Rejected Update"))))
                .andReturn();
        assertThat(disabledUpdate.getResponse().getStatus()).isEqualTo(HttpStatus.BAD_REQUEST.value());
        assertThat(body(disabledUpdate).path("code").asText()).isEqualTo("VALIDATION_ERROR");
        assertThat(auditCount("output-schema.create", "SUCCESS")).isGreaterThanOrEqualTo(1);
        assertThat(auditCount("output-schema.update", "SUCCESS")).isGreaterThanOrEqualTo(1);
        assertThat(auditCount("output-schema.disable", "SUCCESS")).isGreaterThanOrEqualTo(1);
        assertThat(auditCount("output-schema.update", "FAILED")).isGreaterThanOrEqualTo(1);
    }

    /**
     * Confirms a contract must be a JSON object and that Spring Security stops unauthenticated writes before
     * the service can create any tenant-owned record.
     */
    @Test
    void rejectsInvalidSchemaShapeAndMissingToken() throws Exception {
        String token = login("admin", "Admin@123456");
        Map<String, Object> invalid = Map.of(
                "schemaCode", "invalid_schema_shape",
                "schemaName", "Invalid Schema Shape",
                "schemaJson", List.of("not-an-object")
        );
        MvcResult invalidResponse = mockMvc.perform(post("/api/output-schemas")
                        .header("Authorization", "Bearer " + token)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(invalid)))
                .andReturn();
        assertThat(invalidResponse.getResponse().getStatus()).isEqualTo(HttpStatus.BAD_REQUEST.value());
        assertThat(body(invalidResponse).path("code").asText()).isEqualTo("VALIDATION_ERROR");

        MvcResult missingToken = mockMvc.perform(post("/api/output-schemas")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(createRequest("unauthenticated_schema", "Unauthenticated Schema"))))
                .andReturn();
        assertThat(missingToken.getResponse().getStatus()).isEqualTo(HttpStatus.UNAUTHORIZED.value());
        assertThat(body(missingToken).path("code").asText()).isEqualTo("UNAUTHORIZED");
    }

    /**
     * Verifies another tenant's schema is concealed as not found and that the failed lookup is retained in
     * audit history instead of exposing a cross-tenant contract identifier to the caller.
     */
    @Test
    void crossTenantOutputSchemaIsHiddenAndFailedLookupIsAudited() throws Exception {
        jdbcTemplate.update(
                """
                INSERT INTO user_account (tenant_id, user_id, username, password_hash, roles, status)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                "tenant-other", "u-other-schema", "other_schema_admin", ADMIN_PASSWORD_HASH, "[\"SYSTEM_ADMIN\"]", "ACTIVE"
        );
        String otherToken = login("other_schema_admin", "Admin@123456");
        long otherSchemaId = createSchema(otherToken, "other_tenant_schema", "Other Tenant Schema");
        String defaultToken = login("admin", "Admin@123456");

        MvcResult response = mockMvc.perform(get("/api/output-schemas/{id}", otherSchemaId)
                        .header("Authorization", "Bearer " + defaultToken))
                .andReturn();
        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.NOT_FOUND.value());
        assertThat(body(response).path("code").asText()).isEqualTo("NOT_FOUND");
        assertThat(auditCount("output-schema.read", "FAILED")).isGreaterThanOrEqualTo(1);
    }

    /**
     * Demonstrates the Agent reference boundary: a DRAFT Agent may use an enabled schema from its own tenant,
     * while a schema disabled after that binding remains historical data and cannot be assigned again.
     */
    @Test
    void agentCanReferenceEnabledSchemaButCannotAssignDisabledSchema() throws Exception {
        String token = login("admin", "Admin@123456");
        long schemaId = createSchema(token, "agent_result_contract", "Agent Result Contract");

        MvcResult createAgent = mockMvc.perform(post("/api/agents")
                        .header("Authorization", "Bearer " + token)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(agentRequest("output_schema_agent", "Output Schema Agent", schemaId))))
                .andReturn();
        assertThat(createAgent.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        long agentId = body(createAgent).path("data").path("id").asLong();
        assertThat(body(createAgent).path("data").path("outputSchemaId").asLong()).isEqualTo(schemaId);

        MvcResult disable = authenticatedPost("/api/output-schemas/" + schemaId + "/disable", token);
        assertThat(disable.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());

        MvcResult rejectedAgentUpdate = mockMvc.perform(put("/api/agents/{id}", agentId)
                        .header("Authorization", "Bearer " + token)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(agentUpdateRequest("Output Schema Agent", schemaId))))
                .andReturn();
        assertThat(rejectedAgentUpdate.getResponse().getStatus()).isEqualTo(HttpStatus.BAD_REQUEST.value());
        assertThat(body(rejectedAgentUpdate).path("code").asText()).isEqualTo("VALIDATION_ERROR");
        assertThat(auditCount("agent.output-schema.assign", "FAILED")).isGreaterThanOrEqualTo(1);
    }

    /** Logs in through the production endpoint so tests receive the same JWT claims as external callers. */
    private String login(String username, String password) throws Exception {
        MvcResult response = mockMvc.perform(post("/api/auth/login")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of("username", username, "password", password))))
                .andReturn();
        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        return body(response).path("data").path("token").asText();
    }

    /** Creates a schema through the public API and returns only its generated identifier to the test. */
    private long createSchema(String token, String schemaCode, String schemaName) throws Exception {
        MvcResult response = mockMvc.perform(post("/api/output-schemas")
                        .header("Authorization", "Bearer " + token)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(createRequest(schemaCode, schemaName))))
                .andReturn();
        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        assertThat(body(response).path("data").path("enabled").asBoolean()).isTrue();
        return body(response).path("data").path("id").asLong();
    }

    /** Supplies a minimal reusable JSON-object contract without embedding credentials or runtime execution details. */
    private Map<String, Object> createRequest(String schemaCode, String schemaName) {
        return Map.of(
                "schemaCode", schemaCode,
                "schemaName", schemaName,
                "description", "Integration-test final output contract",
                "schemaJson", Map.of("type", "object", "required", List.of("conclusion", "evidence"))
        );
    }

    /** Supplies all mutable schema fields because codes and versions remain stable identity fields. */
    private Map<String, Object> updateRequest(String schemaName) {
        return Map.of(
                "schemaName", schemaName,
                "description", "Updated integration-test final output contract",
                "schemaJson", Map.of("type", "object", "required", List.of("conclusion"), "properties", Map.of("conclusion", Map.of("type", "string")))
        );
    }

    /** Builds an Agent payload with an optional output-schema reference for cross-module integration coverage. */
    private Map<String, Object> agentRequest(String agentCode, String agentName, long outputSchemaId) {
        return Map.of(
                "agentCode", agentCode,
                "agentName", agentName,
                "description", "Integration-test Agent with a structured output contract",
                "systemPrompt", "Use registered tools and return an evidence-backed structured result.",
                "modelProvider", "test-provider",
                "modelName", "test-model",
                "outputSchemaId", outputSchemaId,
                "memoryEnabled", false,
                "humanReviewEnabled", false,
                "maxSteps", 8
        );
    }

    /** Preserves the Agent's mutable fields while attempting to reuse a disabled schema. */
    private Map<String, Object> agentUpdateRequest(String agentName, long outputSchemaId) {
        return Map.of(
                "agentName", agentName,
                "description", "Updated Agent contract reference",
                "systemPrompt", "Use registered tools and return an evidence-backed structured result.",
                "modelProvider", "test-provider",
                "modelName", "test-model-v2",
                "outputSchemaId", outputSchemaId,
                "memoryEnabled", true,
                "humanReviewEnabled", false,
                "maxSteps", 8
        );
    }

    /** Sends a lifecycle command body while preserving the caller's authenticated tenant context. */
    private MvcResult authenticatedPost(String path, String token) throws Exception {
        return mockMvc.perform(post(path).header("Authorization", "Bearer " + token)).andReturn();
    }

    /** Parses the common API response envelope into a navigable assertion structure. */
    private JsonNode body(MvcResult result) throws Exception {
        return objectMapper.readTree(result.getResponse().getContentAsString());
    }

    /** Counts persisted audit records rather than relying on application logs that intentionally omit sensitive payloads. */
    private Integer auditCount(String action, String result) {
        return jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM audit_log WHERE action = ? AND result = ?",
                Integer.class,
                action,
                result
        );
    }
}
