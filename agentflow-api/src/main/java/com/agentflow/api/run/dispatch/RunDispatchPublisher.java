package com.agentflow.api.run.dispatch;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.data.redis.connection.stream.StreamRecords;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.nio.charset.StandardCharsets;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Optional;

/**
 * 按有上限的批次，将持久化 outbox 事件发布到租户隔离的 Redis Stream。
 *
 * <p>Redis 只是投递通道，不是 Run 的事实源。Redis 接收消息后、PostgreSQL 记录完成前如果进程崩溃，
 * 可能产生重复消息；因此未来的 Runtime 消费者必须将 {@code runId} 作为幂等键。</p>
 */
@Component
@ConditionalOnProperty(prefix = "agentflow.dispatch", name = "enabled", havingValue = "true", matchIfMissing = true)
public class RunDispatchPublisher {
    private static final Logger LOGGER = LoggerFactory.getLogger(RunDispatchPublisher.class);

    private final RunDispatchOutboxService outboxService;
    private final StringRedisTemplate redisTemplate;
    private final RunDispatchProperties properties;

    public RunDispatchPublisher(RunDispatchOutboxService outboxService, StringRedisTemplate redisTemplate,
                                RunDispatchProperties properties) {
        this.outboxService = outboxService;
        this.redisTemplate = redisTemplate;
        this.properties = properties;
    }

    /**
     * 每次调度最多领取并发布一个配置批次，确保 API 后台任务的工作量始终有上限。
     */
    @Scheduled(fixedDelayString = "${agentflow.dispatch.fixed-delay-ms:1000}")
    public void publishPending() {
        for (int index = 0; index < properties.getBatchSize(); index++) {
            Optional<RunDispatchEvent> claimed = outboxService.claimNext();
            if (claimed.isEmpty()) {
                return;
            }
            publish(claimed.get());
        }
    }

    /**
     * 只发送标识字段。租户段使用 Base64 URL 编码，防止不可信 tenantId
     * 向 Redis key 命名空间注入分隔符。
     */
    private void publish(RunDispatchEvent event) {
        try {
            Map<String, String> fields = new LinkedHashMap<>();
            fields.put("eventType", event.eventType());
            fields.put("tenantId", event.tenantId());
            fields.put("runId", event.runId());
            fields.put("attempt", Integer.toString(event.attemptCount()));
            redisTemplate.opsForStream().add(
                    StreamRecords.string(fields).withStreamKey(streamKey(event.tenantId()))
            );
            outboxService.complete(event);
        } catch (RuntimeException exception) {
            String failureType = exception.getClass().getSimpleName();
            LOGGER.warn("Run dispatch publication failed for runId={}, failureType={}", event.runId(), failureType);
            outboxService.retry(event, failureType);
        }
    }

    /**
     * 生成稳定的租户级 Stream key，不让原始租户文本直接参与 Redis key 结构。
     */
    String streamKey(String tenantId) {
        String encodedTenant = Base64.getUrlEncoder().withoutPadding()
                .encodeToString(tenantId.getBytes(StandardCharsets.UTF_8));
        return properties.getStreamPrefix() + ":" + encodedTenant + ":run-dispatch";
    }
}
