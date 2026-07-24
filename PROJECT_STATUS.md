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
- Validated an isolated AgentFlow Docker Compose deployment through Nginx, including API and Runtime health endpoints, JWT authentication, Agent lifecycle access, and audit logging.

## In Progress

- None.

## Not Started

- Redis queue dispatch and Runtime start/resume/cancel integration.
- Planner.
- Executor.
- Tool Gateway.
- Trace timeline.
- Structured Output validation.
- Policy application example Agent.
- File upload and document indexing.
- Eval Harness.
- Human Review.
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
