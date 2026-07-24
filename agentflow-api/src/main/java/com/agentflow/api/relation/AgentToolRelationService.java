package com.agentflow.api.relation;

import com.agentflow.api.agent.AgentStatus;
import com.agentflow.api.agent.model.AgentConfig;
import com.agentflow.api.agent.repository.AgentConfigRepository;
import com.agentflow.api.audit.AuditLogService;
import com.agentflow.api.common.ResourceNotFoundException;
import com.agentflow.api.common.ValidationException;
import com.agentflow.api.context.CurrentUser;
import com.agentflow.api.context.TenantContext;
import com.agentflow.api.context.UserContext;
import com.agentflow.api.relation.dto.AgentToolResponse;
import com.agentflow.api.relation.model.AgentToolRelation;
import com.agentflow.api.relation.repository.AgentToolRelationRepository;
import com.agentflow.api.tool.model.ToolConfig;
import com.agentflow.api.tool.repository.ToolConfigRepository;
import org.springframework.stereotype.Service;

import java.util.List;
import java.util.Map;

/**
 * Controls tenant-scoped Agent Tool availability without implementing Tool execution or Gateway behavior.
 */
@Service
public class AgentToolRelationService {
    private static final String RESOURCE_TYPE = "agent_tool_relation";

    private final AgentConfigRepository agentConfigRepository;
    private final ToolConfigRepository toolConfigRepository;
    private final AgentToolRelationRepository relationRepository;
    private final AuditLogService auditLogService;

    public AgentToolRelationService(AgentConfigRepository agentConfigRepository, ToolConfigRepository toolConfigRepository,
                                    AgentToolRelationRepository relationRepository, AuditLogService auditLogService) {
        this.agentConfigRepository = agentConfigRepository;
        this.toolConfigRepository = toolConfigRepository;
        this.relationRepository = relationRepository;
        this.auditLogService = auditLogService;
    }

    /**
     * Binds an enabled Tool Contract to a mutable Agent configuration inside the current tenant.
     */
    public AgentToolResponse bind(long agentId, long toolId) {
        CurrentUser currentUser = UserContext.require();
        AgentConfig agent = requireMutableAgent(agentId, "agent.tool.bind");
        ToolConfig tool = requireEnabledTool(toolId, "agent.tool.bind");
        if (relationRepository.findByTenantAgentAndTool(currentUser.tenantId(), agent.id(), tool.id()).isPresent()) {
            auditLogService.record(currentUser.tenantId(), currentUser.userId(), "agent.tool.bind", RESOURCE_TYPE, null,
                    Map.of("agentId", agentId, "toolId", toolId), "FAILED", tool.riskLevel().name());
            throw new ValidationException("Tool Contract is already bound to this Agent.");
        }
        AgentToolRelation relation = relationRepository.create(currentUser.tenantId(), agent.id(), tool.id());
        recordSuccess(currentUser, "agent.tool.bind", relation, tool);
        return findResponse(agent.id(), tool.id());
    }

    /**
     * Lists all binding records for one tenant-owned Agent, including disabled history required for governance review.
     */
    public List<AgentToolResponse> list(long agentId) {
        requireAgent(agentId, "agent.tool.list");
        return relationRepository.findResponsesByTenantAndAgent(TenantContext.requireTenantId(), agentId);
    }

    /**
     * Enables an existing disabled relation only when its Agent is mutable and the referenced Tool remains enabled.
     */
    public AgentToolResponse enable(long agentId, long toolId) {
        CurrentUser currentUser = UserContext.require();
        AgentConfig agent = requireMutableAgent(agentId, "agent.tool.enable");
        ToolConfig tool = requireEnabledTool(toolId, "agent.tool.enable");
        AgentToolRelation relation = requireRelation(agent.id(), tool.id(), "agent.tool.enable", tool);
        if (relation.enabled()) {
            throw invalidState(currentUser, "agent.tool.enable", relation, tool, "Tool relation is already enabled.");
        }
        relationRepository.updateEnabled(currentUser.tenantId(), agent.id(), tool.id(), true);
        AgentToolRelation enabled = requireRelation(agent.id(), tool.id(), "agent.tool.enable", tool);
        recordSuccess(currentUser, "agent.tool.enable", enabled, tool);
        return findResponse(agent.id(), tool.id());
    }

    /**
     * Logically disables an existing relation while preserving the Agent's historic Tool availability record.
     */
    public AgentToolResponse disable(long agentId, long toolId) {
        CurrentUser currentUser = UserContext.require();
        AgentConfig agent = requireMutableAgent(agentId, "agent.tool.disable");
        ToolConfig tool = requireTool(toolId, "agent.tool.disable");
        AgentToolRelation relation = requireRelation(agent.id(), tool.id(), "agent.tool.disable", tool);
        if (!relation.enabled()) {
            throw invalidState(currentUser, "agent.tool.disable", relation, tool, "Tool relation is already disabled.");
        }
        relationRepository.updateEnabled(currentUser.tenantId(), agent.id(), tool.id(), false);
        AgentToolRelation disabled = requireRelation(agent.id(), tool.id(), "agent.tool.disable", tool);
        recordSuccess(currentUser, "agent.tool.disable", disabled, tool);
        return findResponse(agent.id(), tool.id());
    }

    /**
     * Resolves an Agent by tenant and hides missing or cross-tenant IDs behind the same not-found response.
     */
    private AgentConfig requireAgent(long agentId, String action) {
        CurrentUser currentUser = UserContext.require();
        return agentConfigRepository.findByTenantAndId(currentUser.tenantId(), agentId)
                .orElseGet(() -> {
                    auditLogService.record(currentUser.tenantId(), currentUser.userId(), action, RESOURCE_TYPE,
                            String.valueOf(agentId), Map.of(), "FAILED", "MEDIUM");
                    throw new ResourceNotFoundException("Agent not found.");
                });
    }

    /**
     * Keeps published and archived Agent definitions stable until full versioned relation management is introduced.
     */
    private AgentConfig requireMutableAgent(long agentId, String action) {
        AgentConfig agent = requireAgent(agentId, action);
        if (agent.status() != AgentStatus.DRAFT && agent.status() != AgentStatus.DISABLED) {
            CurrentUser currentUser = UserContext.require();
            auditLogService.record(currentUser.tenantId(), currentUser.userId(), action, RESOURCE_TYPE,
                    String.valueOf(agentId), Map.of("agentStatus", agent.status().name()), "FAILED", "LOW");
            throw new ValidationException("Only DRAFT or DISABLED Agents can change Tool bindings.");
        }
        return agent;
    }

    /**
     * Resolves a Tool Contract by tenant and records a safe failure event without returning cross-tenant details.
     */
    private ToolConfig requireTool(long toolId, String action) {
        CurrentUser currentUser = UserContext.require();
        return toolConfigRepository.findByTenantAndId(currentUser.tenantId(), toolId)
                .orElseGet(() -> {
                    auditLogService.record(currentUser.tenantId(), currentUser.userId(), action, RESOURCE_TYPE,
                            String.valueOf(toolId), Map.of(), "FAILED", "MEDIUM");
                    throw new ResourceNotFoundException("Tool Contract not found.");
                });
    }

    /**
     * Rejects new or re-enabled bindings for globally disabled Tool Contracts before a future Gateway could use them.
     */
    private ToolConfig requireEnabledTool(long toolId, String action) {
        ToolConfig tool = requireTool(toolId, action);
        if (!tool.enabled()) {
            CurrentUser currentUser = UserContext.require();
            auditLogService.record(currentUser.tenantId(), currentUser.userId(), action, RESOURCE_TYPE,
                    String.valueOf(toolId), Map.of("toolEnabled", false), "FAILED", tool.riskLevel().name());
            throw new ValidationException("Disabled Tool Contracts cannot be bound or enabled.");
        }
        return tool;
    }

    /**
     * Resolves a relation within both Agent and Tool identifiers, preventing a relation from leaking across resource scopes.
     */
    private AgentToolRelation requireRelation(long agentId, long toolId, String action, ToolConfig tool) {
        CurrentUser currentUser = UserContext.require();
        return relationRepository.findByTenantAgentAndTool(currentUser.tenantId(), agentId, toolId)
                .orElseGet(() -> {
                    auditLogService.record(currentUser.tenantId(), currentUser.userId(), action, RESOURCE_TYPE, null,
                            Map.of("agentId", agentId, "toolId", toolId), "FAILED", tool.riskLevel().name());
                    throw new ResourceNotFoundException("Agent Tool relation not found.");
                });
    }

    /**
     * Records a rejected lifecycle command without duplicating audit payload construction at call sites.
     */
    private ValidationException invalidState(CurrentUser currentUser, String action, AgentToolRelation relation,
                                             ToolConfig tool, String message) {
        auditLogService.record(currentUser.tenantId(), currentUser.userId(), action, RESOURCE_TYPE,
                String.valueOf(relation.id()), Map.of("enabled", relation.enabled()), "FAILED", tool.riskLevel().name());
        return new ValidationException(message);
    }

    /**
     * Reuses the joined relation lookup so every command returns the same safe Tool identity fields.
     */
    private AgentToolResponse findResponse(long agentId, long toolId) {
        return relationRepository.findResponsesByTenantAndAgent(TenantContext.requireTenantId(), agentId).stream()
                .filter(response -> response.toolId() == toolId)
                .findFirst()
                .orElseThrow();
    }

    /**
     * Writes only relation identifiers and Tool code to audit storage, never the Tool Contract schemas.
     */
    private void recordSuccess(CurrentUser currentUser, String action, AgentToolRelation relation, ToolConfig tool) {
        auditLogService.record(currentUser.tenantId(), currentUser.userId(), action, RESOURCE_TYPE,
                String.valueOf(relation.id()), Map.of("agentId", relation.agentId(), "toolId", relation.toolId(),
                        "toolCode", tool.toolCode(), "enabled", relation.enabled()), "SUCCESS", tool.riskLevel().name());
    }
}
