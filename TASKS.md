# TASKS.md

## Phase 1: Project Skeleton

- [x] Create monorepo structure.
- [x] Add Docker Compose.
- [x] Add database init SQL.
- [x] Add Spring Boot API skeleton.
- [x] Add FastAPI Runtime skeleton.
- [x] Add Vue Web skeleton.
- [x] Add Nginx config.
- [x] Add Codex governance docs.

## Phase 2: Backend Foundation

- [x] Implement user table and JWT authentication.
- [x] Implement unified tenant context.
- [x] Implement audit log service.
- [x] Implement Agent Config CRUD.
- [x] Implement Tool Config CRUD.
- [x] Implement Agent-Tool relation management.
- [x] Implement Output Schema management.

## Phase 3: Agent Run Chain

- [x] Implement Agent Run creation.
- [x] Implement tenant-scoped Run status query.
- [x] Implement Run status machine.
- [x] Implement Redis queue for async run dispatch.
- [ ] Implement Runtime start/resume/cancel APIs.
- [ ] Implement Planner.
- [ ] Implement Executor.
- [ ] Implement Tool Gateway.
- [ ] Implement AgentState snapshots.
- [ ] Implement Trace Span records.
- [ ] Implement SSE run status stream.

## Suggested Next Codex Task

Implement the Runtime Redis Consumer Group and internal start contract, keeping `QUEUED → PLANNING` asynchronous, idempotent, and tenant-scoped.
