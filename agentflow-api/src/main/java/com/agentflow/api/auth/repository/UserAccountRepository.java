package com.agentflow.api.auth.repository;

import com.agentflow.api.auth.model.UserAccount;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.List;
import java.util.Optional;

@Repository
public class UserAccountRepository {
    private static final TypeReference<List<String>> ROLE_LIST_TYPE = new TypeReference<>() {
    };

    private final JdbcTemplate jdbcTemplate;
    private final ObjectMapper objectMapper;

    public UserAccountRepository(JdbcTemplate jdbcTemplate, ObjectMapper objectMapper) {
        this.jdbcTemplate = jdbcTemplate;
        this.objectMapper = objectMapper;
    }

    /**
     * Finds the active account for login by username while leaving tenant expansion available for later RBAC work.
     */
    public Optional<UserAccount> findActiveByUsername(String username) {
        List<UserAccount> users = jdbcTemplate.query(
                """
                SELECT id, tenant_id, user_id, username, password_hash, roles, status
                FROM user_account
                WHERE username = ? AND status = 'ACTIVE'
                ORDER BY id ASC
                LIMIT 1
                """,
                (rs, rowNum) -> mapUser(rs),
                username
        );
        return users.stream().findFirst();
    }

    /**
     * Finds the active account behind a JWT subject so disabled users cannot continue with old tokens.
     */
    public Optional<UserAccount> findActiveByUserId(String userId) {
        List<UserAccount> users = jdbcTemplate.query(
                """
                SELECT id, tenant_id, user_id, username, password_hash, roles, status
                FROM user_account
                WHERE user_id = ? AND status = 'ACTIVE'
                ORDER BY id ASC
                LIMIT 1
                """,
                (rs, rowNum) -> mapUser(rs),
                userId
        );
        return users.stream().findFirst();
    }

    /**
     * Maps a database row into the immutable account model used by authentication code.
     */
    private UserAccount mapUser(ResultSet rs) throws SQLException {
        return new UserAccount(
                rs.getLong("id"),
                rs.getString("tenant_id"),
                rs.getString("user_id"),
                rs.getString("username"),
                rs.getString("password_hash"),
                parseRoles(rs.getString("roles")),
                rs.getString("status")
        );
    }

    /**
     * Parses the JSON role list stored with the account and fails closed if the stored value is invalid.
     */
    private List<String> parseRoles(String rolesJson) {
        try {
            return objectMapper.readValue(rolesJson, ROLE_LIST_TYPE);
        } catch (Exception ex) {
            throw new IllegalStateException("Stored user roles are invalid.");
        }
    }
}
