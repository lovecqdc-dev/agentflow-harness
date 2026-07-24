package com.agentflow.api.tool;

/**
 * Limits Tool Contracts to the registered categories defined by the API design.
 */
public enum ToolType {
    RETRIEVAL,
    READ_DB,
    RULE_CHECK,
    FILE_GENERATE,
    HTTP_CALL,
    WRITE_DB,
    EMAIL_SEND,
    DELETE_ACTION,
    HUMAN_REVIEW
}
