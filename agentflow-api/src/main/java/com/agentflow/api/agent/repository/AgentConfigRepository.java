package com.agentflow.api.agent.repository;

import com.agentflow.api.agent.AgentStatus;
import com.agentflow.api.agent.dto.CreateAgentRequest;
import com.agentflow.api.agent.dto.UpdateAgentRequest;
import com.agentflow.api.agent.model.AgentConfig;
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
 * Performs tenant-filtered persistence for Agent configuration records.
 */
@Repository
public class AgentConfigRepository {
    private final JdbcTemplate jdbcTemplate;
    private final SimpleJdbcInsert agentConfigInsert;

    public AgentConfigRepository(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
        this.agentConfigInsert = new SimpleJdbcInsert(jdbcTemplate)
                .withTableName("agent_config")
                .usingGeneratedKeyColumns("id");
    }

    /**
     * Creates the initial immutable Agent identity as version 1.0.0 in DRAFT state.
     */
    public AgentConfig create(String tenantId, String userId, CreateAgentRequest request, Long outputSchemaId) {
        // Supplying timestamps explicitly keeps JDBC inserts deterministic across PostgreSQL and the H2 test dialect.
        Timestamp now = Timestamp.valueOf(LocalDateTime.now());
        Map<String, Object> values = new HashMap<>();
        values.put("tenant_id", tenantId);
        values.put("agent_code", request.agentCode());
        values.put("agent_name", request.agentName());
        values.put("description", request.description());
        values.put("system_prompt", request.systemPrompt());
        values.put("model_provider", request.modelProvider());
        values.put("model_name", request.modelName());
        // The foreign key is intentionally optional so Agents without a structured output contract remain valid.
        values.put("output_schema_id", outputSchemaId);
        values.put("memory_enabled", request.memoryEnabledOrDefault());
        values.put("human_review_enabled", request.humanReviewEnabledOrDefault());
        values.put("max_steps", request.maxStepsOrDefault());
        values.put("status", AgentStatus.DRAFT.name());
        values.put("version", "1.0.0");
        values.put("created_by", userId);
        values.put("created_at", now);
        values.put("updated_by", userId);
        values.put("updated_at", now);
        Number id = agentConfigInsert.executeAndReturnKey(values);
        return findByTenantAndId(tenantId, id.longValue()).orElseThrow();
    }

    /**
     * Lists only Agent configurations owned by the authenticated tenant.
     */
    public List<AgentConfig> findPageByTenant(String tenantId, int limit, int offset) {
        return jdbcTemplate.query(
                """
                SELECT id, tenant_id, agent_code, agent_name, description, system_prompt,
                       model_provider, model_name, output_schema_id, memory_enabled, human_review_enabled,
                       max_steps, status, version, created_by, created_at, updated_by, updated_at
                FROM agent_config
                WHERE tenant_id = ?
                ORDER BY updated_at DESC, id DESC
                LIMIT ? OFFSET ?
                """,
                (rs, rowNum) -> mapAgent(rs),
                tenantId, limit, offset
        );
    }

    /**
     * Counts Agent configurations visible to the current tenant for page metadata.
     */
    public long countByTenant(String tenantId) {
        Long count = jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM agent_config WHERE tenant_id = ?",
                Long.class,
                tenantId
        );
        return count == null ? 0 : count;
    }

    /**
     * Finds one Agent configuration without allowing cross-tenant visibility.
     */
    public Optional<AgentConfig> findByTenantAndId(String tenantId, long id) {
        List<AgentConfig> agents = jdbcTemplate.query(
                """
                SELECT id, tenant_id, agent_code, agent_name, description, system_prompt,
                       model_provider, model_name, output_schema_id, memory_enabled, human_review_enabled,
                       max_steps, status, version, created_by, created_at, updated_by, updated_at
                FROM agent_config
                WHERE tenant_id = ? AND id = ?
                """,
                (rs, rowNum) -> mapAgent(rs),
                tenantId, id
        );
        return agents.stream().findFirst();
    }

    /**
     * Detects a duplicate code/version pair before insertion so the API returns a business validation response.
     */
    public boolean existsByTenantCodeAndVersion(String tenantId, String agentCode, String version) {
        Integer count = jdbcTemplate.queryForObject(
                """
                SELECT COUNT(*)
                FROM agent_config
                WHERE tenant_id = ? AND agent_code = ? AND version = ?
                """,
                Integer.class,
                tenantId, agentCode, version
        );
        return count != null && count > 0;
    }

    /**
     * Updates the mutable settings of an Agent while retaining its code, version, and tenant identity.
     */
    public void update(String tenantId, long id, String userId, UpdateAgentRequest request, Long outputSchemaId) {
        jdbcTemplate.update(
                """
                UPDATE agent_config
                SET agent_name = ?, description = ?, system_prompt = ?, model_provider = ?, model_name = ?,
                    output_schema_id = ?, memory_enabled = ?, human_review_enabled = ?, max_steps = ?, updated_by = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE tenant_id = ? AND id = ?
                """,
                request.agentName(), request.description(), request.systemPrompt(), request.modelProvider(), request.modelName(),
                outputSchemaId, request.memoryEnabled(), request.humanReviewEnabled(), request.maxSteps(), userId, tenantId, id
        );
    }

    /**
     * Applies a lifecycle status change within the tenant-scoped record.
     */
    public void updateStatus(String tenantId, long id, String userId, AgentStatus status) {
        jdbcTemplate.update(
                """
                UPDATE agent_config
                SET status = ?, updated_by = ?, updated_at = CURRENT_TIMESTAMP
                WHERE tenant_id = ? AND id = ?
                """,
                status.name(), userId, tenantId, id
        );
    }

    /**
     * Returns all persisted versions for the requested Agent code inside the current tenant.
     */
    public List<AgentConfig> findVersionsByTenantAndCode(String tenantId, String agentCode) {
        return jdbcTemplate.query(
                """
                SELECT id, tenant_id, agent_code, agent_name, description, system_prompt,
                       model_provider, model_name, output_schema_id, memory_enabled, human_review_enabled,
                       max_steps, status, version, created_by, created_at, updated_by, updated_at
                FROM agent_config
                WHERE tenant_id = ? AND agent_code = ?
                ORDER BY id DESC
                """,
                (rs, rowNum) -> mapAgent(rs),
                tenantId, agentCode
        );
    }

    /**
     * Maps the persisted status to the explicit Agent lifecycle enum before it reaches business logic.
     */
    private AgentConfig mapAgent(ResultSet rs) throws SQLException {
        Timestamp createdAt = rs.getTimestamp("created_at");
        Timestamp updatedAt = rs.getTimestamp("updated_at");
        return new AgentConfig(
                rs.getLong("id"),
                rs.getString("tenant_id"),
                rs.getString("agent_code"),
                rs.getString("agent_name"),
                rs.getString("description"),
                rs.getString("system_prompt"),
                rs.getString("model_provider"),
                rs.getString("model_name"),
                rs.getObject("output_schema_id", Long.class),
                rs.getBoolean("memory_enabled"),
                rs.getBoolean("human_review_enabled"),
                rs.getInt("max_steps"),
                AgentStatus.valueOf(rs.getString("status")),
                rs.getString("version"),
                rs.getString("created_by"),
                createdAt == null ? null : createdAt.toLocalDateTime(),
                rs.getString("updated_by"),
                updatedAt == null ? null : updatedAt.toLocalDateTime()
        );
    }
}
