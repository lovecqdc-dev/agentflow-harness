-- Idempotent schema upgrades for existing PostgreSQL data volumes.
-- Run this file manually before rebuilding agentflow-api when deploying to an initialized environment.

-- Output Schema support was added after the initial Agent configuration table was already deployed.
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

-- Agent Run creation stores the original object-shaped input and tracks the latest persisted state transition.
ALTER TABLE agent_run ADD COLUMN IF NOT EXISTS input_json JSONB;
ALTER TABLE agent_run ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP DEFAULT NOW();

UPDATE agent_run
SET updated_at = COALESCE(updated_at, created_at, NOW())
WHERE updated_at IS NULL;
