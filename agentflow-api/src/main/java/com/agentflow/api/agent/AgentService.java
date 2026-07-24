package com.agentflow.api.agent;

import com.agentflow.api.agent.dto.AgentPageResponse;
import com.agentflow.api.agent.dto.AgentResponse;
import com.agentflow.api.agent.dto.CreateAgentRequest;
import com.agentflow.api.agent.dto.UpdateAgentRequest;
import com.agentflow.api.agent.model.AgentConfig;
import com.agentflow.api.agent.repository.AgentConfigRepository;
import com.agentflow.api.audit.AuditLogService;
import com.agentflow.api.common.ResourceNotFoundException;
import com.agentflow.api.common.ValidationException;
import com.agentflow.api.context.CurrentUser;
import com.agentflow.api.context.TenantContext;
import com.agentflow.api.context.UserContext;
import com.agentflow.api.outputschema.OutputSchemaService;
import org.springframework.stereotype.Service;

import java.util.List;
import java.util.Map;

/**
 * Enforces tenant isolation, lifecycle rules, and auditing for Agent configuration management.
 */
@Service
public class AgentService {
    private static final String RESOURCE_TYPE = "agent_config";
    private static final String INITIAL_VERSION = "1.0.0";

    private final AgentConfigRepository agentConfigRepository;
    private final AuditLogService auditLogService;
    private final OutputSchemaService outputSchemaService;

    public AgentService(AgentConfigRepository agentConfigRepository, AuditLogService auditLogService,
                        OutputSchemaService outputSchemaService) {
        this.agentConfigRepository = agentConfigRepository;
        this.auditLogService = auditLogService;
        this.outputSchemaService = outputSchemaService;
    }

    /**
     * Creates a DRAFT Agent in the authenticated tenant and records only safe audit metadata.
     */
    public AgentResponse create(CreateAgentRequest request) {
        CurrentUser currentUser = UserContext.require();
        String tenantId = TenantContext.requireTenantId();
        if (agentConfigRepository.existsByTenantCodeAndVersion(tenantId, request.agentCode(), INITIAL_VERSION)) {
            // Keep the audit payload intentionally small: the submitted system prompt is configuration content, not audit data.
            auditLogService.record(tenantId, currentUser.userId(), "agent.create", RESOURCE_TYPE, null,
                    Map.of("agentCode", request.agentCode(), "version", INITIAL_VERSION), "FAILED", "LOW");
            throw new ValidationException("Agent code already exists for version " + INITIAL_VERSION + ".");
        }
        Long outputSchemaId = requireEnabledOutputSchemaId(request.outputSchemaId());
        AgentConfig agent = agentConfigRepository.create(tenantId, currentUser.userId(), request, outputSchemaId);
        recordSuccess(currentUser, "agent.create", agent, Map.of("agentCode", agent.agentCode(), "version", agent.version()));
        return AgentResponse.from(agent);
    }

    /**
     * Returns a page of Agent configurations visible to the authenticated tenant only.
     */
    public AgentPageResponse list(int page, int size) {
        String tenantId = TenantContext.requireTenantId();
        List<AgentResponse> items = agentConfigRepository.findPageByTenant(tenantId, size, page * size)
                .stream()
                .map(AgentResponse::from)
                .toList();
        return new AgentPageResponse(items, page, size, agentConfigRepository.countByTenant(tenantId));
    }

    /**
     * Reads one Agent configuration while treating cross-tenant records as not found.
     */
    public AgentResponse get(long id) {
        return AgentResponse.from(requireAgent(id, "agent.read"));
    }

    /**
     * Updates only a DRAFT or DISABLED Agent so published configurations remain stable.
     */
    public AgentResponse update(long id, UpdateAgentRequest request) {
        CurrentUser currentUser = UserContext.require();
        AgentConfig agent = requireAgent(id, "agent.update");
        if (agent.status() != AgentStatus.DRAFT && agent.status() != AgentStatus.DISABLED) {
            auditLogService.record(currentUser.tenantId(), currentUser.userId(), "agent.update", RESOURCE_TYPE,
                    String.valueOf(id), Map.of("status", agent.status().name()), "FAILED", "LOW");
            throw new ValidationException("Only DRAFT or DISABLED Agents can be updated.");
        }
        Long outputSchemaId = requireEnabledOutputSchemaId(request.outputSchemaId());
        agentConfigRepository.update(TenantContext.requireTenantId(), id, currentUser.userId(), request, outputSchemaId);
        AgentConfig updated = requireAgent(id, "agent.update");
        recordSuccess(currentUser, "agent.update", updated, Map.of("agentCode", updated.agentCode(), "version", updated.version()));
        return AgentResponse.from(updated);
    }

    /**
     * Publishes a DRAFT Agent or re-enables a previously disabled Agent version.
     */
    public AgentResponse publish(long id) {
        return changeStatus(id, "agent.publish", AgentStatus.PUBLISHED, AgentStatus.DRAFT, AgentStatus.DISABLED);
    }

    /**
     * Disables an active published Agent without deleting its configuration history.
     */
    public AgentResponse disable(long id) {
        return changeStatus(id, "agent.disable", AgentStatus.DISABLED, AgentStatus.PUBLISHED);
    }

    /**
     * Archives a non-archived Agent version and prevents it from returning to active lifecycle states.
     */
    public AgentResponse archive(long id) {
        return changeStatus(id, "agent.archive", AgentStatus.ARCHIVED,
                AgentStatus.DRAFT, AgentStatus.TESTING, AgentStatus.PUBLISHED, AgentStatus.DISABLED);
    }

    /**
     * Lists all currently persisted versions that share the requested Agent code in the current tenant.
     */
    public List<AgentResponse> versions(long id) {
        AgentConfig agent = requireAgent(id, "agent.versions");
        return agentConfigRepository.findVersionsByTenantAndCode(TenantContext.requireTenantId(), agent.agentCode())
                .stream()
                .map(AgentResponse::from)
                .toList();
    }

    /**
     * Applies a whitelisted lifecycle transition and records the resulting Agent status.
     */
    private AgentResponse changeStatus(long id, String action, AgentStatus target, AgentStatus... allowedSources) {
        CurrentUser currentUser = UserContext.require();
        AgentConfig agent = requireAgent(id, action);
        boolean allowed = List.of(allowedSources).contains(agent.status());
        if (!allowed) {
            auditLogService.record(currentUser.tenantId(), currentUser.userId(), action, RESOURCE_TYPE,
                    String.valueOf(id), Map.of("status", agent.status().name(), "targetStatus", target.name()), "FAILED", "LOW");
            throw new ValidationException("Agent status " + agent.status() + " cannot transition to " + target + ".");
        }
        agentConfigRepository.updateStatus(TenantContext.requireTenantId(), id, currentUser.userId(), target);
        AgentConfig updated = requireAgent(id, action);
        recordSuccess(currentUser, action, updated, Map.of("agentCode", updated.agentCode(), "status", updated.status().name()));
        return AgentResponse.from(updated);
    }

    /**
     * Verifies optional schema references before they are stored with an Agent. The schema service applies
     * the tenant predicate and records a failed audit event when the supplied identifier is foreign, absent,
     * or disabled; an omitted reference deliberately keeps the Agent's contract optional at this stage.
     */
    private Long requireEnabledOutputSchemaId(Long outputSchemaId) {
        return outputSchemaId == null ? null : outputSchemaService.requireEnabledForCurrentTenant(outputSchemaId).id();
    }

    /**
     * Resolves a tenant-owned Agent and audits failed lookups without disclosing another tenant's data.
     */
    private AgentConfig requireAgent(long id, String action) {
        CurrentUser currentUser = UserContext.require();
        String tenantId = TenantContext.requireTenantId();
        return agentConfigRepository.findByTenantAndId(tenantId, id)
                .orElseGet(() -> {
                    auditLogService.record(tenantId, currentUser.userId(), action, RESOURCE_TYPE, String.valueOf(id),
                            Map.of(), "FAILED", "MEDIUM");
                    throw new ResourceNotFoundException("Agent not found.");
                });
    }

    /**
     * Records successful configuration changes without including the system prompt or other sensitive payloads.
     */
    private void recordSuccess(CurrentUser currentUser, String action, AgentConfig agent, Map<String, Object> parameters) {
        auditLogService.record(currentUser.tenantId(), currentUser.userId(), action, RESOURCE_TYPE,
                String.valueOf(agent.id()), parameters, "SUCCESS", "LOW");
    }
}
