# AgentFlow 状态机设计

## 1. Agent Run 状态

| 状态 | 说明 |
|---|---|
| CREATED | 任务已创建 |
| QUEUED | 已进入队列 |
| PLANNING | 正在任务拆分 |
| PLAN_READY | 计划生成完成 |
| RUNNING | 正在执行 |
| WAITING_INPUT | 等待用户补充信息 |
| WAITING_REVIEW | 等待人工审核 |
| PAUSED | 已暂停 |
| SUCCEEDED | 成功完成 |
| PARTIAL_SUCCEEDED | 部分成功 |
| FAILED | 执行失败 |
| CANCELING | 正在取消 |
| CANCELED | 已取消 |
| TIMEOUT | 执行超时 |

## 2. Agent Run 状态流转图

```mermaid
stateDiagram-v2
    [*] --> CREATED
    CREATED --> QUEUED: 提交运行
    QUEUED --> PLANNING: 调度开始
    PLANNING --> PLAN_READY: 计划生成成功
    PLANNING --> FAILED: 计划生成失败
    PLAN_READY --> RUNNING: 开始执行
    RUNNING --> WAITING_INPUT: 缺少必要信息
    WAITING_INPUT --> RUNNING: 用户补充信息
    RUNNING --> WAITING_REVIEW: 触发人工审核
    WAITING_REVIEW --> RUNNING: 审核通过
    WAITING_REVIEW --> FAILED: 审核驳回
    RUNNING --> PAUSED: 用户暂停
    PAUSED --> RUNNING: 恢复执行
    RUNNING --> SUCCEEDED: 全部步骤成功
    RUNNING --> PARTIAL_SUCCEEDED: 部分步骤成功
    RUNNING --> FAILED: 不可恢复失败
    RUNNING --> TIMEOUT: 超时
    RUNNING --> CANCELING: 用户取消
    WAITING_REVIEW --> CANCELING: 用户取消
    PAUSED --> CANCELING: 用户取消
    CANCELING --> CANCELED: 取消完成
```

## 3. Agent Run 状态约束

1. `SUCCEEDED`、`FAILED`、`CANCELED`、`TIMEOUT` 为终态；
2. 终态任务不允许继续执行；
3. `PAUSED` 可以通过普通恢复接口回到 `RUNNING`，恢复后必须重新投递异步执行消息；
4. `WAITING_REVIEW` 只能由审核员处理；
5. `CANCELING` 不允许新增工具调用，并必须使未完成步骤及活动调用租约失效；
6. `TIMEOUT` 必须记录最后一个执行步骤；
7. `PARTIAL_SUCCEEDED` 必须记录成功步骤和失败步骤；
8. 状态变更必须写入 Trace 和 Audit。

当前 API 已用 `AgentRunStateMachine` 固化上图的合法边，状态更新同时使用“租户 + runId + 预期当前状态”作为更新条件，避免并发执行器覆盖状态。Run 创建实现 `CREATED → QUEUED`：两个状态与 `run_dispatch_outbox` 在同一数据库事务中持久化，并分别写入最小状态 Trace 和审计记录。事务提交后，Redis Stream 发布成功只记录投递 Trace，不改变 Run 状态。Runtime Consumer Group 已实现 `QUEUED → PLANNING`：先按租户锁定 Run，再使用预期 `QUEUED` 条件更新状态，并在同一事务中写入 PLANNING Trace 和 `run.start` Audit。Planner 随后读取同租户上下文，在后端校验严格 JSON 契约、`max_steps`、工具白名单和步骤依赖；成功时将全部 `agent_step`、Planner Trace/Audit 与 `PLANNING → PLAN_READY` 在同一事务提交，不可恢复错误则以相同方式推进到 `FAILED`。Executor 启动会再次校验持久化步骤，把无依赖步骤从 `PENDING` 推进到 `READY`，并将首次 AgentState、Executor Trace/Audit 与 `PLAN_READY → RUNNING` 在同一事务提交；损坏计划原子推进到 `FAILED`。

当前多步骤执行已实现 `READY/FAILED_RETRYABLE → RUNNING → SUCCEEDED/FAILED_*`。Tool Gateway 在
适配器前事务中重新校验租户、账户、绑定、契约、输入 Schema 和风险；需审核步骤原子推进为
`WAITING_REVIEW`，并同步推进 Run。成功时将依赖全部成功的 `PENDING` 步骤推进为 `READY`；没有
剩余步骤且直接工具输出通过最终契约时 Run 进入 `SUCCEEDED`。不可恢复治理或执行错误使步骤进入
`FAILED_TERMINAL`、Run 进入 `FAILED`。Executor 在同一条已续租 Redis 消息中重新选择后续步骤，
但每次状态推进仍以 PostgreSQL 为事实源。

SYNTHESIS 使用相同 Step 状态，但不进入 Tool Gateway：准备事务以 `claim_token` 和有限租约推进
`READY/FAILED_RETRYABLE → RUNNING`；模型在事务外返回严格 JSON 对象；后端 Output Schema 校验
通过后，完成事务同时推进步骤和 Run 到 `SUCCEEDED`。临时供应商故障进入 `FAILED_RETRYABLE`，
超出预算或契约失败进入 `FAILED_TERMINAL/FAILED`。每次 Tool 和 Synthesis 状态变更同步写入
AgentState、Trace 和 Audit。普通 `PAUSED → RUNNING` 恢复及 Run 取消已经实现；审核通过/驳回
也已实现独立事务边界，`WAITING_REVIEW` 仍不能由普通恢复接口绕过。通过后先保存
`REVIEW_APPROVED/READY/RUNNING`，再通过可靠 outbox 异步重新进入 Tool Gateway；驳回直接进入
`REVIEW_REJECTED/FAILED_TERMINAL/FAILED`，不创建执行租约。

## 4. Agent Step 状态

| 状态 | 说明 |
|---|---|
| PENDING | 等待执行 |
| READY | 已满足执行条件 |
| RUNNING | 执行中 |
| WAITING_REVIEW | 等待审核 |
| SUCCEEDED | 成功 |
| FAILED_RETRYABLE | 可重试失败 |
| FAILED_TERMINAL | 不可恢复失败 |
| SKIPPED | 被跳过 |
| CANCELED | 已取消 |

## 5. Agent Step 状态流转图

```mermaid
stateDiagram-v2
    [*] --> PENDING
    PENDING --> READY: 依赖满足
    READY --> RUNNING: 开始执行
    RUNNING --> WAITING_REVIEW: 需要审核
    WAITING_REVIEW --> RUNNING: 审核通过
    WAITING_REVIEW --> FAILED_TERMINAL: 审核驳回
    RUNNING --> SUCCEEDED: 执行成功
    RUNNING --> FAILED_RETRYABLE: 可重试错误
    FAILED_RETRYABLE --> RUNNING: 重试
    FAILED_RETRYABLE --> FAILED_TERMINAL: 超过重试次数
    RUNNING --> FAILED_TERMINAL: 不可恢复错误
    PENDING --> SKIPPED: 条件不满足
    PENDING --> CANCELED: 任务取消
    READY --> CANCELED: 任务取消
    RUNNING --> CANCELED: 任务取消
    WAITING_REVIEW --> CANCELED: 任务取消
    FAILED_RETRYABLE --> CANCELED: 任务取消
```

## 6. Tool Call 状态

| 状态 | 说明 |
|---|---|
| CREATED | 工具调用已创建 |
| ARG_VALIDATING | 参数校验中 |
| ARG_INVALID | 参数非法 |
| REVIEW_REQUIRED | 需要人工审核 |
| REVIEW_APPROVED | 审核通过 |
| REVIEW_REJECTED | 审核驳回 |
| EXECUTING | 工具执行中 |
| OUTPUT_VALIDATING | 出参校验中 |
| SUCCEEDED | 工具成功 |
| FAILED_RETRYABLE | 可重试失败 |
| FAILED_TERMINAL | 不可恢复失败 |
| TIMEOUT | 超时 |

当前数据库对一次尝试保存一个 `tool_call_log` 事实行。输入校验失败直接保存 `ARG_INVALID`，需审核
保存 `REVIEW_REQUIRED`；审批通过先保存 `REVIEW_APPROVED`，重新投递后由 Tool Gateway 将同一行
领取为 `EXECUTING`；审批驳回保存 `REVIEW_REJECTED`。自动允许执行则在适配器前直接保存
`EXECUTING`，完成后更新为
`SUCCEEDED`、`FAILED_RETRYABLE` 或 `FAILED_TERMINAL`。`CREATED`、`ARG_VALIDATING` 和
`OUTPUT_VALIDATING` 是逻辑阶段，不额外创建可被并发观察的短暂数据库行。调用租约过期后，只有
幂等工具可以使用同一个 idempotency key 恢复。Run 取消时，尚处于 `EXECUTING` 或
`REVIEW_REQUIRED` 的调用保存为 `FAILED_TERMINAL` 和稳定原因 `RUN_CANCELED`，并清除 claim
和租约；该记录表示 AgentFlow 不再接受结果，不代表第三方远端动作一定已经物理终止。

## 7. Tool Call 状态流转图

```mermaid
stateDiagram-v2
    [*] --> CREATED
    CREATED --> ARG_VALIDATING
    ARG_VALIDATING --> ARG_INVALID: 参数错误
    ARG_VALIDATING --> REVIEW_REQUIRED: 高风险工具
    ARG_VALIDATING --> EXECUTING: 低风险工具
    REVIEW_REQUIRED --> REVIEW_APPROVED: 审核通过
    REVIEW_REQUIRED --> REVIEW_REJECTED: 审核驳回
    REVIEW_APPROVED --> EXECUTING
    EXECUTING --> OUTPUT_VALIDATING: 执行完成
    EXECUTING --> FAILED_RETRYABLE: 临时错误
    EXECUTING --> FAILED_TERMINAL: 不可恢复错误
    EXECUTING --> TIMEOUT: 超时
    OUTPUT_VALIDATING --> SUCCEEDED: 出参合法
    OUTPUT_VALIDATING --> FAILED_RETRYABLE: 出参可修复
    OUTPUT_VALIDATING --> FAILED_TERMINAL: 出参不可修复
    FAILED_RETRYABLE --> EXECUTING: 重试
```

## 8. Human Review 状态

| 状态 | 说明 |
|---|---|
| CREATED | 审核单创建 |
| PENDING | 等待审核 |
| APPROVED | 审核通过 |
| REJECTED | 审核驳回 |
| MODIFIED_APPROVED | 修改后通过 |
| EXPIRED | 超时未审核 |
| CANCELED | 任务取消 |

当前基础闭环在 Tool Gateway 阻断事务中直接创建可观察的 `PENDING` 审核单，不暴露短暂
`CREATED` 行。`APPROVED` 和 `REJECTED` 是不可互相覆盖的终结结论；相同结论可幂等重试。
`MODIFIED_APPROVED`、`EXPIRED` 尚未实现。

```mermaid
stateDiagram-v2
    [*] --> CREATED
    CREATED --> PENDING
    PENDING --> APPROVED: 通过
    PENDING --> REJECTED: 驳回
    PENDING --> MODIFIED_APPROVED: 修改后通过
    PENDING --> EXPIRED: 超时
    PENDING --> CANCELED: 任务取消
```

## 9. 文档处理状态

| 状态 | 说明 |
|---|---|
| UPLOADED | 文件已上传 |
| PARSING | 解析中 |
| PARSE_FAILED | 解析失败 |
| CHUNKING | 切片中 |
| EMBEDDING | 向量化中 |
| INDEXED | 已入库 |
| DISABLED | 已停用 |
| DELETED | 已删除 |

```mermaid
stateDiagram-v2
    [*] --> UPLOADED
    UPLOADED --> PARSING
    PARSING --> PARSE_FAILED
    PARSING --> CHUNKING
    CHUNKING --> EMBEDDING
    EMBEDDING --> INDEXED
    INDEXED --> DISABLED
    DISABLED --> INDEXED
    INDEXED --> DELETED
    DISABLED --> DELETED
```

## 10. Eval Task 状态

| 状态 | 说明 |
|---|---|
| CREATED | 评测任务创建 |
| QUEUED | 等待执行 |
| RUNNING | 批量评测中 |
| CALCULATING | 指标计算中 |
| COMPLETED | 完成 |
| FAILED | 失败 |
| CANCELED | 取消 |

```mermaid
stateDiagram-v2
    [*] --> CREATED
    CREATED --> QUEUED
    QUEUED --> RUNNING
    RUNNING --> CALCULATING
    CALCULATING --> COMPLETED
    RUNNING --> FAILED
    CALCULATING --> FAILED
    RUNNING --> CANCELED
```
