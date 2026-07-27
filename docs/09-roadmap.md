# AgentFlow 开发路线图

## 1. 总体路线

AgentFlow 按企业级项目推进，不按 Demo 推进。

路线：

```text
项目骨架
↓
配置中心
↓
Agent Run 主链路
↓
Tool Gateway
↓
Trace
↓
示例业务 Agent
↓
结构化输出治理
↓
Eval Harness
↓
Human Review
↓
Memory Guard
↓
企业级权限和部署增强
```

## 2. Phase 1：企业级自部署 MVP 骨架

目标：

项目能在服务器上用 Docker Compose 启动。

功能：

1. monorepo 结构；
2. Spring Boot API 骨架；
3. FastAPI Runtime 骨架；
4. Vue3 Web 骨架；
5. PostgreSQL + pgvector；
6. Redis；
7. MinIO；
8. Nginx；
9. 数据库初始化脚本；
10. Codex 开发治理文档；
11. README 启动说明。

验收标准：

1. `docker compose up -d --build` 可启动；
2. `/api/health` 正常；
3. `/health` 正常；
4. 前端首页可访问；
5. PostgreSQL 初始化表成功。

## 3. Phase 2：后端基础能力

目标：

实现基础企业后台能力。

功能：

1. JWT 登录；
2. 当前用户上下文；
3. tenant_id 上下文；
4. audit_log；
5. Agent Config CRUD；
6. Tool Config CRUD；
7. Agent-Tool 绑定；
8. Output Schema 管理。

验收标准：

1. 可以登录；
2. 可以创建 Agent；
3. 可以创建 Tool；
4. 可以绑定 Agent 和 Tool；
5. 所有查询按 tenant_id 过滤；
6. 所有写操作写审计日志。

## 4. Phase 3：Agent Run 主链路

目标：

跑通一次 Agent 任务。

功能：

1. 创建 Agent Run；
2. Run 状态机；
3. Redis 队列；
4. Runtime start/resume/cancel；
5. Planner；
6. Executor；
7. Tool Gateway 基础版；
8. AgentState 快照；
9. Trace Span；
10. SSE 状态推送。

验收标准：

1. 用户创建任务后返回 runId；
2. run 状态能从 CREATED → QUEUED → PLANNING → RUNNING → SUCCEEDED；
3. 能查看 steps；
4. 能查看 tool calls；
5. 能查看 state snapshots；
6. 能查看 trace spans。

## 5. Phase 4：政策申报示例 Agent

目标：

内置一个可展示的业务 Agent。

功能：

1. 文件上传；
2. 文档解析；
3. 文档切片；
4. pgvector 向量索引；
5. doc_search_tool；
6. condition_extract_tool；
7. company_profile_tool；
8. condition_match_tool；
9. material_generate_tool；
10. report_generate_tool。

验收标准：

1. 上传政策文件；
2. 查询政策条款；
3. 查询模拟企业资料；
4. 逐项匹配政策条件；
5. 输出结构化结果；
6. Trace 能展示完整执行过程。

## 6. Phase 5：结构化输出与失败诊断

目标：

提升 Agent 可靠性。

功能：

1. JSON Schema 输出校验；
2. 输出自动修复；
3. failure_type 失败分类；
4. wrong_tool_selection 诊断；
5. invalid_tool_arguments 诊断；
6. schema_invalid 诊断；
7. evidence_mismatch 诊断；
8. diagnosis_json 生成。

验收标准：

1. 输出 JSON 不合规能识别；
2. 工具参数错误能识别；
3. 工具选择错误能识别；
4. 失败任务能展示失败原因和修复建议。

## 7. Phase 6：Eval Harness

目标：

支持批量评测和版本对比。

功能：

1. Eval Dataset；
2. Eval Case；
3. Eval Task；
4. Eval Result；
5. 批量运行；
6. 工具选择准确率；
7. 工具参数合规率；
8. 输出格式合规率；
9. 证据一致性评分；
10. 评测报告页面。

验收标准：

1. 可以创建测试集；
2. 可以添加测试样本；
3. 可以批量运行 Agent；
4. 可以查看评测总分；
5. 可以查看失败样本；
6. 可以对比不同 Agent / Prompt / Tool 版本。

## 8. Phase 7：Human Review

目标：

支持高风险工具人工审核。

功能：

1. human_review 表；
2. 待审核列表；
3. 审核通过；
4. 审核驳回；
5. 修改后通过；
6. 审核超时；
7. 审核写 Trace；
8. 审核写 Audit。

验收标准：

1. 高风险工具自动进入 WAITING_REVIEW；
2. 审核通过后继续执行；
3. 审核驳回后任务失败；
4. 审核记录可追溯。

## 9. Phase 8：Memory Manager 与 Memory Guard

目标：

支持长期记忆，但防止记忆污染任务。

功能：

1. memory_record；
2. 短期记忆；
3. 会话记忆；
4. 长期记忆；
5. 记忆召回；
6. 相关性过滤；
7. 过期过滤；
8. 租户隔离；
9. 记忆写入审计。

验收标准：

1. 用户偏好可以被记忆；
2. 业务事实必须有来源；
3. 无关记忆不进入 AgentState；
4. 记忆召回写 Trace；
5. 用户偏好不能影响事实判断。

## 10. Phase 9：企业级增强

目标：

达到企业内部试点使用标准。

功能：

1. 完整 RBAC；
2. 多租户管理；
3. Prompt 版本管理；
4. Tool 版本管理；
5. 模型配置中心；
6. 资源配额；
7. 操作审计；
8. 日志脱敏；
9. 监控告警；
10. 备份恢复；
11. HTTPS；
12. 部署脚本。

验收标准：

1. 多角色权限可用；
2. 租户数据隔离；
3. 敏感日志脱敏；
4. 备份脚本可用；
5. 服务器重启后服务自动恢复；
6. 企业内部可试点使用。

## 11. 当前优先级

当前 JWT、租户上下文、配置中心、Agent Run 异步投递、Planner、Executor 多步骤调度、Tool
Gateway 基础治理、SYNTHESIS 严格输出校验、对应 AgentState/Trace/Audit、租户范围 Run
明细查询、租户范围 SSE 状态推送，以及前端认证壳层和只读 Run 工作台已经完成。SSE 以
PostgreSQL 为事实源，具备 JWT/租户校验、最小事件、心跳、重连、容量限制和轮询降级。

当前最优先做：

1. Human Review 处理闭环；
2. Agent 与 Tool 配置管理页面；
3. 其他受治理的生产 Tool 适配器；
4. Structured Output 自动修复与失败诊断；
5. Run pause 与 timeout 闭环。
