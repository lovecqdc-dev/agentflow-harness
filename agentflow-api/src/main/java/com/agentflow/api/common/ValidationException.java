package com.agentflow.api.common;

/**
 * Signals a business validation failure that must use the unified validation response code.
 */
public class ValidationException extends RuntimeException {
    public ValidationException(String message) {
        super(message);
    }
}
