package com.agentflow.api.auth.model;

import java.util.List;

public record UserAccount(
        Long id,
        String tenantId,
        String userId,
        String username,
        String passwordHash,
        List<String> roles,
        String status
) {
    /**
     * Indicates whether this account can authenticate and back existing JWTs.
     */
    public boolean active() {
        return "ACTIVE".equals(status);
    }
}
