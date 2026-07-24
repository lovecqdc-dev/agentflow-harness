package com.agentflow.api.run.dispatch;

import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.context.annotation.Configuration;
import org.springframework.scheduling.annotation.EnableScheduling;

/**
 * 启用有批次上限的 outbox 轮询器，并绑定由环境变量支持的投递配置。
 */
@Configuration
@EnableScheduling
@EnableConfigurationProperties(RunDispatchProperties.class)
public class RunDispatchConfiguration {
}
