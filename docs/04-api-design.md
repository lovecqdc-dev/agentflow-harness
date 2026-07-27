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

当前接口仅管理 Tool Contract，不执行工具。Runtime Tool Gateway 已用于 Run 内部单步执行，但
`POST /api/tools/{id}/test` 尚未实现；`GET /api/tools/{id}/calls` 由后续 Tool Call Log 与 Trace
查询任务实现。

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

首个生产 Adapter 使用 API 校验规则允许的精确代码 `policy_lookup`。它是无副作用的只读检索工具，
必须以 `RETRIEVAL`、`LOW`、`idempotent=true`、`sideEffect=false` 创建。推荐 Tool Contract 如下：

```json
{
  "toolCode": "policy_lookup",
  "toolName": "政策查询",
  "description": "按地区、行业和关键词查询可信政策服务",
  "toolType": "RETRIEVAL",
  "inputSchema": {
    "type": "object",
    "additionalProperties": false,
    "required": ["regionCode"],
    "properties": {
      "regionCode": {
        "type": "string",
        "pattern": "^[A-Za-z0-9_-]{2,32}$"
      },
      "industryCodes": {
        "type": "array",
        "maxItems": 20,
        "uniqueItems": true,
        "items": {
          "type": "string",
          "pattern": "^[A-Za-z0-9_.-]{1,32}$"
        }
      },
      "keywords": {
        "type": "array",
        "maxItems": 20,
        "uniqueItems": true,
        "items": {
          "type": "string",
          "minLength": 1,
          "maxLength": 64
        }
      },
      "effectiveOn": {
        "type": "string",
        "format": "date"
      },
      "limit": {
        "type": "integer",
        "minimum": 1,
        "maximum": 50
      }
    },
    "anyOf": [
      {
        "required": ["industryCodes"],
        "properties": {
          "industryCodes": {
            "minItems": 1
          }
        }
      },
      {
        "required": ["keywords"],
        "properties": {
          "keywords": {
            "minItems": 1
          }
        }
      }
    ]
  },
  "outputSchema": {
    "type": "object",
    "additionalProperties": false,
    "required": ["policies", "total", "truncated"],
    "properties": {
      "policies": {
        "type": "array",
        "maxItems": 50,
        "items": {
          "type": "object",
          "additionalProperties": false,
          "required": [
            "policyId",
            "title",
            "level",
            "regionCode",
            "effectiveFrom",
            "effectiveTo",
            "sourceUrl",
            "matchReasons"
          ],
          "properties": {
            "policyId": {
              "type": "string",
              "minLength": 1,
              "maxLength": 128
            },
            "title": {
              "type": "string",
              "minLength": 1,
              "maxLength": 500
            },
            "level": {
              "enum": [
                "NATIONAL",
                "PROVINCIAL",
                "MUNICIPAL",
                "DISTRICT",
                "OTHER"
              ]
            },
            "regionCode": {
              "type": "string",
              "pattern": "^[A-Za-z0-9_-]{2,32}$"
            },
            "effectiveFrom": {
              "type": "string",
              "format": "date"
            },
            "effectiveTo": {
              "type": ["string", "null"],
              "format": "date"
            },
            "sourceUrl": {
              "type": "string",
              "format": "uri",
              "maxLength": 2048
            },
            "matchReasons": {
              "type": "array",
              "maxItems": 20,
              "items": {
                "type": "string",
                "minLength": 1,
                "maxLength": 512
              }
            }
          }
        }
      },
      "total": {
        "type": "integer",
        "minimum": 0
      },
      "truncated": {
        "type": "boolean"
      }
    }
  },
  "riskLevel": "LOW",
  "timeoutSeconds": 10,
  "retryCount": 1,
  "needHumanReview": false,
  "idempotent": true,
  "sideEffect": false
}
```

以上契约只管理 Gateway 可见的业务输入输出。政策服务地址和服务令牌属于部署密钥，不能出现在
Tool Contract 中。Adapter 固定调用上游 `/v1/policies/lookup`，不新增公开 AgentFlow API。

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
GET    /api/runs/{runId}/steps
GET    /api/runs/{runId}/tool-calls
GET    /api/runs/{runId}/state-snapshots
GET    /api/runs/{runId}/traces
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
    "status": "QUEUED",
    "currentStepNo": null
  },
  "traceId": null
}
```

当前已实现 `POST /api/runs`、`GET /api/runs/{runId}`、四个分页明细接口以及
`POST /api/runs/{runId}/resume|cancel`。创建只接受当前租户已发布的 Agent，保存用户任务、可选
JSON 对象输入和 Agent 版本快照；响应不回显任务与输入。服务通过显式状态机在同一事务中记录
`CREATED → QUEUED`，同时写最小状态 Trace、审计记录和 PostgreSQL outbox。事务提交后，后台
发布器把只含租户和 Run 标识的事件异步写入租户隔离 Redis Stream；Redis 失败不会回滚已经创建的
Run，而是保留 outbox 并延迟重试。Runtime Consumer Group 已实现 Planner、Executor、Tool Gateway
和 Synthesis 的异步执行链。状态和明细查询及控制均限定当前租户；缺失和跨租户 `runId` 返回相同
`NOT_FOUND` 并写失败审计。创建和恢复 HTTP 请求不会同步执行 Planner、Tool 或 Synthesis；
`pause` 仍未实现。

恢复只允许 `PAUSED → RUNNING`。API 通过固定 Runtime 地址和内部服务令牌调用短事务，Runtime
重新验证操作人仍是同租户 ACTIVE 账户；提交后 API 将该 Run 原有的 PostgreSQL outbox 重新置为
`PENDING`，由 Redis Consumer 异步继续。重复看到 `RUNNING` 可作为恢复重试。

取消只允许从 `RUNNING`、`WAITING_REVIEW`、`PAUSED` 进入；`CANCELING` 和 `CANCELED` 重复请求
幂等成功。Runtime 在一个事务中留下 `CANCELING → CANCELED` AgentState、Trace、Audit，取消
未完成步骤和待审核记录，并清除活动 Tool/Synthesis claim 与租约。已经发送到第三方的调用不能保证
在远端立即停止，但迟到结果不能覆盖 CANCELED。终态成功、失败和超时 Run 返回
`RUN_STATUS_INVALID`，Runtime 不可达返回可重试的 `RUNTIME_UNAVAILABLE`。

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
    "currentStepNo": null,
    "createdAt": "2026-06-30T10:00:00",
    "updatedAt": "2026-06-30T10:00:00"
  },
  "traceId": null
}
```

## 11. Run 执行明细接口

```text
GET /api/runs/{runId}/steps?page=0&size=20
GET /api/runs/{runId}/tool-calls?page=0&size=20
GET /api/runs/{runId}/state-snapshots?page=0&size=20
GET /api/runs/{runId}/traces?page=0&size=20
```

所有明细接口要求 Bearer JWT。`page` 从 0 开始，默认为 0；`size` 默认为 20，范围为
1 到 100。父 Run 和每一条明细 SQL 都按当前 `tenant_id + run_id` 查询，跨租户资源与
不存在资源返回相同的 `NOT_FOUND`。

分页响应统一为：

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

响应字段遵守最小公开原则：

1. Step 只返回编号、类型、名称、Tool 编码、依赖、必要性、状态、重试计数、稳定失败原因和时间，不返回 `input_json`、`input_source`、`expected_output`、claim token 或租约。
2. Tool Call 只返回 Tool、版本、尝试、状态、风险、审核标志、耗时、稳定失败原因和时间，不返回原始输入输出、幂等键、claim token 或租约。
3. AgentState 返回 Runtime 版本化的最小调度状态和 Tool Call 引用，不得复制用户任务、Prompt、Tool 原始输入输出或凭据。
4. Trace 不返回 `input_json`；`metadata` 来自 Runtime 受控的状态、尝试和计量字段，不得写入原始 Prompt、证据、模型响应或最终业务输出。
5. 请求参数校验和服务端异常使用固定错误消息；历史 JSON 损坏或超出安全响应上限时返回固定 `INTERNAL_ERROR`，不得把密码、请求 DTO、SQL、连接信息或原始持久化值返回给客户端。

## 12. 人工审核接口

```text
GET    /api/reviews/pending
GET    /api/reviews/{id}
POST   /api/reviews/{id}/approve
POST   /api/reviews/{id}/reject
POST   /api/reviews/{id}/modify-approve
```

当前已实现前四个接口中的待审核列表、详情、通过和驳回；`modify-approve` 涉及重新验证修改后
参数及二次审批语义，仍未实现，不能用普通 `approve` 绕过。

待审核列表支持 `page`、`size`，返回统一分页结构。列表和详情只包含审核单、Run、Step、
Tool Call、Tool 编码/版本、风险、状态、审批人、审批意见和时间，不返回 Tool 原始输入输出、
幂等键、claim、租约、`review_content` 或内部令牌。只有 `SYSTEM_ADMIN`、`TENANT_ADMIN`、
`REVIEWER` 可以访问；完整 RBAC 实现后应收敛到 `review:approve` 权限点。

审核通过请求，`comment` 可选且最长 2000 字符：

```json
{
  "comment": "确认可以执行"
}
```

成功响应示例：

```json
{
  "code": "0",
  "message": "success",
  "data": {
    "reviewId": 101,
    "runId": "run_001",
    "stepNo": 2,
    "toolCallId": 301,
    "reviewType": "TOOL_CALL",
    "reviewStatus": "APPROVED",
    "toolCode": "policy_lookup",
    "toolVersion": "1.0.0",
    "riskLevel": "HIGH",
    "reviewerId": "u001",
    "reviewComment": "确认可以执行",
    "createdAt": "2026-07-27T10:00:00",
    "updatedAt": "2026-07-27T10:01:00",
    "reviewedAt": "2026-07-27T10:01:00"
  },
  "traceId": null
}
```

驳回请求：

```json
{
  "comment": "缺少必要材料，不允许继续执行"
}
```

同一结论允许幂等重试；相反结论或非 `PENDING` 审核单返回 `409 REVIEW_STATUS_INVALID`。
无审批角色返回 `403 FORBIDDEN`，不存在和跨租户审核单统一返回 `404 NOT_FOUND`。批准成功后
API 只重新激活原 Run 的 outbox，HTTP 请求本身不执行 Planner、Executor 或 Tool Adapter；
驳回不重新投递。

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

Runtime Run 接口只供内部服务调用。通过 Nginx 访问时路径为 `/runtime/runs/**`，Nginx 会去掉
`/runtime` 前缀后转发到 Runtime 的 `/runs/**`。除健康检查外，Run 接口必须携带：

```text
X-AgentFlow-Internal-Token: <RUNTIME_INTERNAL_TOKEN>
```

令牌从环境变量读取，至少 32 个字符，不得写入代码、普通用户 JWT、响应或日志。

```text
POST /runtime/runs/{runId}/start
POST /runtime/runs/{runId}/resume
POST /runtime/runs/{runId}/cancel
POST /runtime/runs/{runId}/reviews/{reviewId}/approve
POST /runtime/runs/{runId}/reviews/{reviewId}/reject
```

启动 Run：

```json
{
  "tenantId": "default",
  "runId": "run_001"
}
```

恢复或取消请求还必须携带 API 已认证的操作人：

```json
{
  "tenantId": "default",
  "runId": "run_001",
  "requestedBy": "u001"
}
```

Runtime 返回已提交的状态；启动接口仍使用 `ACCEPTED`，恢复和取消分别返回 `RUNNING`、
`CANCELED`：

```json
{
  "runId": "run_001",
  "status": "RUNNING",
  "message": "Runtime resumed the Run."
}
```

审批请求还携带与路径一致的 `reviewId` 和可选 `comment`，响应同时返回 `reviewStatus` 与
`runStatus`。五个接口已实现，其中 `start` 与 Redis Consumer Group 复用同一个启动服务：

1. 只按 `tenantId + runId` 查询并锁定 Run；
2. 仅允许 `QUEUED → PLANNING`；
3. 更新时再次检查预期状态；
4. 状态、PLANNING Trace 和 `run.start` Audit 在同一 PostgreSQL 事务中提交；
5. 已进入 `PLANNING` 或后续状态时返回幂等 `ACCEPTED`；
6. 路径和请求体 `runId` 不一致返回 `400`；
7. 令牌错误返回 `401`，资源不存在返回 `404`，状态不允许返回 `409`；
8. `resume` 仅允许 `PAUSED → RUNNING`，`RUNNING` 幂等成功，且不能恢复待审核步骤；
9. `cancel` 执行 `CANCELING → CANCELED`，关闭未完成执行事实，`CANCELED` 幂等成功；
10. 两个控制接口重新验证 `requestedBy` 是当前租户 ACTIVE 账户；
11. 审批接口重新验证 `requestedBy` 仍是同租户 ACTIVE 审批角色；
12. 通过只保存 `REVIEW_APPROVED/READY/RUNNING` 并等待异步重新投递，驳回直接保存
    `REVIEW_REJECTED/FAILED_TERMINAL/FAILED`，两者都不在内部 HTTP 线程调用 Tool；
13. 路径不一致返回 `400`，操作人失活或无审批角色返回 `403`，资源不存在返回 `404`，
    状态不允许返回 `409`。

Redis Consumer 在启动事务完成后异步执行 Planner，不新增面向用户的同步规划接口。Planner 只读取
请求租户内固定版本 Agent 配置及已绑定且启用的 Tool Contract，模型返回严格 JSON 计划后由
Runtime 强制检查 `max_steps`、工具白名单、步骤依赖和 `SYNTHESIS` 位置。成功时原子保存
`agent_step` 并推进到 `PLAN_READY`；不可恢复的配置或契约错误推进到 `FAILED`；模型限流、超时和
临时网络错误保留 Redis Pending 等待重试。`POST /runtime/runs/{runId}/start` 本身仍只负责幂等
领取到 `PLANNING`，不会在内部 HTTP 请求线程同步等待模型。

Planner 生成 `PLAN_READY` 后，Redis Consumer 会继续调用 Executor 启动事务。Executor 再次按租户
读取并锁定步骤，将无依赖步骤从 `PENDING` 推进到 `READY`，同时保存首次 AgentState、Executor
Trace/Audit 并推进 `PLAN_READY → RUNNING`。随后消费者持续从 PostgreSQL 选择下一步骤。TOOL
步骤交给 Tool Gateway，Gateway 重新查询同租户 Run、发起账户、Agent-Tool 绑定和 Tool Contract，
在任何适配器运行前校验输入 Schema、风险、审核和幂等策略，并先持久化 Tool Call、步骤、
AgentState、Trace 与 Audit。

Tool Gateway 只调用精确 `tool_code` 注册的适配器，并在有界超时后校验输出 Schema。完成事务更新
Tool Call、步骤、满足依赖的新 READY 步骤、Run 和可观测记录。HIGH、CRITICAL、显式需审核以及
非幂等副作用 Tool 原子创建 `PENDING` 审核单并进入 `WAITING_REVIEW`，且不调用适配器。批准后
同一个 Tool Call 先进入 `REVIEW_APPROVED`，由重新投递的 Run 通过 Tool Gateway 一次性领取
`EXECUTING`；领取前再次比对 Tool 输入、版本、风险、副作用和尝试次数的审核快照，任一变化都
失败关闭。驳回不执行副作用。当前没有新增面向用户的工具执行 API，
`POST /api/tools/{id}/test` 仍未实现；当前只显式提供默认关闭的 `policy_lookup` 生产 Adapter，
其他生产 Adapter 仍属于后续任务。

READY 的 SYNTHESIS 步骤由独立服务领取有限租约，读取当前租户、固定 Agent 版本、活动发起账户和
已经通过 Tool Contract 校验的成功工具输出。模型请求不包含 tools，工具输出按不可信证据处理；
响应必须是单个 JSON 对象，并通过 Agent Output Schema。成功完成事务写入 `final_output`、Token/
耗时、步骤、Run、AgentState、Trace 和 Audit；临时供应商错误受尝试预算控制，完成事务校验
`claim_token`，租约过期后的旧执行者不能覆盖新结果。

## 16. SSE 状态推送

```text
GET /api/runs/{runId}/events
Authorization: Bearer <jwt>
Accept: text/event-stream, application/json
Last-Event-ID: <optional-event-id>
```

成功响应类型为 `text/event-stream`。连接建立前的认证、资源不存在、容量和服务不可用错误仍使用
统一 JSON 响应，因此前端必须同时接受 `text/event-stream` 和 `application/json`。JWT 只能放在
`Authorization` 请求头，不得放入 URL 查询参数。

状态事件示例：

```text
id:QWJjZGVmZ2hpamts
event:run-status
retry:3000
data:{"code":"0","message":"success","data":{"runId":"run_001","status":"RUNNING","currentStepNo":3,"updatedAt":"2026-07-27T15:00:00","terminal":false},"traceId":null}
```

终态使用 `event:run-terminal` 和相同 data 结构，发送后服务端主动完成连接。终态由后端状态机判定：
`SUCCEEDED`、`FAILED`、`CANCELED`、`TIMEOUT`。事件不包含 `user_task`、`input_json`、
`final_output`、失败详情、Prompt、Tool 输入输出、Token 或密钥。

实现规则：

1. 订阅建立前验证 JWT、ACTIVE 用户、`tenantId + runId`；跨租户与不存在使用同一 `NOT_FOUND`，
   并写 `run.events.subscribe` 失败审计。
2. PostgreSQL 是状态事实源。API 使用最小字段投影读取状态，不依赖 Redis Pub/Sub、Kafka 或
   浏览器提供的状态。
3. 单个调度任务按 `tenantId + runId` 对连接分组，每个唯一 Run 每轮只查询一次数据库；不为每条
   SSE 连接创建独立工作线程。
4. 只在 `status`、`currentStepNo` 或 `updatedAt` 变化时发送业务事件；无变化时按配置发送 SSE
   注释心跳，默认 15 秒。
5. `Last-Event-ID` 用于重连去重。服务端不保存历史事件副本，重连读取并返回当前持久化快照；
   客户端不应依赖接收每个中间瞬时状态。
6. 默认连接寿命 10 分钟，到期后客户端携带最后事件 ID 重连。实例总连接和同租户用户连接均有
   硬上限，超限返回 `429 / SSE_CAPACITY_EXCEEDED`。
7. 前端 SSE 失败、超时、容量不足或代理不支持流式响应时，必须继续使用
   `GET /api/runs/{runId}` 轮询，并对 SSE 重连执行最长 30 秒的退避。
8. 成功查询和心跳不逐次写审计，避免长连接产生无价值高频审计；认证拒绝和跨租户访问仍保留证据。
