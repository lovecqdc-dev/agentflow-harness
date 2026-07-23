package com.agentflow.api.auth;

import com.agentflow.api.audit.AuditLogService;
import com.agentflow.api.auth.dto.LoginRequest;
import com.agentflow.api.auth.dto.LoginResponse;
import com.agentflow.api.auth.dto.UserResponse;
import com.agentflow.api.auth.model.UserAccount;
import com.agentflow.api.auth.repository.UserAccountRepository;
import com.agentflow.api.common.UnauthorizedException;
import com.agentflow.api.context.CurrentUser;
import com.agentflow.api.context.UserContext;
import com.agentflow.api.security.JwtService;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.stereotype.Service;

import java.util.Map;

@Service
public class AuthService {
    private static final String DEFAULT_TENANT = "default";

    private final UserAccountRepository userAccountRepository;
    private final PasswordEncoder passwordEncoder;
    private final JwtService jwtService;
    private final AuditLogService auditLogService;

    public AuthService(UserAccountRepository userAccountRepository, PasswordEncoder passwordEncoder,
                       JwtService jwtService, AuditLogService auditLogService) {
        this.userAccountRepository = userAccountRepository;
        this.passwordEncoder = passwordEncoder;
        this.jwtService = jwtService;
        this.auditLogService = auditLogService;
    }

    /**
     * Verifies username/password credentials, writes an audit record, and issues a tenant-scoped JWT.
     */
    public LoginResponse login(LoginRequest request) {
        UserAccount user = userAccountRepository.findActiveByUsername(request.username())
                .orElse(null);
        if (user == null || !user.active() || !passwordEncoder.matches(request.password(), user.passwordHash())) {
            auditLogService.record(DEFAULT_TENANT, null, "auth.login", "user_account", null,
                    Map.of("username", request.username()), "FAILED", "LOW");
            throw new UnauthorizedException("Invalid username or password.");
        }

        CurrentUser currentUser = new CurrentUser(user.userId(), user.username(), user.tenantId(), user.roles());
        String token = jwtService.generate(currentUser);
        auditLogService.record(user.tenantId(), user.userId(), "auth.login", "user_account", user.userId(),
                Map.of("username", user.username()), "SUCCESS", "LOW");
        return new LoginResponse(token, UserResponse.from(currentUser));
    }

    /**
     * Reads the authenticated user from the request context and audits the current-user lookup.
     */
    public UserResponse currentUser() {
        CurrentUser currentUser = UserContext.require();
        auditLogService.record(currentUser.tenantId(), currentUser.userId(), "auth.me", "user_account", currentUser.userId(),
                Map.of("username", currentUser.username()), "SUCCESS", "LOW");
        return UserResponse.from(currentUser);
    }
}
