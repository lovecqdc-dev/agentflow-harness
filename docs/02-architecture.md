# AgentFlow 架构设计

## 1. 总体架构

AgentFlow 采用前后端分离、多服务拆分架构。

核心服务：

| 服务 | 技术栈 | 职责 |
|---|---|---|
| agentflow-web | Vue 3 + TypeScript | 企业管理台 |
| agentflow-api | Spring Boot 3 | 业务后端、权限、配置、任务、审计 |
| agentflow-runtime | FastAPI | Planner、Executor、LLM 调用、AgentState |
| PostgreSQL | PostgreSQL + pgvector | 主业务库、Trace、Eval、向量检索 |
| Redis | Redis 7 | 队列、锁、缓存、运行状态 |
| MinIO | MinIO | 文件、报告、附件 |
| Nginx | Nginx | 反向代理、HTTPS、静态资源 |

## 2. 架构图

```mermaid
flowchart TD
    U[用户/开发者/审核员] --> FE[agentflow-web Vue3]

    FE --> NGINX[Nginx]
    NGINX --> API[agentflow-api Spring Boot]

    API --> AUTH[认证授权 RBAC]
    API --> AGENTCFG[Agent 配置中心]
    API --> TOOLCFG[工具配置中心]
    API --> TASK[任务管理服务]
    API --> FILE[文件管理服务]
    API --> REVIEW[人工审核服务]
    API --> REPORT[报告服务]
    API --> AUDIT[审计服务]

    TASK --> REDIS[Redis 队列/锁/状态缓存]
    REDIS --> RUNTIME[agentflow-runtime FastAPI]

    RUNTIME --> PLANNER[Planner 任务拆分]
    RUNTIME --> EXECUTOR[Executor 执行器]
    RUNTIME --> STATE[AgentState 管理]
    RUNTIME --> MEMORY[Memory Manager]
    RUNTIME --> OUTPUT[Structured Output 校验]
    RUNTIME --> TRACE[Trace 服务]
    RUNTIME --> EVAL[Eval Harness]

    EXECUTOR --> TOOLGW[Tool Gateway 工具网关]

    TOOLGW --> DOC[文档检索工具]
    TOOLGW --> DBT[数据库查询工具]
    TOOLGW --> RULE[规则校验工具]
    TOOLGW --> EXPORT[报告导出工具]
    TOOLGW --> HTTP[外部 HTTP 工具]
    TOOLGW --> HUMAN[人工审核工具]

    API --> PG[(PostgreSQL)]
    API --> MINIO[(MinIO)]
    DOC --> VECTOR[(pgvector)]
    TRACE --> PG
    EVAL --> PG
```

## 3. 服务职责

### 3.1 agentflow-web

职责：

1. 登录页；
2. 首页仪表盘；
3. Agent 配置页面；
4. Tool 配置页面；
5. 任务运行页面；
6. Trace 页面；
7. 评测报告页面；
8. 人工审核页面；
9. 文件管理页面。

### 3.2 agentflow-api

职责：

1. 用户登录与 JWT；
2. RBAC 权限；
3. 租户隔离；
4. Agent 配置管理；
5. Tool 配置管理；
6. Agent-Tool 关系管理；
7. Agent Run 创建；
8. 任务状态查询；
9. SSE 状态推送；
10. 文件上传；
11. 报告管理；
12. 人工审核；
13. 审计日志；
14. 调用 Runtime 服务。

### 3.3 agentflow-runtime

职责：

1. 接收运行任务；
2. Planner 任务拆分；
3. Executor 执行编排；
4. Tool Gateway 调用；
5. AgentState 快照；
6. LLM 调用；
7. Structured Output 校验；
8. Trace 写入；
9. Eval 执行；
10. 失败诊断。

### 3.4 Tool Gateway

职责：

1. 工具存在性校验；
2. Agent 工具权限校验；
3. input_schema 校验；
4. 风险等级判断；
5. 人工审核触发；
6. 工具执行；
7. output_schema 校验；
8. 工具日志写入；
9. Trace 写入；
10. 幂等控制。

## 4. 调用链路

### 4.1 Agent Run 创建链路

```text
Web
↓
agentflow-api 创建 agent_run
↓
agent_run 状态 CREATED
↓
同一 PostgreSQL 事务内校验 CREATED → QUEUED，
更新 agent_run 并写入 run_dispatch_outbox
↓
事务提交后，API 后台发布器将 outbox 事件
写入租户隔离的 Redis Stream
↓
agentflow-runtime Consumer Group 消费任务（后续任务）
↓
幂等推进 QUEUED → PLANNING（后续任务）
```

Redis Stream 不是 Run 的事实源。Redis 暂时不可用时，outbox 事件保留在 PostgreSQL 并按延迟重试；
发布成功后才标记 `DISPATCHED`。发布确认窗口允许同一个 `runId` 重复进入 Stream，因此 Runtime
消费者必须以 `runId` 做幂等控制。

### 4.2 Agent Runtime 执行链路

```text
Runtime 接收 runId
↓
读取 agent_run、agent_config、tool_config
↓
Planner 生成计划
↓
写入 agent_step
↓
Executor 逐步执行
↓
Tool Gateway 校验和执行工具
↓
写入 tool_call_log
↓
写入 agent_state_snapshot
↓
写入 trace_span
↓
生成 final_output
↓
结构化校验
↓
更新 agent_run 终态
```

## 5. 架构原则

### 5.1 API 和 Runtime 分离

`agentflow-api` 负责企业业务系统能力。
`agentflow-runtime` 负责 Agent 执行能力。

二者不能合并。

原因：

1. Java 更适合企业权限、审计、配置和任务管理；
2. Python 更适合 Agent 编排、LLM 调用和模型生态；
3. 分离后便于扩容和故障隔离。

### 5.2 PostgreSQL 是事实源

PostgreSQL 存储：

1. Agent 配置；
2. Tool 配置；
3. Run；
4. Step；
5. Tool Call；
6. Trace；
7. Eval；
8. Memory；
9. Audit；
10. AgentState 快照。
11. Run dispatch outbox。

Redis 不作为事实源，只做：

1. 队列；
2. 缓存；
3. 分布式锁；
4. 运行状态；
5. SSE 推送辅助。

当前 Run 队列使用 Redis Stream。Stream key 采用
`agentflow:tenant:{base64url(tenantId)}:run-dispatch`，避免跨租户共享队列或由租户文本改变 key 结构。

### 5.3 工具必须通过 Tool Gateway

LLM 不允许直接调用真实工具。

标准流程：

```text
LLM 生成工具调用意图
↓
Tool Gateway 校验
↓
必要时人审
↓
执行工具
↓
校验出参
↓
写日志、Trace、审计
↓
返回 Runtime
```

### 5.4 长任务必须异步

Agent Run 不允许同步长时间阻塞 HTTP 请求。

创建任务后返回 runId，前端通过：

1. 轮询；
2. SSE；
3. WebSocket，可选；

查看进度。

## 6. 部署架构

第一阶段采用 Docker Compose：

```text
Nginx
agentflow-web
agentflow-api
agentflow-runtime
PostgreSQL + pgvector
Redis
MinIO
```

后续企业版可扩展：

1. API 多副本；
2. Runtime 多副本；
3. Redis Sentinel / Cluster；
4. PostgreSQL 主从；
5. MinIO 集群；
6. OpenTelemetry；
7. Prometheus + Grafana；
8. Kubernetes。
