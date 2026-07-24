package com.agentflow.api.audit;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

import javax.sql.DataSource;
import java.sql.Connection;
import java.util.Map;

@Service
public class AuditLogService {
    private final JdbcTemplate jdbcTemplate;
    private final ObjectMapper objectMapper;
    private final DataSource dataSource;

    public AuditLogService(JdbcTemplate jdbcTemplate, ObjectMapper objectMapper, DataSource dataSource) {
        this.jdbcTemplate = jdbcTemplate;
        this.objectMapper = objectMapper;
        this.dataSource = dataSource;
    }

    /**
     * Persists an audit event using the shared audit_log contract without storing secrets or raw credentials.
     */
    public void record(String tenantId, String userId, String action, String resourceType,
                       String resourceId, Map<String, Object> requestParams, String result, String riskLevel) {
        String paramsJson = toJson(requestParams);
        if (isPostgres()) {
            jdbcTemplate.update(
                    """
                    INSERT INTO audit_log
                    (tenant_id, user_id, action, resource_type, resource_id, request_params, result, risk_level)
                    VALUES (?, ?, ?, ?, ?, ?::jsonb, ?, ?)
                    """,
                    tenantId, userId, action, resourceType, resourceId, paramsJson, result, riskLevel
            );
            return;
        }
        jdbcTemplate.update(
                """
                INSERT INTO audit_log
                (tenant_id, user_id, action, resource_type, resource_id, request_params, result, risk_level)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                tenantId, userId, action, resourceType, resourceId, paramsJson, result, riskLevel
        );
    }

    /**
     * Commits a rejected-operation audit event independently from a surrounding business transaction. This is
     * required when validation deliberately throws after recording the attempt: otherwise the caller's rollback
     * would erase the very evidence needed to investigate rejected or cross-tenant requests.
     */
    @Transactional(propagation = Propagation.REQUIRES_NEW)
    public void recordFailure(String tenantId, String userId, String action, String resourceType,
                              String resourceId, Map<String, Object> requestParams, String riskLevel) {
        record(tenantId, userId, action, resourceType, resourceId, requestParams, "FAILED", riskLevel);
    }

    /**
     * Serializes safe audit parameters and falls back to an empty object if serialization fails.
     */
    private String toJson(Map<String, Object> requestParams) {
        try {
            return objectMapper.writeValueAsString(requestParams == null ? Map.of() : requestParams);
        } catch (Exception ex) {
            return "{}";
        }
    }

    /**
     * Detects PostgreSQL so JSONB casts are only used where the database supports them.
     */
    private boolean isPostgres() {
        try (Connection connection = dataSource.getConnection()) {
            return "PostgreSQL".equalsIgnoreCase(connection.getMetaData().getDatabaseProductName());
        } catch (Exception ex) {
            return false;
        }
    }
}
