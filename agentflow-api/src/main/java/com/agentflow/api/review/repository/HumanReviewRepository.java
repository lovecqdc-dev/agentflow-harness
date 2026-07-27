package com.agentflow.api.review.repository;

import com.agentflow.api.review.dto.HumanReviewResponse;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.LocalDateTime;
import java.util.List;
import java.util.Optional;

/**
 * 读取租户范围内 Human Review 的最小安全投影。
 *
 * <p>每条 SQL 都显式包含 tenant_id，并且从不选择 review_content、review_result、
 * tool_call_log.input_json 或 output_json。</p>
 */
@Repository
public class HumanReviewRepository {
    private final JdbcTemplate jdbcTemplate;

    /** 注入统一 JDBC 查询入口。 */
    public HumanReviewRepository(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    /** 分页返回当前租户按创建顺序排列的待审核记录。 */
    public List<HumanReviewResponse> findPending(
            String tenantId,
            int limit,
            int offset) {
        return jdbcTemplate.query(
                """
                SELECT review.id, review.run_id, review.step_no, review.tool_call_id,
                       review.review_type, review.review_status, review.reviewer_id,
                       review.review_comment, review.created_at, review.updated_at,
                       review.reviewed_at, call.tool_code, call.tool_version,
                       call.risk_level
                FROM human_review review
                JOIN tool_call_log call
                  ON call.tenant_id = review.tenant_id
                 AND call.id = review.tool_call_id
                WHERE review.tenant_id = ? AND review.review_status = 'PENDING'
                ORDER BY review.created_at, review.id
                LIMIT ? OFFSET ?
                """,
                (resultSet, rowNum) -> mapReview(resultSet),
                tenantId,
                limit,
                offset
        );
    }

    /** 统计当前租户待审核记录总数。 */
    public long countPending(String tenantId) {
        Long count = jdbcTemplate.queryForObject(
                """
                SELECT COUNT(*)
                FROM human_review
                WHERE tenant_id = ? AND review_status = 'PENDING'
                """,
                Long.class,
                tenantId
        );
        return count == null ? 0L : count;
    }

    /** 按租户和审核单标识读取单条安全投影，其他租户记录表现为不存在。 */
    public Optional<HumanReviewResponse> findByTenantAndId(String tenantId, long reviewId) {
        List<HumanReviewResponse> reviews = jdbcTemplate.query(
                """
                SELECT review.id, review.run_id, review.step_no, review.tool_call_id,
                       review.review_type, review.review_status, review.reviewer_id,
                       review.review_comment, review.created_at, review.updated_at,
                       review.reviewed_at, call.tool_code, call.tool_version,
                       call.risk_level
                FROM human_review review
                JOIN tool_call_log call
                  ON call.tenant_id = review.tenant_id
                 AND call.id = review.tool_call_id
                WHERE review.tenant_id = ? AND review.id = ?
                """,
                (resultSet, rowNum) -> mapReview(resultSet),
                tenantId,
                reviewId
        );
        return reviews.stream().findFirst();
    }

    /** 将 JDBC 行转换为不含敏感载荷的公开 DTO。 */
    private HumanReviewResponse mapReview(ResultSet resultSet) throws SQLException {
        return new HumanReviewResponse(
                resultSet.getLong("id"),
                resultSet.getString("run_id"),
                nullableInteger(resultSet, "step_no"),
                nullableLong(resultSet, "tool_call_id"),
                resultSet.getString("review_type"),
                resultSet.getString("review_status"),
                resultSet.getString("tool_code"),
                resultSet.getString("tool_version"),
                resultSet.getString("risk_level"),
                resultSet.getString("reviewer_id"),
                resultSet.getString("review_comment"),
                toLocalDateTime(resultSet.getTimestamp("created_at")),
                toLocalDateTime(resultSet.getTimestamp("updated_at")),
                toLocalDateTime(resultSet.getTimestamp("reviewed_at"))
        );
    }

    /** 保留 SQL NULL，避免把未绑定步骤错误表示为 0。 */
    private Integer nullableInteger(ResultSet resultSet, String column) throws SQLException {
        int value = resultSet.getInt(column);
        return resultSet.wasNull() ? null : value;
    }

    /** 保留 SQL NULL，避免把未绑定 Tool Call 错误表示为 0。 */
    private Long nullableLong(ResultSet resultSet, String column) throws SQLException {
        long value = resultSet.getLong(column);
        return resultSet.wasNull() ? null : value;
    }

    /** 安全转换可空时间字段。 */
    private LocalDateTime toLocalDateTime(Timestamp timestamp) {
        return timestamp == null ? null : timestamp.toLocalDateTime();
    }
}
