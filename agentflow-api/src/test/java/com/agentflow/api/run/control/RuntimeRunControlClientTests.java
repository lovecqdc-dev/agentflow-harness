package com.agentflow.api.run.control;

import com.agentflow.api.common.RunStatusInvalidException;
import com.agentflow.api.common.RuntimeControlUnavailableException;
import com.agentflow.api.common.ReviewStatusInvalidException;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpMethod;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.test.web.client.MockRestServiceServer;
import org.springframework.web.client.RestClient;

import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.springframework.test.web.client.ExpectedCount.once;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.content;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.header;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.method;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.requestTo;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withStatus;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withSuccess;

/**
 * 验证内部客户端只访问固定路径、携带服务令牌和最小控制请求，并收敛不可信响应。
 */
class RuntimeRunControlClientTests {
    private static final String INTERNAL_TOKEN =
            "runtime-control-client-token-at-least-32-characters";

    private MockRestServiceServer server;
    private RuntimeRunControlClient client;

    @BeforeEach
    void setUp() {
        RestClient.Builder builder = RestClient.builder().baseUrl("http://runtime.test");
        server = MockRestServiceServer.bindTo(builder).build();
        RuntimeRunControlProperties properties = new RuntimeRunControlProperties();
        properties.setBaseUrl("http://runtime.test");
        properties.setInternalToken(INTERNAL_TOKEN);
        client = new RuntimeRunControlClient(builder.build(), properties);
    }

    /**
     * 恢复请求只能发送租户、Run 和操作人，令牌放在固定请求头而不是 JSON。
     */
    @Test
    void sendsMinimalAuthenticatedResumeRequest() {
        server.expect(once(), requestTo("http://runtime.test/runs/run_client_test/resume"))
                .andExpect(method(HttpMethod.POST))
                .andExpect(header("X-AgentFlow-Internal-Token", INTERNAL_TOKEN))
                .andExpect(content().json("""
                        {
                          "tenantId": "default",
                          "runId": "run_client_test",
                          "requestedBy": "u001"
                        }
                        """))
                .andRespond(withSuccess("""
                        {
                          "runId": "run_client_test",
                          "status": "RUNNING",
                          "message": "resumed"
                        }
                        """, MediaType.APPLICATION_JSON));

        client.resume("default", "run_client_test", "u001");

        server.verify();
    }

    /**
     * 409 映射为状态冲突，响应 Run 标识不匹配则视为不可信 Runtime 响应。
     */
    @Test
    void mapsConflictAndRejectsMismatchedResponseIdentity() {
        server.expect(once(), requestTo("http://runtime.test/runs/run_conflict/cancel"))
                .andRespond(withStatus(HttpStatus.CONFLICT));
        assertThatThrownBy(() -> client.cancel("default", "run_conflict", "u001"))
                .isInstanceOf(RunStatusInvalidException.class);
        server.verify();

        RestClient.Builder mismatchBuilder = RestClient.builder()
                .baseUrl("http://runtime.test");
        MockRestServiceServer mismatchServer =
                MockRestServiceServer.bindTo(mismatchBuilder).build();
        RuntimeRunControlProperties properties = new RuntimeRunControlProperties();
        properties.setBaseUrl("http://runtime.test");
        properties.setInternalToken(INTERNAL_TOKEN);
        RuntimeRunControlClient mismatchClient =
                new RuntimeRunControlClient(mismatchBuilder.build(), properties);
        mismatchServer.expect(once(), requestTo("http://runtime.test/runs/run_expected/cancel"))
                .andRespond(withSuccess("""
                        {
                          "runId": "run_other",
                          "status": "CANCELED",
                          "message": "canceled"
                        }
                        """, MediaType.APPLICATION_JSON));

        assertThatThrownBy(() -> mismatchClient.cancel("default", "run_expected", "u001"))
                .isInstanceOf(RuntimeControlUnavailableException.class);
        mismatchServer.verify();
    }

    /**
     * 审批请求必须使用固定嵌套路径，并交叉校验 reviewId、审核状态和 Run 状态。
     */
    @Test
    void sendsMinimalAuthenticatedReviewRequestAndMapsConflict() {
        server.expect(
                        once(),
                        requestTo(
                                "http://runtime.test/runs/run_review_client/"
                                        + "reviews/91/approve"
                        )
                )
                .andExpect(method(HttpMethod.POST))
                .andExpect(header("X-AgentFlow-Internal-Token", INTERNAL_TOKEN))
                .andExpect(content().json("""
                        {
                          "tenantId": "default",
                          "runId": "run_review_client",
                          "requestedBy": "u-reviewer",
                          "reviewId": 91,
                          "comment": "允许执行"
                        }
                        """))
                .andRespond(withSuccess("""
                        {
                          "runId": "run_review_client",
                          "reviewId": 91,
                          "reviewStatus": "APPROVED",
                          "runStatus": "RUNNING",
                          "message": "approved"
                        }
                        """, MediaType.APPLICATION_JSON));

        client.approveReview(
                "default",
                "run_review_client",
                91,
                "u-reviewer",
                "允许执行"
        );
        server.verify();

        RestClient.Builder conflictBuilder = RestClient.builder()
                .baseUrl("http://runtime.test");
        MockRestServiceServer conflictServer =
                MockRestServiceServer.bindTo(conflictBuilder).build();
        RuntimeRunControlProperties properties = new RuntimeRunControlProperties();
        properties.setBaseUrl("http://runtime.test");
        properties.setInternalToken(INTERNAL_TOKEN);
        RuntimeRunControlClient conflictClient =
                new RuntimeRunControlClient(conflictBuilder.build(), properties);
        conflictServer.expect(
                        once(),
                        requestTo(
                                "http://runtime.test/runs/run_review_conflict/"
                                        + "reviews/92/reject"
                        )
                )
                .andRespond(withStatus(HttpStatus.CONFLICT));

        assertThatThrownBy(() -> conflictClient.rejectReview(
                "default",
                "run_review_conflict",
                92,
                "u-reviewer",
                null
        )).isInstanceOf(ReviewStatusInvalidException.class);
        conflictServer.verify();
    }

    /**
     * Runtime 基地址必须是纯 origin，避免固定控制路径被隐藏 path 或 URL 用户信息改变。
     */
    @Test
    void rejectsRuntimeBaseUrlThatIsNotAFixedOrigin() {
        RuntimeRunControlProperties properties = new RuntimeRunControlProperties();
        properties.setBaseUrl("https://user@runtime.test/untrusted-base");
        properties.setInternalToken(INTERNAL_TOKEN);

        assertThatThrownBy(
                () -> new RuntimeRunControlConfiguration()
                        .runtimeRunControlRestClient(properties)
        ).isInstanceOf(IllegalStateException.class);
    }
}
