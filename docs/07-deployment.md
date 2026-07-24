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

# Runtime
RUNTIME_BASE_URL=http://agentflow-runtime:8000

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
改成所有租户共享的队列，Runtime 后续必须使用与 API 相同的租户 key 规则和 `runId` 幂等策略。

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

该脚本只添加缺失的 Output Schema、Agent Run 字段和索引，不删除或重写业务记录。执行成功后再重建 `agentflow-api` 容器。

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
