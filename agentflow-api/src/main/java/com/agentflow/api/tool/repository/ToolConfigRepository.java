package com.agentflow.api.tool.repository;

import com.agentflow.api.tool.ToolRiskLevel;
import com.agentflow.api.tool.ToolType;
import com.agentflow.api.tool.dto.CreateToolRequest;
import com.agentflow.api.tool.dto.UpdateToolRequest;
import com.agentflow.api.tool.model.ToolConfig;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.support.GeneratedKeyHolder;
import org.springframework.jdbc.support.KeyHolder;
import org.springframework.stereotype.Repository;

import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.sql.Timestamp;
import java.sql.Types;
import java.time.LocalDateTime;
import java.util.List;
import java.util.Map;
import java.util.Optional;

/**
 * Performs tenant-filtered persistence for Tool Contracts and keeps JSONB handling compatible with H2 tests.
 */
@Repository
public class ToolConfigRepository {
    private static final String INITIAL_VERSION = "1.0.0";

    private final JdbcTemplate jdbcTemplate;
    private final ObjectMapper objectMapper;

    public ToolConfigRepository(JdbcTemplate jdbcTemplate, ObjectMapper objectMapper) {
        this.jdbcTemplate = jdbcTemplate;
        this.objectMapper = objectMapper;
    }

    /**
     * Inserts a new enabled Tool Contract and retrieves it through the same tenant-filtered read path.
     */
    public ToolConfig create(String tenantId, CreateToolRequest request, boolean needHumanReview) {
        KeyHolder keyHolder = new GeneratedKeyHolder();
        Timestamp now = Timestamp.valueOf(LocalDateTime.now());
        jdbcTemplate.update(connection -> {
            PreparedStatement statement = connection.prepareStatement(
                    """
                    INSERT INTO tool_config
                    (tenant_id, tool_code, tool_name, description, tool_type, input_schema, output_schema,
                     risk_level, timeout_seconds, retry_count, need_human_review, idempotent, side_effect,
                     enabled, version, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    Statement.RETURN_GENERATED_KEYS
            );
            statement.setString(1, tenantId);
            statement.setString(2, request.toolCode());
            statement.setString(3, request.toolName());
            statement.setString(4, request.description());
            statement.setString(5, request.toolType().name());
            setSchema(statement, 6, request.inputSchema());
            setSchema(statement, 7, request.outputSchema());
            statement.setString(8, request.riskLevel().name());
            statement.setInt(9, request.timeoutSecondsOrDefault());
            statement.setInt(10, request.retryCountOrDefault());
            statement.setBoolean(11, needHumanReview);
            statement.setBoolean(12, request.idempotentOrDefault());
            statement.setBoolean(13, request.sideEffectOrDefault());
            statement.setBoolean(14, true);
            statement.setString(15, INITIAL_VERSION);
            statement.setTimestamp(16, now);
            statement.setTimestamp(17, now);
            return statement;
        }, keyHolder);
        // H2 returns timestamp default columns alongside the generated identity, while PostgreSQL may return only the key.
        Map<String, Object> generatedKeys = keyHolder.getKeys();
        Number id = generatedKeys == null ? null : (Number) generatedKeys.get("id");
        if (id == null) {
            throw new IllegalStateException("Tool configuration insert did not return an identifier.");
        }
        return findByTenantAndId(tenantId, id.longValue()).orElseThrow();
    }

    /**
     * Returns a page restricted to the tenant propagated from the authenticated request.
     */
    public List<ToolConfig> findPageByTenant(String tenantId, int limit, int offset) {
        return jdbcTemplate.query(
                """
                SELECT id, tenant_id, tool_code, tool_name, description, tool_type, input_schema, output_schema,
                       risk_level, timeout_seconds, retry_count, need_human_review, idempotent, side_effect,
                       enabled, version, created_at, updated_at
                FROM tool_config
                WHERE tenant_id = ?
                ORDER BY updated_at DESC, id DESC
                LIMIT ? OFFSET ?
                """,
                (resultSet, rowNum) -> mapTool(resultSet),
                tenantId, limit, offset
        );
    }

    /**
     * Counts only Tool Contracts visible to the current tenant for page metadata.
     */
    public long countByTenant(String tenantId) {
        Long count = jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM tool_config WHERE tenant_id = ?",
                Long.class,
                tenantId
        );
        return count == null ? 0 : count;
    }

    /**
     * Finds a single Tool Contract without disclosing cross-tenant records.
     */
    public Optional<ToolConfig> findByTenantAndId(String tenantId, long id) {
        List<ToolConfig> tools = jdbcTemplate.query(
                """
                SELECT id, tenant_id, tool_code, tool_name, description, tool_type, input_schema, output_schema,
                       risk_level, timeout_seconds, retry_count, need_human_review, idempotent, side_effect,
                       enabled, version, created_at, updated_at
                FROM tool_config
                WHERE tenant_id = ? AND id = ?
                """,
                (resultSet, rowNum) -> mapTool(resultSet),
                tenantId, id
        );
        return tools.stream().findFirst();
    }

    /**
     * Detects a duplicate code/version pair before insertion so the API can return a controlled validation error.
     */
    public boolean existsByTenantCodeAndVersion(String tenantId, String toolCode, String version) {
        Integer count = jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM tool_config WHERE tenant_id = ? AND tool_code = ? AND version = ?",
                Integer.class,
                tenantId, toolCode, version
        );
        return count != null && count > 0;
    }

    /**
     * Updates the mutable contract fields while preserving the tenant, tool code, version, and enabled state.
     */
    public void update(String tenantId, long id, UpdateToolRequest request, boolean needHumanReview) {
        jdbcTemplate.update(connection -> {
            PreparedStatement statement = connection.prepareStatement(
                    """
                    UPDATE tool_config
                    SET tool_name = ?, description = ?, tool_type = ?, input_schema = ?, output_schema = ?,
                        risk_level = ?, timeout_seconds = ?, retry_count = ?, need_human_review = ?,
                        idempotent = ?, side_effect = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE tenant_id = ? AND id = ?
                    """
            );
            statement.setString(1, request.toolName());
            statement.setString(2, request.description());
            statement.setString(3, request.toolType().name());
            setSchema(statement, 4, request.inputSchema());
            setSchema(statement, 5, request.outputSchema());
            statement.setString(6, request.riskLevel().name());
            statement.setInt(7, request.timeoutSeconds());
            statement.setInt(8, request.retryCount());
            statement.setBoolean(9, needHumanReview);
            statement.setBoolean(10, request.idempotent());
            statement.setBoolean(11, request.sideEffect());
            statement.setString(12, tenantId);
            statement.setLong(13, id);
            return statement;
        });
    }

    /**
     * Disables a Tool Contract without deleting its persisted governance and audit history.
     */
    public void disable(String tenantId, long id) {
        jdbcTemplate.update(
                """
                UPDATE tool_config
                SET enabled = FALSE, updated_at = CURRENT_TIMESTAMP
                WHERE tenant_id = ? AND id = ?
                """,
                tenantId, id
        );
    }

    /**
     * Stores schemas as JSONB on PostgreSQL and as text in the H2 test schema without changing the domain model.
     */
    private void setSchema(PreparedStatement statement, int parameterIndex, JsonNode schema) throws SQLException {
        String schemaJson = schema.toString();
        if (isPostgres(statement.getConnection())) {
            statement.setObject(parameterIndex, schemaJson, Types.OTHER);
            return;
        }
        statement.setString(parameterIndex, schemaJson);
    }

    /**
     * Detects PostgreSQL only for its JSONB JDBC binding behavior; all business constraints remain database independent.
     */
    private boolean isPostgres(Connection connection) throws SQLException {
        return "PostgreSQL".equalsIgnoreCase(connection.getMetaData().getDatabaseProductName());
    }

    /**
     * Maps database JSON into a structured response type so API clients never receive schema strings.
     */
    private ToolConfig mapTool(ResultSet resultSet) throws SQLException {
        Timestamp createdAt = resultSet.getTimestamp("created_at");
        Timestamp updatedAt = resultSet.getTimestamp("updated_at");
        return new ToolConfig(
                resultSet.getLong("id"),
                resultSet.getString("tenant_id"),
                resultSet.getString("tool_code"),
                resultSet.getString("tool_name"),
                resultSet.getString("description"),
                ToolType.valueOf(resultSet.getString("tool_type")),
                parseSchema(resultSet.getString("input_schema")),
                parseSchema(resultSet.getString("output_schema")),
                ToolRiskLevel.valueOf(resultSet.getString("risk_level")),
                resultSet.getInt("timeout_seconds"),
                resultSet.getInt("retry_count"),
                resultSet.getBoolean("need_human_review"),
                resultSet.getBoolean("idempotent"),
                resultSet.getBoolean("side_effect"),
                resultSet.getBoolean("enabled"),
                resultSet.getString("version"),
                createdAt == null ? null : createdAt.toLocalDateTime(),
                updatedAt == null ? null : updatedAt.toLocalDateTime()
        );
    }

    /**
     * Fails fast on corrupted persisted schemas because a Tool Contract must always expose valid JSON.
     */
    private JsonNode parseSchema(String schemaJson) throws SQLException {
        try {
            return objectMapper.readTree(schemaJson);
        } catch (Exception ex) {
            throw new SQLException("Stored Tool Contract schema is invalid JSON.", ex);
        }
    }
}
