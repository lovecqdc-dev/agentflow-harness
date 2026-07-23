package com.agentflow.api.agent;

import com.agentflow.api.agent.dto.AgentPageResponse;
import com.agentflow.api.agent.dto.AgentResponse;
import com.agentflow.api.agent.dto.CreateAgentRequest;
import com.agentflow.api.agent.dto.UpdateAgentRequest;
import com.agentflow.api.common.ApiResponse;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

/**
 * Exposes authenticated, tenant-scoped Agent configuration management endpoints.
 */
@Validated
@RestController
@RequestMapping("/api/agents")
public class AgentController {
    private final AgentService agentService;

    public AgentController(AgentService agentService) {
        this.agentService = agentService;
    }

    /**
     * Creates a new DRAFT Agent configuration for the current tenant.
     */
    @PostMapping
    public ApiResponse<AgentResponse> create(@Valid @RequestBody CreateAgentRequest request) {
        return ApiResponse.success(agentService.create(request));
    }

    /**
     * Lists Agent configurations in a stable tenant-filtered page.
     */
    @GetMapping
    public ApiResponse<AgentPageResponse> list(
            @RequestParam(name = "page", defaultValue = "0") @Min(0) int page,
            @RequestParam(name = "size", defaultValue = "20") @Min(1) @Max(100) int size) {
        return ApiResponse.success(agentService.list(page, size));
    }

    /**
     * Returns one Agent configuration owned by the current tenant.
     */
    @GetMapping("/{id}")
    public ApiResponse<AgentResponse> get(@PathVariable("id") long id) {
        return ApiResponse.success(agentService.get(id));
    }

    /**
     * Updates mutable configuration fields for a DRAFT or DISABLED Agent.
     */
    @PutMapping("/{id}")
    public ApiResponse<AgentResponse> update(@PathVariable("id") long id, @Valid @RequestBody UpdateAgentRequest request) {
        return ApiResponse.success(agentService.update(id, request));
    }

    /**
     * Publishes a DRAFT Agent or re-enables a disabled version.
     */
    @PostMapping("/{id}/publish")
    public ApiResponse<AgentResponse> publish(@PathVariable("id") long id) {
        return ApiResponse.success(agentService.publish(id));
    }

    /**
     * Disables a currently published Agent version.
     */
    @PostMapping("/{id}/disable")
    public ApiResponse<AgentResponse> disable(@PathVariable("id") long id) {
        return ApiResponse.success(agentService.disable(id));
    }

    /**
     * Archives an Agent version without deleting its configuration history.
     */
    @PostMapping("/{id}/archive")
    public ApiResponse<AgentResponse> archive(@PathVariable("id") long id) {
        return ApiResponse.success(agentService.archive(id));
    }

    /**
     * Returns persisted versions for the Agent code associated with the requested identifier.
     */
    @GetMapping("/{id}/versions")
    public ApiResponse<List<AgentResponse>> versions(@PathVariable("id") long id) {
        return ApiResponse.success(agentService.versions(id));
    }
}
