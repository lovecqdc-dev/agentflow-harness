package com.agentflow.api.run.dispatch;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

import java.sql.Timestamp;
import java.time.LocalDateTime;
import java.util.List;
import java.util.Optional;

/**
 * 以 PostgreSQL 作为投递事实源，负责持久化和领取 Run 投递事件。
 */
@Repository
public class RunDispatchOutboxRepository {
    public static final String RUN_QUEUED_EVENT = "RUN_QUEUED";

    private final JdbcTemplate jdbcTemplate;

    public RunDispatchOutboxRepository(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    /**
     * 在 Run 变更为 QUEUED 的同一个事务中插入投递意图。
     */
    public void enqueue(String tenantId, String runId) {
        jdbcTemplate.update(
                """
                INSERT INTO run_dispatch_outbox
                (tenant_id, run_id, event_type, status, attempt_count, next_attempt_at, created_at, updated_at)
                VALUES (?, ?, ?, 'PENDING', 0, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                """,
                tenantId, runId, RUN_QUEUED_EVENT
        );
    }

    /**
     * 恢复 Run 后重新激活原始投递事件。
     *
     * <p>每个 Run 的 RUN_QUEUED 事件具有唯一约束，因此这里复用已有事实行，而不是插入无法区分的
     * 重复事件。Redis 仍可能收到重复消息，Runtime 会按数据库状态和步骤租约幂等收敛。</p>
     */
    public int reactivate(String tenantId, String runId) {
        return jdbcTemplate.update(
                """
                UPDATE run_dispatch_outbox
                SET status = 'PENDING',
                    next_attempt_at = CURRENT_TIMESTAMP,
                    locked_at = NULL,
                    dispatched_at = NULL,
                    last_error = NULL,
                    updated_at = CURRENT_TIMESTAMP
                WHERE tenant_id = ? AND run_id = ? AND event_type = ?
                """,
                tenantId, runId, RUN_QUEUED_EVENT
        );
    }

    /**
     * 锁定一条到期事件，同时跳过已经被其他 API 实例锁定的记录，不进行阻塞等待。
     * 租约已过期的 PROCESSING 记录可以再次被领取，用于恢复进程崩溃前未完成的工作。
     */
    public Optional<RunDispatchEvent> findNextClaimable(LocalDateTime staleBefore) {
        List<RunDispatchEvent> events = jdbcTemplate.query(
                """
                SELECT id, tenant_id, run_id, event_type, attempt_count, created_at
                FROM run_dispatch_outbox
                WHERE (status = 'PENDING' AND next_attempt_at <= CURRENT_TIMESTAMP)
                   OR (status = 'PROCESSING' AND locked_at < ?)
                ORDER BY id
                LIMIT 1
                FOR UPDATE SKIP LOCKED
                """,
                (resultSet, rowNum) -> new RunDispatchEvent(
                        resultSet.getLong("id"),
                        resultSet.getString("tenant_id"),
                        resultSet.getString("run_id"),
                        resultSet.getString("event_type"),
                        resultSet.getInt("attempt_count"),
                        resultSet.getTimestamp("created_at").toLocalDateTime()
                ),
                Timestamp.valueOf(staleBefore)
        );
        return events.stream().findFirst();
    }

    /**
     * 在仍持有所选记录行锁时启动投递租约，并增加尝试次数。
     */
    public int markProcessing(long id) {
        return jdbcTemplate.update(
                """
                UPDATE run_dispatch_outbox
                SET status = 'PROCESSING', attempt_count = attempt_count + 1,
                    locked_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                id
        );
    }

    /**
     * 完成一条已成功发布的事件。状态条件可阻止持有过期租约的工作线程，
     * 错误地完成已经被其他发布器重新领取的事件。
     */
    public int markDispatched(long id) {
        return jdbcTemplate.update(
                """
                UPDATE run_dispatch_outbox
                SET status = 'DISPATCHED', dispatched_at = CURRENT_TIMESTAMP, locked_at = NULL,
                    last_error = NULL, updated_at = CURRENT_TIMESTAMP
                WHERE id = ? AND status = 'PROCESSING'
                """,
                id
        );
    }

    /**
     * 将发布失败的事件恢复为 PENDING，并保存长度受限且不敏感的错误分类。
     */
    public int markRetry(long id, LocalDateTime nextAttemptAt, String safeError) {
        return jdbcTemplate.update(
                """
                UPDATE run_dispatch_outbox
                SET status = 'PENDING', next_attempt_at = ?, locked_at = NULL, last_error = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ? AND status = 'PROCESSING'
                """,
                Timestamp.valueOf(nextAttemptAt), safeError, id
        );
    }
}
