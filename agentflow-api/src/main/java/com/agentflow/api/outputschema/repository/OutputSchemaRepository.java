package com.agentflow.api.outputschema.repository;

import com.agentflow.api.outputschema.dto.CreateOutputSchemaRequest;
import com.agentflow.api.outputschema.dto.UpdateOutputSchemaRequest;
import com.agentflow.api.outputschema.model.OutputSchema;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.support.GeneratedKeyHolder;
import org.springframework.jdbc.support.KeyHolder;
import org.springframework.stereotype.Repository;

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

/** Persists output schemas while binding JSONB correctly on PostgreSQL and text on H2 tests. */
@Repository
public class OutputSchemaRepository {
    private final JdbcTemplate jdbcTemplate;
    private final ObjectMapper objectMapper;

    public OutputSchemaRepository(JdbcTemplate jdbcTemplate, ObjectMapper objectMapper) {
        this.jdbcTemplate = jdbcTemplate;
        this.objectMapper = objectMapper;
    }

    /** Creates an enabled version 1.0.0 schema and returns it through a tenant-filtered read. */
    public OutputSchema create(String tenantId, CreateOutputSchemaRequest request) {
        KeyHolder keys = new GeneratedKeyHolder();
        Timestamp now = Timestamp.valueOf(LocalDateTime.now());
        jdbcTemplate.update(connection -> {
            PreparedStatement statement = connection.prepareStatement(
                    "INSERT INTO output_schema (tenant_id, schema_code, schema_name, description, schema_json, enabled, version, created_at, updated_at) VALUES (?, ?, ?, ?, ?, TRUE, '1.0.0', ?, ?)",
                    Statement.RETURN_GENERATED_KEYS);
            statement.setString(1, tenantId); statement.setString(2, request.schemaCode());
            statement.setString(3, request.schemaName()); statement.setString(4, request.description());
            setJson(statement, 5, request.schemaJson()); statement.setTimestamp(6, now); statement.setTimestamp(7, now);
            return statement;
        }, keys);
        Number id = keys.getKeys() == null ? null : (Number) keys.getKeys().get("id");
        if (id == null) throw new IllegalStateException("Output schema insert did not return an identifier.");
        return findByTenantAndId(tenantId, id.longValue()).orElseThrow();
    }

    /** Returns only schemas owned by the caller's tenant. */
    public List<OutputSchema> findPage(String tenantId, int limit, int offset) {
        return jdbcTemplate.query("SELECT id, tenant_id, schema_code, schema_name, description, schema_json, enabled, version, created_at, updated_at FROM output_schema WHERE tenant_id = ? ORDER BY updated_at DESC, id DESC LIMIT ? OFFSET ?",
                (rs, row) -> map(rs), tenantId, limit, offset);
    }

    /** Counts tenant-visible schemas for response page metadata. */
    public long count(String tenantId) {
        Long count = jdbcTemplate.queryForObject("SELECT COUNT(*) FROM output_schema WHERE tenant_id = ?", Long.class, tenantId);
        return count == null ? 0 : count;
    }

    /** Finds a schema only when it belongs to the supplied tenant. */
    public Optional<OutputSchema> findByTenantAndId(String tenantId, long id) {
        return jdbcTemplate.query("SELECT id, tenant_id, schema_code, schema_name, description, schema_json, enabled, version, created_at, updated_at FROM output_schema WHERE tenant_id = ? AND id = ?",
                (rs, row) -> map(rs), tenantId, id).stream().findFirst();
    }

    /** Detects duplicate schema identities within the same tenant and version. */
    public boolean exists(String tenantId, String code) {
        Integer count = jdbcTemplate.queryForObject("SELECT COUNT(*) FROM output_schema WHERE tenant_id = ? AND schema_code = ? AND version = '1.0.0'", Integer.class, tenantId, code);
        return count != null && count > 0;
    }

    /** Updates mutable content without altering version or enabled state. */
    public void update(String tenantId, long id, UpdateOutputSchemaRequest request) {
        jdbcTemplate.update(connection -> {
            PreparedStatement statement = connection.prepareStatement("UPDATE output_schema SET schema_name = ?, description = ?, schema_json = ?, updated_at = CURRENT_TIMESTAMP WHERE tenant_id = ? AND id = ?");
            statement.setString(1, request.schemaName()); statement.setString(2, request.description()); setJson(statement, 3, request.schemaJson());
            statement.setString(4, tenantId); statement.setLong(5, id); return statement;
        });
    }

    /** Performs logical disable so existing Agent references retain their audit trail. */
    public void disable(String tenantId, long id) {
        jdbcTemplate.update("UPDATE output_schema SET enabled = FALSE, updated_at = CURRENT_TIMESTAMP WHERE tenant_id = ? AND id = ?", tenantId, id);
    }

    /** Uses PostgreSQL's OTHER JDBC type for JSONB and H2's ordinary text representation for tests. */
    private void setJson(PreparedStatement statement, int index, JsonNode value) throws SQLException {
        if ("PostgreSQL".equalsIgnoreCase(statement.getConnection().getMetaData().getDatabaseProductName())) statement.setObject(index, value.toString(), Types.OTHER);
        else statement.setString(index, value.toString());
    }

    /** Parses persisted JSON into structured API data and rejects corrupted rows immediately. */
    private OutputSchema map(ResultSet rs) throws SQLException {
        try {
            Timestamp created = rs.getTimestamp("created_at"); Timestamp updated = rs.getTimestamp("updated_at");
            return new OutputSchema(rs.getLong("id"), rs.getString("tenant_id"), rs.getString("schema_code"), rs.getString("schema_name"),
                    rs.getString("description"), objectMapper.readTree(rs.getString("schema_json")), rs.getBoolean("enabled"), rs.getString("version"),
                    created == null ? null : created.toLocalDateTime(), updated == null ? null : updated.toLocalDateTime());
        } catch (Exception ex) { throw new SQLException("Stored output schema is invalid JSON.", ex); }
    }
}
