package com.agentflow.api.security;

import com.agentflow.api.common.UnauthorizedException;
import com.agentflow.api.context.CurrentUser;
import io.jsonwebtoken.Claims;
import io.jsonwebtoken.Jwts;
import io.jsonwebtoken.security.Keys;
import org.springframework.stereotype.Service;

import javax.crypto.SecretKey;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.Date;
import java.util.List;

@Service
public class JwtService {
    private final JwtProperties jwtProperties;

    public JwtService(JwtProperties jwtProperties) {
        this.jwtProperties = jwtProperties;
    }

    /**
     * Creates a signed JWT containing only stable user identity, tenant, and role claims.
     */
    public String generate(CurrentUser currentUser) {
        Instant now = Instant.now();
        Instant expiresAt = now.plusSeconds(jwtProperties.expireMinutes() * 60);
        return Jwts.builder()
                .subject(currentUser.userId())
                .claim("username", currentUser.username())
                .claim("tenantId", currentUser.tenantId())
                .claim("roles", currentUser.roles())
                .issuedAt(Date.from(now))
                .expiration(Date.from(expiresAt))
                .signWith(secretKey())
                .compact();
    }

    /**
     * Validates a JWT signature and expiration, then converts its claims into a request user context.
     */
    public CurrentUser parse(String token) {
        try {
            Claims claims = Jwts.parser()
                    .verifyWith(secretKey())
                    .build()
                    .parseSignedClaims(token)
                    .getPayload();
            return new CurrentUser(
                    claims.getSubject(),
                    claims.get("username", String.class),
                    claims.get("tenantId", String.class),
                    roles(claims.get("roles"))
            );
        } catch (Exception ex) {
            throw new UnauthorizedException("Invalid or expired token.");
        }
    }

    /**
     * Builds the HMAC signing key from configuration and rejects weak or missing secrets early.
     */
    private SecretKey secretKey() {
        String secret = jwtProperties.secret();
        if (secret == null || secret.getBytes(StandardCharsets.UTF_8).length < 32) {
            throw new IllegalStateException("JWT_SECRET must contain at least 32 bytes.");
        }
        return Keys.hmacShaKeyFor(secret.getBytes(StandardCharsets.UTF_8));
    }

    /**
     * Normalizes the roles claim to strings so downstream authorization checks use a stable type.
     */
    private List<String> roles(Object rolesClaim) {
        if (rolesClaim instanceof List<?> roles) {
            return roles.stream().map(String::valueOf).toList();
        }
        return List.of();
    }
}
