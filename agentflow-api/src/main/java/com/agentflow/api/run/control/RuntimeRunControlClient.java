package com.agentflow.api.run.control;

import com.agentflow.api.common.ResourceNotFoundException;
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
}
