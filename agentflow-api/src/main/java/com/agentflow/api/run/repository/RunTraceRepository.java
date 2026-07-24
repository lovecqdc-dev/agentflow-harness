package com.agentflow.api.run.repository;

import com.agentflow.api.run.AgentRunStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

import javax.sql.DataSource;
import java.sql.Connection;

/**
 * Writes minimal state-transition spans at Run creation time. This keeps the all-Runs-have-Trace invariant
 * intact while the richer trace timeline, sensitive-field masking, and execution spans remain future work.
 */
@Repository
public class RunTraceRepository {
    private final JdbcTemplate jdbcTemplate;
    private final DataSource dataSource;

    public RunTraceRepository(JdbcTemplate jdbcTemplate, DataSource dataSource) {
        this.jdbcTemplate = jdbcTemplate;
        this.dataSource = dataSource;
    }

    /** Records a status transition without persisting the user task, prompt, or arbitrary input payload. */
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

    /** Selects PostgreSQL's JSONB insert syntax only when the active JDBC connection supports it. */
    private boolean isPostgres() {
        try (Connection connection = dataSource.getConnection()) {
            return "PostgreSQL".equalsIgnoreCase(connection.getMetaData().getDatabaseProductName());
        } catch (Exception exception) {
            return false;
        }
    }
}
