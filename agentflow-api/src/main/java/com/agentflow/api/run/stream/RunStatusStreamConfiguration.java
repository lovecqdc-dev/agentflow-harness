package com.agentflow.api.run.stream;

import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.context.annotation.Configuration;

/**
 * 注册 SSE 配置属性。调度能力由 RunDispatchConfiguration 统一启用，
 * 即使 Redis outbox 发布器关闭，状态流仍可独立读取 PostgreSQL。
 */
@Configuration
@EnableConfigurationProperties(RunStatusStreamProperties.class)
public class RunStatusStreamConfiguration {
}
