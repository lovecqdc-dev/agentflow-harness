package com.agentflow.api.common;

/**
 * Signals that a resource is absent from the current tenant's visible data set.
 */
public class ResourceNotFoundException extends RuntimeException {
    public ResourceNotFoundException(String message) {
        super(message);
    }
}
