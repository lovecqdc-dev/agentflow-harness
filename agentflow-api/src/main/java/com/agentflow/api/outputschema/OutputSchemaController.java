package com.agentflow.api.outputschema;

import com.agentflow.api.common.ApiResponse;
import com.agentflow.api.outputschema.dto.CreateOutputSchemaRequest;
import com.agentflow.api.outputschema.dto.OutputSchemaPageResponse;
import com.agentflow.api.outputschema.dto.OutputSchemaResponse;
import com.agentflow.api.outputschema.dto.UpdateOutputSchemaRequest;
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

/** Exposes authenticated Output Schema management endpoints; these endpoints do not execute schema validation. */
@Validated
@RestController
@RequestMapping("/api/output-schemas")
public class OutputSchemaController {
    private final OutputSchemaService service;

    public OutputSchemaController(OutputSchemaService service) {
        this.service = service;
    }

    /** Creates an enabled schema for the current tenant. */
    @PostMapping
    public ApiResponse<OutputSchemaResponse> create(@Valid @RequestBody CreateOutputSchemaRequest request) {
        return ApiResponse.success(service.create(request));
    }

    /** Lists schemas visible to the current tenant. */
    @GetMapping
    public ApiResponse<OutputSchemaPageResponse> list(
            @RequestParam(name = "page", defaultValue = "0") @Min(0) int page,
            @RequestParam(name = "size", defaultValue = "20") @Min(1) @Max(100) int size) {
        return ApiResponse.success(service.list(page, size));
    }

    /** Reads a tenant-owned schema. */
    @GetMapping("/{id}")
    public ApiResponse<OutputSchemaResponse> get(@PathVariable("id") long id) {
        return ApiResponse.success(service.get(id));
    }

    /** Updates an enabled schema. */
    @PutMapping("/{id}")
    public ApiResponse<OutputSchemaResponse> update(@PathVariable("id") long id,
                                                     @Valid @RequestBody UpdateOutputSchemaRequest request) {
        return ApiResponse.success(service.update(id, request));
    }

    /** Logically disables a schema. */
    @PostMapping("/{id}/disable")
    public ApiResponse<OutputSchemaResponse> disable(@PathVariable("id") long id) {
        return ApiResponse.success(service.disable(id));
    }
}
