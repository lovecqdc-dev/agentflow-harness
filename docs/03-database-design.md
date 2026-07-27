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
| user_account | 用户账号 |
| output_schema | 可复用结构化输出契约 |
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

## 3. user_account

```sql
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

CREATE INDEX IF NOT EXISTS idx_user_account_tenant_username
ON user_account (tenant_id, username);
```

默认初始化账号：

```text
username: admin
password: Admin@123456
tenant_id: default
roles: ["SYSTEM_ADMIN"]
```

密码必须使用 BCrypt 哈希存储，不允许明文入库。

## 4. agent_config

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

CREATE INDEX IF NOT EXISTS idx_agent_config_tenant_status
ON agent_config (tenant_id, status);
```

当前 Agent 配置接口可选接受 `outputSchemaId`，并且只允许引用当前租户中启用的 `output_schema` 记录。Agent-Tool 关系由独立接口管理，创建或更新请求不接受 `toolIds` 或客户端传入的 `tenantId`。`tenant_id` 必须从当前认证上下文取得。

当前版本策略：创建时写入 `1.0.0`；本阶段保留版本字段和版本查询接口，但不创建新版本。发布后的配置不可直接修改，需先停用；完整版本演进将在 Agent Run 链路稳定后实现。

## 5. tool_config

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

CREATE INDEX IF NOT EXISTS idx_tool_config_tenant_enabled
ON tool_config (tenant_id, enabled);
```

当前 Tool Config CRUD 创建 `1.0.0` 版本，并允许修改已启用的契约字段；禁用后保留为不可修改的治理历史记录。`input_schema` 与 `output_schema` 必须为 JSON 对象。HIGH 和 CRITICAL 风险等级由后端强制标记 `need_human_review=true`，LOW 风险工具不得声明副作用；FILE_GENERATE 最低为 MEDIUM，HTTP_CALL、WRITE_DB、EMAIL_SEND 最低为 HIGH，DELETE_ACTION 必须为 CRITICAL。执行前的 Schema 校验、调用日志与 Tool Gateway 策略仍属于后续任务。

## 6. agent_tool_relation

```sql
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
```

关系记录由 Agent 和 Tool 的当前认证租户共同约束，不接受客户端 `tenant_id`。绑定只允许 DRAFT 或 DISABLED Agent 使用启用的 Tool；关系使用 `enabled` 逻辑停用，保留历史以支持审计和后续运行快照。

## 7. output_schema

```sql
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
```

Output Schema 是租户级的最终输出结构契约。当前阶段管理 JSON 对象形式的契约及其启用状态；已停用记录不可更新，但会保留给既有 Agent 引用与审计查询。`agent_config.output_schema_id` 是可空引用，创建和更新 Agent 时只接受同租户、启用的 Schema。实际 Agent 输出校验仍由后续 Runtime Structured Output 链路负责。

## 8. agent_run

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

CREATE INDEX IF NOT EXISTS idx_agent_run_tenant_status
ON agent_run (tenant_id, status);

CREATE INDEX IF NOT EXISTS idx_agent_run_run_id
ON agent_run (run_id);
```

当前 Agent Run 创建接口将用户任务和可选 JSON 对象输入持久化为运行快照，先记录 `CREATED`，再通过后端状态机在同一事务中推进到 `QUEUED`。创建请求只接受已发布的同租户 Agent；不会在 HTTP 请求中调用 Runtime、Planner 或 Executor。`input_json` 不写入创建审计、outbox 或最小状态 Trace，避免默认扩大敏感业务数据可见范围。

### 8.1 run_dispatch_outbox

```sql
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
```

outbox 与 `agent_run` 的 `QUEUED` 更新在同一 PostgreSQL 事务中提交，解决“数据库已提交但 Redis
写入失败”造成的任务丢失。发布器使用 `PENDING → PROCESSING → DISPATCHED` 投递状态；
`PROCESSING` 租约超时后允许其他 API 实例重新领取。Redis 发布成功但数据库确认前进程崩溃时可能
重复投递，因此消费端必须以 `runId` 幂等。`last_error` 只保存异常类型，不保存连接串或异常原文。

## 9. agent_step

```sql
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

CREATE INDEX IF NOT EXISTS idx_agent_step_tenant_run
ON agent_step (tenant_id, run_id, step_no);
```

Planner 仅将通过后端策略校验的结构化计划写入本表。`step_type` 当前为 `TOOL` 或
`SYNTHESIS`；`TOOL` 必须引用该 Agent 已绑定且启用的 `tool_code`，`SYNTHESIS` 不携带工具参数且
只能作为最后一步。`input_json` 保存待后续 Tool Gateway 再次校验的参数草稿，不代表参数已经获得
执行许可；`depends_on` 只允许引用更早的步骤编号。全部步骤、`PLAN_READY` 状态、Planner Trace 和
Audit 在同一事务提交。模型原始响应和 Prompt 不写入该表。

`claim_token` 和 `lease_expires_at` 当前用于 SYNTHESIS 的两阶段模型调用。准备事务将步骤推进为
`RUNNING` 并写入有限租约，模型在事务外执行，完成事务必须同时匹配租户、Run、步骤和
`claim_token`。租约过期后新执行者会增加 `retry_count` 并领取新 token，旧执行者只能回放数据库
状态，不能覆盖新结果。Tool 调用的适配器级租约仍保存在 `tool_call_log`，两者职责不混用。

## 10. tool_call_log

```sql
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

CREATE INDEX IF NOT EXISTS idx_tool_call_log_run
ON tool_call_log (run_id);

CREATE INDEX IF NOT EXISTS idx_tool_call_log_tenant_run_step
ON tool_call_log (tenant_id, run_id, step_no, attempt_no);
```

`idempotency_key` 使用 `{runId}:{stepNo}:{attemptNo}` 的确定性格式，并在租户内唯一。每次可重试失败
增加 `attempt_no`，总尝试次数不得超过 Tool Contract 的 `retry_count + 1`。适配器执行前，
Tool Gateway 先写入 `EXECUTING`、`claim_token` 和有限 `lease_expires_at`；只有幂等 Tool 才允许
在租约过期后使用相同幂等键恢复。完成事务必须校验 `claim_token`，防止旧执行者覆盖新结果。

本表允许保存经过契约校验的工具输入和输出，Trace、Audit 与 AgentState 只保存 Tool Call 引用、
状态和稳定失败码，不复制原始值。已有数据由升级脚本补为 `legacy:{id}` 幂等键，并补齐尝试次数和
更新时间；重复执行升级脚本不会重复修改数据。

## 11. agent_state_snapshot

```sql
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

CREATE INDEX IF NOT EXISTS idx_agent_state_snapshot_run
ON agent_state_snapshot (run_id);

CREATE INDEX IF NOT EXISTS idx_agent_state_snapshot_tenant_run
ON agent_state_snapshot (tenant_id, run_id, created_at);
```

AgentState 快照是不可变事实记录。`snapshot_id` 在一个 Run 内具有确定性语义，首次 Executor 快照
使用 `{runId}:EXECUTION_STARTED`，Tool 步骤使用
`{runId}:STEP:{stepNo}:ATTEMPT:{attemptNo}:{outcome}`，配合唯一约束防止重复消息产生重复状态；
历史记录由升级脚本补为 `legacy:{id}`。`snapshot_version` 是状态 JSON 契约版本，不是数据库行版本。
历史 `schemaVersion=1.0/snapshot_version=1` 保持不变；新增 `canceledStepNos` 后，新快照使用
`schemaVersion=1.1/snapshot_version=2`，读取方必须按行版本兼容旧快照。

快照保存 Run 状态和 READY、RUNNING、PENDING、WAITING_REVIEW、FAILED_RETRYABLE、SUCCEEDED、
FAILED_TERMINAL、CANCELED 步骤编号；`canceledStepNos` 防止取消后的步骤从状态证据中消失。输出
索引只保存 `toolCallId` 和状态，不复制用户任务、Prompt、工具参数、原始输出或凭据。Tool Gateway
在适配器前保存 `STEP_STARTED`，完成后保存结果快照；等待审核、治理拒绝、恢复和取消也在各自
状态事务中保存快照、Trace 和 Audit。

Run 取消不新增数据库表。Runtime 先锁活动 `tool_call_log`，再锁 `agent_run` 和步骤，以保持与
Tool 完成事务一致的锁顺序；未完成步骤改为 `CANCELED`，活动 Tool Call 改为
`FAILED_TERMINAL/RUN_CANCELED` 并清除 claim 和租约，待审核记录改为 `CANCELED`。Run 最终保存
`failure_type=canceled`、`failure_reason=RUN_CANCELED` 和 `completed_at`。已经成功或已经终态失败
的步骤和调用保留原始历史事实。

## 12. trace_span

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

## 13. human_review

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
    updated_at TIMESTAMP DEFAULT NOW(),
    reviewed_at TIMESTAMP,
    UNIQUE (tenant_id, tool_call_id)
);

CREATE INDEX IF NOT EXISTS idx_human_review_tenant_status
ON human_review (tenant_id, review_status, created_at, id);
```

当前 Tool Gateway 在把高风险调用推进到 `WAITING_REVIEW` 的同一事务中创建一条 `PENDING`
审核单。每个 `tenant_id + tool_call_id` 只允许一条审核单，避免重复消费生成多份可相互冲突的
结论。`review_content` 只保存 Tool 编码、版本、风险、是否有副作用和尝试次数等治理元数据，
不复制用户任务、Prompt、凭据或原始 Tool 输入。

审核通过时，审核单变为 `APPROVED`，Tool Call 变为 `REVIEW_APPROVED`，步骤恢复为 `READY`，
Run 恢复为 `RUNNING`；真正执行仍由 outbox 和 Redis 异步链重新进入 Tool Gateway 后领取
`EXECUTING` 租约。审核驳回时，审核单和 Tool Call 分别进入 `REJECTED`、`REVIEW_REJECTED`，
步骤和 Run 原子进入 `FAILED_TERMINAL`、`FAILED`，不会创建执行 claim。两条路径都在同一
PostgreSQL 事务中保存 AgentState、Trace 和 Audit。

## 14. eval_dataset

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

## 15. eval_case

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

## 16. eval_task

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

## 17. eval_result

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

## 18. memory_record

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

## 19. audit_log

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

## 20. 后续可新增表

后续版本可新增：

1. role；
2. permission；
3. user_role_relation；
4. tenant；
5. prompt_version；
6. model_config；
7. file_object；
8. document_chunk；
9. report_file；
10. system_config。
