package com.agentflow.api.run;

import com.agentflow.api.common.ApiResponse;
import com.agentflow.api.run.dto.AgentRunResponse;
import com.agentflow.api.run.dto.AgentStateSnapshotResponse;
import com.agentflow.api.run.dto.AgentStepResponse;
import com.agentflow.api.run.dto.CreateAgentRunRequest;
import com.agentflow.api.run.dto.RunDetailPageResponse;
import com.agentflow.api.run.dto.ToolCallResponse;
import com.agentflow.api.run.dto.TraceSpanResponse;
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
 * 提供异步 Run 提交和租户范围内的状态查询接口。控制接口和事件流接口仍属于后续任务，
 * 因此创建 Run 不代表 Planner 或 Executor 已经在当前 HTTP 请求中执行。
 */
@RestController
@Validated
@RequestMapping("/api/runs")
public class AgentRunController {
    private final AgentRunService agentRunService;
    private final AgentRunDetailService agentRunDetailService;

    /** 注入 Run 创建/状态服务和独立的执行明细只读服务。 */
    public AgentRunController(
            AgentRunService agentRunService,
            AgentRunDetailService agentRunDetailService) {
        this.agentRunService = agentRunService;
        this.agentRunDetailService = agentRunDetailService;
    }

    /** 接收当前租户的 Run 请求，并在 QUEUED 状态持久化后返回，不等待实际执行完成。 */
    @PostMapping
    public ApiResponse<AgentRunResponse> create(@Valid @RequestBody CreateAgentRunRequest request) {
        return ApiResponse.success(agentRunService.create(request));
    }

    /**
     * 返回调用方所属租户内 Run 的当前持久化状态，不暴露提交的任务文本或输入数据。
     */
    @GetMapping("/{runId}")
    public ApiResponse<AgentRunResponse> get(@PathVariable("runId") String runId) {
        return ApiResponse.success(agentRunService.get(runId));
    }

    /** 分页返回步骤调度元数据，不回显步骤 input_json。 */
    @GetMapping("/{runId}/steps")
    public ApiResponse<RunDetailPageResponse<AgentStepResponse>> steps(
            @PathVariable("runId") String runId,
            @RequestParam(name = "page", defaultValue = "0") @Min(0) int page,
            @RequestParam(name = "size", defaultValue = "20") @Min(1) @Max(100) int size) {
        return ApiResponse.success(agentRunDetailService.steps(runId, page, size));
    }

    /** 分页返回 Tool Call 治理元数据，不公开原始输入输出、幂等键或领取租约。 */
    @GetMapping("/{runId}/tool-calls")
    public ApiResponse<RunDetailPageResponse<ToolCallResponse>> toolCalls(
            @PathVariable("runId") String runId,
            @RequestParam(name = "page", defaultValue = "0") @Min(0) int page,
            @RequestParam(name = "size", defaultValue = "20") @Min(1) @Max(100) int size) {
        return ApiResponse.success(agentRunDetailService.toolCalls(runId, page, size));
    }

    /** 分页返回不含原始业务输入输出的 AgentState 快照。 */
    @GetMapping("/{runId}/state-snapshots")
    public ApiResponse<RunDetailPageResponse<AgentStateSnapshotResponse>> stateSnapshots(
            @PathVariable("runId") String runId,
            @RequestParam(name = "page", defaultValue = "0") @Min(0) int page,
            @RequestParam(name = "size", defaultValue = "20") @Min(1) @Max(100) int size) {
        return ApiResponse.success(agentRunDetailService.stateSnapshots(runId, page, size));
    }

    /** 分页返回 Trace 时间线，不公开 trace_span.input_json。 */
    @GetMapping("/{runId}/traces")
    public ApiResponse<RunDetailPageResponse<TraceSpanResponse>> traces(
            @PathVariable("runId") String runId,
            @RequestParam(name = "page", defaultValue = "0") @Min(0) int page,
            @RequestParam(name = "size", defaultValue = "20") @Min(1) @Max(100) int size) {
        return ApiResponse.success(agentRunDetailService.traces(runId, page, size));
    }
}
