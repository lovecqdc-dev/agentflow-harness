package com.agentflow.api.security;

import org.springframework.boot.context.properties.ConfigurationProperties;

@ConfigurationProperties(prefix = "agentflow.security.jwt")
public record JwtProperties(String secret, long expireMinutes) {
}
