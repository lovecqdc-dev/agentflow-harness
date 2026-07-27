package com.agentflow.api.run.dispatch;

import com.agentflow.api.audit.AuditLogService;
import com.agentflow.api.run.repository.RunTraceRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;
import java.util.Map;
import java.util.Optional;

/**
 * 管理 outbox 插入、领取、完成和重试调度所需的短数据库事务。
 */
@Service
public class RunDispatchOutboxService {
    private static final String RESOURCE_TYPE = "agent_run";

    private final RunDispatchOutboxRepository repository;
    private final RunTraceRepository runTraceRepository;
    private final AuditLogService auditLogService;
    private final RunDispatchProperties properties;

    public RunDispatchOutboxService(RunDispatchOutboxRepository repository, RunTraceRepository runTraceRepository,
                                    AuditLogService auditLogService, RunDispatchProperties properties) {
        this.repository = repository;
        this.runTraceRepository = runTraceRepository;
        this.auditLogService = auditLogService;
        this.properties = properties;
    }

    /**
     * 保存持久化投递意图，由调用方的 Run 事务统一决定提交或回滚。
     */
    public void enqueue(String tenantId, String runId) {
        repository.enqueue(tenantId, runId);
    }

    /**
     * 在 Runtime 已提交 PAUSED → RUNNING 后重新发布该 Run。
     *
     * <p>该操作只恢复 PostgreSQL outbox，不直接访问 Redis；发布失败仍沿用原有重试租约。</p>
     */
    @Transactional
    public void reactivate(String tenantId, String runId) {
        if (repository.reactivate(tenantId, runId) != 1) {
            throw new IllegalStateException("Run dispatch outbox event is missing.");
        }
    }

    /**
     * 在独立事务中领取一条事件，确保访问 Redis 时不继续持有数据库锁。
     */
    @Transactional
    public Optional<RunDispatchEvent> claimNext() {
        LocalDateTime staleBefore = LocalDateTime.now().minusSeconds(properties.getClaimTimeoutSeconds());
        return repository.findNextClaimable(staleBefore)
                .map(event -> {
                    if (repository.markProcessing(event.id()) != 1) {
                        throw new IllegalStateException("Run dispatch event could not be claimed.");
                    }
                    return event.claimed();
                });
    }

    /**
     * 将发布标记为完成，并写入最小 Trace 和审计事件，不复制业务输入。
     */
    @Transactional
    public void complete(RunDispatchEvent event) {
        if (repository.markDispatched(event.id()) != 1) {
            throw new IllegalStateException("Run dispatch event is no longer owned by this publisher.");
        }
        runTraceRepository.recordDispatch(event.tenantId(), event.runId());
        auditLogService.record(event.tenantId(), "system", "run.dispatch", RESOURCE_TYPE, event.runId(),
                Map.of("queue", "REDIS_STREAM", "attempt", event.attemptCount()), "SUCCESS", "LOW");
    }

    /**
     * 按安全延迟时间安排下一次尝试。异常消息可能包含 Redis 连接等基础设施信息，
     * 因此这里只保存异常类型，不保存异常原文。
     */
    @Transactional
    public void retry(RunDispatchEvent event, String failureType) {
        String safeError = failureType == null || failureType.isBlank() ? "RedisPublishFailure" : failureType;
        LocalDateTime nextAttemptAt = LocalDateTime.now().plusSeconds(properties.getRetryDelaySeconds());
        if (repository.markRetry(event.id(), nextAttemptAt, safeError) != 1) {
            throw new IllegalStateException("Run dispatch event is no longer owned by this publisher.");
        }
    }
}
