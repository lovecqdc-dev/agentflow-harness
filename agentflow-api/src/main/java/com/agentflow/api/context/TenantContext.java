package com.agentflow.api.context;

import com.agentflow.api.common.UnauthorizedException;

import java.util.Optional;

public final class TenantContext {
    private TenantContext() {
    }

    /**
     * Returns the tenant id attached to the current authenticated user.
     */
    public static Optional<String> getTenantId() {
        return UserContext.get().map(CurrentUser::tenantId);
    }

    /**
     * Requires tenant context for tenant-owned data operations.
     */
    public static String requireTenantId() {
        return getTenantId().orElseThrow(() -> new UnauthorizedException("Tenant context is required."));
    }
}
