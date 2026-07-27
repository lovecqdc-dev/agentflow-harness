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
agentflow-runtime Consumer Group 消费任务
↓
使用租户、runId 和预期状态幂等推进 QUEUED → PLANNING
```

Redis Stream 不是 Run 的事实源。Redis 暂时不可用时，outbox 事件保留在 PostgreSQL 并按延迟重试；
发布成功后才标记 `DISPATCHED`。发布确认窗口允许同一个 `runId` 重复进入 Stream，因此 Runtime
消费者以“租户 + `runId`”做幂等控制。Runtime 使用 Consumer Group 读取新消息，并通过
`XAUTOCLAIM` 恢复其他实例遗留的超时 Pending 消息。进入 `PLANNING` 后，消费者继续调用 Planner
和 Executor 启动事务；进入 `RUNNING` 后，在配置的操作上限内持续从 PostgreSQL 重选步骤。Tool
步骤只能交给 Gateway，SYNTHESIS 只能交给无工具合成服务。处理期间使用 Redis Lua 原子确认 owner
并刷新 Pending 空闲时间；批次使用有界并发，长 Run 不会串行阻塞同批其他租户。等待审核或终态已
持久化后才 ACK；基础设施临时错误、有效调用租约和状态并发保留 Pending。领取阈值必须大于单次
Planner、Tool、SYNTHESIS 最大超时和缓冲，作为续租异常时的恢复保护。

### 4.2 Agent Runtime 执行链路

```text
Runtime 接收 runId
↓
读取 agent_run、agent_config、tool_config
↓
Planner 生成计划
↓
后端校验步骤上限、依赖关系和 Agent 工具白名单
↓
同一事务写入 agent_step、Planner Trace/Audit，
推进 PLANNING → PLAN_READY 或 FAILED
↓
Executor 从 PostgreSQL 选择下一 READY/可恢复步骤
↓
TOOL：Tool Gateway 重新校验租户、账户、绑定、
Tool Contract、Schema、风险和审核策略
↓
适配器前事务写入 Tool Call、RUNNING 步骤、
AgentState、Trace 和 Audit
↓
精确 tool_code 适配器在有界超时内执行
↓
校验 output_schema
↓
完成事务更新 Tool Call、步骤、依赖 READY、
Run、AgentState、Trace 和 Audit
↓
仍为 RUNNING 时重新选择下一步骤
↓
SYNTHESIS：领取步骤租约，读取已校验工具输出作为不可信证据，
通过无 tools 模型请求生成严格 JSON 对象
↓
校验 Agent Output Schema
↓
完成事务写入 final_output、模型计量、步骤和 Run 终态、
AgentState、Trace 和 Audit
```

Planner 通过 OpenAI-compatible Chat Completions 协议调用模型，但模型只收到当前租户 Run 的
任务、固定版本 Agent 配置和已绑定且启用的 Tool Contract。模型只能生成调用意图和参数草稿，
不能获得工具执行端点或凭据。模型响应必须通过严格 JSON 契约，Runtime 还会再次强制检查
`max_steps`、工具白名单、步骤依赖和最终汇总位置。Executor 随后在一个事务中重新校验计划，
将无依赖步骤推进到 `READY`，保存首次 AgentState，并推进 `PLAN_READY → RUNNING`。

当前 Executor 已实现多步骤持续调度，并在 Redis 消息处理期间原子续租 Pending 所有权。Tool
Gateway 使用精确 `tool_code` 注册表，
没有注册的工具失败关闭；HIGH、CRITICAL、显式需审核和非幂等副作用工具进入
`WAITING_REVIEW`，不会调用适配器。调用使用确定性幂等键、有限租约和重试预算，适配器前后分别
提交数据库事务。SYNTHESIS 使用独立有限租约和 claim token，在事务外调用无工具模型；模型输出
必须是 JSON 对象，并在 Agent Output Schema 校验后才能写入 `final_output`。恢复和取消控制已经
实现；暂停、审核处理接口和其他生产适配器尚未实现。

首个生产适配器 `policy_lookup` 是固定上游路径的只读窄客户端。它只能由部署配置显式启用，
默认要求 HTTPS，使用独立服务令牌，不接受模型提供地址且不跟随重定向；输入输出通过 Adapter
类型模型和 Tool Contract Schema 两层校验，网络超时和响应大小都有硬上限。该实现不提供通用
HTTP、SQL、文件或 Shell 能力。

公共 Run 控制由 `agentflow-api` 完成 JWT、租户和状态机前置校验，再通过固定 Runtime 地址和
独立服务令牌调用短事务。Runtime 重新确认操作人属于同租户且 ACTIVE。恢复提交后 API 只重新激活
PostgreSQL outbox，由 Redis 异步继续执行；取消在 Runtime 内按 Tool Call → Run/Step 的固定锁顺序
关闭未完成执行和租约，迟到结果因 claim token 失效不能反写终态。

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

当前 SSE Run 状态流不使用 Redis 推送辅助，而由 `agentflow-api` 按
`tenantId + runId` 对活动连接分组后读取 PostgreSQL 最小状态投影。这样 Redis Stream 仍只承担
异步 Run 投递，状态流不会把队列数据误当成最终状态。每个唯一 Run 每轮只产生一次数据库查询，
服务端不为每个浏览器连接创建独立线程，并通过实例总量、同用户数量、连接寿命和心跳间隔限制资源。

当前 Run 队列使用 Redis Stream。Stream key 采用
`agentflow:tenant:{base64url(tenantId)}:run-dispatch`，避免跨租户共享队列或由租户文本改变 key 结构。
Runtime 使用增量 `SCAN` 发现动态租户 Stream，消费前重新计算租户 key 并与消息所属 Stream 比较。
消息中不包含用户任务、Prompt 或原始输入；实际执行数据仍从 PostgreSQL 按租户读取。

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

当前 Web 工作台优先使用受 JWT 保护的 `GET /api/runs/{runId}/events`。浏览器使用 fetch 流读取，
使 Bearer Token 只进入请求头；SSE 断线、容量不足或代理不支持流式响应时自动回退到状态轮询。
重连只保证获取 PostgreSQL 最新快照，不承诺回放所有中间瞬时状态。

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
