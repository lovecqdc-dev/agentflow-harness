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

## 9. 审计事件

必须审计：

1. 用户登录；
2. Agent 创建、修改、发布、停用；
3. Tool 创建、修改、停用；
4. Agent Run 创建、入队状态变更、Redis 投递成功，以及被拒绝的 Run 状态查询；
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
