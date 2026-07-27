package com.agentflow.api.review;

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
import org.springframework.jdbc.support.GeneratedKeyHolder;
import org.springframework.jdbc.support.KeyHolder;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;

import java.sql.PreparedStatement;
import java.sql.Statement;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

/**
 * 验证公开 Human Review 接口的 JWT、审批角色、租户隐藏、最小响应和可靠恢复边界。
 *
 * <p>Runtime 原子事务由 Python 测试覆盖；这里用可观察客户端替身模拟 Runtime 已提交的数据库
 * 事实，确保 Spring API 不会在请求线程中自行执行 Tool。</p>
 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
@AutoConfigureMockMvc
@ActiveProfiles("test")
class HumanReviewApiIntegrationTests {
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
     * 待审核列表和详情必须只返回治理元数据，不允许 Tool 输入输出或幂等键进入响应。
     */
    @Test
    void listsPendingReviewsWithSafeTenantScopedProjection() throws Exception {
        String token = login("admin", "Admin@123456");
        ReviewFixture fixture = createPendingReview("review_list_safe", "default");

        MvcResult pending = mockMvc.perform(get("/api/reviews/pending")
                        .header("Authorization", "Bearer " + token)
                        .param("page", "0")
                        .param("size", "100"))
                .andReturn();
        MvcResult detail = mockMvc.perform(get("/api/reviews/{reviewId}", fixture.reviewId())
                        .header("Authorization", "Bearer " + token))
                .andReturn();

        assertThat(pending.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        JsonNode items = body(pending).path("data").path("items");
        JsonNode item = findByReviewId(items, fixture.reviewId());
        assertThat(item.path("runId").asText()).isEqualTo(fixture.runId());
        assertThat(item.path("toolCode").asText()).isEqualTo(fixture.toolCode());
        assertThat(item.path("riskLevel").asText()).isEqualTo("HIGH");
        assertThat(item.has("inputJson")).isFalse();
        assertThat(item.has("outputJson")).isFalse();
        assertThat(item.has("idempotencyKey")).isFalse();
        assertThat(item.has("reviewContent")).isFalse();
        assertThat(detail.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
    }

    /**
     * 批准后 API 必须重新激活 outbox，且返回 Runtime 已提交的 APPROVED 审核事实。
     */
    @Test
    void approvesReviewAndReactivatesReliableDispatch() throws Exception {
        String token = login("admin", "Admin@123456");
        ReviewFixture fixture = createPendingReview("review_approve", "default");
        doAnswer(invocation -> {
            commitApprovedFacts(fixture);
            return null;
        }).when(runtimeRunControlClient).approveReview(
                "default",
                fixture.runId(),
                fixture.reviewId(),
                "u001",
                "确认允许执行"
        );

        MvcResult response = mockMvc.perform(post(
                        "/api/reviews/{reviewId}/approve",
                        fixture.reviewId())
                        .header("Authorization", "Bearer " + token)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(
                                Map.of("comment", "确认允许执行")
                        )))
                .andReturn();

        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        assertThat(body(response).path("data").path("reviewStatus").asText())
                .isEqualTo("APPROVED");
        assertThat(jdbcTemplate.queryForObject(
                "SELECT status FROM run_dispatch_outbox WHERE run_id = ?",
                String.class,
                fixture.runId()
        )).isEqualTo("PENDING");
        assertThat(auditCount("review.approve.request", "SUCCESS"))
                .isGreaterThanOrEqualTo(1);
        verify(runtimeRunControlClient).approveReview(
                "default",
                fixture.runId(),
                fixture.reviewId(),
                "u001",
                "确认允许执行"
        );
    }

    /**
     * 驳回后不得重新投递 Run，响应和审计都应反映 REJECTED 结论。
     */
    @Test
    void rejectsReviewWithoutReactivatingDispatch() throws Exception {
        String token = login("admin", "Admin@123456");
        ReviewFixture fixture = createPendingReview("review_reject", "default");
        doAnswer(invocation -> {
            commitRejectedFacts(fixture);
            return null;
        }).when(runtimeRunControlClient).rejectReview(
                "default",
                fixture.runId(),
                fixture.reviewId(),
                "u001",
                "风险不可接受"
        );

        MvcResult response = mockMvc.perform(post(
                        "/api/reviews/{reviewId}/reject",
                        fixture.reviewId())
                        .header("Authorization", "Bearer " + token)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(
                                Map.of("comment", "风险不可接受")
                        )))
                .andReturn();

        assertThat(response.getResponse().getStatus()).isEqualTo(HttpStatus.OK.value());
        assertThat(body(response).path("data").path("reviewStatus").asText())
                .isEqualTo("REJECTED");
        assertThat(jdbcTemplate.queryForObject(
                "SELECT status FROM run_dispatch_outbox WHERE run_id = ?",
                String.class,
                fixture.runId()
        )).isEqualTo("DISPATCHED");
        assertThat(auditCount("review.reject.request", "SUCCESS"))
                .isGreaterThanOrEqualTo(1);
    }

    /**
     * 无审批角色和跨租户请求都必须在接触 Runtime 前被拒绝。
     */
    @Test
    void rejectsUnprivilegedAndCrossTenantReviewRequests() throws Exception {
        ReviewFixture fixture = createPendingReview("review_access", "default");
        createUser(
                "default",
                "u-business-review",
                "business_review_user",
                "[\"BUSINESS_USER\"]"
        );
        createUser(
                "tenant-review-other",
                "u-other-reviewer",
                "other_review_user",
                "[\"REVIEWER\"]"
        );
        String businessToken = login("business_review_user", "Admin@123456");
        String otherToken = login("other_review_user", "Admin@123456");

        MvcResult forbidden = mockMvc.perform(get("/api/reviews/pending")
                        .header("Authorization", "Bearer " + businessToken))
                .andReturn();
        MvcResult concealed = mockMvc.perform(get(
                        "/api/reviews/{reviewId}",
                        fixture.reviewId())
                        .header("Authorization", "Bearer " + otherToken))
                .andReturn();

        assertThat(forbidden.getResponse().getStatus())
                .isEqualTo(HttpStatus.FORBIDDEN.value());
        assertThat(body(forbidden).path("code").asText()).isEqualTo("FORBIDDEN");
        assertThat(concealed.getResponse().getStatus())
                .isEqualTo(HttpStatus.NOT_FOUND.value());
        verify(runtimeRunControlClient, never()).approveReview(
                "default",
                fixture.runId(),
                fixture.reviewId(),
                "u-business-review",
                null
        );
    }

    /** 创建一套精确关联的 WAITING_REVIEW 数据库事实和已完成 outbox。 */
    private ReviewFixture createPendingReview(String suffix, String tenantId) {
        String runId = "run_" + suffix;
        String toolCode = "tool_" + suffix;
        jdbcTemplate.update(
                """
                INSERT INTO tool_config
                (tenant_id, tool_code, tool_name, description, tool_type,
                 input_schema, output_schema, risk_level, timeout_seconds,
                 retry_count, need_human_review, idempotent, side_effect,
                 enabled, version)
                VALUES (?, ?, ?, ?, 'HTTP_CALL', '{}', '{}', 'HIGH', 10,
                        0, TRUE, TRUE, TRUE, TRUE, '1.0.0')
                """,
                tenantId,
                toolCode,
                toolCode,
                "Human Review integration tool"
        );
        jdbcTemplate.update(
                """
                INSERT INTO agent_run
                (tenant_id, run_id, agent_id, agent_version, user_id, user_task,
                 status, current_step_no, created_at, updated_at)
                VALUES (?, ?, 1, '1.0.0', 'u001', 'sensitive task',
                        'WAITING_REVIEW', 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                """,
                tenantId,
                runId
        );
        jdbcTemplate.update(
                """
                INSERT INTO agent_step
                (tenant_id, run_id, step_no, step_type, step_name, tool_code,
                 input_json, depends_on, required, status, retry_count,
                 created_at, updated_at)
                VALUES (?, ?, 1, 'TOOL', 'review step', ?, '{"secret":"value"}',
                        '[]', TRUE, 'WAITING_REVIEW', 0,
                        CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                """,
                tenantId,
                runId,
                toolCode
        );
        KeyHolder callKey = new GeneratedKeyHolder();
        jdbcTemplate.update(connection -> {
            PreparedStatement statement = connection.prepareStatement(
                    """
                    INSERT INTO tool_call_log
                    (tenant_id, run_id, step_no, tool_code, tool_version,
                     idempotency_key, attempt_no, input_json, output_json,
                     status, risk_level, review_required, created_at, updated_at)
                    VALUES (?, ?, 1, ?, '1.0.0', ?, 1,
                            '{"secret":"tool-input"}', '{"secret":"tool-output"}',
                            'REVIEW_REQUIRED', 'HIGH', TRUE,
                            CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                    """,
                    Statement.RETURN_GENERATED_KEYS
            );
            statement.setString(1, tenantId);
            statement.setString(2, runId);
            statement.setString(3, toolCode);
            statement.setString(4, runId + ":1:1");
            return statement;
        }, callKey);
        long toolCallId = generatedId(callKey, "Tool Call");

        KeyHolder reviewKey = new GeneratedKeyHolder();
        jdbcTemplate.update(connection -> {
            PreparedStatement statement = connection.prepareStatement(
                    """
                    INSERT INTO human_review
                    (tenant_id, run_id, step_no, tool_call_id, review_type,
                     review_status, review_content, created_at, updated_at)
                    VALUES (?, ?, 1, ?, 'TOOL_CALL', 'PENDING',
                            '{"secret":"must-not-return"}',
                            CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                    """,
                    Statement.RETURN_GENERATED_KEYS
            );
            statement.setString(1, tenantId);
            statement.setString(2, runId);
            statement.setLong(3, toolCallId);
            return statement;
        }, reviewKey);
        long reviewId = generatedId(reviewKey, "Human Review");
        jdbcTemplate.update(
                """
                INSERT INTO run_dispatch_outbox
                (tenant_id, run_id, event_type, status, attempt_count,
                 next_attempt_at, dispatched_at, created_at, updated_at)
                VALUES (?, ?, 'RUN_QUEUED', 'DISPATCHED', 1,
                        CURRENT_TIMESTAMP, CURRENT_TIMESTAMP,
                        CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                """,
                tenantId,
                runId
        );
        return new ReviewFixture(reviewId, toolCallId, runId, toolCode);
    }

    /** 模拟 Runtime 在一个事务中提交通过后的最小可观察事实。 */
    private void commitApprovedFacts(ReviewFixture fixture) {
        jdbcTemplate.update(
                """
                UPDATE human_review
                SET review_status = 'APPROVED', reviewer_id = 'u001',
                    reviewed_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                fixture.reviewId()
        );
        jdbcTemplate.update(
                "UPDATE tool_call_log SET status = 'REVIEW_APPROVED' WHERE id = ?",
                fixture.toolCallId()
        );
        jdbcTemplate.update(
                "UPDATE agent_step SET status = 'READY' WHERE run_id = ? AND step_no = 1",
                fixture.runId()
        );
        jdbcTemplate.update(
                "UPDATE agent_run SET status = 'RUNNING' WHERE run_id = ?",
                fixture.runId()
        );
    }

    /** 模拟 Runtime 在一个事务中提交驳回后的最小可观察事实。 */
    private void commitRejectedFacts(ReviewFixture fixture) {
        jdbcTemplate.update(
                """
                UPDATE human_review
                SET review_status = 'REJECTED', reviewer_id = 'u001',
                    reviewed_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                fixture.reviewId()
        );
        jdbcTemplate.update(
                "UPDATE tool_call_log SET status = 'REVIEW_REJECTED' WHERE id = ?",
                fixture.toolCallId()
        );
        jdbcTemplate.update(
                "UPDATE agent_step SET status = 'FAILED_TERMINAL' "
                        + "WHERE run_id = ? AND step_no = 1",
                fixture.runId()
        );
        jdbcTemplate.update(
                "UPDATE agent_run SET status = 'FAILED' WHERE run_id = ?",
                fixture.runId()
        );
    }

    /** 创建 ACTIVE 测试账户，角色每次从数据库重新加载到当前用户上下文。 */
    private void createUser(String tenantId, String userId, String username, String roles) {
        jdbcTemplate.update(
                """
                INSERT INTO user_account
                (tenant_id, user_id, username, password_hash, roles, status)
                VALUES (?, ?, ?, ?, ?, 'ACTIVE')
                """,
                tenantId,
                userId,
                username,
                ADMIN_PASSWORD_HASH,
                roles
        );
    }

    /** 使用正式登录接口获得测试 JWT。 */
    private String login(String username, String password) throws Exception {
        MvcResult response = mockMvc.perform(post("/api/auth/login")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(
                                Map.of("username", username, "password", password)
                        )))
                .andReturn();
        return body(response).path("data").path("token").asText();
    }

    /** 从分页数组中定位当前测试创建的审核单。 */
    private JsonNode findByReviewId(JsonNode items, long reviewId) {
        for (JsonNode item : items) {
            if (item.path("reviewId").asLong() == reviewId) {
                return item;
            }
        }
        throw new AssertionError("Pending review was not returned.");
    }

    /** 解析统一 API 响应。 */
    private JsonNode body(MvcResult result) throws Exception {
        return objectMapper.readTree(result.getResponse().getContentAsString());
    }

    /** 查询指定审批请求审计结果数量。 */
    private Integer auditCount(String action, String result) {
        return jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM audit_log WHERE action = ? AND result = ?",
                Integer.class,
                action,
                result
        );
    }

    /** 兼容 H2 返回多个默认列和 PostgreSQL 只返回 identity 两种 generated keys 形式。 */
    private long generatedId(KeyHolder keyHolder, String resourceName) {
        Map<String, Object> keys = keyHolder.getKeys();
        Number id = keys == null ? null : (Number) keys.get("id");
        if (id == null) {
            throw new IllegalStateException(resourceName + " insert did not return an id.");
        }
        return id.longValue();
    }

    /** 保存一套测试审批事实的稳定标识。 */
    private record ReviewFixture(
            long reviewId,
            long toolCallId,
            String runId,
            String toolCode
    ) {
    }
}
