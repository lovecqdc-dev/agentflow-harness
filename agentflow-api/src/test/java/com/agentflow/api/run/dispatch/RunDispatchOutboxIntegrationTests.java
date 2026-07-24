package com.agentflow.api.run.dispatch;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * 使用与 API 集成测试相同的 H2 PostgreSQL 兼容模式验证投递租约生命周期。
 */
@SpringBootTest
@ActiveProfiles("test")
@Transactional
class RunDispatchOutboxIntegrationTests {
    @Autowired
    private RunDispatchOutboxRepository repository;

    @Autowired
    private JdbcTemplate jdbcTemplate;

    /**
     * 清理共享内存数据库中由 Run API 测试创建的 PENDING 事件，隔离每个租约测试。
     */
    @BeforeEach
    void clearOutbox() {
        jdbcTemplate.update("DELETE FROM run_dispatch_outbox");
    }

    /**
     * 验证失败事件会恢复为 PENDING，并可被再次领取，最终进入 DISPATCHED。
     */
    @Test
    void claimsRetriesAndCompletesOutboxEvent() {
        repository.enqueue("tenant-dispatch", "run_dispatch_test");

        RunDispatchEvent firstClaim = repository.findNextClaimable(LocalDateTime.now().minusMinutes(1))
                .orElseThrow();
        assertThat(repository.markProcessing(firstClaim.id())).isEqualTo(1);
        assertThat(repository.markRetry(
                firstClaim.id(), LocalDateTime.now().minusSeconds(1), "RedisConnectionFailure"
        )).isEqualTo(1);

        RunDispatchEvent secondClaim = repository.findNextClaimable(LocalDateTime.now().minusMinutes(1))
                .orElseThrow();
        assertThat(repository.markProcessing(secondClaim.id())).isEqualTo(1);
        assertThat(repository.markDispatched(secondClaim.id())).isEqualTo(1);

        assertThat(jdbcTemplate.queryForObject(
                "SELECT status FROM run_dispatch_outbox WHERE id = ?",
                String.class, secondClaim.id()
        )).isEqualTo("DISPATCHED");
        assertThat(jdbcTemplate.queryForObject(
                "SELECT attempt_count FROM run_dispatch_outbox WHERE id = ?",
                Integer.class, secondClaim.id()
        )).isEqualTo(2);
    }
}
