package com.agentflow.api.run.control;

import com.agentflow.api.common.ResourceNotFoundException;
import com.agentflow.api.common.ForbiddenException;
import com.agentflow.api.common.ReviewStatusInvalidException;
import com.agentflow.api.common.RunStatusInvalidException;
import com.agentflow.api.common.RuntimeControlUnavailableException;
import org.springframework.http.HttpStatusCode;
import org.springframework.stereotype.Component;
import org.springframework.web.client.ResourceAccessException;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;
import org.springframework.web.client.RestClientResponseException;

/**
 * 通过固定内部端点调用 Runtime 的短控制事务。
 *
 * <p>客户端不会调用 Planner、Tool 或模型接口。所有响应和异常都收敛为稳定业务错误，
 * 不把 Runtime 响应正文、内部令牌或网络连接信息返回给普通用户。</p>
 */
@Component
public class RuntimeRunControlClient {
    private static final String INTERNAL_TOKEN_HEADER = "X-AgentFlow-Internal-Token";

    private final RestClient restClient;
    private final RuntimeRunControlProperties properties;

    public RuntimeRunControlClient(
            RestClient runtimeRunControlRestClient,
            RuntimeRunControlProperties properties) {
        this.restClient = runtimeRunControlRestClient;
        this.properties = properties;
    }

    /** 请求 Runtime 恢复 PAUSED Run，并要求响应状态与固定契约一致。 */
    public void resume(String tenantId, String runId, String requestedBy) {
        invoke("resume", tenantId, runId, requestedBy, "RUNNING");
    }

    /** 请求 Runtime 完成取消事务，并要求响应已经到达 CANCELED。 */
    public void cancel(String tenantId, String runId, String requestedBy) {
        invoke("cancel", tenantId, runId, requestedBy, "CANCELED");
    }

    /** 请求 Runtime 批准审核单；真正 Tool 执行由后续异步投递完成。 */
    public void approveReview(
            String tenantId,
            String runId,
            long reviewId,
            String requestedBy,
            String comment) {
        invokeReview(
                "approve",
                tenantId,
                runId,
                reviewId,
                requestedBy,
                comment,
                "APPROVED"
        );
    }

    /** 请求 Runtime 驳回审核单，并要求响应已经提交 REJECTED 事实。 */
    public void rejectReview(
            String tenantId,
            String runId,
            long reviewId,
            String requestedBy,
            String comment) {
        invokeReview(
                "reject",
                tenantId,
                runId,
                reviewId,
                requestedBy,
                comment,
                "REJECTED"
        );
    }

    private void invoke(
            String operation,
            String tenantId,
            String runId,
            String requestedBy,
            String expectedStatus) {
        try {
            RuntimeControlResponse response = restClient.post()
                    .uri("/runs/{runId}/{operation}", runId, operation)
                    .header(INTERNAL_TOKEN_HEADER, properties.getInternalToken())
                    .body(new RuntimeControlRequest(tenantId, runId, requestedBy))
                    .retrieve()
                    .body(RuntimeControlResponse.class);
            if (response == null
                    || !runId.equals(response.runId())
                    || !expectedStatus.equals(response.status())) {
                throw new RuntimeControlUnavailableException(
                        "Runtime returned an invalid control response."
                );
            }
        } catch (RestClientResponseException exception) {
            throw mapHttpFailure(exception.getStatusCode());
        } catch (ResourceAccessException exception) {
            throw new RuntimeControlUnavailableException(
                    "Runtime control service is unavailable."
            );
        } catch (RestClientException exception) {
            throw new RuntimeControlUnavailableException(
                    "Runtime control request failed."
            );
        }
    }

    /**
     * 调用审核内部契约，并同时校验 Run、审核单和审核状态，防止接受错配响应。
     */
    private void invokeReview(
            String operation,
            String tenantId,
            String runId,
            long reviewId,
            String requestedBy,
            String comment,
            String expectedReviewStatus) {
        try {
            RuntimeReviewResponse response = restClient.post()
                    .uri(
                            "/runs/{runId}/reviews/{reviewId}/{operation}",
                            runId,
                            reviewId,
                            operation
                    )
                    .header(INTERNAL_TOKEN_HEADER, properties.getInternalToken())
                    .body(new RuntimeReviewRequest(
                            tenantId,
                            runId,
                            requestedBy,
                            reviewId,
                            comment
                    ))
                    .retrieve()
                    .body(RuntimeReviewResponse.class);
            if (response == null
                    || !runId.equals(response.runId())
                    || reviewId != response.reviewId()
                    || !expectedReviewStatus.equals(response.reviewStatus())
                    || response.runStatus() == null
                    || response.runStatus().isBlank()) {
                throw new RuntimeControlUnavailableException(
                        "Runtime returned an invalid Human Review response."
                );
            }
        } catch (RestClientResponseException exception) {
            throw mapReviewHttpFailure(exception.getStatusCode());
        } catch (ResourceAccessException exception) {
            throw new RuntimeControlUnavailableException(
                    "Runtime Human Review service is unavailable."
            );
        } catch (RestClientException exception) {
            throw new RuntimeControlUnavailableException(
                    "Runtime Human Review request failed."
            );
        }
    }

    /**
     * 只依据 HTTP 状态分类，不读取可能包含内部诊断信息的响应正文。
     */
    private RuntimeException mapHttpFailure(HttpStatusCode status) {
        if (status.value() == 404) {
            return new ResourceNotFoundException("Run not found.");
        }
        if (status.value() == 409) {
            return new RunStatusInvalidException(
                    "Run cannot be controlled from its current state."
            );
        }
        return new RuntimeControlUnavailableException(
                "Runtime control service is unavailable."
        );
    }

    /** 审批接口将未找到、无角色和状态冲突分别映射为稳定业务异常。 */
    private RuntimeException mapReviewHttpFailure(HttpStatusCode status) {
        if (status.value() == 404) {
            return new ResourceNotFoundException("Human Review not found.");
        }
        if (status.value() == 403) {
            return new ForbiddenException("Reviewer is not authorized.");
        }
        if (status.value() == 409) {
            return new ReviewStatusInvalidException(
                    "Human Review cannot be decided from its current state."
            );
        }
        return new RuntimeControlUnavailableException(
                "Runtime Human Review service is unavailable."
        );
    }

    /** 内部请求只携带租户、Run 标识和已认证操作人，不复制任务或输入。 */
    private record RuntimeControlRequest(
            String tenantId,
            String runId,
            String requestedBy
    ) {
    }

    /** Runtime 响应中的 message 不参与业务判断，避免依赖可变展示文本。 */
    private record RuntimeControlResponse(
            String runId,
            String status,
            String message
    ) {
    }

    /** 内部审批请求只增加审核单标识和长度受控评论，不携带 Tool 输入。 */
    private record RuntimeReviewRequest(
            String tenantId,
            String runId,
            String requestedBy,
            long reviewId,
            String comment
    ) {
    }

    /** Runtime 审批响应必须同时确认审核结论和数据库 Run 状态。 */
    private record RuntimeReviewResponse(
            String runId,
            long reviewId,
            String reviewStatus,
            String runStatus,
            String message
    ) {
    }
}
