package com.agentflow.api.run.repository;

import com.agentflow.api.run.AgentRunStatus;
import com.agentflow.api.run.dto.CreateAgentRunRequest;
import com.agentflow.api.run.model.AgentRun;
import com.agentflow.api.run.model.RunStatusSnapshot;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.sql.Types;
import java.time.LocalDateTime;
import java.util.List;
import java.util.Optional;

/**
 * 使用显式租户条件持久化 Agent Run 请求。Repository 刻意不依赖 Runtime 客户端，
 * 因为持久化和异步投递属于两个独立职责。
 */
@Repository
public class AgentRunRepository {
    private final JdbcTemplate jdbcTemplate;
    private final ObjectMapper objectMapper;

    public AgentRunRepository(JdbcTemplate jdbcTemplate, ObjectMapper objectMapper) {
        this.jdbcTemplate = jdbcTemplate;
        this.objectMapper = objectMapper;
    }

    /** 保存初始 CREATED 状态，随后由 Service 按文档规则推进到 QUEUED。 */
    public AgentRun create(String tenantId, String runId, long agentId, String agentVersion, String userId,
                           CreateAgentRunRequest request) {
        Timestamp now = Timestamp.valueOf(LocalDateTime.now());
        jdbcTemplate.update(connection -> {
            PreparedStatement statement = connection.prepareStatement(
                    """
                    INSERT INTO agent_run
                    (tenant_id, run_id, agent_id, agent_version, user_id, user_task, task_type, input_json,
                     status, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """);
            statement.setString(1, tenantId);
            statement.setString(2, runId);
            statement.setLong(3, agentId);
            statement.setString(4, agentVersion);
            statement.setString(5, userId);
            statement.setString(6, request.userTask());
            statement.setString(7, request.taskType());
            setJson(statement, 8, request.input());
            statement.setString(9, AgentRunStatus.CREATED.name());
            statement.setTimestamp(10, now);
            statement.setTimestamp(11, now);
            return statement;
        });
        return findByTenantAndRunId(tenantId, runId).orElseThrow();
    }

    /**
     * 只有持久化状态仍符合调用方预期时才推进状态。受影响行数作为乐观并发控制信号，
     * 防止两个工作线程提交相互竞争的状态流转。
     */
    public int transitionStatus(String tenantId, String runId, AgentRunStatus expected, AgentRunStatus target) {
        return jdbcTemplate.update(
                """
                UPDATE agent_run
                SET status = ?, updated_at = CURRENT_TIMESTAMP
                WHERE tenant_id = ? AND run_id = ? AND status = ?
                """,
                target.name(), tenantId, runId, expected.name()
        );
    }

    /** 只在指定租户内查询 Run，防止 runId 变成跨租户资源句柄。 */
    public Optional<AgentRun> findByTenantAndRunId(String tenantId, String runId) {
        List<AgentRun> runs = jdbcTemplate.query(
                """
                SELECT id, tenant_id, run_id, agent_id, agent_version, user_id, user_task, task_type, input_json,
                       current_step_no, status, created_at, updated_at
                FROM agent_run
                WHERE tenant_id = ? AND run_id = ?
                """,
                (resultSet, rowNum) -> map(resultSet), tenantId, runId
        );
        return runs.stream().findFirst();
    }

    /**
     * 为 SSE 高频刷新读取最小状态投影。
     *
     * <p>查询始终包含 tenant_id，且不会把任务、输入、最终输出或失败详情加载到 Java 内存。
     * 即使未来调用方误序列化该对象，也不存在通过状态流泄露这些字段的可能。</p>
     */
    public Optional<RunStatusSnapshot> findStatusByTenantAndRunId(String tenantId, String runId) {
        List<RunStatusSnapshot> snapshots = jdbcTemplate.query(
                """
                SELECT run_id, status, current_step_no, updated_at
                FROM agent_run
                WHERE tenant_id = ? AND run_id = ?
                """,
                (resultSet, rowNum) -> {
                    Timestamp updatedAt = resultSet.getTimestamp("updated_at");
                    Integer currentStepNo = resultSet.getObject("current_step_no", Integer.class);
                    return new RunStatusSnapshot(
                            resultSet.getString("run_id"),
                            AgentRunStatus.valueOf(resultSet.getString("status")),
                            currentStepNo,
                            updatedAt == null ? null : updatedAt.toLocalDateTime()
                    );
                },
                tenantId,
                runId
        );
        return snapshots.stream().findFirst();
    }

    /** PostgreSQL 使用 JSONB 绑定，H2 集成测试结构使用等价文本表示。 */
    private void setJson(PreparedStatement statement, int index, JsonNode value) throws SQLException {
        if (value == null || value.isNull()) {
            statement.setNull(index, Types.VARCHAR);
        } else if ("PostgreSQL".equalsIgnoreCase(statement.getConnection().getMetaData().getDatabaseProductName())) {
            statement.setObject(index, value.toString(), Types.OTHER);
        } else {
            statement.setString(index, value.toString());
        }
    }

    /** 仅供内部逻辑重建结构化输入；API 响应默认不会返回该敏感字段。 */
    private AgentRun map(ResultSet resultSet) throws SQLException {
        try {
            Timestamp createdAt = resultSet.getTimestamp("created_at");
            Timestamp updatedAt = resultSet.getTimestamp("updated_at");
            String input = resultSet.getString("input_json");
            return new AgentRun(
                    resultSet.getLong("id"),
                    resultSet.getString("tenant_id"),
                    resultSet.getString("run_id"),
                    resultSet.getLong("agent_id"),
                    resultSet.getString("agent_version"),
                    resultSet.getString("user_id"),
                    resultSet.getString("user_task"),
                    resultSet.getString("task_type"),
                    input == null ? null : objectMapper.readTree(input),
                    resultSet.getObject("current_step_no", Integer.class),
                    AgentRunStatus.valueOf(resultSet.getString("status")),
                    createdAt == null ? null : createdAt.toLocalDateTime(),
                    updatedAt == null ? null : updatedAt.toLocalDateTime()
            );
        } catch (Exception exception) {
            throw new SQLException("Stored Agent Run input is invalid JSON.", exception);
        }
    }
}
