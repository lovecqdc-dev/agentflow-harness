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
