# Codex 开发工作流

## 1. 目标

本项目需要长期使用 Codex 辅助开发，因此必须防止：

1. Codex 忘记项目目标；
2. Codex 忘记当前状态；
3. Codex 改错架构；
4. Codex 越界开发；
5. Codex 重命名状态和枚举；
6. Codex 绕过 Tool Gateway；
7. Codex 忽略租户、权限、审计；
8. Codex 改了代码但不更新文档；
9. Codex 引入不必要依赖；
10. Codex 一次任务太大导致漂移。

## 2. 仓库内长期记忆

项目必须维护以下文件：

```text
AGENTS.md
PROJECT_STATUS.md
DECISIONS.md
TASKS.md
CHANGELOG.md
docs/
```

作用：

| 文件 | 作用 |
|---|---|
| AGENTS.md | Codex 必须遵守的项目规则 |
| PROJECT_STATUS.md | 当前真实项目状态 |
| DECISIONS.md | 架构决策记录 |
| TASKS.md | 任务池 |
| CHANGELOG.md | 变更记录 |
| docs/ | 详细设计文档 |

## 3. Codex 必须遵守的工作方式

每个任务开始前，Codex 必须读取：

1. `AGENTS.md`；
2. `PROJECT_STATUS.md`；
3. `DECISIONS.md`；
4. 当前任务相关 docs；
5. `TASKS.md`。

复杂任务必须先输出计划，不得直接编码。

## 4. 任务模板

每次给 Codex 的任务建议使用以下模板：

```md
# Codex Task

## Goal

说明本次任务目标。

## Context

相关文件：

- AGENTS.md
- PROJECT_STATUS.md
- DECISIONS.md
- docs/xxx.md

## Scope

本次只实现：

- xxx
- xxx

本次不实现：

- xxx
- xxx

## Constraints

- 必须遵守 tenant_id 隔离；
- 必须使用统一响应格式；
- 不允许绕过 Tool Gateway；
- 不允许改已接受 ADR；
- 不允许实现任务范围外功能。

## Done When

- 代码可编译；
- 测试通过；
- 文档已更新；
- PROJECT_STATUS.md 已更新；
- CHANGELOG.md 已更新；
- 没有无关文件修改。
```

## 5. 推荐分支策略

```text
main
develop
feature/api-auth
feature/api-agent-config
feature/api-tool-config
feature/runtime-planner
feature/runtime-executor
feature/web-agent-page
feature/deploy-compose
```

规则：

1. 每个 Codex 任务一个分支；
2. 每个分支只做一个明确任务；
3. 不允许多个 Codex 任务同时改同一个核心模块；
4. 合并前必须 Review diff；
5. 合并后更新 PROJECT_STATUS.md。

## 6. 防漂移硬规则

写进 `AGENTS.md`：

```md
## Anti-Drift Rules

1. Before coding, read AGENTS.md, PROJECT_STATUS.md, DECISIONS.md, and task-related docs.
2. Do not change architecture decisions unless explicitly asked.
3. Do not rename existing statuses, enums, tables, or API paths without updating docs and migrations.
4. Do not implement features outside the task scope.
5. Do not replace selected technology stack.
6. Do not introduce new production dependencies without explanation.
7. Do not bypass tenant_id, RBAC, audit, or Tool Contract.
8. Do not make long-running Agent runs synchronous.
9. Do not let LLM directly execute tools.
10. After finishing, update PROJECT_STATUS.md and CHANGELOG.md.
```

## 7. 任务结束交接模板

每次 Codex 完成任务后，应写交接记录：

```md
# Task Handoff

## Changed Files

- xxx
- xxx

## Implemented

- xxx
- xxx

## Not Implemented

- xxx
- xxx

## How To Test

```bash
mvn test
pytest
npm run build
```

## Risks

- xxx

## Next Suggested Task

- xxx
```

建议保存到：

```text
docs/handoffs/YYYY-MM-DD-task-name.md
```

## 8. 检查脚本

项目应提供：

```bash
scripts/check-api.sh
scripts/check-runtime.sh
scripts/check-web.sh
scripts/check-all.sh
scripts/smoke-test.sh
```

每个任务完成前至少运行相关检查。

## 9. 推荐开发顺序

### 阶段一：项目骨架

1. monorepo 目录结构；
2. docker-compose；
3. PostgreSQL / Redis / MinIO；
4. Spring Boot API skeleton；
5. FastAPI Runtime skeleton；
6. Vue skeleton；
7. Nginx config；
8. `.env.example`；
9. README startup guide。

### 阶段二：后端基础

1. JWT 登录；
2. 当前用户上下文；
3. tenant_id 上下文；
4. audit_log 服务；
5. Agent Config CRUD；
6. Tool Config CRUD；
7. Output Schema 管理。

### 阶段三：Agent Run 主链路

1. 创建 Agent Run；
2. Run 状态机；
3. Planner；
4. Executor；
5. Tool Gateway；
6. AgentState 快照；
7. Trace Span；
8. SSE 状态推送。

### 阶段四：示例 Agent

1. 政策文件上传；
2. 文档解析；
3. 切片；
4. pgvector 检索；
5. 企业资料模拟表；
6. 条件匹配工具；
7. 材料清单工具；
8. 报告生成工具。

### 阶段五：治理增强

1. Structured Output 校验；
2. Tool Contract 校验；
3. 失败诊断；
4. Eval Dataset；
5. Eval Case；
6. 批量评测；
7. 评测报告；
8. Human Review；
9. Memory Manager；
10. Memory Guard。

## 10. 第一批 Codex 任务建议

### Task 1：实现 JWT 登录

范围：

1. user_account 表；
2. 登录接口；
3. JWT 工具类；
4. Security Filter；
5. `/api/auth/me`；
6. 初始化 admin 用户；
7. 基础测试。

不做：

1. 完整 RBAC；
2. 多租户管理页面；
3. 前端登录页。

### Task 2：实现 Agent Config CRUD

范围：

1. entity；
2. mapper/repository；
3. service；
4. controller；
5. DTO；
6. validation；
7. tenant_id 过滤；
8. audit_log。

不做：

1. Runtime 调用；
2. Planner；
3. Tool Gateway。

### Task 3：实现 Tool Config CRUD

范围：

1. tool_config CRUD；
2. input_schema 校验；
3. output_schema 校验；
4. risk_level 枚举；
5. enable / disable；
6. audit_log。

不做：

1. 工具真实执行；
2. 人工审核；
3. Runtime 集成。