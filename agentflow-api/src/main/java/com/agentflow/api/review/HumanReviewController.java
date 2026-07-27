package com.agentflow.api.review;

import com.agentflow.api.common.ApiResponse;
import com.agentflow.api.review.dto.HumanReviewResponse;
import com.agentflow.api.review.dto.ReviewDecisionRequest;
import com.agentflow.api.run.dto.RunDetailPageResponse;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * 提供租户范围内的 Human Review 查询和短决策请求。
 *
 * <p>批准只恢复异步 Run 投递，不在 Controller 请求线程中执行 Tool；驳回由 Runtime
 * 原子终止执行事实。</p>
 */
@RestController
@Validated
@RequestMapping("/api/reviews")
public class HumanReviewController {
    private final HumanReviewService humanReviewService;

    /** 注入唯一的审批业务服务。 */
    public HumanReviewController(HumanReviewService humanReviewService) {
        this.humanReviewService = humanReviewService;
    }

    /** 分页返回当前租户待审核记录，不回显 Tool 原始输入输出。 */
    @GetMapping("/pending")
    public ApiResponse<RunDetailPageResponse<HumanReviewResponse>> pending(
            @RequestParam(name = "page", defaultValue = "0") @Min(0) int page,
            @RequestParam(name = "size", defaultValue = "20") @Min(1) @Max(100) int size) {
        return ApiResponse.success(humanReviewService.pending(page, size));
    }

    /** 返回当前租户单条审核治理投影，跨租户标识统一表现为不存在。 */
    @GetMapping("/{reviewId}")
    public ApiResponse<HumanReviewResponse> get(
            @PathVariable("reviewId") @Min(1) long reviewId) {
        return ApiResponse.success(humanReviewService.get(reviewId));
    }

    /** 批准待审核 Tool Call，并在 Runtime 提交后重新激活可靠异步投递。 */
    @PostMapping("/{reviewId}/approve")
    public ApiResponse<HumanReviewResponse> approve(
            @PathVariable("reviewId") @Min(1) long reviewId,
            @Valid @RequestBody ReviewDecisionRequest request) {
        return ApiResponse.success(humanReviewService.approve(reviewId, request));
    }

    /** 驳回待审核 Tool Call，Runtime 不会创建执行 claim 或调用 Tool Adapter。 */
    @PostMapping("/{reviewId}/reject")
    public ApiResponse<HumanReviewResponse> reject(
            @PathVariable("reviewId") @Min(1) long reviewId,
            @Valid @RequestBody ReviewDecisionRequest request) {
        return ApiResponse.success(humanReviewService.reject(reviewId, request));
    }
}
