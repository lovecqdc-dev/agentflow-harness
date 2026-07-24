package com.agentflow.api.run.repository;

import com.agentflow.api.run.AgentRunStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

import javax.sql.DataSource;
import java.sql.Connection;

/**
 * 在 Run 创建阶段写入最小状态流转 Span，确保“所有 Run 都必须有 Trace”的约束成立。
 * 更完整的 Trace 时间线、敏感字段脱敏和执行 Span 仍由后续任务实现。
 */
@Repository
public class RunTraceRepository {
    private final JdbcTemplate jdbcTemplate;
    private final DataSource dataSource;

    public RunTraceRepository(JdbcTemplate jdbcTemplate, DataSource dataSource) {
        this.jdbcTemplate = jdbcTemplate;
        this.dataSource = dataSource;
    }

    /** 记录状态流转，但不持久化用户任务、Prompt 或任意输入载荷。 */
    public void recordState(String tenantId, String runId, AgentRunStatus status) {
        String output = "{\"runStatus\":\"" + status.name() + "\"}";
        if (isPostgres()) {
            jdbcTemplate.update(
                    """
                    INSERT INTO trace_span (tenant_id, run_id, span_id, span_type, span_name, output_json, status)
                    VALUES (?, ?, ?, ?, ?, ?::jsonb, ?)
                    """,
                    tenantId, runId, runId + ":" + status.name(), "RUN_STATE", status.name(), output, status.name()
            );
            return;
        }
        jdbcTemplate.update(
                """
                INSERT INTO trace_span (tenant_id, run_id, span_id, span_type, span_name, output_json, status)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                tenantId, runId, runId + ":" + status.name(), "RUN_STATE", status.name(), output, status.name()
        );
    }

    /**
     * 将 Redis 发布成功记录为投递事件，而不是 Run 状态流转。
     */
    public void recordDispatch(String tenantId, String runId) {
        String output = "{\"channel\":\"REDIS_STREAM\"}";
        if (isPostgres()) {
            jdbcTemplate.update(
                    """
                    INSERT INTO trace_span
                    (tenant_id, run_id, span_id, span_type, span_name, output_json, status)
                    VALUES (?, ?, ?, ?, ?, ?::jsonb, ?)
                    ON CONFLICT (run_id, span_id) DO NOTHING
                    """,
                    tenantId, runId, runId + ":DISPATCHED", "RUN_DISPATCH", "REDIS_DISPATCH",
                    output, "DISPATCHED"
            );
            return;
        }
        jdbcTemplate.update(
                """
                MERGE INTO trace_span
                (tenant_id, run_id, span_id, span_type, span_name, output_json, status)
                KEY (run_id, span_id)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                tenantId, runId, runId + ":DISPATCHED", "RUN_DISPATCH", "REDIS_DISPATCH",
                output, "DISPATCHED"
        );
    }

    /** 仅在当前 JDBC 连接为 PostgreSQL 时使用 JSONB 插入语法。 */
    private boolean isPostgres() {
        try (Connection connection = dataSource.getConnection()) {
            return "PostgreSQL".equalsIgnoreCase(connection.getMetaData().getDatabaseProductName());
        } catch (Exception exception) {
            return false;
        }
    }
}
