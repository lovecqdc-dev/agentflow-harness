# CHANGELOG.md

## 0.1.0 - Initial Skeleton

### Changed

- Docker Compose now exposes only Nginx; database, Redis, MinIO, API, Runtime, and Web services remain on the Docker network. Nginx host ports are configurable through `NGINX_HTTP_PORT` and `NGINX_HTTPS_PORT`.
- Nginx now maps `/runtime/health` to the Runtime service health endpoint correctly.
- Runtime image builds now use longer pip download timeouts, retries, and a configurable PyPI mirror for self-hosted server networks.
- Docker deployment now defaults to configurable China-accessible image mirror prefixes for base images and Compose service images.
- `agentflow-api` Docker builds now use a Maven mirror configuration and verbose Maven output for easier server-side troubleshooting.
- `agentflow-api` packaging now explicitly runs Spring Boot `repackage`, so the deployment image receives an executable application JAR.
- Docker Compose now fixes its project name as `agentflow`, preventing container-name conflicts when the compose file is invoked by path.
- `agentflow-api` Maven compilation now targets Java 17 so Java record types compile correctly.
- `scripts/check-api.sh` now falls back to a Maven JDK 17 Docker image when the host does not provide Java 17.

### Added

- Explicit Agent Run transition validation with optimistic status updates and terminal-state protection.
- PostgreSQL Run dispatch outbox with bounded retry leases, tenant-isolated Redis Streams, dispatch Trace, and audit records.
- Tenant-scoped `GET /api/runs/{runId}` status lookup with JWT protection, safe response fields, cross-tenant concealment, and rejected-access audit records.
- Tenant-scoped Agent Run submission for published Agents with `CREATED → QUEUED` persistence, creation Trace spans, and audit records.
- Idempotent PostgreSQL upgrade script for existing data volumes, covering Output Schema and Agent Run additions.
- Tenant-scoped Output Schema CRUD with JSON contract persistence, logical disable, audit records, and Agent output-schema reference validation.
- Tenant-scoped Agent-Tool relation management with lifecycle checks, logical relation disable, and audit records.
- Tenant-scoped Tool Config CRUD with JSON Tool Contract persistence, risk-policy enforcement, logical disable, and integration tests.
- Tenant-scoped Agent Config CRUD with paged listing, controlled publish/disable/archive actions, and version lookup.
- Agent configuration audit records, lifecycle validation, cross-tenant access blocking, and Agent API integration tests.
- `agentflow-api` JWT authentication with `POST /api/auth/login` and `GET /api/auth/me`.
- `user_account` table, default admin seed, BCrypt password storage, and test-only H2 auth schema.
- Current user and tenant context foundation for future tenant-filtered APIs.
- Login success, login failure, and current-user audit records.
- Monorepo project structure.
- Codex development governance docs.
- Docker Compose deployment.
- PostgreSQL + pgvector, Redis, MinIO, Nginx services.
- Spring Boot API skeleton.
- FastAPI Runtime skeleton.
- Vue3 Web skeleton.
- Initial database schema.
- Deployment scripts.
- Check scripts.
