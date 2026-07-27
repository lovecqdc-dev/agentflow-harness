package com.agentflow.api.review;

import com.agentflow.api.audit.AuditLogService;
import com.agentflow.api.common.ForbiddenException;
import com.agentflow.api.common.ResourceNotFoundException;
import com.agentflow.api.common.ReviewStatusInvalidException;
import com.agentflow.api.context.CurrentUser;
import com.agentflow.api.context.TenantContext;
import com.agentflow.api.context.UserContext;
import com.agentflow.api.review.dto.HumanReviewResponse;
import com.agentflow.api.review.dto.ReviewDecisionRequest;
import com.agentflow.api.review.repository.HumanReviewRepository;
import com.agentflow.api.run.control.RuntimeRunControlClient;
import com.agentflow.api.run.dispatch.RunDispatchOutboxService;
import com.agentflow.api.run.dto.RunDetailPageResponse;
import org.springframework.stereotype.Service;

import java.util.Map;
import java.util.Set;

/**
 * 协调租户范围审批查询、角色校验、Runtime 决策事务和可靠异步恢复。
 *
 * <p>API 只负责用户边界和公开契约。Run、Step、Tool Call、AgentState 与 Trace 的权威状态
 * 由 Runtime 在一个 PostgreSQL 事务中修改。</p>
 */
@Service
public class HumanReviewService {
    private static final String RESOURCE_TYPE = "human_review";
    private static final Set<String> REVIEWER_ROLES =
            Set.of("SYSTEM_ADMIN", "TENANT_ADMIN", "REVIEWER");

    private final HumanReviewRepository humanReviewRepository;
    private final RuntimeRunControlClient runtimeRunControlClient;
    private final RunDispatchOutboxService dispatchOutboxService;
    private final AuditLogService auditLogService;

    /** 注入审批只读仓库、Runtime 控制客户端、可靠投递服务和审计服务。 */
    public HumanReviewService(
            HumanReviewRepository humanReviewRepository,
            RuntimeRunControlClient runtimeRunControlClient,
            RunDispatchOutboxService dispatchOutboxService,
            AuditLogService auditLogService) {
        this.humanReviewRepository = humanReviewRepository;
        this.runtimeRunControlClient = runtimeRunControlClient;
        this.dispatchOutboxService = dispatchOutboxService;
        this.auditLogService = auditLogService;
    }

    /** 查询当前租户待审核列表；只有受控审批角色可以读取。 */
    public RunDetailPageResponse<HumanReviewResponse> pending(int page, int size) {
        requireReviewer("review.pending.read", null);
        String tenantId = TenantContext.requireTenantId();
        int offset = Math.multiplyExact(page, size);
        return new RunDetailPageResponse<>(
                humanReviewRepository.findPending(tenantId, size, offset),
                page,
                size,
                humanReviewRepository.countPending(tenantId)
        );
    }

    /** 查询当前租户单条审核记录；跨租户和不存在使用同一个 404。 */
    public HumanReviewResponse get(long reviewId) {
        CurrentUser currentUser = requireReviewer("review.read", reviewId);
        String tenantId = TenantContext.requireTenantId();
        return requireReview(tenantId, currentUser, reviewId, "review.read");
    }

    /** 批准待审核调用，并在 Runtime 提交后重新激活原 Run 的 outbox。 */
    public HumanReviewResponse approve(long reviewId, ReviewDecisionRequest request) {
        return decide(reviewId, request, true);
    }

    /** 驳回待审核调用；驳回后不重新投递，也不会执行 Tool。 */
    public HumanReviewResponse reject(long reviewId, ReviewDecisionRequest request) {
        return decide(reviewId, request, false);
    }

    /**
     * 处理审批短事务。
     *
     * <p>APPROVED 允许同结论幂等重试，以便 Runtime 已提交、但 API 尚未重新激活 outbox 时补偿。
     * 相反结论和其他终结状态必须返回冲突，不能覆盖第一位审批人的事实。</p>
     */
    private HumanReviewResponse decide(
            long reviewId,
            ReviewDecisionRequest request,
            boolean approved) {
        String targetStatus = approved ? "APPROVED" : "REJECTED";
        String action = approved ? "review.approve.request" : "review.reject.request";
        CurrentUser currentUser = requireReviewer(action, reviewId);
        String tenantId = TenantContext.requireTenantId();
        HumanReviewResponse review = requireReview(
                tenantId,
                currentUser,
                reviewId,
                action
        );
        if (!"PENDING".equals(review.reviewStatus())
                && !targetStatus.equals(review.reviewStatus())) {
            auditLogService.recordFailure(
                    tenantId,
                    currentUser.userId(),
                    action,
                    RESOURCE_TYPE,
                    String.valueOf(reviewId),
                    Map.of("currentStatus", review.reviewStatus()),
                    "HIGH"
            );
            throw new ReviewStatusInvalidException(
                    "Human Review cannot be decided from status "
                            + review.reviewStatus() + "."
            );
        }

        String comment = normalizeComment(request.comment());
        try {
            if (approved) {
                runtimeRunControlClient.approveReview(
                        tenantId,
                        review.runId(),
                        reviewId,
                        currentUser.userId(),
                        comment
                );
                dispatchOutboxService.reactivate(tenantId, review.runId());
            } else {
                runtimeRunControlClient.rejectReview(
                        tenantId,
                        review.runId(),
                        reviewId,
                        currentUser.userId(),
                        comment
                );
            }
        } catch (RuntimeException exception) {
            auditLogService.recordFailure(
                    tenantId,
                    currentUser.userId(),
                    action,
                    RESOURCE_TYPE,
                    String.valueOf(reviewId),
                    Map.of("reason", exception.getClass().getSimpleName()),
                    "HIGH"
            );
            throw exception;
        }
        auditLogService.record(
                tenantId,
                currentUser.userId(),
                action,
                RESOURCE_TYPE,
                String.valueOf(reviewId),
                Map.of("decision", targetStatus, "runId", review.runId()),
                "SUCCESS",
                "HIGH"
        );
        return humanReviewRepository.findByTenantAndId(tenantId, reviewId)
                .orElseThrow(() -> new IllegalStateException(
                        "Runtime committed a Human Review that cannot be read."
                ));
    }

    /**
     * 同时要求认证用户拥有审批角色。完整 RBAC 尚未实现前，角色集合由 API 和 Runtime
     * 双重校验，避免仅依赖 JWT 中的角色声明。
     */
    private CurrentUser requireReviewer(String action, Long reviewId) {
        CurrentUser currentUser = UserContext.require();
        boolean allowed = currentUser.roles().stream().anyMatch(REVIEWER_ROLES::contains);
        if (allowed) {
            return currentUser;
        }
        auditLogService.recordFailure(
                currentUser.tenantId(),
                currentUser.userId(),
                action,
                RESOURCE_TYPE,
                reviewId == null ? null : String.valueOf(reviewId),
                Map.of("reason", "REVIEWER_ROLE_REQUIRED"),
                "HIGH"
        );
        throw new ForbiddenException("Reviewer role is required.");
    }

    /** 对不存在和跨租户审核单使用同一响应，并保留被拒绝访问的审计证据。 */
    private HumanReviewResponse requireReview(
            String tenantId,
            CurrentUser currentUser,
            long reviewId,
            String action) {
        return humanReviewRepository.findByTenantAndId(tenantId, reviewId)
                .orElseGet(() -> {
                    auditLogService.recordFailure(
                            tenantId,
                            currentUser.userId(),
                            action,
                            RESOURCE_TYPE,
                            String.valueOf(reviewId),
                            Map.of("reviewId", reviewId),
                            "HIGH"
                    );
                    throw new ResourceNotFoundException("Human Review not found.");
                });
    }

    /** 纯空白意见不持久化，其他文本保持原内容并由 DTO 限制最大长度。 */
    private String normalizeComment(String comment) {
        if (comment == null) {
            return null;
        }
        String normalized = comment.trim();
        return normalized.isEmpty() ? null : normalized;
    }
}
