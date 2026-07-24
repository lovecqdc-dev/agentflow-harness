package com.agentflow.api.outputschema;

import com.agentflow.api.audit.AuditLogService;
import com.agentflow.api.common.ResourceNotFoundException;
import com.agentflow.api.common.ValidationException;
import com.agentflow.api.context.CurrentUser;
import com.agentflow.api.context.TenantContext;
import com.agentflow.api.context.UserContext;
import com.agentflow.api.outputschema.dto.CreateOutputSchemaRequest;
import com.agentflow.api.outputschema.dto.OutputSchemaPageResponse;
import com.agentflow.api.outputschema.dto.OutputSchemaResponse;
import com.agentflow.api.outputschema.dto.UpdateOutputSchemaRequest;
import com.agentflow.api.outputschema.model.OutputSchema;
import com.agentflow.api.outputschema.repository.OutputSchemaRepository;
import com.fasterxml.jackson.databind.JsonNode;
import org.springframework.stereotype.Service;

import java.util.Map;

/** Enforces tenant isolation and audit rules for reusable final-output schema contracts. */
@Service
public class OutputSchemaService {
    private static final String RESOURCE = "output_schema";
    private final OutputSchemaRepository repository;
    private final AuditLogService audit;

    public OutputSchemaService(OutputSchemaRepository repository, AuditLogService audit) { this.repository = repository; this.audit = audit; }

    /** Creates a schema after validating its bounded JSON-object shape. */
    public OutputSchemaResponse create(CreateOutputSchemaRequest request) {
        CurrentUser user = UserContext.require(); String tenant = TenantContext.requireTenantId();
        try {
            validate(request.schemaJson());
        } catch (ValidationException exception) {
            // Do not persist the rejected JSON contract itself; its code is enough to identify the failed write.
            audit.record(tenant, user.userId(), "output-schema.create", RESOURCE, null,
                    Map.of("schemaCode", request.schemaCode()), "FAILED", "LOW");
            throw exception;
        }
        if (repository.exists(tenant, request.schemaCode())) {
            audit.record(tenant, user.userId(), "output-schema.create", RESOURCE, null, Map.of("schemaCode", request.schemaCode()), "FAILED", "LOW");
            throw new ValidationException("Output schema code already exists for version 1.0.0.");
        }
        OutputSchema schema = repository.create(tenant, request);
        success(user, "output-schema.create", schema); return OutputSchemaResponse.from(schema);
    }

    /** Lists schemas owned by the current tenant. */
    public OutputSchemaPageResponse list(int page, int size) {
        String tenant = TenantContext.requireTenantId();
        return new OutputSchemaPageResponse(repository.findPage(tenant, size, page * size).stream().map(OutputSchemaResponse::from).toList(), page, size, repository.count(tenant));
    }

    /** Reads one schema while hiding cross-tenant identifiers. */
    public OutputSchemaResponse get(long id) { return OutputSchemaResponse.from(require(id, "output-schema.read")); }

    /** Updates enabled schemas only, keeping disabled schema history immutable. */
    public OutputSchemaResponse update(long id, UpdateOutputSchemaRequest request) {
        CurrentUser user = UserContext.require(); OutputSchema schema = require(id, "output-schema.update");
        if (!schema.enabled()) throw failed(user, "output-schema.update", schema, "Disabled output schemas cannot be updated.");
        try {
            validate(request.schemaJson());
        } catch (ValidationException exception) {
            audit.record(user.tenantId(), user.userId(), "output-schema.update", RESOURCE, String.valueOf(id),
                    Map.of("schemaCode", schema.schemaCode()), "FAILED", "LOW");
            throw exception;
        }
        repository.update(user.tenantId(), id, request); OutputSchema updated = require(id, "output-schema.update");
        success(user, "output-schema.update", updated); return OutputSchemaResponse.from(updated);
    }

    /** Logically disables a schema while preserving existing Agent references. */
    public OutputSchemaResponse disable(long id) {
        CurrentUser user = UserContext.require(); OutputSchema schema = require(id, "output-schema.disable");
        if (!schema.enabled()) throw failed(user, "output-schema.disable", schema, "Output schema is already disabled.");
        repository.disable(user.tenantId(), id); OutputSchema disabled = require(id, "output-schema.disable");
        success(user, "output-schema.disable", disabled); return OutputSchemaResponse.from(disabled);
    }

    /** Provides a protected lookup for Agent configuration code that must reject disabled schemas. */
    public OutputSchema requireEnabledForCurrentTenant(long id) {
        OutputSchema schema = require(id, "agent.output-schema.assign");
        if (!schema.enabled()) {
            // Schema assignment is a configuration write; rejected disabled references must be visible in audit history.
            throw failed(UserContext.require(), "agent.output-schema.assign", schema,
                    "Disabled output schemas cannot be assigned to an Agent.");
        }
        return schema;
    }

    /** Validates the persisted contract only; runtime output validation remains owned by the future Runtime/Gateway chain. */
    private void validate(JsonNode json) {
        if (!json.isObject()) throw new ValidationException("schemaJson must be a JSON object.");
        if (json.toString().length() > 20_000) throw new ValidationException("schemaJson exceeds the maximum supported size.");
    }

    /** Resolves schemas with a tenant predicate and writes a failed audit event for missing or foreign IDs. */
    private OutputSchema require(long id, String action) {
        CurrentUser user = UserContext.require();
        return repository.findByTenantAndId(user.tenantId(), id).orElseGet(() -> {
            audit.record(user.tenantId(), user.userId(), action, RESOURCE, String.valueOf(id), Map.of(), "FAILED", "MEDIUM");
            throw new ResourceNotFoundException("Output schema not found.");
        });
    }

    /** Records schema actions without persisting JSON contract content in the audit payload. */
    private void success(CurrentUser user, String action, OutputSchema schema) {
        audit.record(user.tenantId(), user.userId(), action, RESOURCE, String.valueOf(schema.id()), Map.of("schemaCode", schema.schemaCode(), "enabled", schema.enabled()), "SUCCESS", "LOW");
    }

    /** Records rejected lifecycle changes consistently. */
    private ValidationException failed(CurrentUser user, String action, OutputSchema schema, String message) {
        audit.record(user.tenantId(), user.userId(), action, RESOURCE, String.valueOf(schema.id()), Map.of("enabled", schema.enabled()), "FAILED", "LOW");
        return new ValidationException(message);
    }
}
