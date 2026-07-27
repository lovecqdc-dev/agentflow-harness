package com.agentflow.api.run;

import com.agentflow.api.agent.AgentStatus;
import com.agentflow.api.agent.model.AgentConfig;
import com.agentflow.api.agent.repository.AgentConfigRepository;
import com.agentflow.api.audit.AuditLogService;
import com.agentflow.api.common.ResourceNotFoundException;
import com.agentflow.api.common.RunStatusInvalidException;
import com.agentflow.api.common.ValidationException;
import com.agentflow.api.context.CurrentUser;
import com.agentflow.api.context.TenantContext;
import com.agentflow.api.context.UserContext;
import com.agentflow.api.run.dto.AgentRunResponse;
import com.agentflow.api.run.dto.CreateAgentRunRequest;
import com.agentflow.api.run.dispatch.RunDispatchOutboxService;
import com.agentflow.api.run.model.AgentRun;
import com.agentflow.api.run.control.RuntimeRunControlClient;
import com.agentflow.api.run.repository.AgentRunRepository;
import com.agentflow.api.run.repository.RunTraceRepository;
import com.fasterxml.jackson.databind.JsonNode;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.Map;
import java.util.UUID;

/**
 * 创建并读取租户范围内的异步 Run 记录。创建流程在 QUEUED 状态结束，同时保存投递 outbox 事件；
 * Redis 投递由独立后台发布器负责，因此 HTTP 请求不会同步执行 Agent。
 */
@Service
public class AgentRunService {
    private static final String RESOURCE_TYPE = "agent_run";

    private final AgentConfigRepository agentConfigRepository;
    private final AgentRunRepository agentRunRepository;
    private final RunTraceRepository runTraceRepository;
    private final AgentRunStateMachine stateMachine;
    private final RunDispatchOutboxService dispatchOutboxService;
    private final RuntimeRunControlClient runtimeRunControlClient;
    private final AuditLogService auditLogService;

    public AgentRunService(AgentConfigRepository agentConfigRepository, AgentRunRepository agentRunRepository,
                           RunTraceRepository runTraceRepository, AgentRunStateMachine stateMachine,
                           RunDispatchOutboxService dispatchOutboxService,
                           RuntimeRunControlClient runtimeRunControlClient,
                           AuditLogService auditLogService) {
        this.agentConfigRepository = agentConfigRepository;
        this.agentRunRepository = agentRunRepository;
        this.runTraceRepository = runTraceRepository;
        this.stateMachine = stateMachine;
        this.dispatchOutboxService = dispatchOutboxService;
        this.runtimeRunControlClient = runtimeRunControlClient;
        this.auditLogService = auditLogService;
    }

    /**
     * 在同一个数据库事务中依次持久化 CREATED 和 QUEUED。方法返回前会为两个生命周期事件写入
     * Trace 和 Audit，但事务内部不会调用任何外部服务。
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

        stateMachine.requireTransition(AgentRunStatus.CREATED, AgentRunStatus.QUEUED);
        if (agentRunRepository.transitionStatus(
                tenantId, runId, AgentRunStatus.CREATED, AgentRunStatus.QUEUED
        ) != 1) {
            throw new IllegalStateException("Run status changed before it could be queued.");
        }
        runTraceRepository.recordState(tenantId, runId, AgentRunStatus.QUEUED);
        dispatchOutboxService.enqueue(tenantId, runId);
        auditLogService.record(tenantId, currentUser.userId(), "run.queue", RESOURCE_TYPE, runId,
                Map.of("agentId", agent.id(), "status", AgentRunStatus.QUEUED.name()), "SUCCESS", "LOW");
        return AgentRunResponse.from(agentRunRepository.findByTenantAndRunId(tenantId, created.runId()).orElseThrow());
    }

    /**
     * 只解析当前租户拥有的 Run 记录。不存在的 ID 和其他租户的 ID 使用相同响应，
     * 防止调用方通过 Run 标识探测其他租户的执行历史。
     * 状态轮询未来会高频发生，因此成功查询不逐次写审计；被拒绝的查询仍会保留审计证据，
     * 用于排查跨租户访问或非法访问。
     */
    @Transactional(readOnly = true)
    public AgentRunResponse get(String runId) {
        CurrentUser currentUser = UserContext.require();
        String tenantId = TenantContext.requireTenantId();
        AgentRun run = agentRunRepository.findByTenantAndRunId(tenantId, runId)
                .orElseGet(() -> {
                    auditLogService.recordFailure(tenantId, currentUser.userId(), "run.read", RESOURCE_TYPE, runId,
                            Map.of("runId", runId), "MEDIUM");
                    throw new ResourceNotFoundException("Run not found.");
                });
        return AgentRunResponse.from(run);
    }

    /**
     * 请求 Runtime 恢复 PAUSED Run，并在确认数据库已进入 RUNNING 后重新激活可靠投递 outbox。
     *
     * <p>RUNNING 被允许作为幂等重试状态：如果 Runtime 已提交恢复、但 API 在重新激活 outbox 前
     * 中断，调用方重试仍可补齐投递。HTTP 请求本身不会执行 Planner、Tool 或 Synthesis。</p>
     */
    public AgentRunResponse resume(String runId) {
        CurrentUser currentUser = UserContext.require();
        String tenantId = TenantContext.requireTenantId();
        AgentRun run = requireRunForControl(tenantId, currentUser, runId, "run.resume.request");
        if (run.status() == AgentRunStatus.PAUSED) {
            stateMachine.requireTransition(AgentRunStatus.PAUSED, AgentRunStatus.RUNNING);
        } else if (run.status() != AgentRunStatus.RUNNING) {
            rejectControlStatus(tenantId, currentUser, run, "run.resume.request");
        }

        try {
            runtimeRunControlClient.resume(tenantId, runId, currentUser.userId());
            dispatchOutboxService.reactivate(tenantId, runId);
        } catch (RuntimeException exception) {
            auditLogService.recordFailure(
                    tenantId,
                    currentUser.userId(),
                    "run.resume.request",
                    RESOURCE_TYPE,
                    runId,
                    Map.of("reason", exception.getClass().getSimpleName()),
                    "MEDIUM"
            );
            throw exception;
        }
        auditLogService.record(
                tenantId,
                currentUser.userId(),
                "run.resume.request",
                RESOURCE_TYPE,
                runId,
                Map.of("status", AgentRunStatus.RUNNING.name()),
                "SUCCESS",
                "MEDIUM"
        );
        return AgentRunResponse.from(
                agentRunRepository.findByTenantAndRunId(tenantId, runId).orElseThrow()
        );
    }

    /**
     * 请求 Runtime 取消 Run。Runtime 在返回前完成 CANCELING → CANCELED 和未完成步骤清理，
     * API 只记录用户控制请求，不在业务服务中直接改写 Runtime 执行事实。
     */
    public AgentRunResponse cancel(String runId) {
        CurrentUser currentUser = UserContext.require();
        String tenantId = TenantContext.requireTenantId();
        AgentRun run = requireRunForControl(tenantId, currentUser, runId, "run.cancel.request");
        if (run.status() == AgentRunStatus.RUNNING
                || run.status() == AgentRunStatus.WAITING_REVIEW
                || run.status() == AgentRunStatus.PAUSED) {
            stateMachine.requireTransition(run.status(), AgentRunStatus.CANCELING);
        } else if (run.status() != AgentRunStatus.CANCELING
                && run.status() != AgentRunStatus.CANCELED) {
            rejectControlStatus(tenantId, currentUser, run, "run.cancel.request");
        }

        try {
            runtimeRunControlClient.cancel(tenantId, runId, currentUser.userId());
        } catch (RuntimeException exception) {
            auditLogService.recordFailure(
                    tenantId,
                    currentUser.userId(),
                    "run.cancel.request",
                    RESOURCE_TYPE,
                    runId,
                    Map.of("reason", exception.getClass().getSimpleName()),
                    "MEDIUM"
            );
            throw exception;
        }
        auditLogService.record(
                tenantId,
                currentUser.userId(),
                "run.cancel.request",
                RESOURCE_TYPE,
                runId,
                Map.of("status", AgentRunStatus.CANCELED.name()),
                "SUCCESS",
                "MEDIUM"
        );
        return AgentRunResponse.from(
                agentRunRepository.findByTenantAndRunId(tenantId, runId).orElseThrow()
        );
    }

    /**
     * 控制接口沿用状态查询的租户隐藏规则，并为拒绝访问保存独立审计。
     */
    private AgentRun requireRunForControl(
            String tenantId,
            CurrentUser currentUser,
            String runId,
            String action) {
        return agentRunRepository.findByTenantAndRunId(tenantId, runId)
                .orElseGet(() -> {
                    auditLogService.recordFailure(
                            tenantId,
                            currentUser.userId(),
                            action,
                            RESOURCE_TYPE,
                            runId,
                            Map.of("runId", runId),
                            "MEDIUM"
                    );
                    throw new ResourceNotFoundException("Run not found.");
                });
    }

    /**
     * 在调用 Runtime 前拒绝不属于状态机的控制请求，并保存当前非敏感状态。
     */
    private void rejectControlStatus(
            String tenantId,
            CurrentUser currentUser,
            AgentRun run,
            String action) {
        auditLogService.recordFailure(
                tenantId,
                currentUser.userId(),
                action,
                RESOURCE_TYPE,
                run.runId(),
                Map.of("currentStatus", run.status().name()),
                "MEDIUM"
        );
        throw new RunStatusInvalidException(
                "Run cannot be controlled from status " + run.status().name() + "."
        );
    }

    /**
     * 要求 Agent 必须处于已发布状态，因为草稿、停用或归档版本不能作为合法执行快照。
     * 不存在或属于其他租户的 ID 统一隐藏为资源不存在，并写入失败审计。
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
     * 持久化前将输入限制为有大小上限的 JSON 对象。任务文本和输入可能包含敏感业务内容，
     * 因此不会复制到审计元数据或创建阶段的 Trace Span 中。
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
