package com.agentflow.api.run.stream;

import com.agentflow.api.audit.AuditLogService;
import com.agentflow.api.common.ApiResponse;
import com.agentflow.api.common.ResourceNotFoundException;
import com.agentflow.api.common.RunStatusStreamCapacityException;
import com.agentflow.api.common.RunStatusStreamUnavailableException;
import com.agentflow.api.context.CurrentUser;
import com.agentflow.api.context.TenantContext;
import com.agentflow.api.context.UserContext;
import com.agentflow.api.run.AgentRunStateMachine;
import com.agentflow.api.run.dto.RunStatusEventResponse;
import com.agentflow.api.run.model.RunStatusSnapshot;
import com.agentflow.api.run.repository.AgentRunRepository;
import jakarta.annotation.PreDestroy;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.MediaType;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ConcurrentMap;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * 管理租户隔离的 Run 状态 SSE 会话。
 *
 * <p>每个连接不会创建独立工作线程。一个有固定频率的调度任务先按 tenantId 和 runId
 * 对连接分组，再为每个唯一 Run 查询一次 PostgreSQL 并广播变更。这样连接数量增加时，
 * 数据库查询量主要跟正在观察的 Run 数量增长，而不是跟浏览器标签页数量线性增长。</p>
 *
 * <p>请求线程中的用户上下文会在 JWT 过滤器结束时清理，因此订阅建立时必须复制最小身份字段。
 * 后台调度线程绝不读取 ThreadLocal，也不会把 Token、角色或租户标识写入事件。</p>
 */
@Service
public class RunStatusStreamService {
    private static final Logger LOGGER = LoggerFactory.getLogger(RunStatusStreamService.class);
    private static final String RESOURCE_TYPE = "agent_run";

    private final AgentRunRepository agentRunRepository;
    private final AgentRunStateMachine stateMachine;
    private final AuditLogService auditLogService;
    private final RunStatusStreamProperties properties;
    private final ConcurrentMap<String, ClientSession> sessions = new ConcurrentHashMap<>();
    private final Map<UserKey, Integer> connectionsByUser = new HashMap<>();
    private final Object capacityLock = new Object();

    public RunStatusStreamService(
            AgentRunRepository agentRunRepository,
            AgentRunStateMachine stateMachine,
            AuditLogService auditLogService,
            RunStatusStreamProperties properties) {
        this.agentRunRepository = agentRunRepository;
        this.stateMachine = stateMachine;
        this.auditLogService = auditLogService;
        this.properties = properties;
    }

    /**
     * 在返回长连接前完成开关检查、JWT 用户读取、租户范围资源检查和容量预留。
     *
     * <p>Last-Event-ID 只用于抑制重连后的重复活动状态。由于本通道传播的是数据库最新快照，
     * 服务端不维护历史事件缓存；即使客户端错过中间状态，重连后也会得到当前持久化事实。
     * 终态始终重发并立即关闭连接，确保客户端能够可靠停止轮询和重连。</p>
     */
    public SseEmitter subscribe(String runId, String lastEventId) {
        if (!properties.isEnabled()) {
            throw new RunStatusStreamUnavailableException("Run status streaming is disabled.");
        }

        CurrentUser currentUser = UserContext.require();
        String tenantId = TenantContext.requireTenantId();
        RunStatusSnapshot initial = requireVisibleRun(tenantId, currentUser.userId(), runId);
        SseEmitter emitter = new SseEmitter(properties.getConnectionTimeoutMs());
        ClientSession session = new ClientSession(
                UUID.randomUUID().toString(),
                new RunKey(tenantId, runId),
                new UserKey(tenantId, currentUser.userId()),
                emitter
        );
        registerCallbacks(session);

        boolean terminal = stateMachine.isTerminal(initial.status());
        if (!terminal) {
            reserve(session);
        }

        try {
            String currentEventId = eventId(initial);
            if (terminal || !currentEventId.equals(lastEventId)) {
                sendStatus(session, initial, currentEventId, terminal);
            } else {
                sendComment(session, "connected");
                // 客户端已经确认过该版本，服务端仍需记住其指纹，避免下一轮刷新重复发送。
                session.markWritten(currentEventId);
            }
            session.ready().set(true);
            if (terminal) {
                complete(session);
            }
            return emitter;
        } catch (IOException | RuntimeException exception) {
            remove(session);
            emitter.completeWithError(exception);
            throw new RunStatusStreamUnavailableException("Run status stream could not be opened.");
        }
    }

    /**
     * 以固定频率刷新全部活动连接。查询按 Run 分组，单个 Run 查询失败不会中断其他租户或 Run；
     * 失败连接保留到下一轮重试，同时现有心跳不会伪装成数据库状态已经成功刷新。
     */
    @Scheduled(fixedDelayString = "${agentflow.sse.poll-interval-ms:1000}")
    public void refreshStreams() {
        if (!properties.isEnabled() || sessions.isEmpty()) {
            return;
        }

        Map<RunKey, List<ClientSession>> grouped = groupCurrentSessions();
        for (Map.Entry<RunKey, List<ClientSession>> entry : grouped.entrySet()) {
            Optional<RunStatusSnapshot> snapshot;
            try {
                RunKey key = entry.getKey();
                snapshot = agentRunRepository.findStatusByTenantAndRunId(key.tenantId(), key.runId());
            } catch (RuntimeException exception) {
                LOGGER.warn(
                        "Run 状态流刷新失败，connectionCount={}，exceptionType={}",
                        entry.getValue().size(),
                        exception.getClass().getSimpleName()
                );
                continue;
            }

            if (snapshot.isEmpty()) {
                entry.getValue().forEach(this::sendUnavailableAndComplete);
                continue;
            }
            broadcast(entry.getValue(), snapshot.get());
        }
    }

    /**
     * 应用关闭时主动完成仍存活的响应，避免 Servlet 容器等待到每条连接各自超时。
     */
    @PreDestroy
    public void closeAll() {
        new ArrayList<>(sessions.values()).forEach(this::complete);
    }

    /**
     * 读取最小状态快照并沿用普通 Run 查询的“跨租户等同不存在”规则。
     * 被拒绝的订阅会写审计，但成功状态刷新不会产生高频审计噪声。
     */
    private RunStatusSnapshot requireVisibleRun(String tenantId, String userId, String runId) {
        return agentRunRepository.findStatusByTenantAndRunId(tenantId, runId)
                .orElseGet(() -> {
                    auditLogService.recordFailure(
                            tenantId,
                            userId,
                            "run.events.subscribe",
                            RESOURCE_TYPE,
                            runId,
                            Map.of("runId", runId),
                            "MEDIUM"
                    );
                    throw new ResourceNotFoundException("Run not found.");
                });
    }

    /**
     * 在同一个临界区检查实例总容量和租户用户容量，并登记连接。
     * 用户维度同时包含 tenantId，避免不同租户碰巧复用 userId 时互相占用配额。
     */
    private void reserve(ClientSession session) {
        synchronized (capacityLock) {
            int userConnections = connectionsByUser.getOrDefault(session.userKey(), 0);
            if (sessions.size() >= properties.getMaxConnections()
                    || userConnections >= properties.getMaxConnectionsPerUser()) {
                throw new RunStatusStreamCapacityException(
                        "Run status stream capacity is temporarily exhausted."
                );
            }
            sessions.put(session.sessionId(), session);
            connectionsByUser.put(session.userKey(), userConnections + 1);
        }
    }

    /** 注册三类 Servlet 异步结束回调，所有路径最终都进入同一个幂等清理方法。 */
    private void registerCallbacks(ClientSession session) {
        session.emitter().onCompletion(() -> remove(session));
        session.emitter().onTimeout(() -> {
            remove(session);
            session.emitter().complete();
        });
        session.emitter().onError(exception -> remove(session));
    }

    /** 对当前并发 Map 建立稳定分组快照，避免遍历期间连接加入或退出影响本轮广播。 */
    private Map<RunKey, List<ClientSession>> groupCurrentSessions() {
        Map<RunKey, List<ClientSession>> grouped = new HashMap<>();
        for (ClientSession session : sessions.values()) {
            if (session.ready().get() && !session.closed().get()) {
                grouped.computeIfAbsent(session.runKey(), ignored -> new ArrayList<>()).add(session);
            }
        }
        return grouped;
    }

    /**
     * 只在状态指纹变化时发送业务事件；无变化时按配置发送注释心跳。
     * 终态事件发送成功后立即完成连接，不让浏览器继续占用服务器容量。
     */
    private void broadcast(List<ClientSession> recipients, RunStatusSnapshot snapshot) {
        boolean terminal = stateMachine.isTerminal(snapshot.status());
        String currentEventId = eventId(snapshot);
        for (ClientSession session : recipients) {
            try {
                if (!currentEventId.equals(session.lastEventId())) {
                    sendStatus(session, snapshot, currentEventId, terminal);
                } else if (heartbeatDue(session)) {
                    sendComment(session, "heartbeat");
                }
                if (terminal) {
                    complete(session);
                }
            } catch (IOException | RuntimeException exception) {
                remove(session);
                session.emitter().completeWithError(exception);
            }
        }
    }

    /**
     * 业务事件使用统一 ApiResponse 作为 data，并通过 SSE event/id 字段区分状态和终态。
     * reconnectTime 只是客户端建议值，前端仍会实施自己的有上限退避和轮询降级。
     */
    private void sendStatus(
            ClientSession session,
            RunStatusSnapshot snapshot,
            String currentEventId,
            boolean terminal) throws IOException {
        RunStatusEventResponse data = RunStatusEventResponse.from(snapshot, terminal);
        session.emitter().send(SseEmitter.event()
                .id(currentEventId)
                .name(terminal ? "run-terminal" : "run-status")
                .reconnectTime(properties.getClientReconnectMs())
                .data(ApiResponse.success(data), MediaType.APPLICATION_JSON));
        session.markWritten(currentEventId);
    }

    /** 注释心跳不会触发前端业务处理，也不会创建虚假的状态版本。 */
    private void sendComment(ClientSession session, String comment) throws IOException {
        session.emitter().send(SseEmitter.event().comment(comment));
        session.markWritten(session.lastEventId());
    }

    /**
     * 已建立连接对应的资源异常消失时发送固定错误事件后关闭。
     * 事件不包含数据库异常、租户信息或资源历史数据。
     */
    private void sendUnavailableAndComplete(ClientSession session) {
        try {
            session.emitter().send(SseEmitter.event()
                    .name("run-unavailable")
                    .data(ApiResponse.error("NOT_FOUND", "Run not found."), MediaType.APPLICATION_JSON));
        } catch (IOException | RuntimeException ignored) {
            // 客户端断开时无需再次记录错误；下面的统一清理仍会释放容量。
        } finally {
            complete(session);
        }
    }

    /** 使用单调时钟判断心跳间隔，避免系统时间校准造成心跳突发或长时间停发。 */
    private boolean heartbeatDue(ClientSession session) {
        long elapsedNanos = System.nanoTime() - session.lastWriteNanos();
        return elapsedNanos >= properties.getHeartbeatIntervalMs() * 1_000_000L;
    }

    /** 完成响应并执行幂等移除；回调再次进入 remove 不会重复扣减用户计数。 */
    private void complete(ClientSession session) {
        remove(session);
        session.emitter().complete();
    }

    /**
     * 只有首次成功将 closed 从 false 改为 true 的线程负责修改容量计数。
     * 终态发送、超时、网络错误和容器关闭可能并发到达，因此这里必须幂等。
     */
    private void remove(ClientSession session) {
        if (!session.closed().compareAndSet(false, true)) {
            return;
        }
        synchronized (capacityLock) {
            if (sessions.remove(session.sessionId(), session)) {
                connectionsByUser.computeIfPresent(
                        session.userKey(),
                        (ignored, count) -> count <= 1 ? null : count - 1
                );
            }
        }
    }

    /**
     * 根据完整状态快照生成确定性事件 ID。SHA-256 只用于低碰撞指纹，不承担认证职责；
     * 截取后的 Base64 URL 文本可以安全写入 SSE id 行。
     */
    private String eventId(RunStatusSnapshot snapshot) {
        String source = snapshot.runId()
                + "|" + snapshot.status().name()
                + "|" + snapshot.currentStepNo()
                + "|" + snapshot.updatedAt();
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256")
                    .digest(source.getBytes(StandardCharsets.UTF_8));
            byte[] prefix = new byte[12];
            System.arraycopy(digest, 0, prefix, 0, prefix.length);
            return Base64.getUrlEncoder().withoutPadding().encodeToString(prefix);
        } catch (NoSuchAlgorithmException exception) {
            throw new IllegalStateException("SHA-256 is unavailable.", exception);
        }
    }

    /** 一个 RunKey 对应一次数据库查询及其所有订阅者。 */
    private record RunKey(String tenantId, String runId) {
    }

    /** 用户容量键包含租户，保证相同 userId 不会形成跨租户耦合。 */
    private record UserKey(String tenantId, String userId) {
    }

    /**
     * 保存长连接运行期所需的最小可变状态。
     * ready 防止调度线程与首次事件并发发送，lastEventId 和 lastWriteNanos 只由发送路径更新，
     * closed 用于跨线程幂等清理。
     */
    private static final class ClientSession {
        private final String sessionId;
        private final RunKey runKey;
        private final UserKey userKey;
        private final SseEmitter emitter;
        private final AtomicBoolean ready = new AtomicBoolean(false);
        private final AtomicBoolean closed = new AtomicBoolean(false);
        private volatile String lastEventId;
        private volatile long lastWriteNanos = System.nanoTime();

        private ClientSession(String sessionId, RunKey runKey, UserKey userKey, SseEmitter emitter) {
            this.sessionId = sessionId;
            this.runKey = runKey;
            this.userKey = userKey;
            this.emitter = emitter;
        }

        private String sessionId() {
            return sessionId;
        }

        private RunKey runKey() {
            return runKey;
        }

        private UserKey userKey() {
            return userKey;
        }

        private SseEmitter emitter() {
            return emitter;
        }

        private AtomicBoolean ready() {
            return ready;
        }

        private AtomicBoolean closed() {
            return closed;
        }

        private String lastEventId() {
            return lastEventId;
        }

        private long lastWriteNanos() {
            return lastWriteNanos;
        }

        private void markWritten(String eventId) {
            lastEventId = eventId;
            lastWriteNanos = System.nanoTime();
        }
    }
}
