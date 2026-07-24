package com.agentflow.api.run.repository;

import com.agentflow.api.run.AgentRunStatus;
import com.agentflow.api.run.dto.CreateAgentRunRequest;
import com.agentflow.api.run.model.AgentRun;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.sql.Types;
import java.time.LocalDateTime;
import java.util.List;
import java.util.Optional;

/**
 * Persists Agent Run requests with an explicit tenant predicate. The repository deliberately has no Runtime
 * client dependency: persistence and asynchronous dispatch are separate responsibilities.
 */
@Repository
public class AgentRunRepository {
    private final JdbcTemplate jdbcTemplate;
    private final ObjectMapper objectMapper;

    public AgentRunRepository(JdbcTemplate jdbcTemplate, ObjectMapper objectMapper) {
        this.jdbcTemplate = jdbcTemplate;
        this.objectMapper = objectMapper;
    }

    /** Stores the initial CREATED state before the service records the documented transition to QUEUED. */
    public AgentRun create(String tenantId, String runId, long agentId, String agentVersion, String userId,
                           CreateAgentRunRequest request) {
        Timestamp now = Timestamp.valueOf(LocalDateTime.now());
        jdbcTemplate.update(connection -> {
            PreparedStatement statement = connection.prepareStatement(
                    """
                    INSERT INTO agent_run
                    (tenant_id, run_id, agent_id, agent_version, user_id, user_task, task_type, input_json,
                     status, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """);
            statement.setString(1, tenantId);
            statement.setString(2, runId);
            statement.setLong(3, agentId);
            statement.setString(4, agentVersion);
            statement.setString(5, userId);
            statement.setString(6, request.userTask());
            statement.setString(7, request.taskType());
            setJson(statement, 8, request.input());
            statement.setString(9, AgentRunStatus.CREATED.name());
            statement.setTimestamp(10, now);
            statement.setTimestamp(11, now);
            return statement;
        });
        return findByTenantAndRunId(tenantId, runId).orElseThrow();
    }

    /** Advances status inside the caller's transaction so dispatch cannot observe an uncommitted Run record. */
    public void updateStatus(String tenantId, String runId, AgentRunStatus status) {
        jdbcTemplate.update(
                "UPDATE agent_run SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE tenant_id = ? AND run_id = ?",
                status.name(), tenantId, runId
        );
    }

    /** Resolves a Run only inside its tenant, preventing run identifiers from becoming cross-tenant handles. */
    public Optional<AgentRun> findByTenantAndRunId(String tenantId, String runId) {
        List<AgentRun> runs = jdbcTemplate.query(
                """
                SELECT id, tenant_id, run_id, agent_id, agent_version, user_id, user_task, task_type, input_json,
                       status, created_at, updated_at
                FROM agent_run
                WHERE tenant_id = ? AND run_id = ?
                """,
                (resultSet, rowNum) -> map(resultSet), tenantId, runId
        );
        return runs.stream().findFirst();
    }

    /** Binds JSONB on PostgreSQL and the text representation used by the H2 integration-test schema. */
    private void setJson(PreparedStatement statement, int index, JsonNode value) throws SQLException {
        if (value == null || value.isNull()) {
            statement.setNull(index, Types.VARCHAR);
        } else if ("PostgreSQL".equalsIgnoreCase(statement.getConnection().getMetaData().getDatabaseProductName())) {
            statement.setObject(index, value.toString(), Types.OTHER);
        } else {
            statement.setString(index, value.toString());
        }
    }

    /** Rebuilds structured input only for internal use; API responses intentionally avoid returning it by default. */
    private AgentRun map(ResultSet resultSet) throws SQLException {
        try {
            Timestamp createdAt = resultSet.getTimestamp("created_at");
            Timestamp updatedAt = resultSet.getTimestamp("updated_at");
            String input = resultSet.getString("input_json");
            return new AgentRun(
                    resultSet.getLong("id"),
                    resultSet.getString("tenant_id"),
                    resultSet.getString("run_id"),
                    resultSet.getLong("agent_id"),
                    resultSet.getString("agent_version"),
                    resultSet.getString("user_id"),
                    resultSet.getString("user_task"),
                    resultSet.getString("task_type"),
                    input == null ? null : objectMapper.readTree(input),
                    AgentRunStatus.valueOf(resultSet.getString("status")),
                    createdAt == null ? null : createdAt.toLocalDateTime(),
                    updatedAt == null ? null : updatedAt.toLocalDateTime()
            );
        } catch (Exception exception) {
            throw new SQLException("Stored Agent Run input is invalid JSON.", exception);
        }
    }
}
