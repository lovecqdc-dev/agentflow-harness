-- 已存在 PostgreSQL 数据卷使用的幂等数据库升级脚本。
-- 向已初始化环境部署时，应在重新构建 agentflow-api 前手动执行本文件。

-- 初始 Agent 配置表部署完成后新增 Output Schema 支持。
ALTER TABLE agent_config ADD COLUMN IF NOT EXISTS output_schema_id BIGINT;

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

CREATE INDEX IF NOT EXISTS idx_output_schema_tenant_enabled
ON output_schema (tenant_id, enabled);

-- Agent Run 创建流程保存原始对象类型输入，并记录最新持久化状态流转。
ALTER TABLE agent_run ADD COLUMN IF NOT EXISTS input_json JSONB;
ALTER TABLE agent_run ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP DEFAULT NOW();

UPDATE agent_run
SET updated_at = COALESCE(updated_at, created_at, NOW())
WHERE updated_at IS NULL;

-- Run 投递使用 PostgreSQL outbox，避免已提交的 QUEUED Run 在 Redis 故障期间丢失。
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

-- 对已有 QUEUED Run 执行一次补录；唯一约束保证重复执行升级脚本仍然幂等。
INSERT INTO run_dispatch_outbox
(tenant_id, run_id, event_type, status, attempt_count, next_attempt_at, created_at, updated_at)
SELECT tenant_id, run_id, 'RUN_QUEUED', 'PENDING', 0, NOW(), NOW(), NOW()
FROM agent_run
WHERE status = 'QUEUED'
ON CONFLICT (tenant_id, run_id, event_type) DO NOTHING;

-- Planner 持久化严格步骤类型、参数草稿、依赖关系和核心表时间字段。
ALTER TABLE agent_step ADD COLUMN IF NOT EXISTS step_type VARCHAR(32) NOT NULL DEFAULT 'TOOL';
ALTER TABLE agent_step ADD COLUMN IF NOT EXISTS input_json JSONB NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE agent_step ADD COLUMN IF NOT EXISTS depends_on JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE agent_step ADD COLUMN IF NOT EXISTS created_at TIMESTAMP DEFAULT NOW();
ALTER TABLE agent_step ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP DEFAULT NOW();
ALTER TABLE agent_step ADD COLUMN IF NOT EXISTS claim_token VARCHAR(64);
ALTER TABLE agent_step ADD COLUMN IF NOT EXISTS lease_expires_at TIMESTAMP;
ALTER TABLE agent_step ALTER COLUMN expected_output TYPE TEXT;

UPDATE agent_step
SET created_at = COALESCE(created_at, NOW()),
    updated_at = COALESCE(updated_at, created_at, NOW())
WHERE created_at IS NULL OR updated_at IS NULL;

CREATE INDEX IF NOT EXISTS idx_agent_step_tenant_run
ON agent_step (tenant_id, run_id, step_no);

-- Executor 使用确定性快照编号保存首次 AgentState，并为历史快照补齐兼容标识。
ALTER TABLE agent_state_snapshot ADD COLUMN IF NOT EXISTS snapshot_id VARCHAR(192);
ALTER TABLE agent_state_snapshot ADD COLUMN IF NOT EXISTS snapshot_version INT NOT NULL DEFAULT 1;

UPDATE agent_state_snapshot
SET snapshot_id = COALESCE(snapshot_id, 'legacy:' || id::text),
    snapshot_type = COALESCE(snapshot_type, 'LEGACY')
WHERE snapshot_id IS NULL OR snapshot_type IS NULL;

ALTER TABLE agent_state_snapshot ALTER COLUMN snapshot_id SET NOT NULL;
ALTER TABLE agent_state_snapshot ALTER COLUMN snapshot_type SET NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uk_agent_state_snapshot_identity
ON agent_state_snapshot (tenant_id, run_id, snapshot_id);

CREATE INDEX IF NOT EXISTS idx_agent_state_snapshot_tenant_run
ON agent_state_snapshot (tenant_id, run_id, created_at);

-- Tool Gateway 使用租户幂等键、尝试次数和有限租约防止重复调用及僵死领取。
ALTER TABLE tool_call_log ADD COLUMN IF NOT EXISTS attempt_no INT NOT NULL DEFAULT 1;
ALTER TABLE tool_call_log ADD COLUMN IF NOT EXISTS claim_token VARCHAR(64);
ALTER TABLE tool_call_log ADD COLUMN IF NOT EXISTS lease_expires_at TIMESTAMP;
ALTER TABLE tool_call_log ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP DEFAULT NOW();

WITH ranked_calls AS (
    SELECT id,
           ROW_NUMBER() OVER (
               PARTITION BY tenant_id, idempotency_key
               ORDER BY id
           ) AS duplicate_no
    FROM tool_call_log
)
UPDATE tool_call_log call
SET idempotency_key = 'legacy:' || call.id::text
FROM ranked_calls ranked
WHERE call.id = ranked.id
  AND (call.idempotency_key IS NULL OR ranked.duplicate_no > 1);

UPDATE tool_call_log
SET attempt_no = COALESCE(attempt_no, 1),
    updated_at = COALESCE(updated_at, created_at, NOW())
WHERE attempt_no IS NULL OR updated_at IS NULL;

ALTER TABLE tool_call_log ALTER COLUMN idempotency_key SET NOT NULL;
ALTER TABLE tool_call_log ALTER COLUMN attempt_no SET NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uk_tool_call_log_tenant_idempotency
ON tool_call_log (tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS idx_tool_call_log_tenant_run_step
ON tool_call_log (tenant_id, run_id, step_no, attempt_no);

-- Human Review 处理需要更新时间、每个 Tool Call 唯一审核单和租户状态列表索引。
ALTER TABLE human_review ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP DEFAULT NOW();

UPDATE human_review
SET updated_at = COALESCE(updated_at, reviewed_at, created_at, NOW())
WHERE updated_at IS NULL;

ALTER TABLE human_review ALTER COLUMN updated_at SET NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uk_human_review_tenant_tool_call
ON human_review (tenant_id, tool_call_id);

CREATE INDEX IF NOT EXISTS idx_human_review_tenant_status
ON human_review (tenant_id, review_status, created_at, id);
