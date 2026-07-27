package com.agentflow.api.run;

import com.agentflow.api.audit.AuditLogService;
import com.agentflow.api.common.ResourceNotFoundException;
import com.agentflow.api.common.ValidationException;
import com.agentflow.api.context.CurrentUser;
import com.agentflow.api.context.TenantContext;
import com.agentflow.api.context.UserContext;
import com.agentflow.api.run.dto.AgentStateSnapshotResponse;
import com.agentflow.api.run.dto.AgentStepResponse;
import com.agentflow.api.run.dto.RunDetailPageResponse;
import com.agentflow.api.run.dto.ToolCallResponse;
import com.agentflow.api.run.dto.TraceSpanResponse;
import com.agentflow.api.run.repository.AgentRunRepository;
import com.agentflow.api.run.repository.RunExecutionDetailRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.List;
import java.util.Map;

/**
 * 为管理端提供租户范围内的 Run 执行明细。
 *
 * <p>服务先通过 AgentRunRepository 隐藏跨租户资源，再查询只读投影。成功分页查询不逐页写审计，
 * 避免时间线刷新产生大量低价值记录；不存在和跨租户访问仍使用独立事务写失败审计。</p>
 */
@Service
public class AgentRunDetailService {
    private static final String RESOURCE_TYPE = "agent_run";

    private final AgentRunRepository agentRunRepository;
    private final RunExecutionDetailRepository detailRepository;
    private final AuditLogService auditLogService;

    /** 注入租户 Run 校验、明细投影查询和拒绝访问审计边界。 */
    public AgentRunDetailService(
            AgentRunRepository agentRunRepository,
            RunExecutionDetailRepository detailRepository,
            AuditLogService auditLogService) {
        this.agentRunRepository = agentRunRepository;
        this.detailRepository = detailRepository;
        this.auditLogService = auditLogService;
    }

    /** 返回步骤页，步骤参数和模型生成的输入说明不进入响应。 */
    @Transactional(readOnly = true)
    public RunDetailPageResponse<AgentStepResponse> steps(String runId, int page, int size) {
        QueryContext context = requireRun(runId, "run.steps.read");
        int offset = offset(page, size);
        List<AgentStepResponse> items = detailRepository.findSteps(
                context.tenantId(), runId, size, offset
        );
        return new RunDetailPageResponse<>(
                items, page, size, detailRepository.countSteps(context.tenantId(), runId)
        );
    }

    /** 返回 Tool Call 治理页，不公开 Tool 的原始输入输出和内部幂等、租约字段。 */
    @Transactional(readOnly = true)
    public RunDetailPageResponse<ToolCallResponse> toolCalls(String runId, int page, int size) {
        QueryContext context = requireRun(runId, "run.tool-calls.read");
        int offset = offset(page, size);
        List<ToolCallResponse> items = detailRepository.findToolCalls(
                context.tenantId(), runId, size, offset
        );
        return new RunDetailPageResponse<>(
                items, page, size, detailRepository.countToolCalls(context.tenantId(), runId)
        );
    }

    /** 返回 Runtime 已设计为最小状态集合和 Tool Call 引用的 AgentState 快照页。 */
    @Transactional(readOnly = true)
    public RunDetailPageResponse<AgentStateSnapshotResponse> stateSnapshots(
            String runId, int page, int size) {
        QueryContext context = requireRun(runId, "run.state-snapshots.read");
        int offset = offset(page, size);
        List<AgentStateSnapshotResponse> items = detailRepository.findStateSnapshots(
                context.tenantId(), runId, size, offset
        );
        return new RunDetailPageResponse<>(
                items, page, size, detailRepository.countStateSnapshots(context.tenantId(), runId)
        );
    }

    /** 返回不含 Trace input_json 的时间线页，metadata 只承载 Runtime 受控状态与计量字段。 */
    @Transactional(readOnly = true)
    public RunDetailPageResponse<TraceSpanResponse> traces(String runId, int page, int size) {
        QueryContext context = requireRun(runId, "run.traces.read");
        int offset = offset(page, size);
        List<TraceSpanResponse> items = detailRepository.findTraces(
                context.tenantId(), runId, size, offset
        );
        return new RunDetailPageResponse<>(
                items, page, size, detailRepository.countTraces(context.tenantId(), runId)
        );
    }

    /**
     * 验证当前 JWT 租户拥有 Run；其他租户和不存在 ID 使用相同 404 与审计字段，防止资源探测。
     */
    private QueryContext requireRun(String runId, String action) {
        CurrentUser currentUser = UserContext.require();
        String tenantId = TenantContext.requireTenantId();
        if (agentRunRepository.findByTenantAndRunId(tenantId, runId).isEmpty()) {
            auditLogService.recordFailure(
                    tenantId,
                    currentUser.userId(),
                    action,
                    RESOURCE_TYPE,
                    runId,
                    Map.of("runId", runId),
                    "MEDIUM"
            );
            throw new ResourceNotFoundException("Run not found.");
        }
        return new QueryContext(tenantId);
    }

    /** 使用 long 计算分页偏移，避免超大 page 参数发生整数溢出并回绕到其他记录。 */
    private int offset(int page, int size) {
        long offset = (long) page * size;
        if (offset > Integer.MAX_VALUE) {
            throw new ValidationException("Requested page offset is too large.");
        }
        return (int) offset;
    }

    /** 只在 Service 内传递已经认证的租户标识，避免 Repository 从客户端参数获取 tenant_id。 */
    private record QueryContext(String tenantId) {
    }
}
