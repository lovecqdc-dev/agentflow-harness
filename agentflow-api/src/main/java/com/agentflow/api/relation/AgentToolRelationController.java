package com.agentflow.api.relation;

import com.agentflow.api.common.ApiResponse;
import com.agentflow.api.relation.dto.AgentToolResponse;
import com.agentflow.api.relation.dto.BindToolRequest;
import jakarta.validation.Valid;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

/**
 * Manages the Tool Contracts available to an Agent; it intentionally has no execution endpoint.
 */
@RestController
@RequestMapping("/api/agents/{agentId}/tools")
public class AgentToolRelationController {
    private final AgentToolRelationService relationService;

    public AgentToolRelationController(AgentToolRelationService relationService) {
        this.relationService = relationService;
    }

    /**
     * Creates an enabled Agent-to-Tool availability binding.
     */
    @PostMapping
    public ApiResponse<AgentToolResponse> bind(@PathVariable("agentId") long agentId,
                                               @Valid @RequestBody BindToolRequest request) {
        return ApiResponse.success(relationService.bind(agentId, request.toolId()));
    }

    /**
     * Lists active and disabled binding records for the requested Agent's current tenant.
     */
    @GetMapping
    public ApiResponse<List<AgentToolResponse>> list(@PathVariable("agentId") long agentId) {
        return ApiResponse.success(relationService.list(agentId));
    }

    /**
     * Re-enables an existing disabled binding after Agent and Tool lifecycle checks pass.
     */
    @PostMapping("/{toolId}/enable")
    public ApiResponse<AgentToolResponse> enable(@PathVariable("agentId") long agentId,
                                                  @PathVariable("toolId") long toolId) {
        return ApiResponse.success(relationService.enable(agentId, toolId));
    }

    /**
     * Logically disables an existing binding while retaining its audit and configuration history.
     */
    @PostMapping("/{toolId}/disable")
    public ApiResponse<AgentToolResponse> disable(@PathVariable("agentId") long agentId,
                                                   @PathVariable("toolId") long toolId) {
        return ApiResponse.success(relationService.disable(agentId, toolId));
    }
}
