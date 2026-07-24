package com.agentflow.api.run;

import com.agentflow.api.agent.AgentStatus;
import com.agentflow.api.agent.model.AgentConfig;
import com.agentflow.api.agent.repository.AgentConfigRepository;
import com.agentflow.api.audit.AuditLogService;
import com.agentflow.api.common.ResourceNotFoundException;
import com.agentflow.api.common.ValidationException;
import com.agentflow.api.context.CurrentUser;
import com.agentflow.api.context.TenantContext;
import com.agentflow.api.context.UserContext;
import com.agentflow.api.run.dto.AgentRunResponse;
import com.agentflow.api.run.dto.CreateAgentRunRequest;
import com.agentflow.api.run.model.AgentRun;
import com.agentflow.api.run.repository.AgentRunRepository;
import com.agentflow.api.run.repository.RunTraceRepository;
import com.fasterxml.jackson.databind.JsonNode;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.Map;
import java.util.UUID;

/**
 * Creates tenant-scoped asynchronous Run records. This service stops at QUEUED: a later dispatch task owns
 * Redis publication and Runtime invocation, so an HTTP request can never execute a long-running Agent inline.
 */
@Service
public class AgentRunService {
    private static final String RESOURCE_TYPE = "agent_run";

    private final AgentConfigRepository agentConfigRepository;
    private final AgentRunRepository agentRunRepository;
    private final RunTraceRepository runTraceRepository;
    private final AuditLogService auditLogService;

    public AgentRunService(AgentConfigRepository agentConfigRepository, AgentRunRepository agentRunRepository,
                           RunTraceRepository runTraceRepository, AuditLogService auditLogService) {
        this.agentConfigRepository = agentConfigRepository;
        this.agentRunRepository = agentRunRepository;
        this.runTraceRepository = runTraceRepository;
        this.auditLogService = auditLogService;
    }

    /**
     * Persists CREATED then QUEUED inside one database transaction. Both lifecycle events receive Trace and
     * Audit records before the method returns, while no external service is called inside the transaction.
     */
    @Transactional
    public AgentRunResponse create(CreateAgentRunRequest request) {
        CurrentUser currentUser = UserContext.require();
        String tenantId = TenantContext.requireTenantId();
        AgentConfig agent = requirePublishedAgent(tenantId, currentUser, request.agentId());
        validateInput(tenantId, currentUser, request);

        String runId = "run_" + UUID.randomUUID().toString().replace("-", "");
        AgentRun created = agentRunRepository.create(
                tenantId, runId, agent.id(), agent.version(), currentUser.userId(), request
        );
        runTraceRepository.recordState(tenantId, runId, AgentRunStatus.CREATED);
        auditLogService.record(tenantId, currentUser.userId(), "run.create", RESOURCE_TYPE, runId,
                Map.of("agentId", agent.id(), "agentVersion", agent.version(), "status", AgentRunStatus.CREATED.name()),
                "SUCCESS", "LOW");

        agentRunRepository.updateStatus(tenantId, runId, AgentRunStatus.QUEUED);
        runTraceRepository.recordState(tenantId, runId, AgentRunStatus.QUEUED);
        auditLogService.record(tenantId, currentUser.userId(), "run.queue", RESOURCE_TYPE, runId,
                Map.of("agentId", agent.id(), "status", AgentRunStatus.QUEUED.name()), "SUCCESS", "LOW");
        return AgentRunResponse.from(agentRunRepository.findByTenantAndRunId(tenantId, created.runId()).orElseThrow());
    }

    /**
     * Requires a published Agent because draft, disabled, and archived configuration versions are not valid
     * executable snapshots. Missing or foreign IDs are deliberately concealed as not found and audited.
     */
    private AgentConfig requirePublishedAgent(String tenantId, CurrentUser currentUser, long agentId) {
        AgentConfig agent = agentConfigRepository.findByTenantAndId(tenantId, agentId)
                .orElseGet(() -> {
                    auditLogService.recordFailure(tenantId, currentUser.userId(), "run.create", RESOURCE_TYPE, null,
                            Map.of("agentId", agentId), "MEDIUM");
                    throw new ResourceNotFoundException("Agent not found.");
                });
        if (agent.status() != AgentStatus.PUBLISHED) {
            auditLogService.recordFailure(tenantId, currentUser.userId(), "run.create", RESOURCE_TYPE, null,
                    Map.of("agentId", agentId, "agentStatus", agent.status().name()), "LOW");
            throw new ValidationException("Only PUBLISHED Agents can create Runs.");
        }
        return agent;
    }

    /**
     * Restricts input to a bounded JSON object before persistence. The task text and input are never copied
     * into audit metadata or the creation Trace spans because they can contain sensitive business content.
     */
    private void validateInput(String tenantId, CurrentUser currentUser, CreateAgentRunRequest request) {
        JsonNode input = request.input();
        if (input == null || input.isNull()) {
            return;
        }
        if (!input.isObject() || input.toString().length() > 20_000) {
            auditLogService.recordFailure(tenantId, currentUser.userId(), "run.create", RESOURCE_TYPE, null,
                    Map.of("agentId", request.agentId()), "LOW");
            throw new ValidationException("input must be a JSON object no larger than 20,000 characters.");
        }
    }
}
