package com.agentflow.api.run;

import com.agentflow.api.common.ApiResponse;
import com.agentflow.api.run.dto.AgentRunResponse;
import com.agentflow.api.run.dto.CreateAgentRunRequest;
import jakarta.validation.Valid;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * Exposes asynchronous Run submission only. Read, control, and event-stream endpoints remain separate tasks
 * so this controller cannot imply that creating a Run also starts Planner or Executor work synchronously.
 */
@RestController
@RequestMapping("/api/runs")
public class AgentRunController {
    private final AgentRunService agentRunService;

    public AgentRunController(AgentRunService agentRunService) {
        this.agentRunService = agentRunService;
    }

    /** Accepts a tenant-scoped Run request and returns after persisting the QUEUED state, never after execution. */
    @PostMapping
    public ApiResponse<AgentRunResponse> create(@Valid @RequestBody CreateAgentRunRequest request) {
        return ApiResponse.success(agentRunService.create(request));
    }
}
