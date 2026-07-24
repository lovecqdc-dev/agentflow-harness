package com.agentflow.api.tool;

import com.agentflow.api.common.ApiResponse;
import com.agentflow.api.tool.dto.CreateToolRequest;
import com.agentflow.api.tool.dto.ToolPageResponse;
import com.agentflow.api.tool.dto.ToolResponse;
import com.agentflow.api.tool.dto.UpdateToolRequest;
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

/**
 * Exposes authenticated, tenant-scoped Tool Contract management without exposing any execution capability.
 */
@Validated
@RestController
@RequestMapping("/api/tools")
public class ToolController {
    private final ToolService toolService;

    public ToolController(ToolService toolService) {
        this.toolService = toolService;
    }

    /**
     * Creates an enabled Tool Contract for the current tenant.
     */
    @PostMapping
    public ApiResponse<ToolResponse> create(@Valid @RequestBody CreateToolRequest request) {
        return ApiResponse.success(toolService.create(request));
    }

    /**
     * Lists Tool Contracts in a stable page, scoped by the tenant carried in the JWT.
     */
    @GetMapping
    public ApiResponse<ToolPageResponse> list(
            @RequestParam(name = "page", defaultValue = "0") @Min(0) int page,
            @RequestParam(name = "size", defaultValue = "20") @Min(1) @Max(100) int size) {
        return ApiResponse.success(toolService.list(page, size));
    }

    /**
     * Returns one Tool Contract only when the current tenant owns it.
     */
    @GetMapping("/{id}")
    public ApiResponse<ToolResponse> get(@PathVariable("id") long id) {
        return ApiResponse.success(toolService.get(id));
    }

    /**
     * Updates mutable fields of an enabled Tool Contract without changing its code or version.
     */
    @PutMapping("/{id}")
    public ApiResponse<ToolResponse> update(@PathVariable("id") long id, @Valid @RequestBody UpdateToolRequest request) {
        return ApiResponse.success(toolService.update(id, request));
    }

    /**
     * Disables a Tool Contract as a logical deletion while retaining its governance record.
     */
    @PostMapping("/{id}/disable")
    public ApiResponse<ToolResponse> disable(@PathVariable("id") long id) {
        return ApiResponse.success(toolService.disable(id));
    }
}
