# Testing Strategy

## Required Checks

- API unit tests.
- Runtime unit tests.
- Frontend build.
- Docker Compose smoke test.
- Database init script check.
- Status transition tests.
- Tool Contract schema validation tests.

## Scripts

```bash
bash scripts/check-api.sh
bash scripts/check-runtime.sh
bash scripts/check-web.sh
bash scripts/check-all.sh
```

`scripts/check-api.sh` uses local Maven only when Java 17 is available. If the host `JAVA_HOME` does not point to Java 17, it runs the API tests through the Maven JDK 17 Docker image instead.

在 Windows 主机无法启动 WSL Bash 时，Runtime 可以使用同一 `requirements.txt` 创建本地虚拟环境后直接执行：

```powershell
Push-Location agentflow-runtime
.\.venv\Scripts\python.exe -m pytest
Pop-Location
```

Planner 测试必须覆盖严格 JSON 响应解析、未注册工具拒绝、`max_steps`、依赖顺序、上下文上限、
`PLANNING → PLAN_READY/FAILED` 事务路径，以及模型临时故障不 ACK 的行为。数据库结构变化还应
使用 PostgreSQL 执行 `deploy/postgres/upgrade.sql`，并验证 `agent_step`、Run 状态、Trace 和
Audit 在同一次规划中一致落库。

Executor 启动测试必须覆盖 `PLAN_READY → RUNNING`、无依赖步骤 `PENDING → READY`、首次
AgentState、Trace/Audit 同事务写入、损坏计划失败、重复消息幂等，以及 Executor 临时故障不 ACK。
Tool Gateway 测试必须覆盖 ACTIVE 发起账户、租户隔离、唯一启用 Agent-Tool 绑定、Tool Contract
防御性校验、输入/输出 JSON Schema、HIGH/CRITICAL 审核阻断、未注册适配器失败关闭、确定性幂等
键、调用租约、重试预算和 claim token。测试必须证明适配器晚于准备事务执行，并证明审核阻断和
非法输入路径不会调用适配器。

具体生产 Adapter 测试必须使用受控本地假上游，不能依赖真实外部凭据或公网稳定性。
`policy_lookup` 至少覆盖固定路径、租户和认证请求头、窄输入归一化、严格输出解析、不跟随重定向、
HTTP 状态可重试分类、网络失败、响应字节上限、HTTPS 默认值、显式注册开关和错误消息不泄露令牌。

Run 控制测试必须覆盖 JWT、跨租户隐藏、固定 Runtime 路径、内部令牌、ACTIVE 操作人、合法状态边、
重复请求幂等、恢复 outbox 重新激活、Runtime 不可达 503、`CANCELING → CANCELED`、未完成步骤和
活动 Tool Call/审核/Trace 清理、claim/租约失效、AgentState 的 `canceledStepNos`，以及迟到结果
不能覆盖终态且不会让 Redis 消息永久 Pending。

Run SSE 测试必须覆盖 JWT、跨租户隐藏和失败审计、最小字段事件、初始快照、状态变化、终态发送后
关闭、Last-Event-ID 去重、心跳、实例/用户容量和 429 降级语义。前端必须验证 Bearer Token 不进入
URL、网络分块可增量解析、连接退出时取消、最长 30 秒重连退避和五秒轮询降级。部署检查必须确认
Nginx 保留 `/api/runs/{runId}/events` 原路径、关闭代理缓冲，且读取超时大于 SSE 连接寿命。

Executor 循环测试必须覆盖 READY 重选、多步骤持续推进、可重试失败退避、操作次数上限、等待审核
后 ACK、有效调用租约不 ACK、依赖步骤推进、有界消息并发，以及处理期间 Redis Pending 所有权原子
续租。数据库结构变化应在真实 PostgreSQL 中连续执行两次 `deploy/postgres/upgrade.sql`。

SYNTHESIS 测试必须覆盖无 tools 的模型请求、严格 JSON 对象解析、工具证据的不可信边界、上下文
上限、Agent Output Schema 成功和失败、供应商临时故障有限重试、步骤租约过期恢复、旧 claim
禁止覆盖，以及 final_output、Token、AgentState、Trace 和 Audit 的事务一致性。

Web 认证和 Run 工作台变更必须先执行 `npm run build`，再通过浏览器验证登录、受保护路由、
`/auth/me` 会话恢复、退出、Run 查询、四类明细标签、分页和加载/错误状态。至少检查一个宽屏和
一个 390px 左右的移动端视口，确认页面和固定工具条没有横向溢出；测试不得读取或打印 JWT、
密码或 `sessionStorage` 内容。
