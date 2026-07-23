package com.agentflow.api.context;

import com.agentflow.api.common.UnauthorizedException;

import java.util.Optional;

public final class UserContext {
    private static final ThreadLocal<CurrentUser> CURRENT_USER = new ThreadLocal<>();

    private UserContext() {
    }

    /**
     * Stores the authenticated user for the current request thread.
     */
    public static void set(CurrentUser currentUser) {
        CURRENT_USER.set(currentUser);
    }

    /**
     * Returns the current request user when authentication has already been resolved.
     */
    public static Optional<CurrentUser> get() {
        return Optional.ofNullable(CURRENT_USER.get());
    }

    /**
     * Requires an authenticated user and returns a unified unauthorized error when none exists.
     */
    public static CurrentUser require() {
        return get().orElseThrow(() -> new UnauthorizedException("Authentication is required."));
    }

    /**
     * Clears request-local user state to prevent context leakage between servlet threads.
     */
    public static void clear() {
        CURRENT_USER.remove();
    }
}
