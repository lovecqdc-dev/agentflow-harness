package com.agentflow.api.common;

import jakarta.validation.ConstraintViolationException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.MethodArgumentNotValidException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestControllerAdvice;

@RestControllerAdvice
public class GlobalExceptionHandler {
    private static final Logger LOGGER = LoggerFactory.getLogger(GlobalExceptionHandler.class);

    /**
     * 将请求参数校验异常转换为平台统一响应格式。
     */
    @ExceptionHandler(MethodArgumentNotValidException.class)
    @ResponseStatus(HttpStatus.BAD_REQUEST)
    public ApiResponse<Void> handleValidation(MethodArgumentNotValidException ex) {
        return ApiResponse.error("VALIDATION_ERROR", "Request validation failed.");
    }

    /**
     * 处理 Controller 方法参数上的 @Min、@Max 等约束，避免分页参数错误落入 500 响应。
     */
    @ExceptionHandler(ConstraintViolationException.class)
    @ResponseStatus(HttpStatus.BAD_REQUEST)
    public ApiResponse<Void> handleConstraintViolation(ConstraintViolationException ex) {
        return ApiResponse.error("VALIDATION_ERROR", "Request validation failed.");
    }

    /**
     * 将业务规则校验异常转换为文档约定的参数校验响应。
     */
    @ExceptionHandler(ValidationException.class)
    @ResponseStatus(HttpStatus.BAD_REQUEST)
    public ApiResponse<Void> handleBusinessValidation(ValidationException ex) {
        return ApiResponse.error("VALIDATION_ERROR", ex.getMessage());
    }

    /**
     * 将当前租户范围内的资源不存在异常转换为统一的资源未找到响应。
     */
    @ExceptionHandler(ResourceNotFoundException.class)
    @ResponseStatus(HttpStatus.NOT_FOUND)
    public ApiResponse<Void> handleNotFound(ResourceNotFoundException ex) {
        return ApiResponse.error("NOT_FOUND", ex.getMessage());
    }

    /**
     * 将非法状态机流转报告为与 Run 当前持久化状态冲突。
     */
    @ExceptionHandler(RunStatusInvalidException.class)
    @ResponseStatus(HttpStatus.CONFLICT)
    public ApiResponse<Void> handleRunStatusInvalid(RunStatusInvalidException ex) {
        return ApiResponse.error("RUN_STATUS_INVALID", ex.getMessage());
    }

    /**
     * 将认证异常转换为统一的未授权响应。
     */
    @ExceptionHandler(UnauthorizedException.class)
    @ResponseStatus(HttpStatus.UNAUTHORIZED)
    public ApiResponse<Void> handleUnauthorized(UnauthorizedException ex) {
        return ApiResponse.error("UNAUTHORIZED", ex.getMessage());
    }

    /**
     * 将已认证但无审批权限的请求转换为统一禁止访问响应。
     */
    @ExceptionHandler(ForbiddenException.class)
    @ResponseStatus(HttpStatus.FORBIDDEN)
    public ApiResponse<Void> handleForbidden(ForbiddenException ex) {
        return ApiResponse.error("FORBIDDEN", ex.getMessage());
    }

    /**
     * 并发审批、相反结论或损坏的执行状态都以稳定冲突码返回，调用方不得自行绕过。
     */
    @ExceptionHandler(ReviewStatusInvalidException.class)
    @ResponseStatus(HttpStatus.CONFLICT)
    public ApiResponse<Void> handleReviewStatusInvalid(ReviewStatusInvalidException ex) {
        return ApiResponse.error("REVIEW_STATUS_INVALID", ex.getMessage());
    }

    /**
     * Runtime 不可达或返回不可信响应时使用 503，调用方可以安全重试同一个幂等控制请求。
     */
    @ExceptionHandler(RuntimeControlUnavailableException.class)
    @ResponseStatus(HttpStatus.SERVICE_UNAVAILABLE)
    public ApiResponse<Void> handleRuntimeUnavailable(RuntimeControlUnavailableException ex) {
        return ApiResponse.error("RUNTIME_UNAVAILABLE", ex.getMessage());
    }

    /**
     * SSE 实例总容量或单用户容量耗尽时返回 429，客户端应立即使用普通状态轮询，
     * 而不是把容量限制误判成服务故障并快速重连。
     */
    @ExceptionHandler(RunStatusStreamCapacityException.class)
    @ResponseStatus(HttpStatus.TOO_MANY_REQUESTS)
    public ApiResponse<Void> handleRunStatusStreamCapacity(RunStatusStreamCapacityException ex) {
        return ApiResponse.error("SSE_CAPACITY_EXCEEDED", ex.getMessage());
    }

    /**
     * 部署环境关闭状态流或初始连接无法建立时返回 503，普通 JSON 状态接口仍然可用。
     */
    @ExceptionHandler(RunStatusStreamUnavailableException.class)
    @ResponseStatus(HttpStatus.SERVICE_UNAVAILABLE)
    public ApiResponse<Void> handleRunStatusStreamUnavailable(RunStatusStreamUnavailableException ex) {
        return ApiResponse.error("SSE_UNAVAILABLE", ex.getMessage());
    }

    /**
     * 将未预期的服务端异常收敛到固定响应，避免 JDBC SQL、连接信息或持久化数据进入客户端。
     *
     * <p>日志只记录异常类型，不记录异常消息和堆栈。具体诊断应通过内部指标、受控 Trace
     * 或脱敏后的专用日志完成，不能以牺牲密钥和业务数据边界为代价。</p>
     */
    @ExceptionHandler(Exception.class)
    @ResponseStatus(HttpStatus.INTERNAL_SERVER_ERROR)
    public ApiResponse<Void> handleException(Exception ex) {
        LOGGER.error("未处理的服务端异常，exceptionType={}", ex.getClass().getSimpleName());
        return ApiResponse.error("INTERNAL_ERROR", "An internal error occurred.");
    }
}
