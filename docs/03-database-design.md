# AgentFlow 数据库设计

## 1. 设计原则

1. 使用 PostgreSQL 作为主数据库；
2. 使用 JSONB 存储动态结构，例如 Schema、Trace input/output、AgentState；
3. 所有核心业务表必须包含 `tenant_id`；
4. 所有核心表必须包含 `created_at`；
5. 状态字段使用明确枚举；
6. 历史 Run 必须保留 Agent 版本和 Tool 版本；
7. Redis 不作为事实源；
8. 删除优先使用逻辑删除或状态停用。

## 2. 核心表清单

| 表名 | 说明 |
|---|---|
| agent_config | Agent 配置 |
| tool_config | 工具配置 |
| agent_tool_relation | Agent 与 Tool 绑定关系 |
| agent_run | Agent 运行任务 |
| agent_step | Agent 执行步骤 |
| tool_call_log | 工具调用日志 |
| agent_state_snapshot | AgentState 快照 |
| trace_span | Trace 执行链路 |
| human_review | 人工审核 |
| eval_dataset | 评测数据集 |
| eval_case | 评测样本 |
| eval_task | 评测任务 |
| eval_result | 评测结果 |
| memory_record | 记忆记录 |
| audit_log | 审计日志 |

## 3. agent_config

```sql
CREATE TABLE IF NOT EXISTS agent_config (
    id BIGSERIAL PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    agent_code VARCHAR(128) NOT NULL,
    agent_name VARCHAR(255) NOT NULL,
    description TEXT,
    system_prompt TEXT NOT NULL,
    model_provider VARCHAR(64) NOT NULL,
    model_name VARCHAR(128) NOT NULL,
    output_schema_id BIGINT,
    memory_enabled BOOLEAN DEFAULT FALSE,
    human_review_enabled BOOLEAN DEFAULT FALSE,
    max_steps INT DEFAULT 8,
    retry_policy JSONB,
    status VARCHAR(32) NOT NULL,
    version VARCHAR(32) NOT NULL,
    created_by VARCHAR(64),
    created_at TIMESTAMP DEFAULT NOW(),
    updated_by VARCHAR(64),
    updated_at TIMESTAMP DEFAULT NOW(),
    UNIQUE (tenant_id, agent_code, version)
);
```

## 4. tool_config

```sql
CREATE TABLE IF NOT EXISTS tool_config (
    id BIGSERIAL PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    tool_code VARCHAR(128) NOT NULL,
    tool_name VARCHAR(255) NOT NULL,
    description TEXT,
    tool_type VARCHAR(64) NOT NULL,
    input_schema JSONB NOT NULL,
    output_schema JSONB NOT NULL,
    risk_level VARCHAR(32) NOT NULL,
    timeout_seconds INT DEFAULT 30,
    retry_count INT DEFAULT 0,
    need_human_review BOOLEAN DEFAULT FALSE,
    idempotent BOOLEAN DEFAULT TRUE,
    side_effect BOOLEAN DEFAULT FALSE,
    enabled BOOLEAN DEFAULT TRUE,
    version VARCHAR(32) NOT NULL,
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW(),
    UNIQUE (tenant_id, tool_code, version)
);
```

## 5. agent_tool_relation

```sql
CREATE TABLE IF NOT EXISTS agent_tool_relation (
    id BIGSERIAL PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    agent_id BIGINT NOT NULL,
    tool_id BIGINT NOT NULL,
    enabled BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT NOW()
);
```

## 6. agent_run

```sql
CREATE TABLE IF NOT EXISTS agent_run (
    id BIGSERIAL PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    run_id VARCHAR(128) NOT NULL UNIQUE,
    agent_id BIGINT NOT NULL,
    agent_version VARCHAR(32) NOT NULL,
    user_id VARCHAR(64) NOT NULL,
    user_task TEXT NOT NULL,
    task_type VARCHAR(128),
    status VARCHAR(32) NOT NULL,
    current_step_no INT,
    final_output JSONB,
    failure_type VARCHAR(128),
    failure_reason TEXT,
    total_tokens INT DEFAULT 0,
    total_cost NUMERIC(12,6) DEFAULT 0,
    total_duration_ms BIGINT DEFAULT 0,
    created_at TIMESTAMP DEFAULT NOW(),
    started_at TIMESTAMP,
    completed_at TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_agent_run_tenant_status
ON agent_run (tenant_id, status);

CREATE INDEX IF NOT EXISTS idx_agent_run_run_id
ON agent_run (run_id);
```

## 7. agent_step

```sql
CREATE TABLE IF NOT EXISTS agent_step (
    id BIGSERIAL PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    run_id VARCHAR(128) NOT NULL,
    step_no INT NOT NULL,
    step_name VARCHAR(255) NOT NULL,
    tool_code VARCHAR(128),
    input_source TEXT,
    expected_output VARCHAR(255),
    required BOOLEAN DEFAULT TRUE,
    status VARCHAR(32) NOT NULL,
    retry_count INT DEFAULT 0,
    started_at TIMESTAMP,
    completed_at TIMESTAMP,
    error_message TEXT,
    UNIQUE (run_id, step_no)
);
```

## 8. tool_call_log

```sql
CREATE TABLE IF NOT EXISTS tool_call_log (
    id BIGSERIAL PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    run_id VARCHAR(128) NOT NULL,
    step_no INT,
    tool_code VARCHAR(128) NOT NULL,
    tool_version VARCHAR(32),
    idempotency_key VARCHAR(255),
    input_json JSONB,
    output_json JSONB,
    status VARCHAR(32) NOT NULL,
    risk_level VARCHAR(32),
    review_required BOOLEAN DEFAULT FALSE,
    duration_ms BIGINT,
    error_message TEXT,
    created_at TIMESTAMP DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_tool_call_log_run
ON tool_call_log (run_id);
```

## 9. agent_state_snapshot

```sql
CREATE TABLE IF NOT EXISTS agent_state_snapshot (
    id BIGSERIAL PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    run_id VARCHAR(128) NOT NULL,
    step_no INT,
    snapshot_type VARCHAR(64),
    state_json JSONB NOT NULL,
    created_at TIMESTAMP DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_agent_state_snapshot_run
ON agent_state_snapshot (run_id);
```

## 10. trace_span

```sql
CREATE TABLE IF NOT EXISTS trace_span (
    id BIGSERIAL PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    run_id VARCHAR(128) NOT NULL,
    span_id VARCHAR(128) NOT NULL,
    parent_span_id VARCHAR(128),
    span_type VARCHAR(64) NOT NULL,
    span_name VARCHAR(255) NOT NULL,
    input_json JSONB,
    output_json JSONB,
    status VARCHAR(32) NOT NULL,
    duration_ms BIGINT,
    error_message TEXT,
    created_at TIMESTAMP DEFAULT NOW(),
    UNIQUE (run_id, span_id)
);

CREATE INDEX IF NOT EXISTS idx_trace_span_run
ON trace_span (run_id);
```

## 11. human_review

```sql
CREATE TABLE IF NOT EXISTS human_review (
    id BIGSERIAL PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    run_id VARCHAR(128) NOT NULL,
    step_no INT,
    tool_call_id BIGINT,
    review_type VARCHAR(64) NOT NULL,
    review_status VARCHAR(32) NOT NULL,
    review_content JSONB,
    review_result JSONB,
    reviewer_id VARCHAR(64),
    review_comment TEXT,
    created_at TIMESTAMP DEFAULT NOW(),
    reviewed_at TIMESTAMP
);
```

## 12. eval_dataset

```sql
CREATE TABLE IF NOT EXISTS eval_dataset (
    id BIGSERIAL PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    dataset_name VARCHAR(255) NOT NULL,
    description TEXT,
    task_type VARCHAR(128),
    status VARCHAR(32) NOT NULL,
    created_by VARCHAR(64),
    created_at TIMESTAMP DEFAULT NOW()
);
```

## 13. eval_case

```sql
CREATE TABLE IF NOT EXISTS eval_case (
    id BIGSERIAL PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    dataset_id BIGINT NOT NULL,
    case_no VARCHAR(64),
    input_task TEXT NOT NULL,
    expected_tools JSONB,
    expected_output JSONB,
    expected_evidence JSONB,
    metadata JSONB,
    enabled BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT NOW()
);
```

## 14. eval_task

```sql
CREATE TABLE IF NOT EXISTS eval_task (
    id BIGSERIAL PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    eval_task_id VARCHAR(128) NOT NULL UNIQUE,
    dataset_id BIGINT NOT NULL,
    agent_id BIGINT NOT NULL,
    agent_version VARCHAR(32),
    status VARCHAR(32) NOT NULL,
    total_cases INT DEFAULT 0,
    completed_cases INT DEFAULT 0,
    average_score NUMERIC(5,2),
    created_at TIMESTAMP DEFAULT NOW(),
    completed_at TIMESTAMP
);
```

## 15. eval_result

```sql
CREATE TABLE IF NOT EXISTS eval_result (
    id BIGSERIAL PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    eval_task_id VARCHAR(128) NOT NULL,
    run_id VARCHAR(128),
    case_id BIGINT NOT NULL,
    task_success_score NUMERIC(5,2),
    tool_selection_score NUMERIC(5,2),
    tool_argument_score NUMERIC(5,2),
    schema_valid_score NUMERIC(5,2),
    evidence_score NUMERIC(5,2),
    hallucination_score NUMERIC(5,2),
    total_score NUMERIC(5,2),
    diagnosis_json JSONB,
    created_at TIMESTAMP DEFAULT NOW()
);
```

## 16. memory_record

```sql
CREATE TABLE IF NOT EXISTS memory_record (
    id BIGSERIAL PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    user_id VARCHAR(64),
    agent_id BIGINT,
    memory_type VARCHAR(64) NOT NULL,
    scope VARCHAR(64),
    content TEXT NOT NULL,
    source VARCHAR(128),
    source_run_id VARCHAR(128),
    relevance_tags JSONB,
    expire_time TIMESTAMP,
    enabled BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW()
);
```

## 17. audit_log

```sql
CREATE TABLE IF NOT EXISTS audit_log (
    id BIGSERIAL PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    user_id VARCHAR(64),
    action VARCHAR(128) NOT NULL,
    resource_type VARCHAR(64),
    resource_id VARCHAR(128),
    ip_address VARCHAR(64),
    user_agent TEXT,
    request_params JSONB,
    result VARCHAR(32),
    risk_level VARCHAR(32),
    created_at TIMESTAMP DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_audit_log_tenant_created
ON audit_log (tenant_id, created_at);
```

## 18. 后续可新增表

后续版本可新增：

1. user_account；
2. role；
3. permission；
4. user_role_relation；
5. tenant；
6. output_schema；
7. prompt_version；
8. model_config；
9. file_object；
10. document_chunk；
11. report_file；
12. system_config。
