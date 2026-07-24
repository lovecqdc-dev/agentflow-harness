package com.agentflow.api.relation.repository;

import com.agentflow.api.relation.dto.AgentToolResponse;
import com.agentflow.api.relation.model.AgentToolRelation;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.simple.SimpleJdbcInsert;
import org.springframework.stereotype.Repository;

import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.LocalDateTime;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;

/**
 * Persists Agent-to-Tool availability bindings using tenant predicates on every operation.
 */
@Repository
public class AgentToolRelationRepository {
    private final JdbcTemplate jdbcTemplate;
    private final SimpleJdbcInsert relationInsert;

    public AgentToolRelationRepository(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
        this.relationInsert = new SimpleJdbcInsert(jdbcTemplate)
                .withTableName("agent_tool_relation")
                .usingGeneratedKeyColumns("id");
    }

    /**
     * Creates an enabled relation once both endpoint records have passed service-level ownership checks.
     */
    public AgentToolRelation create(String tenantId, long agentId, long toolId) {
        Timestamp now = Timestamp.valueOf(LocalDateTime.now());
        Map<String, Object> values = new HashMap<>();
        values.put("tenant_id", tenantId);
        values.put("agent_id", agentId);
        values.put("tool_id", toolId);
        values.put("enabled", true);
        values.put("created_at", now);
        values.put("updated_at", now);
        Number id = relationInsert.executeAndReturnKey(values);
        return findByTenantAgentAndTool(tenantId, agentId, toolId).orElseThrow();
    }

    /**
     * Lists bindings for one tenant-owned Agent and joins Tool identity without exposing contract schemas.
     */
    public List<AgentToolResponse> findResponsesByTenantAndAgent(String tenantId, long agentId) {
        return jdbcTemplate.query(
                """
                SELECT r.id, r.agent_id, r.tool_id, r.enabled, r.created_at, r.updated_at,
                       t.tool_code, t.tool_name, t.tool_type, t.risk_level, t.enabled AS tool_enabled
                FROM agent_tool_relation r
                JOIN tool_config t ON t.id = r.tool_id AND t.tenant_id = r.tenant_id
                WHERE r.tenant_id = ? AND r.agent_id = ?
                ORDER BY r.updated_at DESC, r.id DESC
                """,
                (resultSet, rowNum) -> mapResponse(resultSet), tenantId, agentId
        );
    }

    /**
     * Resolves a relation only inside the current tenant and Agent scope.
     */
    public Optional<AgentToolRelation> findByTenantAgentAndTool(String tenantId, long agentId, long toolId) {
        List<AgentToolRelation> relations = jdbcTemplate.query(
                """
                SELECT id, tenant_id, agent_id, tool_id, enabled, created_at, updated_at
                FROM agent_tool_relation
                WHERE tenant_id = ? AND agent_id = ? AND tool_id = ?
                """,
                (resultSet, rowNum) -> mapRelation(resultSet), tenantId, agentId, toolId
        );
        return relations.stream().findFirst();
    }

    /**
     * Updates only availability state so relation identity and creation history stay stable.
     */
    public void updateEnabled(String tenantId, long agentId, long toolId, boolean enabled) {
        jdbcTemplate.update(
                """
                UPDATE agent_tool_relation
                SET enabled = ?, updated_at = CURRENT_TIMESTAMP
                WHERE tenant_id = ? AND agent_id = ? AND tool_id = ?
                """,
                enabled, tenantId, agentId, toolId
        );
    }

    /**
     * Maps a joined list row into the API representation without reading Tool schemas or descriptions.
     */
    private AgentToolResponse mapResponse(ResultSet resultSet) throws SQLException {
        Timestamp createdAt = resultSet.getTimestamp("created_at");
        Timestamp updatedAt = resultSet.getTimestamp("updated_at");
        return new AgentToolResponse(
                resultSet.getLong("id"), resultSet.getLong("agent_id"), resultSet.getLong("tool_id"),
                resultSet.getString("tool_code"), resultSet.getString("tool_name"), resultSet.getString("tool_type"),
                resultSet.getString("risk_level"), resultSet.getBoolean("tool_enabled"), resultSet.getBoolean("enabled"),
                createdAt == null ? null : createdAt.toLocalDateTime(),
                updatedAt == null ? null : updatedAt.toLocalDateTime()
        );
    }

    /**
     * Maps the persistence record used for lifecycle decisions before exposing relation details to callers.
     */
    private AgentToolRelation mapRelation(ResultSet resultSet) throws SQLException {
        Timestamp createdAt = resultSet.getTimestamp("created_at");
        Timestamp updatedAt = resultSet.getTimestamp("updated_at");
        return new AgentToolRelation(
                resultSet.getLong("id"), resultSet.getString("tenant_id"), resultSet.getLong("agent_id"),
                resultSet.getLong("tool_id"), resultSet.getBoolean("enabled"),
                createdAt == null ? null : createdAt.toLocalDateTime(),
                updatedAt == null ? null : updatedAt.toLocalDateTime()
        );
    }
}
