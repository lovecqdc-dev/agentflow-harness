package com.agentflow.api.run;

import com.agentflow.api.common.RuntimeControlUnavailableException;
import com.agentflow.api.run.control.RuntimeRunControlClient;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;

import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

/**
 * 验证公共控制接口的 JWT、租户、状态、Runtime 转发和恢复投递边界。
 *
 * <p>Runtime 数据库事务由 Python 测试覆盖；这里使用可观察客户端替身，并在返回前模拟 Runtime
 * 已提交的数据库状态，避免集成测试依赖真实网络服务。</p>
 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
@AutoConfigureMockMvc
@ActiveProfiles("test")
class AgentRunControlApiIntegrationTests {
    private static final String ADMIN_PASSWORD_HASH =
            "$2a$10$YjVMvr8FKCSXBonMDcekoOJm28/AveNFHTfleYzWS/lBSkJkBmefC";

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private ObjectMapper objectMapper;

    @Autowired
    private JdbcTemplate jdbcTemplate;

    @MockBean
    private RuntimeRunControlClient runtimeRunControlClient;

    /**
     * 恢复成功后 API 必须返回 RUNNING，并把已完成的原始 outbox 重新置为 PENDING。
     */
    @Test
    void resumesPausedRunAndReactivatesReliableDispatch() throws Exception {
        String token = login("admin", "Admin@123456");
        long agentId = createAndPublishAgent(token, "control_resume_agent");
        String runId = createRun(token, agentId);
        jdbcTemplate.update(
                "UPDATE agent_run SET status = 'PAUSED', current_step_no = 1 WHERE run_id = ?",
                runId
        );
        jdbcTemplate.update(
                "UPDATE run_dispatch_outbox SET status = 'DISPATCHED', dispatched_at = CURRENT_TIMESTAMP "
                        + "WHERE run_id = ?",
                runId
        );
        doAnswer(invocation -> {
            jdbcTemplate.update(
                    "UPDATE agent_run SET status = 'RUNNING', updated_at = CURRENT_TIMESTAMP WHERE run_id = ?",
                    runId
            );
            return null;
        }).when(runtimeRunControlClient).resume("default", runId, "u001");

        MvcResult response = mockMvc.perform(post("/api/runs/{runId}/resume", runId)
                        .header("Authorization", "Bearer " + token))
                .andReturn();

        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        assertThat(body(response).path("data").path("status").asText()).isEqualTo("RUNNING");
        assertThat(jdbcTemplate.queryForObject(
                "SELECT status FROM run_dispatch_outbox WHERE run_id = ?",
                String.class,
                runId
        )).isEqualTo("PENDING");
        assertThat(auditCount("run.resume.request", "SUCCESS")).isGreaterThanOrEqualTo(1);
    }

    /**
     * 取消只接受 Runtime 已提交的 CANCELED 事实，并记录当前 JWT 用户为请求人。
     */
    @Test
    void cancelsRunningRunThroughProtectedRuntimeClient() throws Exception {
        String token = login("admin", "Admin@123456");
        long agentId = createAndPublishAgent(token, "control_cancel_agent");
        String runId = createRun(token, agentId);
        jdbcTemplate.update("UPDATE agent_run SET status = 'RUNNING' WHERE run_id = ?", runId);
        doAnswer(invocation -> {
            jdbcTemplate.update(
                    "UPDATE agent_run SET status = 'CANCELED', updated_at = CURRENT_TIMESTAMP WHERE run_id = ?",
                    runId
            );
            return null;
        }).when(runtimeRunControlClient).cancel("default", runId, "u001");

        MvcResult response = mockMvc.perform(post("/api/runs/{runId}/cancel", runId)
                        .header("Authorization", "Bearer " + token))
                .andReturn();

        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        assertThat(body(response).path("data").path("status").asText()).isEqualTo("CANCELED");
        assertThat(auditCount("run.cancel.request", "SUCCESS")).isGreaterThanOrEqualTo(1);
        verify(runtimeRunControlClient).cancel("default", runId, "u001");
    }

    /**
     * 非法状态和跨租户资源必须在 API 边界被拒绝，不能接触内部 Runtime 客户端。
     */
    @Test
    void rejectsInvalidStateAndCrossTenantControlBeforeRuntimeCall() throws Exception {
        String token = login("admin", "Admin@123456");
        long agentId = createAndPublishAgent(token, "control_reject_agent");
        String queuedRunId = createRun(token, agentId);

        MvcResult invalid = mockMvc.perform(post("/api/runs/{runId}/cancel", queuedRunId)
                        .header("Authorization", "Bearer " + token))
                .andReturn();

        jdbcTemplate.update(
                """
                INSERT INTO user_account (tenant_id, user_id, username, password_hash, roles, status)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                "tenant-control-other",
                "u-control-other",
                "control_other_admin",
                ADMIN_PASSWORD_HASH,
                "[\"SYSTEM_ADMIN\"]",
                "ACTIVE"
        );
        String otherToken = login("control_other_admin", "Admin@123456");
        MvcResult crossTenant = mockMvc.perform(post("/api/runs/{runId}/resume", queuedRunId)
                        .header("Authorization", "Bearer " + otherToken))
                .andReturn();

        assertThat(invalid.getResponse().getStatus()).isEqualTo(HttpStatus.CONFLICT.value());
        assertThat(body(invalid).path("code").asText()).isEqualTo("RUN_STATUS_INVALID");
        assertThat(crossTenant.getResponse().getStatus()).isEqualTo(HttpStatus.NOT_FOUND.value());
        verify(runtimeRunControlClient, never()).resume(anyString(), anyString(), anyString());
        verify(runtimeRunControlClient, never()).cancel(anyString(), anyString(), anyString());
    }

    /**
     * Runtime 暂时不可达时返回可重试 503，并保持 PAUSED 与已完成 outbox 不变。
     */
    @Test
    void keepsPausedStateWhenRuntimeControlIsUnavailable() throws Exception {
        String token = login("admin", "Admin@123456");
        long agentId = createAndPublishAgent(token, "control_unavailable_agent");
        String runId = createRun(token, agentId);
        jdbcTemplate.update("UPDATE agent_run SET status = 'PAUSED' WHERE run_id = ?", runId);
        jdbcTemplate.update(
                "UPDATE run_dispatch_outbox SET status = 'DISPATCHED' WHERE run_id = ?",
                runId
        );
        doThrow(new RuntimeControlUnavailableException("Runtime control service is unavailable."))
                .when(runtimeRunControlClient)
                .resume("default", runId, "u001");

        MvcResult response = mockMvc.perform(post("/api/runs/{runId}/resume", runId)
                        .header("Authorization", "Bearer " + token))
                .andReturn();

        assertThat(response.getResponse().getStatus())
                .isEqualTo(HttpStatus.SERVICE_UNAVAILABLE.value());
        assertThat(body(response).path("code").asText()).isEqualTo("RUNTIME_UNAVAILABLE");
        assertThat(jdbcTemplate.queryForObject(
                "SELECT status FROM agent_run WHERE run_id = ?",
                String.class,
                runId
        )).isEqualTo("PAUSED");
        assertThat(jdbcTemplate.queryForObject(
                "SELECT status FROM run_dispatch_outbox WHERE run_id = ?",
                String.class,
                runId
        )).isEqualTo("DISPATCHED");
        assertThat(auditCount("run.resume.request", "FAILED")).isGreaterThanOrEqualTo(1);
    }

    /** 使用正式认证入口生成当前租户 JWT。 */
    private String login(String username, String password) throws Exception {
        MvcResult response = mockMvc.perform(post("/api/auth/login")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(
                                Map.of("username", username, "password", password)
                        )))
                .andReturn();
        return body(response).path("data").path("token").asText();
    }

    /** 创建并发布一个只用于控制测试的 Agent。 */
    private long createAndPublishAgent(String token, String code) throws Exception {
        MvcResult create = mockMvc.perform(post("/api/agents")
                        .header("Authorization", "Bearer " + token)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of(
                                "agentCode", code,
                                "agentName", code,
                                "description", "Run control integration Agent",
                                "systemPrompt", "Return structured test output.",
                                "modelProvider", "test-provider",
                                "modelName", "test-model",
                                "memoryEnabled", false,
                                "humanReviewEnabled", false,
                                "maxSteps", 4
                        ))))
                .andReturn();
        long agentId = body(create).path("data").path("id").asLong();
        mockMvc.perform(post("/api/agents/{id}/publish", agentId)
                        .header("Authorization", "Bearer " + token))
                .andReturn();
        return agentId;
    }

    /** 创建带有原始可靠投递 outbox 的 QUEUED Run。 */
    private String createRun(String token, long agentId) throws Exception {
        MvcResult response = mockMvc.perform(post("/api/runs")
                        .header("Authorization", "Bearer " + token)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of(
                                "agentId", agentId,
                                "userTask", "Validate run control behavior.",
                                "input", Map.of("caseId", "control-test")
                        ))))
                .andReturn();
        return body(response).path("data").path("runId").asText();
    }

    /** 解析统一响应。 */
    private JsonNode body(MvcResult result) throws Exception {
        return objectMapper.readTree(result.getResponse().getContentAsString());
    }

    /** 查询指定控制动作的审计结果数量。 */
    private Integer auditCount(String action, String result) {
        return jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM audit_log WHERE action = ? AND result = ?",
                Integer.class,
                action,
                result
        );
    }
}
