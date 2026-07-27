package com.agentflow.api.run;

import com.agentflow.api.common.ApiResponse;
import com.agentflow.api.run.dto.AgentRunResponse;
import com.agentflow.api.run.dto.AgentStateSnapshotResponse;
import com.agentflow.api.run.dto.AgentStepResponse;
import com.agentflow.api.run.dto.CreateAgentRunRequest;
import com.agentflow.api.run.dto.RunDetailPageResponse;
import com.agentflow.api.run.dto.ToolCallResponse;
import com.agentflow.api.run.dto.TraceSpanResponse;
import com.agentflow.api.run.stream.RunStatusStreamService;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;

/**
 * 提供异步 Run 提交、租户范围状态查询和短控制请求。恢复与取消只提交状态控制，
 * 不在当前 HTTP 请求中执行 Planner、Executor 或 Tool。
 */
@RestController
@Validated
@RequestMapping("/api/runs")
public class AgentRunController {
    private final AgentRunService agentRunService;
    private final AgentRunDetailService agentRunDetailService;
    private final RunStatusStreamService runStatusStreamService;

    /** 注入 Run 创建/状态服务和独立的执行明细只读服务。 */
    public AgentRunController(
            AgentRunService agentRunService,
            AgentRunDetailService agentRunDetailService,
            RunStatusStreamService runStatusStreamService) {
        this.agentRunService = agentRunService;
        this.agentRunDetailService = agentRunDetailService;
        this.runStatusStreamService = runStatusStreamService;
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

    /**
     * 建立当前租户 Run 的状态事件流。
     *
     * <p>JWT 继续通过 Authorization 请求头传递，Token 不允许进入查询参数。
     * 重连时浏览器可以携带 Last-Event-ID；服务端返回最新数据库快照，而不维护事件历史副本。</p>
     */
    @GetMapping("/{runId}/events")
    public ResponseEntity<SseEmitter> events(
            @PathVariable("runId") String runId,
            @RequestHeader(name = "Last-Event-ID", required = false) String lastEventId) {
        SseEmitter emitter = runStatusStreamService.subscribe(runId, lastEventId);
        return ResponseEntity.ok()
                .contentType(MediaType.TEXT_EVENT_STREAM)
                .header("Cache-Control", "no-cache, no-transform")
                .body(emitter);
    }

    /** 恢复当前租户 PAUSED Run，并通过可靠 outbox 重新触发异步消费。 */
    @PostMapping("/{runId}/resume")
    public ApiResponse<AgentRunResponse> resume(@PathVariable("runId") String runId) {
        return ApiResponse.success(agentRunService.resume(runId));
    }

    /** 取消当前租户仍允许取消的 Run，并返回 Runtime 已提交的 CANCELED 事实。 */
    @PostMapping("/{runId}/cancel")
    public ApiResponse<AgentRunResponse> cancel(@PathVariable("runId") String runId) {
        return ApiResponse.success(agentRunService.cancel(runId));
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
