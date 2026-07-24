package com.agentflow.api.run.dispatch;

import java.time.LocalDateTime;

/**
 * 表示一条已被领取、等待发布到 Redis 的持久化 outbox 记录。
 *
 * <p>事件只包含标识字段。用户任务、Prompt 和任意输入 JSON 都保留在 PostgreSQL 中，
 * 不会复制到 Redis 投递元数据。</p>
 */
public record RunDispatchEvent(
        long id,
        String tenantId,
        String runId,
        String eventType,
        int attemptCount,
        LocalDateTime createdAt
) {
    /**
     * 返回领取事务增加持久化尝试次数后的内存对象。
     */
    public RunDispatchEvent claimed() {
        return new RunDispatchEvent(id, tenantId, runId, eventType, attemptCount + 1, createdAt);
    }
}
