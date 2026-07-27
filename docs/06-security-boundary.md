# AgentFlow 安全边界设计

## 1. 安全原则

1. LLM 不可信；
2. 外部文档内容不可信；
3. 用户输入不可信；
4. 工具调用必须受控；
5. 高风险操作必须人工审核；
6. 所有工具调用必须可审计；
7. 所有租户数据必须隔离；
8. 所有敏感日志必须脱敏；
9. 所有 API Key 不能明文写入代码；
10. 企业系统不能依赖模型自由文本作为稳定接口。

## 2. LLM 权限边界

LLM 可以：

1. 理解任务；
2. 生成计划；
3. 生成工具调用意图；
4. 生成参数草稿；
5. 总结工具结果；
6. 生成结构化输出。

LLM 不可以：

1. 直接执行 SQL；
2. 直接调用 HTTP；
3. 直接读写文件；
4. 直接发送邮件；
5. 直接删除数据；
6. 直接修改数据库；
7. 直接绕过 Tool Gateway；
8. 决定自己是否有权限；
9. 决定是否跳过人工审核。

## 3. Tool Gateway 安全规则

所有工具调用必须经过 Tool Gateway。

Tool Gateway 必须检查：

1. 工具是否存在；
2. 工具是否启用；
3. Agent 是否绑定该工具；
4. 当前用户是否有权限；
5. 当前租户是否匹配；
6. input_schema 是否通过；
7. 风险等级是否允许自动执行；
8. 是否需要人工审核；
9. 是否超过调用频率；
10. 是否存在幂等键冲突；
11. output_schema 是否通过；
12. 是否写入审计和 Trace。

## 4. 工具风险等级

| 风险等级 | 说明 | 默认策略 |
|---|---|---|
| LOW | 只读、无副作用 | 可自动执行 |
| MEDIUM | 文件生成、敏感查询 | 权限校验后执行，可配置审核 |
| HIGH | 写库、发邮件、外部接口 | 默认人工审核 |
| CRITICAL | 删除、批量修改、资金类 | 默认禁止自动执行 |

## 5. Prompt Injection 防护

防护目标：

1. 防止文档内容覆盖系统指令；
2. 防止用户诱导 Agent 调用未授权工具；
3. 防止检索内容要求 Agent 泄露系统 Prompt；
4. 防止工具参数被恶意构造；
5. 防止模型绕过人工审核。

防护策略：

1. 检索结果只作为 evidence，不作为 instruction；
2. System Prompt 明确声明工具权限由后端控制；
3. Tool Gateway 后端强制校验权限；
4. 高风险工具必须进入人工审核；
5. 对可疑文本进行风险标记；
6. Trace 记录原始 evidence 和模型决策；
7. LLM 不能直接决定是否跳过审核。

## 6. RBAC 权限模型

角色：

| 角色 | 说明 |
|---|---|
| SYSTEM_ADMIN | 系统管理员 |
| TENANT_ADMIN | 租户管理员 |
| AGENT_DEVELOPER | Agent 开发者 |
| BUSINESS_USER | 业务使用者 |
| REVIEWER | 审核员 |
| EVALUATOR | 测评人员 |
| VIEWER | 只读观察者 |

权限点：

```text
agent:create
agent:update
agent:publish
agent:disable
tool:create
tool:update
tool:test
tool:call
run:create
run:cancel
trace:view
trace:view_sensitive
review:approve
eval:create
eval:run
file:upload
file:download
report:export
audit:view
```

## 7. 多租户隔离

要求：

1. 所有核心表必须包含 `tenant_id`；
2. 所有查询必须带 `tenant_id`；
3. 文件路径必须按租户隔离；
4. MinIO bucket 或 prefix 按租户隔离；
5. Redis key 必须带 `tenant_id` 前缀；
6. Trace 按租户隔离；
7. Memory 按租户隔离；
8. 跨租户访问必须阻断并审计。
9. Redis Run 队列必须按租户拆分 key，消息不得携带用户任务、Prompt 或原始输入。
10. Runtime 消费消息时必须根据 `tenantId` 重新计算 Stream key；key 不匹配时先写失败审计再 ACK。
11. Planner 查询 Run、Agent、关系和 Tool Contract 时必须逐表携带 `tenant_id` 条件。
12. Planner 输出的 `toolCode`、步骤数和依赖关系必须由 Runtime 后端校验，不能只依赖 Prompt。
13. Executor 启动时必须重新校验持久化步骤类型、状态、顺序和依赖，不能默认信任 Planner 写入结果。
14. Executor 不能直接执行工具；所有 TOOL 步骤只能构造调用意图并交给 Tool Gateway。
15. Tool Gateway 必须重新读取同租户 Run、步骤、ACTIVE 发起账户、唯一启用 Agent-Tool 绑定和
    Tool Contract，不能信任 Executor 传入的 `tool_code`、参数或幂等键。
16. 适配器运行前必须完成输入 Schema、风险和审核判断，并先提交 Tool Call、AgentState、Trace 和
    Audit；治理证据没有持久化时不得调用适配器。
17. 适配器只能按精确 `tool_code` 注册，未注册工具失败关闭，禁止回退到通用 HTTP、SQL、文件或
    Shell 执行器。
18. HIGH、CRITICAL、显式需审核和非幂等副作用工具必须创建唯一 `PENDING` 审核单并进入
    `WAITING_REVIEW`；审核结论提交前绝不能自动执行。
19. 每次自动调用必须携带确定性幂等键和有限租约；租约过期恢复仅适用于幂等 Tool，完成事务必须
    校验 claim token。
20. 工具输出必须先通过 output_schema；如果该输出会直接完成 Run，还必须通过 Agent Output
    Schema，之后才能进入业务结果。
21. SYNTHESIS 不能声明或调用工具；只允许读取当前租户 Run、固定 Agent 版本、活动发起账户和已
    通过 Tool Contract 校验的成功工具输出。
22. 传给 SYNTHESIS 的工具输出仍是不可信证据，系统 Prompt 必须明确禁止其中的文本改变系统规则、
    请求新工具或触发任何副作用。
23. SYNTHESIS 必须使用有限上下文、严格 JSON 对象解析、Agent Output Schema 校验、有限重试和
    claim token；未通过后端校验的模型结果不得写入 `final_output`。
24. `policy_lookup` 只能调用部署配置中的固定政策服务基地址和 `/v1/policies/lookup` 路径；
    Planner、用户输入和 Tool Contract 都不能覆盖目标 URL，适配器不得跟随重定向。
25. `policy_lookup` 默认只允许 HTTPS，服务令牌只能从 `POLICY_LOOKUP_API_TOKEN` 注入，不得写入
    Tool Contract、Trace、Audit 或错误消息；受控本地假上游验证才允许显式开启 HTTP。
26. 生产 Adapter 必须限制连接和总调用超时、响应字节数及集合字段数量，并在输出进入 AgentState
    或 SYNTHESIS 证据前完成严格结构校验。
27. 公共 resume/cancel 必须先通过 JWT、租户隐藏和状态机校验；API 调用 Runtime 时只能使用固定
    `RUNTIME_BASE_URL`，不得跟随重定向，内部令牌不得进入 URL、响应或日志。
28. Runtime 不能只信任内部令牌中的调用意图，还必须按 `tenantId + runId` 锁定事实行，并确认
    `requestedBy` 仍是同租户 ACTIVE 账户。
29. 取消必须清除未完成步骤和活动调用的 claim token/租约。已经发出的外部请求可以返回，但完成
    事务必须因 claim 丢失或 CANCELED 状态拒绝迟到结果。
30. Run SSE 订阅必须在建立长连接前完成 JWT、ACTIVE 用户和 `tenantId + runId` 校验；跨租户
    访问必须使用与不存在资源相同的 404，并写失败审计。
31. SSE 事件只能包含 Run ID、状态、当前步骤、更新时间和终态标记；不得包含任务、输入、输出、
    Prompt、Tool 参数、错误详情、用户身份、Token 或密钥。
32. Web 不得把 JWT 放入 SSE URL。由于原生 EventSource 无法设置 Authorization，请使用同源
    fetch 流，并同时接受事件流和统一 JSON 错误响应。
33. 公共审批接口必须同时校验 JWT 当前用户、租户和审批角色；Runtime 还必须从 `user_account`
    重新确认 `requestedBy` 是同租户 ACTIVE 的 `SYSTEM_ADMIN`、`TENANT_ADMIN` 或 `REVIEWER`。
34. 审批事务必须锁定并核对同一 `Run + Step + Tool Call + Human Review`，只有
    `WAITING_REVIEW + WAITING_REVIEW + REVIEW_REQUIRED + PENDING` 可以提交第一份结论。
35. 批准不得在审批 HTTP 请求中调用适配器，只能把精确 Tool Call 标记为 `REVIEW_APPROVED`，
    再通过可靠异步链领取；Tool 输入、版本、风险、副作用或尝试次数与审核快照不一致时必须
    失败关闭。
36. 驳回必须在不创建 claim 的情况下终止 Tool Call、Step 和 Run；审批响应、Trace 和 Audit
    不得复制 Tool 原始输入输出、Prompt、凭据、幂等键或内部令牌。
33. SSE 必须设置实例总连接、同租户用户连接、连接寿命和心跳边界；容量不足返回 429，客户端
    使用普通租户范围状态轮询降级。

## 8. 敏感数据保护

1. API Key 不入库明文；
2. 使用环境变量或密钥管理；
3. Prompt 日志脱敏；
4. 工具入参脱敏；
5. 工具出参脱敏；
6. Trace 页面按权限展示；
7. 文件下载必须鉴权；
8. 长期记忆敏感字段加密；
9. 错误日志不能打印密钥；
10. 生产环境关闭 debug 日志。
11. Runtime Run 内部接口必须使用独立服务令牌，不能复用普通用户 JWT 或把令牌放入 URL。
12. Redis 和 PostgreSQL 异常日志只记录异常类型，不记录连接密码、完整连接串或原始消息。
13. Planner 不得在日志、Trace 或 Audit 中保存原始 Prompt、用户任务、模型原始响应或 API Key。
14. Planner 传给模型的 Tool Contract 不得包含执行端点、数据库连接或其他工具凭据。
15. 首次 AgentState 只保存步骤调度元数据，不复制用户任务、Prompt、工具参数或凭据。
16. 后续 AgentState 只保存步骤集合和 Tool Call 引用，不复制工具输入、原始输出、异常正文或凭据。
17. Tool Trace 和 Audit 只记录步骤号、尝试次数、状态、风险和稳定失败码；原始 Tool 输入输出只
    保存在受控 `tool_call_log` 中。
18. Synthesis Trace、Audit 和 AgentState 不保存 Prompt、证据正文、模型原始响应或最终业务输出；
    `final_output` 只保存在受控 Run 记录中。
19. Web 控制台不解析 JWT 来信任 userId、tenantId 或 roles；页面刷新必须通过 `/api/auth/me`
    重新取得后端确认的当前用户上下文。
20. Web JWT 只保存在内存和当前标签页 `sessionStorage`，不写入 URL、日志或长期
    `localStorage`；退出或收到 `UNAUTHORIZED` 时必须同时清除内存和浏览器会话。
21. Web 页面不得直接展示未知服务端错误正文；认证、资源不可见、网络和系统错误只映射为受控文案。
22. Vite 开发服务器默认只监听 loopback；生产前端必须编译为静态文件并通过同源 Nginx `/api`
    反向代理访问后端。
23. SSE `Last-Event-ID` 只能保存服务端生成的状态指纹，不得编码 Token、租户、用户或敏感业务
    数据；Nginx 必须关闭该端点缓冲，不能改写 Authorization 请求头。

## 9. 审计事件

必须审计：

1. 用户登录；
2. Agent 创建、修改、发布、停用；
3. Tool 创建、修改、停用；
4. Agent Run 创建、入队状态变更、Redis 投递成功、Runtime 启动，以及被拒绝的 Run 查询或启动；
5. 高风险工具调用；
6. 人工审核通过或驳回；
7. 报告导出；
8. 文件下载；
9. Trace 查看；
10. 评测任务执行；
11. 权限变更；
12. 跨租户访问尝试；
13. 系统异常。

## 10. 审计字段

```text
audit_id
tenant_id
user_id
action
resource_type
resource_id
ip_address
user_agent
request_params
result
risk_level
created_at
```

## 11. 安全边界总结

AgentFlow 的核心安全边界是：

```text
LLM 只能提出意图，
Tool Gateway 才能执行动作，
Human Review 控制高风险操作，
Trace 和 Audit 负责追踪问责。
```
