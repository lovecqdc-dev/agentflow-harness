# CHANGELOG.md

## 0.1.0 - Initial Skeleton

### Changed

- The frontend now registers only the Element Plus controls it uses and lazy-loads route views, reducing the main production JavaScript bundle from about 1,047 kB to about 444 kB.
- The Vite development server now binds to loopback by default; production remains a static Nginx build.
- Request-validation and unexpected API exceptions now return fixed messages instead of exposing passwords, DTO contents, JDBC SQL, connection details, or persisted data.
- Runtime Consumer now processes Run messages with bounded concurrency, atomically renews Pending ownership during long work, and repeatedly advances database-backed steps until review, terminal, active, or configured operation-limit boundaries.
- Retryable Tool and Synthesis failures now use a short configured delay inside the owned message, while database/Redis/model infrastructure failures remain Pending for Consumer Group recovery.
- Runtime deployment configuration now exposes consumer concurrency, retry delay, per-message operation limit, and independent Synthesis timeout/context/output/retry limits.
- Runtime Consumer claim-idle validation now covers the largest Planner, Synthesis, or Tool Gateway timeout plus a lease buffer.
- AgentState snapshots now represent running, review-waiting, retryable, completed, failed, and terminal Run states without storing raw Tool inputs or outputs.
- Runtime resume/cancel placeholders now return `501` behind internal authentication instead of falsely reporting accepted operations.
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

- Authenticated Vue management-console shell with login, session restoration through `/api/auth/me`, protected routes, trusted tenant/user context, and logout.
- Read-only Run workspace with status lookup, Step/Tool Call/AgentState/Trace tabs, independent pagination, manual refresh, and active-Run polling.
- Responsive browser validation for desktop and mobile layouts, login/logout, detail loading, and session restoration.
- Tenant-scoped paged Run detail endpoints for Steps, Tool Calls, AgentState snapshots, and Trace spans, with database-level sensitive-column projection and concealed cross-tenant access.
- Run detail integration tests covering JWT enforcement, tenant filtering, pagination bounds, sensitive-field omission, rejected-access audits, and invalid persisted JSON masking.
- OpenAI-compatible Synthesis client with no tool capability, explicit untrusted-evidence handling, strict JSON object parsing, and Agent Output Schema validation.
- Transactional Synthesis step claims, expiring leases, finite retries, stale-claim protection, final output and model usage accounting, plus AgentState/Trace/Audit evidence.
- Isolated PostgreSQL Synthesis smoke validation covering success, retry recovery, stale-claim rejection, Schema mismatch, and persisted evidence counts.
- Isolated Redis 7 validation for the atomic Pending-owner heartbeat script.
- Tool Gateway governance with tenant-scoped Run/step locking, active-user checks, exact Agent-Tool binding, defensive Tool Contract validation, input/output JSON Schema validation, backend risk policy, and review blocking.
- Exact-code Tool adapter registry, bounded execution timeouts, deterministic idempotency keys, expiring claim leases, retry-budget enforcement, and fail-closed missing-adapter behavior.
- Transactional Tool Call, Agent Step, Run, dependency promotion, AgentState, Trace, and Audit persistence before and after each adapter call.
- PostgreSQL Tool Call attempt, claim lease, update timestamp, tenant idempotency uniqueness, and tenant/Run/step indexes with an idempotent existing-volume upgrade.
- Isolated PostgreSQL Tool Gateway smoke validation covering low-risk success, duplicate suppression, forged-idempotency rejection, high-risk review blocking, invalid-input rejection, and adapter non-invocation on blocked paths.
- Transactional Executor start with `PLAN_READY → RUNNING`, dependency-based initial `READY` steps, deterministic AgentState snapshots, Executor Trace/Audit, and idempotent Redis recovery.
- A Tool Gateway protocol that keeps all tool execution behind tenant, permission, schema, risk, and review enforcement.
- Runtime Planner with an OpenAI-compatible model adapter, strict JSON contract parsing, backend tool allowlist enforcement, dependency validation, and configured context limits.
- Transactional `agent_step` persistence with explicit `PLANNING → PLAN_READY/FAILED` transitions, Planner Trace/Audit records, token accounting, and retry-safe Redis acknowledgement.
- Runtime Redis Consumer Group with dynamic tenant Stream discovery, stale Pending recovery, bounded reads, and retry-safe ACK behavior.
- Idempotent tenant-scoped `QUEUED → PLANNING` claiming with transactional Trace/Audit and a protected internal start endpoint.
- Runtime service-token configuration and Stream tenant-key validation with durable cross-tenant rejection audit.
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
