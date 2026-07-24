package com.agentflow.api.tool;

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
 * Exercises Tool Contract APIs through Spring Security to verify tenant propagation, risk rules, and audit writes.
 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
@AutoConfigureMockMvc
@ActiveProfiles("test")
class ToolApiIntegrationTests {
    private static final String ADMIN_PASSWORD_HASH = "$2a$10$YjVMvr8FKCSXBonMDcekoOJm28/AveNFHTfleYzWS/lBSkJkBmefC";

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private ObjectMapper objectMapper;

    @Autowired
    private JdbcTemplate jdbcTemplate;

    /**
     * Verifies contract CRUD, server-enforced review policy, disable immutability, and safe audit persistence.
     */
    @Test
    void managesToolContractWithinTenantAndWritesAuditRecords() throws Exception {
        String token = login("admin", "Admin@123456");
        long id = createTool(token, "policy_lookup_tool", "Policy Lookup Tool");

        MvcResult listResponse = mockMvc.perform(get("/api/tools?page=0&size=20")
                        .header("Authorization", "Bearer " + token))
                .andReturn();
        JsonNode listBody = body(listResponse);
        assertThat(listResponse.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        assertThat(listBody.path("data").path("total").asLong()).isGreaterThanOrEqualTo(1);

        MvcResult updateResponse = mockMvc.perform(put("/api/tools/{id}", id)
                        .header("Authorization", "Bearer " + token)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(updateRequest("Policy Lookup Writer"))))
                .andReturn();
        JsonNode updated = body(updateResponse).path("data");
        assertThat(updateResponse.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        assertThat(updated.path("toolName").asText()).isEqualTo("Policy Lookup Writer");
        assertThat(updated.path("riskLevel").asText()).isEqualTo("HIGH");
        assertThat(updated.path("needHumanReview").asBoolean()).isTrue();
        assertThat(updated.path("inputSchema").isObject()).isTrue();
        assertThat(updated.path("tenantId").isMissingNode()).isTrue();

        MvcResult disableResponse = authenticatedPost("/api/tools/" + id + "/disable", token);
        assertThat(disableResponse.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        assertThat(body(disableResponse).path("data").path("enabled").asBoolean()).isFalse();

        MvcResult disabledUpdate = mockMvc.perform(put("/api/tools/{id}", id)
                        .header("Authorization", "Bearer " + token)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(updateRequest("Should Be Rejected"))))
                .andReturn();
        assertThat(disabledUpdate.getResponse().getStatus()).isEqualTo(HttpStatus.BAD_REQUEST.value());
        assertThat(body(disabledUpdate).path("code").asText()).isEqualTo("VALIDATION_ERROR");

        assertThat(auditCount("tool.create", "SUCCESS")).isGreaterThanOrEqualTo(1);
        assertThat(auditCount("tool.update", "SUCCESS")).isGreaterThanOrEqualTo(1);
        assertThat(auditCount("tool.disable", "SUCCESS")).isGreaterThanOrEqualTo(1);
    }

    /**
     * Verifies malformed contract shapes and unsafe LOW-risk side effects are rejected before persistence.
     */
    @Test
    void rejectsInvalidOrUnderclassifiedToolContract() throws Exception {
        String token = login("admin", "Admin@123456");
        Map<String, Object> invalidRequest = Map.ofEntries(
                Map.entry("toolCode", "invalid_schema_tool"),
                Map.entry("toolName", "Invalid Schema Tool"),
                Map.entry("toolType", "READ_DB"),
                Map.entry("inputSchema", List.of("not-an-object")),
                Map.entry("outputSchema", Map.of("type", "object")),
                Map.entry("riskLevel", "LOW"),
                Map.entry("sideEffect", false)
        );
        MvcResult invalidSchema = mockMvc.perform(post("/api/tools")
                        .header("Authorization", "Bearer " + token)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(invalidRequest)))
                .andReturn();
        assertThat(invalidSchema.getResponse().getStatus()).isEqualTo(HttpStatus.BAD_REQUEST.value());

        Map<String, Object> unsafeRiskRequest = Map.ofEntries(
                Map.entry("toolCode", "unsafe_risk_tool"),
                Map.entry("toolName", "Unsafe Risk Tool"),
                Map.entry("toolType", "WRITE_DB"),
                Map.entry("inputSchema", Map.of("type", "object")),
                Map.entry("outputSchema", Map.of("type", "object")),
                Map.entry("riskLevel", "MEDIUM"),
                Map.entry("sideEffect", false)
        );
        MvcResult unsafeRisk = mockMvc.perform(post("/api/tools")
                        .header("Authorization", "Bearer " + token)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(unsafeRiskRequest)))
                .andReturn();
        assertThat(unsafeRisk.getResponse().getStatus()).isEqualTo(HttpStatus.BAD_REQUEST.value());
        assertThat(body(unsafeRisk).path("code").asText()).isEqualTo("VALIDATION_ERROR");
        assertThat(auditCount("tool.create", "FAILED")).isGreaterThanOrEqualTo(2);
    }

    /**
     * Confirms Spring Security blocks Tool Contract writes before any tenant-owned record can be created.
     */
    @Test
    void createRejectsMissingToken() throws Exception {
        MvcResult response = mockMvc.perform(post("/api/tools")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(createRequest("unauthenticated_tool", "Unauthenticated Tool"))))
                .andReturn();
        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.UNAUTHORIZED.value());
        assertThat(body(response).path("code").asText()).isEqualTo("UNAUTHORIZED");
    }

    /**
     * Creates another tenant's contract and verifies the default tenant receives a concealed not-found result and audit event.
     */
    @Test
    void crossTenantToolIsHiddenAndFailedLookupIsAudited() throws Exception {
        jdbcTemplate.update(
                """
                INSERT INTO user_account (tenant_id, user_id, username, password_hash, roles, status)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                "tenant-other", "u-other-tool", "other_tool_admin", ADMIN_PASSWORD_HASH, "[\"SYSTEM_ADMIN\"]", "ACTIVE"
        );
        String otherToken = login("other_tool_admin", "Admin@123456");
        long otherToolId = createTool(otherToken, "other_tenant_tool", "Other Tenant Tool");
        String defaultToken = login("admin", "Admin@123456");

        MvcResult response = mockMvc.perform(get("/api/tools/{id}", otherToolId)
                        .header("Authorization", "Bearer " + defaultToken))
                .andReturn();
        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.NOT_FOUND.value());
        assertThat(body(response).path("code").asText()).isEqualTo("NOT_FOUND");
        assertThat(auditCount("tool.read", "FAILED")).isGreaterThanOrEqualTo(1);
    }

    /**
     * Logs in through the production authentication endpoint so all requests use the real JWT tenant context.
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
     * Creates a complete low-risk contract suitable for exercising persistence without invoking any external tool.
     */
    private long createTool(String token, String toolCode, String toolName) throws Exception {
        MvcResult response = mockMvc.perform(post("/api/tools")
                        .header("Authorization", "Bearer " + token)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(createRequest(toolCode, toolName))))
                .andReturn();
        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        JsonNode responseBody = body(response);
        assertThat(responseBody.path("data").path("enabled").asBoolean()).isTrue();
        assertThat(responseBody.path("data").path("version").asText()).isEqualTo("1.0.0");
        return responseBody.path("data").path("id").asLong();
    }

    /**
     * Supplies contract-only fields and deliberately excludes credentials, executable endpoints, and tenant ownership.
     */
    private Map<String, Object> createRequest(String toolCode, String toolName) {
        return Map.ofEntries(
                Map.entry("toolCode", toolCode),
                Map.entry("toolName", toolName),
                Map.entry("description", "Integration-test Tool Contract"),
                Map.entry("toolType", "READ_DB"),
                Map.entry("inputSchema", Map.of("type", "object", "required", List.of("query"))),
                Map.entry("outputSchema", Map.of("type", "object", "required", List.of("records"))),
                Map.entry("riskLevel", "LOW"),
                Map.entry("timeoutSeconds", 10),
                Map.entry("retryCount", 1),
                Map.entry("needHumanReview", false),
                Map.entry("idempotent", true),
                Map.entry("sideEffect", false)
        );
    }

    /**
     * Uses a HIGH-risk write contract to prove server policy adds human review even when the request opts out.
     */
    private Map<String, Object> updateRequest(String toolName) {
        return Map.ofEntries(
                Map.entry("toolName", toolName),
                Map.entry("description", "Updated integration-test Tool Contract"),
                Map.entry("toolType", "WRITE_DB"),
                Map.entry("inputSchema", Map.of("type", "object", "required", List.of("record"))),
                Map.entry("outputSchema", Map.of("type", "object", "required", List.of("result"))),
                Map.entry("riskLevel", "HIGH"),
                Map.entry("timeoutSeconds", 20),
                Map.entry("retryCount", 2),
                Map.entry("needHumanReview", false),
                Map.entry("idempotent", false),
                Map.entry("sideEffect", true)
        );
    }

    /**
     * Sends an empty lifecycle command body while preserving Bearer authentication.
     */
    private MvcResult authenticatedPost(String path, String token) throws Exception {
        return mockMvc.perform(post(path).header("Authorization", "Bearer " + token)).andReturn();
    }

    /**
     * Parses the unified API response envelope into a navigable JSON structure for assertions.
     */
    private JsonNode body(MvcResult result) throws Exception {
        return objectMapper.readTree(result.getResponse().getContentAsString());
    }

    /**
     * Counts persisted audit events to verify the storage contract instead of relying on logs.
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
