package com.agentflow.api.auth.dto;

import com.agentflow.api.context.CurrentUser;

import java.util.List;

public record UserResponse(String userId, String username, String tenantId, List<String> roles) {
    /**
     * Converts internal request context into the public API user payload.
     */
    public static UserResponse from(CurrentUser currentUser) {
        return new UserResponse(
                currentUser.userId(),
                currentUser.username(),
                currentUser.tenantId(),
                List.copyOf(currentUser.roles())
        );
    }
}
