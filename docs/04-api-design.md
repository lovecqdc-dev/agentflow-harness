# AgentFlow API 设计

## 1. API 设计原则

1. 所有业务接口统一以 `/api` 开头；
2. Runtime 内部接口统一以 `/runtime` 开头；
3. 所有 API 返回统一响应结构；
4. 所有写操作必须鉴权；
5. 所有查询必须带租户上下文；
6. 长任务不使用同步阻塞方式；
7. Agent Run 创建后返回 runId；
8. 前端通过轮询或 SSE 查询运行状态。

## 2. 统一响应格式

```json
{
  "code": "0",
  "message": "success",
  "data": {},
  "traceId": "optional"
}
```

错误示例：

```json
{
  "code": "VALIDATION_ERROR",
  "message": "参数校验失败",
  "data": null,
  "traceId": "optional"
}
```

## 3. 通用错误码

| code | 说明 |
|---|---|
| 0 | 成功 |
| VALIDATION_ERROR | 参数校验失败 |
| UNAUTHORIZED | 未登录 |
| FORBIDDEN | 无权限 |
| NOT_FOUND | 资源不存在 |
| TENANT_REQUIRED | 缺少租户 |
| INTERNAL_ERROR | 系统异常 |
| TOOL_NOT_FOUND | 工具不存在 |
| PERMISSION_DENIED | 工具权限不足 |
| SCHEMA_INVALID | Schema 校验失败 |
| RUN_STATUS_INVALID | 任务状态不允许操作 |
| REVIEW_REQUIRED | 需要人工审核 |

## 4. 健康检查

```text
GET /api/health
```

响应：

```json
{
  "code": "0",
  "message": "success",
  "data": {
    "service": "agentflow-api",
    "status": "UP"
  }
}
```

Runtime：

```text
GET /health
```

## 5. 登录认证接口

```text
POST /api/auth/login
GET  /api/auth/me
POST /api/auth/logout
```

当前已实现：

```text
POST /api/auth/login
GET  /api/auth/me
```

`POST /api/auth/logout` 预留，尚未实现。除 `/api/health`、`/actuator/**`、`/api/auth/login` 外，`/api/**` 默认需要 Bearer JWT。

登录请求：

```json
{
  "username": "admin",
  "password": "Admin@123456"
}
```

登录响应：

```json
{
  "code": "0",
  "message": "success",
  "data": {
    "token": "jwt_token",
    "user": {
      "userId": "u001",
      "username": "admin",
      "tenantId": "default",
      "roles": ["SYSTEM_ADMIN"]
    }
  },
  "traceId": null
}
```

当前用户响应：

```json
{
  "code": "0",
  "message": "success",
  "data": {
    "userId": "u001",
    "username": "admin",
    "tenantId": "default",
    "roles": ["SYSTEM_ADMIN"]
  },
  "traceId": null
}
```

认证失败响应：

```json
{
  "code": "UNAUTHORIZED",
  "message": "Invalid username or password.",
  "data": null,
  "traceId": null
}
```

## 6. Agent 配置接口

```text
POST   /api/agents
GET    /api/agents
GET    /api/agents/{id}
PUT    /api/agents/{id}
POST   /api/agents/{id}/publish
POST   /api/agents/{id}/disable
POST   /api/agents/{id}/archive
GET    /api/agents/{id}/versions
```

创建 Agent 请求：

```json
{
  "agentCode": "policy_application_agent",
  "agentName": "政策申报分析 Agent",
  "description": "用于分析企业是否符合政策申报条件",
  "systemPrompt": "你是一个企业政策申报分析助手，必须基于工具结果和引用证据给出判断。",
  "modelProvider": "deepseek",
  "modelName": "deepseek-chat",
  "outputSchemaId": 1,
  "memoryEnabled": true,
  "humanReviewEnabled": true,
  "maxSteps": 8
}
```

Agent 状态：

```text
DRAFT
TESTING
PUBLISHED
DISABLED
ARCHIVED
```

当前已实现：创建、分页列表、详情、更新、发布、停用、归档和版本查询。所有接口都要求 Bearer JWT，`tenantId` 从 JWT 当前用户上下文取得，客户端不得传入该字段。

列表接口支持 `page`（默认 `0`）和 `size`（默认 `20`，最大 `100`），返回：

```json
{
  "code": "0",
  "message": "success",
  "data": {
    "items": [],
    "page": 0,
    "size": 20,
    "total": 0
  },
  "traceId": null
}
```

创建时固定为 `DRAFT` 和版本 `1.0.0`。更新请求不接受 `agentCode` 或 `status`，仅允许修改 `DRAFT`、`DISABLED` 的配置；已发布版本不可直接修改。当前允许 `DRAFT` 或 `DISABLED` 发布、`PUBLISHED` 停用、未归档版本归档。跨租户 ID 一律返回 `NOT_FOUND`，并写失败审计记录。

`outputSchemaId` 是创建和更新 Agent 时的可选字段；提供时必须引用当前租户内启用的 Output Schema，跨租户、缺失或已停用的 ID 均被拒绝并写失败审计。`toolIds`、新版本创建和 `TESTING` 状态流转仍由后续 Agent-Tool 或 Agent Run 链路任务实现。

## 7. Tool 配置接口

```text
POST   /api/tools
GET    /api/tools
GET    /api/tools/{id}
PUT    /api/tools/{id}
POST   /api/tools/{id}/disable
```

当前接口仅管理 Tool Contract，不执行工具。`POST /api/tools/{id}/test` 由后续 Tool Gateway 实现，`GET /api/tools/{id}/calls` 由 Tool Call Log 与 Trace 任务实现。

创建 Tool 请求：

```json
{
  "toolCode": "condition_match_tool",
  "toolName": "条件匹配工具",
  "description": "根据政策条件和企业资料进行逐项匹配",
  "toolType": "RULE_CHECK",
  "inputSchema": {
    "type": "object",
    "required": ["policyConditions", "companyProfile"]
  },
  "outputSchema": {
    "type": "object",
    "required": ["conditionResults", "overallStatus"]
  },
  "riskLevel": "LOW",
  "timeoutSeconds": 10,
  "retryCount": 1,
  "needHumanReview": false,
  "idempotent": true,
  "sideEffect": false
}
```

Tool 类型：

```text
RETRIEVAL
READ_DB
RULE_CHECK
FILE_GENERATE
HTTP_CALL
WRITE_DB
EMAIL_SEND
DELETE_ACTION
HUMAN_REVIEW
```

风险等级：

```text
LOW
MEDIUM
HIGH
CRITICAL
```

当前风险约束：HIGH、CRITICAL 工具会由后端强制设置 `needHumanReview=true`；LOW 工具不能声明 `sideEffect=true`。FILE_GENERATE 最低为 MEDIUM，HTTP_CALL、WRITE_DB、EMAIL_SEND 最低为 HIGH，DELETE_ACTION 必须为 CRITICAL。禁用是逻辑停用，禁用后的 Tool Contract 不可更新。

## 8. Agent-Tool 绑定接口

```text
POST /api/agents/{agentId}/tools
GET  /api/agents/{agentId}/tools
POST /api/agents/{agentId}/tools/{toolId}/enable
POST /api/agents/{agentId}/tools/{toolId}/disable
```

创建绑定请求：

```json
{
  "toolId": 1
}
```

绑定只管理 Agent 可用 Tool Contract，不调用工具。Agent 必须处于 DRAFT 或 DISABLED，Tool 必须启用；跨租户 Agent、Tool 或关系一律返回 `NOT_FOUND` 并写失败审计。

## 9. Output Schema 接口

```text
POST   /api/output-schemas
GET    /api/output-schemas
GET    /api/output-schemas/{id}
PUT    /api/output-schemas/{id}
POST   /api/output-schemas/{id}/disable
```

创建请求：

```json
{
  "schemaCode": "policy_analysis_result",
  "schemaName": "政策分析结果",
  "description": "政策申报分析 Agent 的最终结构化输出契约",
  "schemaJson": {
    "type": "object",
    "required": ["conclusion", "evidence"]
  }
}
```

所有接口要求 Bearer JWT，Schema 仅对所属租户可见。`schemaJson` 必须是 JSON 对象，序列化后最大 20,000 个字符；创建版本固定为 `1.0.0`。禁用采用逻辑停用且不可逆，停用后的 Schema 不可修改，也不能再绑定到 Agent。该接口只管理结构化输出契约，不在 API 服务中执行 Agent 输出校验；实际校验属于后续 Runtime Structured Output 链路。

## 10. Agent Run 接口

```text
POST   /api/runs
GET    /api/runs
GET    /api/runs/{runId}
POST   /api/runs/{runId}/pause
POST   /api/runs/{runId}/resume
POST   /api/runs/{runId}/cancel
GET    /api/runs/{runId}/output
GET    /api/runs/{runId}/events
```

创建运行任务请求：

```json
{
  "agentId": 1,
  "userTask": "帮我判断这家公司是否符合政策申报条件，并生成材料清单",
  "input": {
    "companyId": "company_001",
    "fileIds": [1001, 1002]
  }
}
```

创建运行任务响应：

```json
{
  "code": "0",
  "message": "success",
  "data": {
    "runId": "run_20260630_000001",
    "agentId": 1,
    "agentVersion": "1.0.0",
    "status": "QUEUED"
  },
  "traceId": null
}
```

当前已实现 `POST /api/runs` 与 `GET /api/runs/{runId}`。创建只接受当前租户已发布的 Agent，保存用户任务、可选 JSON 对象输入和 Agent 版本快照；响应不回显任务与输入。服务通过显式状态机在同一事务中记录 `CREATED → QUEUED`，同时写最小状态 Trace、审计记录和 PostgreSQL outbox。事务提交后，后台发布器把只含租户和 Run 标识的事件异步写入租户隔离 Redis Stream；Redis 失败不会回滚已经创建的 Run，而是保留 outbox 并延迟重试。状态查询只读取当前租户的 Run，缺失和跨租户 `runId` 均返回 `NOT_FOUND` 并写失败审计；成功响应复用创建接口的脱敏 Run 元数据，不会复制高频轮询审计。创建请求不会同步调用 Runtime、Planner、Executor 或 Tool Gateway；Runtime 消费、`QUEUED → PLANNING`、状态机控制接口、Trace 明细和 SSE 仍由后续 Agent Run 链路任务实现。

状态查询响应：

```json
{
  "code": "0",
  "message": "success",
  "data": {
    "runId": "run_20260630_000001",
    "agentId": 1,
    "agentVersion": "1.0.0",
    "status": "QUEUED",
    "createdAt": "2026-06-30T10:00:00",
    "updatedAt": "2026-06-30T10:00:00"
  },
  "traceId": null
}
```

## 11. Trace 接口

```text
GET /api/runs/{runId}/trace
GET /api/runs/{runId}/steps
GET /api/runs/{runId}/tool-calls
GET /api/runs/{runId}/states
```

Trace 响应示例：

```json
{
  "runId": "run_001",
  "spans": [
    {
      "spanId": "span_001",
      "parentSpanId": null,
      "spanType": "RUN",
      "spanName": "Policy Agent Run",
      "status": "SUCCESS",
      "durationMs": 1024
    }
  ]
}
```

## 12. 人工审核接口

```text
GET    /api/reviews/pending
GET    /api/reviews/{id}
POST   /api/reviews/{id}/approve
POST   /api/reviews/{id}/reject
POST   /api/reviews/{id}/modify-approve
```

审核通过请求：

```json
{
  "comment": "确认可以执行"
}
```

驳回请求：

```json
{
  "comment": "缺少必要材料，不允许继续执行"
}
```

修改后通过请求：

```json
{
  "modifiedInput": {},
  "comment": "已修正参数，允许继续执行"
}
```

## 13. Eval 接口

```text
POST   /api/eval-datasets
GET    /api/eval-datasets
POST   /api/eval-cases
POST   /api/evals/run
POST   /api/evals/batch
GET    /api/evals/{evalTaskId}
GET    /api/evals/{evalTaskId}/report
```

创建评测任务请求：

```json
{
  "datasetId": 1,
  "agentId": 1,
  "agentVersion": "v1.0.0"
}
```

## 14. 文件接口

```text
POST   /api/files/upload
GET    /api/files
GET    /api/files/{id}
POST   /api/files/{id}/parse
POST   /api/files/{id}/index
DELETE /api/files/{id}
```

上传文件：

```text
multipart/form-data
file=<binary>
```

## 15. Runtime 内部接口

Runtime 接口只供 agentflow-api 调用，不直接暴露给普通用户。

```text
POST /runtime/runs/{runId}/start
POST /runtime/runs/{runId}/resume
POST /runtime/runs/{runId}/cancel
```

启动 Run：

```json
{
  "tenantId": "default",
  "runId": "run_001"
}
```

Runtime 返回：

```json
{
  "runId": "run_001",
  "status": "ACCEPTED",
  "message": "runtime accepted"
}
```

## 16. SSE 状态推送

```text
GET /api/runs/{runId}/events
```

事件示例：

```json
{
  "runId": "run_001",
  "status": "RUNNING",
  "currentStepNo": 3,
  "message": "正在执行条件匹配工具"
}
```
