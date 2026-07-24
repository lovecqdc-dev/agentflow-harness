package com.agentflow.api.tool;

import com.agentflow.api.audit.AuditLogService;
import com.agentflow.api.common.ResourceNotFoundException;
import com.agentflow.api.common.ValidationException;
import com.agentflow.api.context.CurrentUser;
import com.agentflow.api.context.TenantContext;
import com.agentflow.api.context.UserContext;
import com.agentflow.api.tool.dto.CreateToolRequest;
import com.agentflow.api.tool.dto.ToolPageResponse;
import com.agentflow.api.tool.dto.ToolResponse;
import com.agentflow.api.tool.dto.UpdateToolRequest;
import com.agentflow.api.tool.model.ToolConfig;
import com.agentflow.api.tool.repository.ToolConfigRepository;
import com.fasterxml.jackson.databind.JsonNode;
import org.springframework.stereotype.Service;

import java.util.List;
import java.util.Map;

/**
 * Enforces Tool Contract tenant isolation, risk policy, lifecycle controls, and safe audit logging.
 */
@Service
public class ToolService {
    private static final String RESOURCE_TYPE = "tool_config";
    private static final String INITIAL_VERSION = "1.0.0";
    private static final int MAX_SCHEMA_LENGTH = 20_000;

    private final ToolConfigRepository toolConfigRepository;
    private final AuditLogService auditLogService;

    public ToolService(ToolConfigRepository toolConfigRepository, AuditLogService auditLogService) {
        this.toolConfigRepository = toolConfigRepository;
        this.auditLogService = auditLogService;
    }

    /**
     * Registers an enabled Tool Contract after validating schemas and enforcing non-client-controlled risk policy.
     */
    public ToolResponse create(CreateToolRequest request) {
        CurrentUser currentUser = UserContext.require();
        String tenantId = TenantContext.requireTenantId();
        validateCreateContract(currentUser, request);
        if (toolConfigRepository.existsByTenantCodeAndVersion(tenantId, request.toolCode(), INITIAL_VERSION)) {
            auditLogService.record(tenantId, currentUser.userId(), "tool.create", RESOURCE_TYPE, null,
                    Map.of("toolCode", request.toolCode(), "version", INITIAL_VERSION), "FAILED", request.riskLevel().name());
            throw new ValidationException("Tool code already exists for version " + INITIAL_VERSION + ".");
        }
        ToolConfig tool = toolConfigRepository.create(tenantId, request, resolveHumanReview(request.riskLevel(), request.needHumanReviewOrDefault()));
        recordSuccess(currentUser, "tool.create", tool, Map.of("toolCode", tool.toolCode(), "version", tool.version()));
        return ToolResponse.from(tool);
    }

    /**
     * Returns Tool Contracts that are visible only inside the authenticated tenant.
     */
    public ToolPageResponse list(int page, int size) {
        String tenantId = TenantContext.requireTenantId();
        List<ToolResponse> items = toolConfigRepository.findPageByTenant(tenantId, size, page * size)
                .stream()
                .map(ToolResponse::from)
                .toList();
        return new ToolPageResponse(items, page, size, toolConfigRepository.countByTenant(tenantId));
    }

    /**
     * Reads one Tool Contract while making cross-tenant resources indistinguishable from missing resources.
     */
    public ToolResponse get(long id) {
        return ToolResponse.from(requireTool(id, "tool.read"));
    }

    /**
     * Updates an enabled Tool Contract; disabled contracts remain immutable historical governance records.
     */
    public ToolResponse update(long id, UpdateToolRequest request) {
        CurrentUser currentUser = UserContext.require();
        ToolConfig tool = requireTool(id, "tool.update");
        if (!tool.enabled()) {
            auditLogService.record(currentUser.tenantId(), currentUser.userId(), "tool.update", RESOURCE_TYPE,
                    String.valueOf(id), Map.of("enabled", false), "FAILED", tool.riskLevel().name());
            throw new ValidationException("Disabled Tool Contracts cannot be updated.");
        }
        validateUpdateContract(currentUser, tool, request);
        toolConfigRepository.update(TenantContext.requireTenantId(), id, request,
                resolveHumanReview(request.riskLevel(), request.needHumanReview()));
        ToolConfig updated = requireTool(id, "tool.update");
        recordSuccess(currentUser, "tool.update", updated, Map.of("toolCode", updated.toolCode(), "version", updated.version()));
        return ToolResponse.from(updated);
    }

    /**
     * Disables a Tool Contract without deleting it, preserving future auditability and referential history.
     */
    public ToolResponse disable(long id) {
        CurrentUser currentUser = UserContext.require();
        ToolConfig tool = requireTool(id, "tool.disable");
        if (!tool.enabled()) {
            auditLogService.record(currentUser.tenantId(), currentUser.userId(), "tool.disable", RESOURCE_TYPE,
                    String.valueOf(id), Map.of("enabled", false), "FAILED", tool.riskLevel().name());
            throw new ValidationException("Tool Contract is already disabled.");
        }
        toolConfigRepository.disable(TenantContext.requireTenantId(), id);
        ToolConfig disabled = requireTool(id, "tool.disable");
        recordSuccess(currentUser, "tool.disable", disabled, Map.of("toolCode", disabled.toolCode(), "enabled", false));
        return ToolResponse.from(disabled);
    }

    /**
     * Validates only the persisted contract shape; runtime input/output validation belongs to the future Tool Gateway.
     */
    private void validateContract(JsonNode inputSchema, JsonNode outputSchema, ToolType toolType,
                                  ToolRiskLevel riskLevel, boolean sideEffect) {
        validateSchema(inputSchema, "inputSchema");
        validateSchema(outputSchema, "outputSchema");
        if (riskLevel == ToolRiskLevel.LOW && sideEffect) {
            throw new ValidationException("LOW risk tools cannot declare side effects.");
        }
        validateMinimumRisk(toolType, riskLevel);
    }

    /**
     * Audits rejected create payloads without persisting schemas, which can contain sensitive field descriptions.
     */
    private void validateCreateContract(CurrentUser currentUser, CreateToolRequest request) {
        try {
            validateContract(request.inputSchema(), request.outputSchema(), request.toolType(), request.riskLevel(),
                    request.sideEffectOrDefault());
        } catch (ValidationException ex) {
            auditLogService.record(currentUser.tenantId(), currentUser.userId(), "tool.create", RESOURCE_TYPE, null,
                    Map.of("toolCode", request.toolCode()), "FAILED", request.riskLevel().name());
            throw ex;
        }
    }

    /**
     * Audits rejected update payloads using only the existing contract identity and requested risk classification.
     */
    private void validateUpdateContract(CurrentUser currentUser, ToolConfig tool, UpdateToolRequest request) {
        try {
            validateContract(request.inputSchema(), request.outputSchema(), request.toolType(), request.riskLevel(),
                    request.sideEffect());
        } catch (ValidationException ex) {
            auditLogService.record(currentUser.tenantId(), currentUser.userId(), "tool.update", RESOURCE_TYPE,
                    String.valueOf(tool.id()), Map.of("toolCode", tool.toolCode()), "FAILED", request.riskLevel().name());
            throw ex;
        }
    }

    /**
     * Prevents high-impact Tool types from being misclassified below the security-boundary minimum risk level.
     */
    private void validateMinimumRisk(ToolType toolType, ToolRiskLevel riskLevel) {
        if ((toolType == ToolType.FILE_GENERATE && riskLevel.ordinal() < ToolRiskLevel.MEDIUM.ordinal())
                || ((toolType == ToolType.HTTP_CALL || toolType == ToolType.WRITE_DB || toolType == ToolType.EMAIL_SEND)
                && riskLevel.ordinal() < ToolRiskLevel.HIGH.ordinal())
                || (toolType == ToolType.DELETE_ACTION && riskLevel != ToolRiskLevel.CRITICAL)) {
            throw new ValidationException("Tool type " + toolType + " requires a higher risk level.");
        }
    }

    /**
     * Ensures the stored schema is a bounded JSON object rather than an arbitrary JSON value or unbounded payload.
     */
    private void validateSchema(JsonNode schema, String fieldName) {
        if (!schema.isObject()) {
            throw new ValidationException(fieldName + " must be a JSON object.");
        }
        if (schema.toString().length() > MAX_SCHEMA_LENGTH) {
            throw new ValidationException(fieldName + " exceeds the maximum supported size.");
        }
    }

    /**
     * Raises review requirements for HIGH and CRITICAL contracts regardless of a client-provided boolean.
     */
    private boolean resolveHumanReview(ToolRiskLevel riskLevel, boolean requestedReview) {
        return riskLevel.requiresHumanReview() || requestedReview;
    }

    /**
     * Resolves a tenant-owned Tool Contract and audits concealed cross-tenant or missing-resource access attempts.
     */
    private ToolConfig requireTool(long id, String action) {
        CurrentUser currentUser = UserContext.require();
        String tenantId = TenantContext.requireTenantId();
        return toolConfigRepository.findByTenantAndId(tenantId, id)
                .orElseGet(() -> {
                    auditLogService.record(tenantId, currentUser.userId(), action, RESOURCE_TYPE, String.valueOf(id),
                            Map.of(), "FAILED", "MEDIUM");
                    throw new ResourceNotFoundException("Tool Contract not found.");
                });
    }

    /**
     * Writes only non-sensitive Tool Contract metadata; schemas are deliberately excluded from audit payloads.
     */
    private void recordSuccess(CurrentUser currentUser, String action, ToolConfig tool, Map<String, Object> parameters) {
        auditLogService.record(currentUser.tenantId(), currentUser.userId(), action, RESOURCE_TYPE,
                String.valueOf(tool.id()), parameters, "SUCCESS", tool.riskLevel().name());
    }
}
