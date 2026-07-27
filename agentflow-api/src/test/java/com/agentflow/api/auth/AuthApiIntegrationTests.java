package com.agentflow.api.auth;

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

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
@AutoConfigureMockMvc
@ActiveProfiles("test")
class AuthApiIntegrationTests {
    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private ObjectMapper objectMapper;

    @Autowired
    private JdbcTemplate jdbcTemplate;

    @Test
    void loginReturnsJwtAndCurrentUserForDefaultAdmin() throws Exception {
        MvcResult response = login("admin", "Admin@123456");
        JsonNode body = body(response);

        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        assertThat(body.path("code").asText()).isEqualTo("0");
        assertThat(body.path("data").path("token").asText()).isNotBlank();
        JsonNode user = body.path("data").path("user");
        assertThat(user.path("userId").asText()).isEqualTo("u001");
        assertThat(user.path("username").asText()).isEqualTo("admin");
        assertThat(user.path("tenantId").asText()).isEqualTo("default");
        assertThat(user.path("roles").get(0).asText()).isEqualTo("SYSTEM_ADMIN");
    }

    @Test
    void loginRejectsInvalidPasswordWithUnifiedUnauthorizedResponse() throws Exception {
        MvcResult response = login("admin", "wrong-password");
        JsonNode body = body(response);

        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.UNAUTHORIZED.value());
        assertThat(body.path("code").asText()).isEqualTo("UNAUTHORIZED");
        assertThat(body.path("data").isNull()).isTrue();
    }

    /**
     * 请求体验证异常可能携带完整 DTO 描述，因此错误响应必须使用固定消息，不能回显同一请求中的密码。
     */
    @Test
    void loginValidationDoesNotEchoPassword() throws Exception {
        String passwordMarker = "validation-password-must-not-be-returned";
        MvcResult response = login("", passwordMarker);
        JsonNode body = body(response);

        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.BAD_REQUEST.value());
        assertThat(body.path("code").asText()).isEqualTo("VALIDATION_ERROR");
        assertThat(body.path("message").asText()).isEqualTo("Request validation failed.");
        assertThat(response.getResponse().getContentAsString()).doesNotContain(passwordMarker);
    }

    @Test
    void meRejectsMissingTokenWithUnifiedUnauthorizedResponse() throws Exception {
        MvcResult response = mockMvc.perform(get("/api/auth/me"))
                .andReturn();
        JsonNode body = body(response);

        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.UNAUTHORIZED.value());
        assertThat(body.path("code").asText()).isEqualTo("UNAUTHORIZED");
    }

    @Test
    void meRejectsInvalidTokenWithUnifiedUnauthorizedResponse() throws Exception {
        MvcResult response = mockMvc.perform(get("/api/auth/me").header("Authorization", "Bearer invalid-token"))
                .andReturn();
        JsonNode body = body(response);

        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.UNAUTHORIZED.value());
        assertThat(body.path("code").asText()).isEqualTo("UNAUTHORIZED");
    }

    @Test
    void meReturnsCurrentUserWhenBearerTokenIsValid() throws Exception {
        MvcResult loginResponse = login("admin", "Admin@123456");
        String token = body(loginResponse).path("data").path("token").asText();

        MvcResult response = mockMvc.perform(get("/api/auth/me").header("Authorization", "Bearer " + token))
                .andReturn();
        JsonNode body = body(response);

        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        JsonNode user = body.path("data");
        assertThat(user.path("userId").asText()).isEqualTo("u001");
        assertThat(user.path("username").asText()).isEqualTo("admin");
        assertThat(user.path("tenantId").asText()).isEqualTo("default");
        assertThat(user.path("roles").get(0).asText()).isEqualTo("SYSTEM_ADMIN");
    }

    @Test
    void authOperationsWriteAuditRecords() throws Exception {
        login("admin", "wrong-password");
        MvcResult loginResponse = login("admin", "Admin@123456");
        String token = body(loginResponse).path("data").path("token").asText();
        mockMvc.perform(get("/api/auth/me").header("Authorization", "Bearer " + token)).andReturn();

        Integer successfulLogins = auditCount("auth.login", "SUCCESS");
        Integer failedLogins = auditCount("auth.login", "FAILED");
        Integer currentUserViews = auditCount("auth.me", "SUCCESS");

        assertThat(successfulLogins).isGreaterThanOrEqualTo(1);
        assertThat(failedLogins).isGreaterThanOrEqualTo(1);
        assertThat(currentUserViews).isGreaterThanOrEqualTo(1);
    }

    private MvcResult login(String username, String password) throws Exception {
        return mockMvc.perform(post("/api/auth/login")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of("username", username, "password", password))))
                .andReturn();
    }

    private JsonNode body(MvcResult result) throws Exception {
        return objectMapper.readTree(result.getResponse().getContentAsString());
    }

    private Integer auditCount(String action, String result) {
        return jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM audit_log WHERE action = ? AND result = ?",
                Integer.class,
                action,
                result
        );
    }
}
