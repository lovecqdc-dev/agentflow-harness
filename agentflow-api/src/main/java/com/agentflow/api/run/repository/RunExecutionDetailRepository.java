package com.agentflow.api.run.repository;

import com.agentflow.api.run.dto.AgentStateSnapshotResponse;
import com.agentflow.api.run.dto.AgentStepResponse;
import com.agentflow.api.run.dto.ToolCallResponse;
import com.agentflow.api.run.dto.TraceSpanResponse;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.LocalDateTime;
import java.util.List;

/**
 * 读取一个租户 Run 的执行明细投影。
 *
 * <p>每条 SQL 同时携带 tenant_id 和 run_id。Repository 只选择允许公开的列，避免先读取原始
 * Tool 输入输出、幂等键、claim token 或 Trace input 后再依赖上层过滤。</p>
 */
@Repository
public class RunExecutionDetailRepository {
    private static final int MAX_STATE_JSON_LENGTH = 100_000;
    private static final int MAX_TRACE_METADATA_LENGTH = 20_000;
    private static final int MAX_FAILURE_REASON_LENGTH = 512;

    private final JdbcTemplate jdbcTemplate;
    private final ObjectMapper objectMapper;

    /** 注入 JDBC 查询入口和统一 JSON 解析器。 */
    public RunExecutionDetailRepository(JdbcTemplate jdbcTemplate, ObjectMapper objectMapper) {
        this.jdbcTemplate = jdbcTemplate;
        this.objectMapper = objectMapper;
    }

    /** 按步骤编号返回当前租户 Run 的调度元数据页。 */
    public List<AgentStepResponse> findSteps(String tenantId, String runId, int limit, int offset) {
        return jdbcTemplate.query(
                """
                SELECT step_no, step_type, step_name, tool_code, depends_on, required,
                       status, retry_count, error_message, started_at, completed_at,
                       created_at, updated_at
                FROM agent_step
                WHERE tenant_id = ? AND run_id = ?
                ORDER BY step_no
                LIMIT ? OFFSET ?
                """,
                (resultSet, rowNum) -> mapStep(resultSet),
                tenantId, runId, limit, offset
        );
    }

    /** 统计当前租户 Run 的步骤总数。 */
    public long countSteps(String tenantId, String runId) {
        return count(
                "SELECT COUNT(*) FROM agent_step WHERE tenant_id = ? AND run_id = ?",
                tenantId,
                runId
        );
    }

    /** 按步骤和尝试编号返回 Tool Call 元数据页，不选择 input_json 或 output_json。 */
    public List<ToolCallResponse> findToolCalls(String tenantId, String runId, int limit, int offset) {
        return jdbcTemplate.query(
                """
                SELECT id, step_no, tool_code, tool_version, attempt_no, status,
                       risk_level, review_required, duration_ms, error_message,
                       created_at, updated_at
                FROM tool_call_log
                WHERE tenant_id = ? AND run_id = ?
                ORDER BY step_no, attempt_no, id
                LIMIT ? OFFSET ?
                """,
                (resultSet, rowNum) -> mapToolCall(resultSet),
                tenantId, runId, limit, offset
        );
    }

    /** 统计当前租户 Run 的 Tool Call 总数。 */
    public long countToolCalls(String tenantId, String runId) {
        return count(
                "SELECT COUNT(*) FROM tool_call_log WHERE tenant_id = ? AND run_id = ?",
                tenantId,
                runId
        );
    }

    /** 按创建顺序返回不可变 AgentState 快照页。 */
    public List<AgentStateSnapshotResponse> findStateSnapshots(
            String tenantId, String runId, int limit, int offset) {
        return jdbcTemplate.query(
                """
                SELECT snapshot_id, snapshot_version, step_no, snapshot_type,
                       state_json, created_at, id
                FROM agent_state_snapshot
                WHERE tenant_id = ? AND run_id = ?
                ORDER BY created_at, id
                LIMIT ? OFFSET ?
                """,
                (resultSet, rowNum) -> mapStateSnapshot(resultSet),
                tenantId, runId, limit, offset
        );
    }

    /** 统计当前租户 Run 的 AgentState 快照总数。 */
    public long countStateSnapshots(String tenantId, String runId) {
        return count(
                "SELECT COUNT(*) FROM agent_state_snapshot WHERE tenant_id = ? AND run_id = ?",
                tenantId,
                runId
        );
    }

    /** 按创建顺序返回 Trace 时间线页，刻意不选择 input_json。 */
    public List<TraceSpanResponse> findTraces(String tenantId, String runId, int limit, int offset) {
        return jdbcTemplate.query(
                """
                SELECT span_id, parent_span_id, span_type, span_name, output_json,
                       status, duration_ms, error_message, created_at, id
                FROM trace_span
                WHERE tenant_id = ? AND run_id = ?
                ORDER BY created_at, id
                LIMIT ? OFFSET ?
                """,
                (resultSet, rowNum) -> mapTrace(resultSet),
                tenantId, runId, limit, offset
        );
    }

    /** 统计当前租户 Run 的 Trace Span 总数。 */
    public long countTraces(String tenantId, String runId) {
        return count(
                "SELECT COUNT(*) FROM trace_span WHERE tenant_id = ? AND run_id = ?",
                tenantId,
                runId
        );
    }

    /**
     * 执行由本类源码声明的固定计数 SQL，tenantId 和 runId 始终通过 JDBC 参数绑定。
     * 调用点分别写出完整 SQL，便于代码审查确认不存在来自请求参数的表名或 SQL 片段。
     */
    private long count(String sql, String tenantId, String runId) {
        Long count = jdbcTemplate.queryForObject(
                sql,
                Long.class,
                tenantId,
                runId
        );
        return count == null ? 0 : count;
    }

    /** 将步骤行映射为不含 input_json、input_source 和 expected_output 的安全响应。 */
    private AgentStepResponse mapStep(ResultSet resultSet) throws SQLException {
        return new AgentStepResponse(
                resultSet.getInt("step_no"),
                resultSet.getString("step_type"),
                resultSet.getString("step_name"),
                resultSet.getString("tool_code"),
                parseJsonArray(resultSet.getString("depends_on"), "Agent Step dependencies"),
                resultSet.getBoolean("required"),
                resultSet.getString("status"),
                resultSet.getInt("retry_count"),
                sanitizeFailureReason(resultSet.getString("error_message")),
                localDateTime(resultSet, "started_at"),
                localDateTime(resultSet, "completed_at"),
                localDateTime(resultSet, "created_at"),
                localDateTime(resultSet, "updated_at")
        );
    }

    /** 将 Tool Call 行映射为治理元数据，不读取原始参数、结果和内部领取字段。 */
    private ToolCallResponse mapToolCall(ResultSet resultSet) throws SQLException {
        return new ToolCallResponse(
                resultSet.getLong("id"),
                nullableInteger(resultSet, "step_no"),
                resultSet.getString("tool_code"),
                resultSet.getString("tool_version"),
                resultSet.getInt("attempt_no"),
                resultSet.getString("status"),
                resultSet.getString("risk_level"),
                resultSet.getBoolean("review_required"),
                nullableLong(resultSet, "duration_ms"),
                sanitizeFailureReason(resultSet.getString("error_message")),
                localDateTime(resultSet, "created_at"),
                localDateTime(resultSet, "updated_at")
        );
    }

    /** 解析 Runtime 保证不含原始业务值的 AgentState JSON 对象。 */
    private AgentStateSnapshotResponse mapStateSnapshot(ResultSet resultSet) throws SQLException {
        return new AgentStateSnapshotResponse(
                resultSet.getString("snapshot_id"),
                resultSet.getInt("snapshot_version"),
                nullableInteger(resultSet, "step_no"),
                resultSet.getString("snapshot_type"),
                parseJsonObject(
                        resultSet.getString("state_json"),
                        "AgentState",
                        MAX_STATE_JSON_LENGTH
                ),
                localDateTime(resultSet, "created_at")
        );
    }

    /** 映射不含 input_json 的 Trace，并把 output_json 作为受控 metadata 返回。 */
    private TraceSpanResponse mapTrace(ResultSet resultSet) throws SQLException {
        return new TraceSpanResponse(
                resultSet.getString("span_id"),
                resultSet.getString("parent_span_id"),
                resultSet.getString("span_type"),
                resultSet.getString("span_name"),
                resultSet.getString("status"),
                nullableLong(resultSet, "duration_ms"),
                sanitizeFailureReason(resultSet.getString("error_message")),
                parseNullableJsonObject(
                        resultSet.getString("output_json"),
                        "Trace metadata",
                        MAX_TRACE_METADATA_LENGTH
                ),
                localDateTime(resultSet, "created_at")
        );
    }

    /** 解析必须为数组的步骤依赖，拒绝损坏的历史数据。 */
    private JsonNode parseJsonArray(String value, String fieldName) throws SQLException {
        JsonNode parsed = parseJson(value, fieldName, MAX_TRACE_METADATA_LENGTH);
        if (!parsed.isArray()) {
            throw new SQLException(fieldName + " must be a JSON array.");
        }
        return parsed;
    }

    /** 解析必须为对象的 JSON 字段，避免向客户端返回字符串形式的嵌套 JSON。 */
    private JsonNode parseJsonObject(String value, String fieldName, int maxLength) throws SQLException {
        JsonNode parsed = parseJson(value, fieldName, maxLength);
        if (!parsed.isObject()) {
            throw new SQLException(fieldName + " must be a JSON object.");
        }
        return parsed;
    }

    /** 允许 Trace metadata 为 null，其余值仍必须是大小受限的 JSON 对象。 */
    private JsonNode parseNullableJsonObject(String value, String fieldName, int maxLength) throws SQLException {
        return value == null ? null : parseJsonObject(value, fieldName, maxLength);
    }

    /** 在解析前限制持久化 JSON 长度，防止异常历史记录形成超大管理端响应。 */
    private JsonNode parseJson(String value, String fieldName, int maxLength) throws SQLException {
        if (value == null || value.length() > maxLength) {
            throw new SQLException(fieldName + " is missing or exceeds the safe response limit.");
        }
        try {
            return objectMapper.readTree(value);
        } catch (Exception exception) {
            throw new SQLException(fieldName + " is invalid JSON.", exception);
        }
    }

    /** 读取可空整数，避免 JDBC 的原始 0 值掩盖数据库 NULL。 */
    private Integer nullableInteger(ResultSet resultSet, String column) throws SQLException {
        int value = resultSet.getInt(column);
        return resultSet.wasNull() ? null : value;
    }

    /** 读取可空长整数，适用于 duration_ms 等尚未完成时为空的字段。 */
    private Long nullableLong(ResultSet resultSet, String column) throws SQLException {
        long value = resultSet.getLong(column);
        return resultSet.wasNull() ? null : value;
    }

    /** 将 JDBC Timestamp 转为项目现有响应使用的 LocalDateTime。 */
    private LocalDateTime localDateTime(ResultSet resultSet, String column) throws SQLException {
        Timestamp timestamp = resultSet.getTimestamp(column);
        return timestamp == null ? null : timestamp.toLocalDateTime();
    }

    /** 限制历史错误文本长度并移除控制字符，当前 Runtime 正常只写入稳定原因码。 */
    private String sanitizeFailureReason(String value) {
        if (value == null) {
            return null;
        }
        String sanitized = value.replaceAll("\\p{Cntrl}", " ");
        return sanitized.length() <= MAX_FAILURE_REASON_LENGTH
                ? sanitized
                : sanitized.substring(0, MAX_FAILURE_REASON_LENGTH);
    }
}
