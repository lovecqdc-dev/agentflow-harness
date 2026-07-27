CREATE EXTENSION IF NOT EXISTS vector;

-- 用户账户按租户隔离，只保存用于 API 认证的 BCrypt 密码哈希。
CREATE TABLE IF NOT EXISTS user_account (
    id BIGSERIAL PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    user_id VARCHAR(64) NOT NULL,
    username VARCHAR(128) NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    roles JSONB NOT NULL,
    status VARCHAR(32) NOT NULL,
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW(),
    UNIQUE (tenant_id, username),
    UNIQUE (user_id)
);

CREATE INDEX IF NOT EXISTS idx_user_account_tenant_username ON user_account (tenant_id, username);

INSERT INTO user_account
(tenant_id, user_id, username, password_hash, roles, status)
VALUES
('default', 'u001', 'admin', '$2a$10$YjVMvr8FKCSXBonMDcekoOJm28/AveNFHTfleYzWS/lBSkJkBmefC', '["SYSTEM_ADMIN"]'::jsonb, 'ACTIVE')
ON CONFLICT (tenant_id, username) DO NOTHING;

-- 可复用输出契约归租户所有，防止 Agent 选择其他租户的 Schema。
CREATE TABLE IF NOT EXISTS output_schema (
    id BIGSERIAL PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    schema_code VARCHAR(128) NOT NULL,
    schema_name VARCHAR(255) NOT NULL,
    description TEXT,
    schema_json JSONB NOT NULL,
    enabled BOOLEAN DEFAULT TRUE,
    version VARCHAR(32) NOT NULL,
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW(),
    UNIQUE (tenant_id, schema_code, version)
);

-- 支持按租户查询 Schema 列表，并在写入 Agent 配置前检查启用状态。
CREATE INDEX IF NOT EXISTS idx_output_schema_tenant_enabled ON output_schema (tenant_id, enabled);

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

-- 支持租户范围内的 Agent 列表和生命周期查询，避免扫描其他租户记录。
CREATE INDEX IF NOT EXISTS idx_agent_config_tenant_status ON agent_config (tenant_id, status);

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

-- 支持按租户查询 Tool Contract 列表，并为后续 Tool Gateway 提供启用状态检查。
CREATE INDEX IF NOT EXISTS idx_tool_config_tenant_enabled ON tool_config (tenant_id, enabled);

CREATE TABLE IF NOT EXISTS agent_tool_relation (
    id BIGSERIAL PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    agent_id BIGINT NOT NULL,
    tool_id BIGINT NOT NULL,
    enabled BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW(),
    UNIQUE (tenant_id, agent_id, tool_id)
);

CREATE INDEX IF NOT EXISTS idx_agent_tool_relation_tenant_agent
ON agent_tool_relation (tenant_id, agent_id, enabled);

CREATE TABLE IF NOT EXISTS agent_run (
    id BIGSERIAL PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    run_id VARCHAR(128) NOT NULL UNIQUE,
    agent_id BIGINT NOT NULL,
    agent_version VARCHAR(32) NOT NULL,
    user_id VARCHAR(64) NOT NULL,
    user_task TEXT NOT NULL,
    task_type VARCHAR(128),
    input_json JSONB,
    status VARCHAR(32) NOT NULL,
    current_step_no INT,
    final_output JSONB,
    failure_type VARCHAR(128),
    failure_reason TEXT,
    total_tokens INT DEFAULT 0,
    total_cost NUMERIC(12,6) DEFAULT 0,
    total_duration_ms BIGINT DEFAULT 0,
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW(),
    started_at TIMESTAMP,
    completed_at TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_agent_run_tenant_status ON agent_run (tenant_id, status);
CREATE INDEX IF NOT EXISTS idx_agent_run_run_id ON agent_run (run_id);

CREATE TABLE IF NOT EXISTS run_dispatch_outbox (
    id BIGSERIAL PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    run_id VARCHAR(128) NOT NULL,
    event_type VARCHAR(64) NOT NULL,
    status VARCHAR(32) NOT NULL,
    attempt_count INT DEFAULT 0,
    next_attempt_at TIMESTAMP DEFAULT NOW(),
    locked_at TIMESTAMP,
    dispatched_at TIMESTAMP,
    last_error VARCHAR(255),
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW(),
    UNIQUE (tenant_id, run_id, event_type)
);

CREATE INDEX IF NOT EXISTS idx_run_dispatch_outbox_due
ON run_dispatch_outbox (status, next_attempt_at);

CREATE TABLE IF NOT EXISTS agent_step (
    id BIGSERIAL PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    run_id VARCHAR(128) NOT NULL,
    step_no INT NOT NULL,
    step_type VARCHAR(32) NOT NULL,
    step_name VARCHAR(255) NOT NULL,
    tool_code VARCHAR(128),
    input_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    input_source TEXT,
    expected_output TEXT,
    depends_on JSONB NOT NULL DEFAULT '[]'::jsonb,
    required BOOLEAN DEFAULT TRUE,
    status VARCHAR(32) NOT NULL,
    retry_count INT DEFAULT 0,
    claim_token VARCHAR(64),
    lease_expires_at TIMESTAMP,
    started_at TIMESTAMP,
    completed_at TIMESTAMP,
    error_message TEXT,
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW(),
    UNIQUE (run_id, step_no)
);

-- Planner 和后续 Executor 始终按租户、Run、步骤顺序读取计划。
CREATE INDEX IF NOT EXISTS idx_agent_step_tenant_run
ON agent_step (tenant_id, run_id, step_no);

CREATE TABLE IF NOT EXISTS tool_call_log (
    id BIGSERIAL PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    run_id VARCHAR(128) NOT NULL,
    step_no INT,
    tool_code VARCHAR(128) NOT NULL,
    tool_version VARCHAR(32),
    idempotency_key VARCHAR(255) NOT NULL,
    attempt_no INT NOT NULL DEFAULT 1,
    claim_token VARCHAR(64),
    lease_expires_at TIMESTAMP,
    input_json JSONB,
    output_json JSONB,
    status VARCHAR(32) NOT NULL,
    risk_level VARCHAR(32),
    review_required BOOLEAN DEFAULT FALSE,
    duration_ms BIGINT,
    error_message TEXT,
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW(),
    UNIQUE (tenant_id, idempotency_key)
);
CREATE INDEX IF NOT EXISTS idx_tool_call_log_run ON tool_call_log (run_id);
CREATE INDEX IF NOT EXISTS idx_tool_call_log_tenant_run_step
ON tool_call_log (tenant_id, run_id, step_no, attempt_no);

CREATE TABLE IF NOT EXISTS agent_state_snapshot (
    id BIGSERIAL PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    run_id VARCHAR(128) NOT NULL,
    snapshot_id VARCHAR(192) NOT NULL,
    snapshot_version INT NOT NULL DEFAULT 1,
    step_no INT,
    snapshot_type VARCHAR(64) NOT NULL,
    state_json JSONB NOT NULL,
    created_at TIMESTAMP DEFAULT NOW(),
    UNIQUE (tenant_id, run_id, snapshot_id)
);
CREATE INDEX IF NOT EXISTS idx_agent_state_snapshot_run ON agent_state_snapshot (run_id);
CREATE INDEX IF NOT EXISTS idx_agent_state_snapshot_tenant_run
ON agent_state_snapshot (tenant_id, run_id, created_at);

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
CREATE INDEX IF NOT EXISTS idx_trace_span_run ON trace_span (run_id);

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
    updated_at TIMESTAMP DEFAULT NOW(),
    reviewed_at TIMESTAMP,
    UNIQUE (tenant_id, tool_call_id)
);

CREATE INDEX IF NOT EXISTS idx_human_review_tenant_status
ON human_review (tenant_id, review_status, created_at, id);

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
CREATE INDEX IF NOT EXISTS idx_audit_log_tenant_created ON audit_log (tenant_id, created_at);
