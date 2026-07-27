# agentflow-runtime

基于 FastAPI 的 Agent 执行服务。

当前已实现：

- 健康检查；
- 租户隔离 Redis Stream Consumer Group；
- Pending 消息超时领取、处理期间原子续租、有界并发与临时故障重试；
- `QUEUED → PLANNING` 原子状态领取；
- OpenAI-compatible Planner 模型适配；
- 严格 Planner JSON 契约、工具白名单、步骤上限和依赖校验；
- `PLANNING → PLAN_READY/FAILED` 原子状态迁移；
- `agent_step` 计划持久化、Planner Trace 和 Audit；
- `PLAN_READY → RUNNING` Executor 原子启动；
- 无依赖步骤 `PENDING → READY` 和首次版本化 AgentState 快照；
- Tool Gateway 租户、绑定、账户、契约、Schema、风险和审核治理；
- 精确注册、默认关闭的只读 `policy_lookup` 生产 Tool Adapter；
- 多步骤 Executor 循环、READY Tool 步骤执行、幂等键、调用租约、重试预算和依赖推进；
- 独立 SYNTHESIS 模型调用、有限尝试租约、严格 JSON 与最终 Output Schema 校验；
- Tool Call、步骤、Run、AgentState、Trace 和 Audit 两段事务持久化；
- 重复 `runId` 幂等处理；
- 受服务令牌保护的内部启动、恢复和取消接口；
- `PAUSED → RUNNING` 恢复及 `CANCELING → CANCELED` 取消清理；
- 启动和控制状态 AgentState、Trace 与 Audit。

当前未实现：

- 其他真实生产 Tool 适配器；
- Human Review 和 timeout 路径的 AgentState 快照；
- SSE 状态推送；
- Run pause 和 Human Review 处理。

生产环境通过 `RUNTIME_CONSUMER_ENABLED=true` 启用消费者，并必须设置至少 32 个字符的
`RUNTIME_INTERNAL_TOKEN`，同时配置 `LLM_BASE_URL` 和 `LLM_API_KEY`。服务令牌只用于服务间
HTTP 接口，不能写入代码或日志；模型密钥也不会写入 Prompt、Trace、Audit 或错误日志。

Redis 消息在计划原子写入并推进到 `PLAN_READY` 后继续启动 Executor。进入 `RUNNING` 后，消费者
在配置的操作次数内持续从 PostgreSQL 重选下一步骤，并在处理期间原子刷新当前 Consumer 的 Pending
所有权。Tool 或 Synthesis 成功后继续推进；等待审核和终态结果持久化后 ACK；有效调用租约、状态
并发和基础设施临时故障不 ACK，由 Consumer Group 重新领取。批次使用有界并发，单个长 Run 不会
串行阻塞同批其他租户消息。

恢复接口只允许 `PAUSED → RUNNING`，不能替代 `WAITING_REVIEW` 的审核处理。API 在 Runtime
提交恢复事务后重新激活已有 PostgreSQL outbox，由 Redis Consumer 异步继续执行。取消接口在同一
事务中写入 `CANCELING → CANCELED` 证据，关闭未完成步骤、活动 Tool Call、待审核记录和执行租约。
已经发往第三方的网络请求可能在远端继续运行，但其迟到结果不能再覆盖 CANCELED 数据库事实。

Executor 不直接持有工具适配器。Tool Gateway 在适配器前重新校验数据库事实并先提交最小证据，
适配器完成后再原子更新 Tool Call、步骤、Run 和 AgentState。生产注册表仅在
`POLICY_LOOKUP_ENABLED=true` 时按精确代码注册 `policy_lookup`；其他未明确注册的 `tool_code`
会失败关闭。高风险和需审核工具停在 `WAITING_REVIEW`，不会调用适配器。

`policy_lookup` 只向配置的政策服务基地址追加固定 `/v1/policies/lookup` 路径，不接受 Planner
提供 URL，也不跟随重定向。部署时必须通过 `POLICY_LOOKUP_BASE_URL` 和
`POLICY_LOOKUP_API_TOKEN` 注入地址与独立服务令牌；默认要求 HTTPS，只有受控本地假上游测试可以
显式设置 `POLICY_LOOKUP_ALLOW_INSECURE_HTTP=true`。响应大小由
`POLICY_LOOKUP_MAX_RESPONSE_BYTES` 限制，输入和输出还会分别通过 Adapter 类型模型及 Tool
Contract JSON Schema 校验。

SYNTHESIS 不经过 Tool Gateway，也不具备工具能力。它只读取当前租户、固定 Agent 版本和已经通过
Tool Contract 校验的成功输出，将工具内容作为不可信证据交给模型。模型必须返回一个 JSON 对象；
配置了 Agent Output Schema 时，结果通过后端 Schema 校验后才能写入 `agent_run.final_output`。

不连接 PostgreSQL/Redis 的本地测试可以保持 `RUNTIME_CONSUMER_ENABLED=false`。执行测试：

```bash
python -m pytest
```
