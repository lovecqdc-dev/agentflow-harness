# PROJECT_STATUS.md

## Current Phase

Phase 3: Agent Run chain foundation.

## Completed

- Created monorepo structure.
- Added Codex governance files.
- Added Docker Compose for PostgreSQL + pgvector, Redis, MinIO, Spring Boot API, FastAPI Runtime, Vue Web, Nginx.
- Added initial PostgreSQL schema script.
- Added Spring Boot API skeleton.
- Added FastAPI Runtime skeleton.
- Added Vue 3 frontend skeleton.
- Added deployment and check scripts.
- Added configurable Docker Hub mirror prefixes for Docker Compose deployment.
- Added a Maven mirror configuration for containerized `agentflow-api` builds.
- Fixed `agentflow-api` Maven compiler release to Java 17 for container builds.
- Updated API check script to fall back to a Maven JDK 17 Docker image when host `JAVA_HOME` is not Java 17.
- Implemented `agentflow-api` JWT authentication, current user context, tenant context foundation, and login audit records.
- Implemented tenant-scoped Agent Config CRUD, controlled Agent lifecycle actions, and Agent configuration audit records.
- Implemented tenant-scoped Tool Config CRUD, JSON Tool Contract persistence, backend-enforced risk review rules, logical disable, and audit records.
- Implemented Agent-Tool relation management with tenant isolation, Agent and Tool lifecycle checks, logical relation disable, and audit records.
- Implemented tenant-scoped Output Schema CRUD with JSON contract persistence, logical disable, audit records, and optional enabled-schema references from Agent configurations.
- Implemented tenant-scoped Agent Run creation for published Agents, including persisted `CREATED → QUEUED` state transition, minimal state Trace, and audit records without synchronous Runtime execution.
- Implemented tenant-scoped Agent Run status lookup with safe response fields, JWT protection, concealed cross-tenant access, and failed-access audit records.
- Implemented the explicit Agent Run transition graph with optimistic status predicates and terminal-state protection.
- Implemented reliable tenant-scoped Redis Stream dispatch through a PostgreSQL outbox, bounded claiming, retry leases, dispatch Trace, and audit records.
- Implemented the Runtime Redis Consumer Group with dynamic tenant Stream discovery, stale Pending recovery, tenant-key validation, and retry-safe ACK behavior.
- Implemented idempotent tenant-scoped `QUEUED → PLANNING` claiming with transactional Trace/Audit and a service-token-protected internal start endpoint.
- Implemented the Runtime Planner with an OpenAI-compatible model adapter, strict JSON response contracts, registered-tool allowlisting, `max_steps` and dependency enforcement, and bounded context.
- Implemented transactional plan persistence to `agent_step`, explicit `PLANNING → PLAN_READY/FAILED` transitions, token/duration accounting, and Planner Trace/Audit without storing raw prompts or model responses.
- Updated Redis acknowledgement semantics so transient Planner, Executor, Synthesis, or database failures remain Pending while idempotent completion, review waits, and durable terminal failures are acknowledged.
- Implemented transactional Executor start with defensive plan validation, dependency-based initial `READY` steps, explicit `PLAN_READY → RUNNING`, and idempotent duplicate handling.
- Implemented the first immutable AgentState snapshot with a deterministic snapshot identifier, versioned JSON contract, Executor/state Trace, and Audit in the same transaction.
- Implemented the Tool Gateway governance foundation with tenant-scoped locking, active-user validation, exact Agent-Tool binding, defensive Tool Contract checks, JSON Schema validation, backend risk/review enforcement, and fail-closed adapter lookup.
- Implemented deterministic Tool Call idempotency keys, attempt limits, expiring claim leases, stale-claim protection, Tool Trace/Audit, and transactional step/Run/AgentState updates around adapter execution.
- Implemented the first concrete governed Tool adapter, `policy_lookup`, with an API-compatible exact tool code, a fixed read-only upstream path, strict typed input/output contracts, tenant propagation, HTTPS-by-default transport, an independent service token, redirect blocking, and bounded timeout/response size.
- Implemented JWT-protected public Run resume/cancel APIs and fixed-address, service-token-protected Runtime control contracts with tenant and ACTIVE-requester revalidation.
- Implemented `PAUSED → RUNNING` resume with reliable outbox reactivation, plus transactional `RUNNING/WAITING_REVIEW/PAUSED → CANCELING → CANCELED` cancellation that closes unfinished steps, active Tool Calls, pending reviews, execution Trace, claims, and leases.
- Added resume/cancel AgentState snapshots, deterministic control Trace, user/system Audit evidence, idempotent retries, and stale Tool/Synthesis result protection.
- Implemented bounded-concurrency multi-step Executor scheduling: one Redis Run message repeatedly selects database-backed steps, applies finite retry delays, stops on review/terminal states, and retains Pending ownership on transient or active work.
- Implemented Redis Pending message heartbeats with an atomic owner check and lease refresh, so long Planner, Tool, and Synthesis chains are not reclaimed while their consumer is still active.
- Implemented dependency promotion after Tool success and direct final-output validation when a Tool result completes a Run without Synthesis.
- Implemented independent Synthesis execution with an OpenAI-compatible no-tools client, untrusted-evidence Prompt boundary, strict JSON object parsing, bounded context/output, and Agent Output Schema validation.
- Implemented Synthesis attempt leases, finite retries, stale-claim protection, final-output/token/duration persistence, and transactional AgentState/Trace/Audit updates.
- Added immutable Tool step AgentState snapshots that store step status sets and Tool Call references without copying raw Tool inputs or outputs.
- Implemented tenant-scoped paged Run detail APIs for Steps, Tool Calls, AgentState snapshots, and Trace spans, with concealed cross-tenant access and database-level sensitive-column projection.
- Added Run detail integration coverage for JWT enforcement, tenant filtering, stable pagination, response-field minimization, invalid stored JSON masking, and rejected-access audit records.
- Implemented the first authenticated `agentflow-web` management-console slice with login, session restoration, protected routes, trusted current-user/tenant display, logout, and controlled error messages.
- Implemented a read-only Run workspace backed by the status, Step, Tool Call, AgentState, and Trace APIs, including per-resource pagination, manual refresh, active-Run polling, and terminal-state polling shutdown.
- Implemented tenant-scoped Run status SSE with JWT/ACTIVE-user checks, concealed cross-tenant access, PostgreSQL grouped polling, minimal unified events, deterministic reconnect IDs, heartbeats, terminal completion, and bounded instance/user capacity.
- Integrated authenticated fetch-based SSE into the Run workspace without placing JWTs in URLs, including current-step display, bounded reconnect backoff, lifecycle cleanup, and five-second polling fallback.
- Updated Nginx to preserve the Run events API path, disable proxy buffering, and keep the upstream connection alive beyond the configured SSE lifetime.
- Added SSE integration coverage for initial/terminal events, sensitive-field omission, JWT enforcement, cross-tenant concealment/audit, and per-user connection limits.
- Implemented the Human Review processing foundation with tenant-scoped pending/detail APIs, reviewer-role checks in both API and Runtime, service-token-protected approve/reject contracts, and concealed cross-tenant access.
- Added one-review-per-Tool-Call persistence, transactional `PENDING → APPROVED/REJECTED` decisions, legal Run/Step/Tool Call transition enforcement, and same-decision idempotency without opposite-decision overwrite.
- Approved Tool Calls now return to the reliable asynchronous Run chain as `REVIEW_APPROVED → EXECUTING`; rejected calls terminate without creating a Tool claim or invoking an adapter.
- Added Human Review AgentState, Tool Trace, and user/system Audit evidence in the same PostgreSQL transaction as each decision, without copying raw Tool inputs, outputs, comments, prompts, credentials, or internal tokens into Trace/Audit.
- Validated the Web console through a production build and browser interaction at 1440px and 390px widths, including login, Run lookup, all detail tabs, session restoration, logout, and horizontal-overflow checks.
- Validated the Runtime consumer against real PostgreSQL and Redis: the test Run reached `PLANNING`, Trace/Audit were persisted once, and the Consumer Group had no Pending message.
- Validated the Planner in isolated real PostgreSQL and Redis containers with a controlled model endpoint: the Run reached `PLAN_READY`, two steps and both Planner/state Trace records were persisted, Audit was written once, and Redis Pending was empty.
- Validated `deploy/postgres/upgrade.sql` twice against PostgreSQL to confirm the Planner columns and index are idempotent.
- Validated the Planner-to-Executor chain in isolated real PostgreSQL and Redis containers: the Run reached `RUNNING`, initial steps became `READY/PENDING`, one AgentState and one Executor Audit were persisted, duplicate delivery stayed idempotent, and Redis Pending was empty.
- Validated AgentState database upgrade idempotency and legacy snapshot backfill against PostgreSQL.
- Validated Tool Gateway against isolated real PostgreSQL: the low-risk path called the adapter once and succeeded, duplicate execution was suppressed, a forged idempotency key was rejected without modifying the original call, HIGH risk stopped at `WAITING_REVIEW`, invalid input failed before adapter execution, and Tool Call/AgentState/Trace/Audit records were consistent.
- Validated `policy_lookup` against a controlled local fake upstream, covering exact request path and headers, typed payload normalization, strict response parsing, retryable/permanent status mapping, redirect rejection, response-size limits, malformed output, invalid input, network failure, secret-safe errors, and explicit registry enablement.
- Validated Run control through Runtime repository/API tests and Spring API integration tests, covering internal-token enforcement, requester identity, tenant concealment, legal-state checks, resume redispatch, cancel cleanup, idempotency, Runtime-unavailable handling, and terminal Pending acknowledgement.
- Validated Human Review through Runtime repository/API tests and Spring API integration tests, covering role and tenant enforcement, safe response projection, approve redispatch, reject-without-redispatch, idempotency, stable conflicts, and transactional evidence.
- Validated the Tool Call database upgrade twice, including claim columns and the tenant idempotency unique index.
- Validated Synthesis against isolated real PostgreSQL: success, retry-then-success, stale-claim rejection, Schema mismatch failure, and AgentState/Trace/Audit counts all matched persisted state.
- Validated the Redis 7 Consumer Group heartbeat Lua against an isolated real Redis instance.
- Validated an isolated AgentFlow Docker Compose deployment through Nginx, including API and Runtime health endpoints, JWT authentication, Agent lifecycle access, and audit logging.

## In Progress

- None.

## Not Started

- Additional concrete governed Tool adapters.
- AgentState snapshots for timeout paths.
- Structured Output automatic repair and failure diagnosis beyond the implemented strict validation.
- Policy application example Agent.
- File upload and document indexing.
- Eval Harness.
- Human Review management pages, modified approval, and review expiry.
- Memory Guard.
- Full RBAC and tenant isolation.

## Current Architecture

- `agentflow-api`: Spring Boot business backend.
- `agentflow-runtime`: FastAPI runtime.
- `agentflow-web`: Vue 3 frontend.
- PostgreSQL stores business data, Trace, Eval, AgentState, Audit.
- Redis handles queue, cache, lock, and runtime status.
- MinIO stores uploaded files and generated reports.
- Nginx handles reverse proxy.

## Important Constraints

- Do not implement synchronous long-running Agent execution.
- Do not let LLM directly call tools.
- Do not bypass Tool Contract validation.
- Do not remove `tenant_id` fields.
- Do not store API keys in code.
- Do not merge API and Runtime services.
