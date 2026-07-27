package com.agentflow.api.security;

import com.agentflow.api.common.ApiResponse;
import com.agentflow.api.common.UnauthorizedException;
import com.agentflow.api.auth.model.UserAccount;
import com.agentflow.api.auth.repository.UserAccountRepository;
import com.agentflow.api.context.CurrentUser;
import com.agentflow.api.context.UserContext;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.servlet.FilterChain;
import jakarta.servlet.DispatcherType;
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
    private static final String CURRENT_USER_REQUEST_ATTRIBUTE =
            JwtAuthenticationFilter.class.getName() + ".currentUser";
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
            CurrentUser currentUser = resolveCurrentUser(request);
            if (currentUser != null) {
                establishSecurityContext(currentUser);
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
     * SSE 完成、超时或出错时 Servlet 会对同一个请求执行 ASYNC 分发。
     *
     * <p>初始分发已经校验 JWT 和 ACTIVE 用户，异步分发只恢复保存在请求对象上的不可变用户快照，
     * 不重新读取可能已经过期的 Token。否则一个正常存活到超时边界的流可能在响应提交后被认证失败
     * 覆盖。普通初始请求仍然每次重新校验 Token 和数据库账户状态。</p>
     */
    private CurrentUser resolveCurrentUser(HttpServletRequest request) {
        if (request.getDispatcherType() == DispatcherType.ASYNC) {
            Object attribute = request.getAttribute(CURRENT_USER_REQUEST_ATTRIBUTE);
            return attribute instanceof CurrentUser currentUser ? currentUser : null;
        }

        String token = bearerToken(request);
        if (token == null) {
            return null;
        }
        CurrentUser tokenUser = jwtService.parse(token);
        UserAccount user = userAccountRepository.findActiveByUserId(tokenUser.userId())
                .orElseThrow(() -> new UnauthorizedException("Invalid or expired token."));
        CurrentUser currentUser = new CurrentUser(user.userId(), user.username(), user.tenantId(), user.roles());
        request.setAttribute(CURRENT_USER_REQUEST_ATTRIBUTE, currentUser);
        return currentUser;
    }

    /** 同时建立 Spring Security 和平台 UserContext，保证同步与异步分发使用一致身份。 */
    private void establishSecurityContext(CurrentUser currentUser) {
        UserContext.set(currentUser);
        SecurityContextHolder.getContext().setAuthentication(new UsernamePasswordAuthenticationToken(
                currentUser,
                null,
                currentUser.roles().stream().map(SimpleGrantedAuthority::new).toList()
        ));
    }

    /**
     * 默认 OncePerRequestFilter 会跳过 ASYNC 分发；状态流需要恢复初始请求身份供安全链完成响应。
     */
    @Override
    protected boolean shouldNotFilterAsyncDispatch() {
        return false;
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
