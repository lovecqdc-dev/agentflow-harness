package com.agentflow.api.security;

import com.agentflow.api.common.ApiResponse;
import com.agentflow.api.common.UnauthorizedException;
import com.agentflow.api.auth.model.UserAccount;
import com.agentflow.api.auth.repository.UserAccountRepository;
import com.agentflow.api.context.CurrentUser;
import com.agentflow.api.context.UserContext;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.http.MediaType;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

import java.io.IOException;

@Component
public class JwtAuthenticationFilter extends OncePerRequestFilter {
    private final JwtService jwtService;
    private final ObjectMapper objectMapper;
    private final UserAccountRepository userAccountRepository;

    public JwtAuthenticationFilter(JwtService jwtService, ObjectMapper objectMapper, UserAccountRepository userAccountRepository) {
        this.jwtService = jwtService;
        this.objectMapper = objectMapper;
        this.userAccountRepository = userAccountRepository;
    }

    /**
     * Resolves Bearer JWT authentication, re-checks that the user is still active, and clears thread-local context.
     */
    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain filterChain)
            throws ServletException, IOException {
        try {
            String token = bearerToken(request);
            if (token != null) {
                CurrentUser tokenUser = jwtService.parse(token);
                UserAccount user = userAccountRepository.findActiveByUserId(tokenUser.userId())
                        .orElseThrow(() -> new UnauthorizedException("Invalid or expired token."));
                CurrentUser currentUser = new CurrentUser(user.userId(), user.username(), user.tenantId(), user.roles());
                UserContext.set(currentUser);
                SecurityContextHolder.getContext().setAuthentication(new UsernamePasswordAuthenticationToken(
                        currentUser,
                        null,
                        currentUser.roles().stream().map(SimpleGrantedAuthority::new).toList()
                ));
            }
            filterChain.doFilter(request, response);
        } catch (UnauthorizedException ex) {
            response.setStatus(HttpServletResponse.SC_UNAUTHORIZED);
            response.setContentType(MediaType.APPLICATION_JSON_VALUE);
            objectMapper.writeValue(response.getWriter(), ApiResponse.error("UNAUTHORIZED", ex.getMessage()));
        } finally {
            UserContext.clear();
            SecurityContextHolder.clearContext();
        }
    }

    /**
     * Extracts a Bearer token from the Authorization header without accepting other authentication schemes.
     */
    private String bearerToken(HttpServletRequest request) {
        String authorization = request.getHeader("Authorization");
        if (authorization == null || !authorization.startsWith("Bearer ")) {
            return null;
        }
        return authorization.substring(7);
    }
}
