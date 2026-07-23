# AgentFlow

AgentFlow 是一套企业级工具调用型 Agent 执行评测与可靠性治理平台。

它不是普通聊天机器人，也不是简单 RAG Demo，而是面向企业内部 Agent 应用的 Agent Harness。

## 核心能力

- Agent 配置管理
- Tool Registry 工具注册中心
- Tool Contract 工具契约
- Planner-Executor 任务编排
- AgentState 状态持久化
- Tool Gateway 工具治理
- Trace 执行链路追踪
- Structured Output 结构化输出校验
- Eval Harness 自动评测
- Human Review 人工审核
- RBAC、审计、多租户预留
- Docker Compose 私有化部署

## 项目结构

```text
agentflow/
├── agentflow-api/        # Spring Boot 业务后端
├── agentflow-runtime/    # FastAPI Agent Runtime
├── agentflow-web/        # Vue3 前端
├── deploy/               # Docker Compose / Nginx / 初始化脚本
├── docs/                 # 项目设计文档
├── scripts/              # 检查、部署、备份脚本
├── AGENTS.md             # Codex 项目规则
├── PROJECT_STATUS.md     # 当前项目状态
├── DECISIONS.md          # 架构决策
├── TASKS.md              # 任务池
└── CHANGELOG.md          # 变更记录
```
## Core Design Documents

- `docs/01-enterprise-design.md`：企业级总体设计文档
- `docs/02-architecture.md`：架构设计
- `docs/03-database-design.md`：数据库设计
- `docs/04-api-design.md`：接口设计
- `docs/05-state-machine.md`：状态流转
- `docs/06-security-boundary.md`：安全边界
- `docs/07-deployment.md`：部署说明
- `docs/08-codex-workflow.md`：Codex 开发流程
- `docs/09-roadmap.md`：开发路线图

## 本地启动

```bash
cp .env.example .env
docker compose -f deploy/docker-compose.yml --env-file .env up -d --build
```

默认部署镜像前缀使用国内可访问镜像源。若需要切换到企业私有镜像仓库或其他加速源，修改 `.env` 中的：

```env
DOCKERHUB_LIBRARY_PREFIX=docker.m.daocloud.io/library
DOCKERHUB_PGVECTOR_PREFIX=docker.m.daocloud.io/pgvector
DOCKERHUB_MINIO_PREFIX=docker.m.daocloud.io/minio
```

`agentflow-api` 容器构建时默认使用 `agentflow-api/docker/maven-settings.xml` 中的 Maven 镜像配置，避免服务器访问 Maven Central 超时。

访问：

- 前端：http://localhost:${NGINX_HTTP_PORT:-80}
- API 健康检查：http://localhost:${NGINX_HTTP_PORT:-80}/api/health
- Runtime 健康检查：http://localhost:${NGINX_HTTP_PORT:-80}/runtime/health
- MinIO Console：默认不对宿主机暴露

## 开发检查

```bash
bash scripts/check-all.sh
```
