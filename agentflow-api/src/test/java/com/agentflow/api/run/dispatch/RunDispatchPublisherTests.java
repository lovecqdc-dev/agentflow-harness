package com.agentflow.api.run.dispatch;

import org.junit.jupiter.api.Test;
import org.springframework.data.redis.connection.stream.RecordId;
import org.springframework.data.redis.connection.stream.StringRecord;
import org.springframework.data.redis.core.StreamOperations;
import org.springframework.data.redis.core.StringRedisTemplate;

import java.time.LocalDateTime;
import java.util.Optional;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * 验证租户可控文本不能改变 Redis key 的命名空间结构。
 */
class RunDispatchPublisherTests {
    /**
     * Base64 URL 编码使 tenantId 中的分隔符无法进入 Redis key 的结构分段。
     */
    @Test
    void buildsStableTenantIsolatedStreamKey() {
        RunDispatchProperties properties = new RunDispatchProperties();
        RunDispatchPublisher publisher = new RunDispatchPublisher(null, null, properties);

        String streamKey = publisher.streamKey("tenant:../../other");

        assertThat(streamKey).startsWith("agentflow:tenant:");
        assertThat(streamKey).endsWith(":run-dispatch");
        assertThat(streamKey).doesNotContain("../");
        assertThat(streamKey.split(":")).hasSize(4);
    }

    /**
     * 验证 Redis 确认接收消息后，持久化 outbox 会被标记为完成。
     */
    @Test
    @SuppressWarnings("unchecked")
    void completesOutboxAfterRedisAcceptsEvent() {
        RunDispatchOutboxService outboxService = mock(RunDispatchOutboxService.class);
        StringRedisTemplate redisTemplate = mock(StringRedisTemplate.class);
        StreamOperations<String, Object, Object> streamOperations = mock(StreamOperations.class);
        RunDispatchEvent event = event();
        when(outboxService.claimNext()).thenReturn(Optional.of(event), Optional.empty());
        when(redisTemplate.opsForStream()).thenReturn(streamOperations);
        when(streamOperations.add(any(StringRecord.class))).thenReturn(RecordId.of("1-0"));

        new RunDispatchPublisher(outboxService, redisTemplate, new RunDispatchProperties()).publishPending();

        verify(outboxService).complete(event);
        verify(outboxService, never()).retry(any(), any());
    }

    /**
     * 验证 Redis 异常不会丢弃已领取事件，并且只记录安全的异常类型。
     */
    @Test
    @SuppressWarnings("unchecked")
    void schedulesRetryWhenRedisPublicationFails() {
        RunDispatchOutboxService outboxService = mock(RunDispatchOutboxService.class);
        StringRedisTemplate redisTemplate = mock(StringRedisTemplate.class);
        StreamOperations<String, Object, Object> streamOperations = mock(StreamOperations.class);
        RunDispatchEvent event = event();
        when(outboxService.claimNext()).thenReturn(Optional.of(event), Optional.empty());
        when(redisTemplate.opsForStream()).thenReturn(streamOperations);
        when(streamOperations.add(any(StringRecord.class))).thenThrow(new IllegalStateException("redis unavailable"));

        new RunDispatchPublisher(outboxService, redisTemplate, new RunDispatchProperties()).publishPending();

        verify(outboxService).retry(event, "IllegalStateException");
        verify(outboxService, never()).complete(any());
    }

    /**
     * 为发布成功和失败分支测试提供一条只包含标识字段的消息。
     */
    private RunDispatchEvent event() {
        return new RunDispatchEvent(
                1L, "default", "run_dispatch_unit", RunDispatchOutboxRepository.RUN_QUEUED_EVENT,
                1, LocalDateTime.of(2026, 7, 24, 14, 0)
        );
    }
}
