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
3. `PAUSED` 可以恢复；
4. `WAITING_REVIEW` 只能由审核员处理；
5. `CANCELING` 不允许新增工具调用；
6. `TIMEOUT` 必须记录最后一个执行步骤；
7. `PARTIAL_SUCCEEDED` 必须记录成功步骤和失败步骤；
8. 状态变更必须写入 Trace 和 Audit。

当前 API 已用 `AgentRunStateMachine` 固化上图的合法边，状态更新同时使用“租户 + runId + 预期当前状态”作为更新条件，避免并发执行器覆盖状态。Run 创建实现 `CREATED → QUEUED`：两个状态与 `run_dispatch_outbox` 在同一数据库事务中持久化，并分别写入最小状态 Trace 和审计记录。事务提交后，Redis Stream 发布成功只记录投递 Trace，不改变 Run 状态。`GET /api/runs/{runId}` 仅查询已持久化的当前状态。Runtime 消费、`QUEUED → PLANNING` 及其后的实际状态推进仍由后续任务实现。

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
    READY --> CANCELED: 任务取消
    RUNNING --> CANCELED: 任务取消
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
