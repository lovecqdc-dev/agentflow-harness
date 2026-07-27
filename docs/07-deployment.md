# AgentFlow 部署设计

## 1. 部署目标

第一阶段支持单服务器 Docker Compose 私有化部署。

目标：

1. 在自租服务器上部署；
2. 支持 Nginx 反向代理；
3. 支持 PostgreSQL 数据持久化；
4. 支持 Redis 持久化；
5. 支持 MinIO 文件存储；
6. 支持日志目录挂载；
7. 支持环境变量配置；
8. 支持备份脚本；
9. 支持后续 HTTPS 配置；
10. 支持后续企业内网部署。

## 2. 推荐服务器配置

最低配置：

```text
2 核 CPU
4 GB RAM
80 GB 磁盘
Ubuntu 22.04 / CentOS 7+
```

推荐配置：

```text
4 核 CPU
8 GB RAM
160 GB SSD
Ubuntu 22.04 LTS
```

说明：

第一阶段不建议在服务器上跑本地大模型。
模型调用可以使用 DeepSeek、通义千问、OpenAI Compatible API 或企业内网模型网关。

## 3. 推荐部署目录

```text
/opt/agentflow/
├── docker-compose.yml
├── .env
├── nginx/
├── data/
│   ├── postgres/
│   ├── redis/
│   ├── minio/
│   └── logs/
├── backups/
└── scripts/
```

## 4. 环境变量

`.env.example`：

```env
# Base
APP_ENV=prod
APP_DOMAIN=localhost
PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
NGINX_HTTP_PORT=80
NGINX_HTTPS_PORT=443

# PostgreSQL
POSTGRES_DB=agentflow
POSTGRES_USER=agentflow
POSTGRES_PASSWORD=change_me

# Redis
REDIS_PASSWORD=change_me
RUN_DISPATCH_ENABLED=true
RUN_DISPATCH_FIXED_DELAY_MS=1000
RUN_DISPATCH_BATCH_SIZE=20
RUN_DISPATCH_RETRY_DELAY_SECONDS=10
RUN_DISPATCH_CLAIM_TIMEOUT_SECONDS=60
RUN_DISPATCH_STREAM_PREFIX=agentflow:tenant
RUNTIME_CONSUMER_ENABLED=true
RUNTIME_CONSUMER_GROUP=agentflow-runtime
RUNTIME_CONSUMER_BATCH_SIZE=20
RUNTIME_CONSUMER_CONCURRENCY=4
RUNTIME_CONSUMER_BLOCK_MS=1000
RUNTIME_CONSUMER_CLAIM_IDLE_MS=120000
RUNTIME_CONSUMER_SCAN_INTERVAL_SECONDS=2
RUNTIME_CONSUMER_ERROR_DELAY_SECONDS=2
RUNTIME_CONSUMER_RETRY_DELAY_SECONDS=2
RUNTIME_CONSUMER_MAX_OPERATIONS_PER_MESSAGE=1200

# MinIO
MINIO_ROOT_USER=agentflow
MINIO_ROOT_PASSWORD=change_me

# JWT
JWT_SECRET=change_me_long_random_secret_at_least_32_chars
JWT_EXPIRE_MINUTES=1440

# LLM
LLM_PROVIDER=openai_compatible
LLM_BASE_URL=https://api.deepseek.com
LLM_API_KEY=change_me
LLM_MODEL=deepseek-chat
PLANNER_REQUEST_TIMEOUT_SECONDS=30
PLANNER_MAX_OUTPUT_TOKENS=4096
PLANNER_MAX_CONTEXT_CHARS=100000
SYNTHESIS_REQUEST_TIMEOUT_SECONDS=30
SYNTHESIS_MAX_OUTPUT_TOKENS=4096
SYNTHESIS_MAX_CONTEXT_CHARS=100000
SYNTHESIS_RETRY_COUNT=2
TOOL_GATEWAY_MAX_TIMEOUT_SECONDS=60

# Runtime
RUNTIME_BASE_URL=http://agentflow-runtime:8000
RUNTIME_INTERNAL_TOKEN=change_me_runtime_internal_token_at_least_32_chars

# File
MAX_UPLOAD_SIZE_MB=50
```

## 5. Docker Compose 启动

```bash
cp .env.example .env
docker compose --project-name agentflow -f deploy/docker-compose.yml --env-file .env up -d --build
```

`agentflow-api` is packaged as an executable Spring Boot JAR during this build; its container starts the JAR with `java -jar`. The explicit Compose project name keeps container and network names stable when the file is invoked by path.

`RUN_DISPATCH_ENABLED` 控制 API 的 PostgreSQL outbox 发布器。生产环境默认启用；本地只读调试可以关闭。
发布器每次最多处理 `RUN_DISPATCH_BATCH_SIZE` 条事件，失败后按配置延迟重试。不要将 Stream key
改成所有租户共享的队列。Runtime 使用相同的租户 key 规则和 `runId` 幂等策略，并通过
`RUNTIME_CONSUMER_CLAIM_IDLE_MS` 控制崩溃实例 Pending 消息的重新领取时间。活动消费者会在处理
长 Run 时原子刷新所有权；`RUNTIME_CONSUMER_CONCURRENCY` 限制单实例同时处理的消息数，
`RUNTIME_CONSUMER_MAX_OPERATIONS_PER_MESSAGE` 防止异常链路无限占用一条消息。

`RUNTIME_INTERNAL_TOKEN` 是 Runtime Run 内部接口的服务间令牌，部署时必须替换示例值且至少
32 个字符。该令牌不用于 Redis 消费，不应出现在 Nginx 配置、命令行参数或日志中。
已有部署的 `.env` 在重建 Runtime 前必须补充该变量，否则 Docker Compose 会拒绝生成配置。
不连接 PostgreSQL/Redis 的本地健康检查模式可以显式设置 `RUNTIME_CONSUMER_ENABLED=false`。

启用 Runtime 消费者也会启用 Planner，因此 `LLM_PROVIDER` 当前必须为 `openai_compatible`，
`LLM_BASE_URL` 必须是有效 HTTP(S) 地址，并且 `LLM_API_KEY` 不能为空。
`RUNTIME_CONSUMER_CLAIM_IDLE_MS` 必须大于单次 Planner、SYNTHESIS、
`TOOL_GATEWAY_MAX_TIMEOUT_SECONDS` 最大超时和 10 秒调用租约缓冲，作为消息续租故障时的恢复保护。
Tool Contract 的 `timeout_seconds` 如果超过部署上限会被 Runtime 作为非法契约拒绝。
`PLANNER_MAX_CONTEXT_CHARS` 在发起网络请求前限制用户任务、Agent Prompt、Run 输入和 Tool
Contract 的合计规模。
`SYNTHESIS_MAX_CONTEXT_CHARS` 限制用户任务、Agent Prompt、Run 输入、Output Schema 和已校验工具
证据的合计规模；`SYNTHESIS_RETRY_COUNT` 表示首次调用之外允许的重试次数。

Runtime 当前不内置生产 Tool 适配器。适配器必须在进程启动时按精确 `tool_code` 注册，密钥和连接
配置继续通过环境变量或后续 Secret 机制注入，不能写入 `tool_config` 的 Schema、代码或日志。没有
注册适配器的 Tool 会留下失败证据并失败关闭，不会退回到任意 HTTP、SQL 或 Shell 调用。

只修改 `.env` 不会改变已经运行容器的环境变量或 Redis `--requirepass` 启动参数。变更
`REDIS_PASSWORD` 后必须使用同一份 `.env` 重建 Redis、API 和 Runtime，数据卷会继续保留：

```bash
docker compose --project-name agentflow -f deploy/docker-compose.yml --env-file .env \
  up -d --force-recreate redis agentflow-api agentflow-runtime
```

重建后应检查三个容器均处于运行状态，并确认 Runtime 日志中没有
`AuthenticationError`。不要通过反复重启掩盖密码不一致问题，应比较 Compose 渲染配置与容器实际配置。

查看状态：

```bash
docker ps
```

健康检查：

```bash
curl http://localhost:${NGINX_HTTP_PORT:-80}/api/health
curl http://localhost:${NGINX_HTTP_PORT:-80}/runtime/health
```

### 已初始化数据库升级

`init.sql` 只会在 PostgreSQL 数据目录首次创建时由容器执行。部署到已有数据卷前，先完成备份，再从项目根目录执行幂等升级脚本：

```bash
docker exec -i agentflow-postgres \
  psql -U "${POSTGRES_USER:-agentflow}" -d "${POSTGRES_DB:-agentflow}" \
  < deploy/postgres/upgrade.sql
```

该脚本只添加缺失的 Output Schema、Agent Run、Planner、AgentState、Tool Call 和 Synthesis
租约字段及索引；历史 Tool Call 的幂等键会按稳定规则补齐，不删除业务记录。执行成功后再重建
`agentflow-api` 和 `agentflow-runtime` 容器。

访问地址：

```text
前端：http://localhost:${NGINX_HTTP_PORT:-80}
API：http://localhost:${NGINX_HTTP_PORT:-80}/api/health
Runtime：http://localhost:${NGINX_HTTP_PORT:-80}/runtime/health
MinIO Console：默认不对宿主机暴露
Nginx：http://localhost
```

## 6. Docker Compose 服务

服务清单：

1. postgres；
2. redis；
3. minio；
4. agentflow-api；
5. agentflow-runtime；
6. agentflow-web；
7. nginx。

## 7. Nginx 配置

```nginx
server {
    listen 80;
    server_name _;

    client_max_body_size 50m;

    location / {
        proxy_pass http://agentflow-web:80;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }

    location /api/ {
        proxy_pass http://agentflow-api:8080/api/;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }

    location /runtime/ {
        proxy_pass http://agentflow-runtime:8000/;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }

    location /sse/ {
        proxy_pass http://agentflow-api:8080/sse/;
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_buffering off;
        proxy_cache off;
    }
}
```

## 8. HTTPS 配置

后续正式部署建议使用：

```text
Nginx + Certbot + Let's Encrypt
```

或者使用云厂商证书。

HTTPS 配置后：

1. 强制 HTTP 跳转 HTTPS；
2. Cookie 设置 Secure；
3. JWT 传输只走 HTTPS；
4. MinIO Console 不建议暴露公网；
5. PostgreSQL、Redis 不暴露公网。

## 9. 端口建议

| 服务 | 内部端口 | 是否公网暴露 |
|---|---|---|
| Nginx | 80 / 443 | 是 |
| agentflow-web | 80 | 仅 Docker 内网 |
| agentflow-api | 8080 | 仅 Docker 内网 |
| agentflow-runtime | 8000 | 仅 Docker 内网 |
| PostgreSQL | 5432 | 仅 Docker 内网 |
| Redis | 6379 | 仅 Docker 内网 |
| MinIO API | 9000 | 仅 Docker 内网 |
| MinIO Console | 9001 | 仅 Docker 内网 |

## 10. 备份策略

需要备份：

1. PostgreSQL；
2. MinIO 文件；
3. `.env`；
4. Nginx 配置；
5. 上传文件和报告；
6. 初始化 SQL 和迁移脚本。

备份脚本示例：

```bash
#!/usr/bin/env bash
set -euo pipefail

BASE_DIR="/opt/agentflow"
BACKUP_DIR="$BASE_DIR/backups/$(date +%Y%m%d_%H%M%S)"
mkdir -p "$BACKUP_DIR"

docker exec agentflow-postgres pg_dump -U "${POSTGRES_USER:-agentflow}" "${POSTGRES_DB:-agentflow}" > "$BACKUP_DIR/agentflow.sql"

if [ -d "$BASE_DIR/deploy/data/minio" ]; then
  tar -czf "$BACKUP_DIR/minio.tar.gz" "$BASE_DIR/deploy/data/minio"
fi

if [ -f "$BASE_DIR/.env" ]; then
  cp "$BASE_DIR/.env" "$BACKUP_DIR/.env.backup"
fi

echo "Backup completed: $BACKUP_DIR"
```

## 11. 日志目录

建议挂载：

```text
/opt/agentflow/data/logs/api
/opt/agentflow/data/logs/runtime
/opt/agentflow/data/logs/nginx
```

## 12. 上线检查清单

上线前检查：

1. `.env` 中所有默认密码已修改；
2. JWT_SECRET 足够长；
3. PostgreSQL 不暴露公网；
4. Redis 不暴露公网；
5. MinIO Console 不暴露公网；
6. Nginx 配置 client_max_body_size；
7. 日志目录可写；
8. 备份脚本可执行；
9. `/api/health` 正常；
10. `/health` 正常；
11. 前端能访问；
12. Docker 容器 restart 策略已配置；
13. 服务器防火墙只开放必要端口。

## 13. 后续企业增强

后续可升级：

1. PostgreSQL 主从；
2. Redis Sentinel；
3. MinIO 集群；
4. API 多副本；
5. Runtime 多副本；
6. Prometheus + Grafana；
7. OpenTelemetry；
8. Kubernetes；
9. 企业 SSO；
10. 私有模型网关。
