# agentflow-web

AgentFlow 的 Vue 3 企业管理控制台。

Current scope:

- JWT 登录与当前标签页会话恢复
- 受保护路由和当前用户/租户上下文
- Run 状态查询
- Step、Tool Call、AgentState 和 Trace 分页明细
- 运行中 Run 的受认证 SSE 状态更新、断线重连和轮询降级

Next tasks:

- Agent Config page
- Tool Config page
- Run 创建和控制操作
- Human Review 页面

本地开发默认使用同源 `/api`。如需直接连接其他 API 地址，可通过
`VITE_API_BASE_URL` 覆盖，但生产部署应继续由 Nginx 提供同源反向代理。
