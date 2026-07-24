package com.agentflow.api.run;

import com.agentflow.api.common.ApiResponse;
import com.agentflow.api.run.dto.AgentRunResponse;
import com.agentflow.api.run.dto.CreateAgentRunRequest;
import jakarta.validation.Valid;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * 提供异步 Run 提交和租户范围内的状态查询接口。控制接口和事件流接口仍属于后续任务，
 * 因此创建 Run 不代表 Planner 或 Executor 已经在当前 HTTP 请求中执行。
 */
@RestController
@RequestMapping("/api/runs")
public class AgentRunController {
    private final AgentRunService agentRunService;

    public AgentRunController(AgentRunService agentRunService) {
        this.agentRunService = agentRunService;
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
}
