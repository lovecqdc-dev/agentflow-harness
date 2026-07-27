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
- [x] Implement Runtime Redis Consumer Group and internal start contract.
- [ ] Implement Runtime resume/cancel APIs.
- [x] Implement Planner.
- [x] Implement Executor start contract and first AgentState snapshot.
- [x] Execute one READY Tool step through the governed Tool Gateway.
- [x] Implement Executor step execution loop.
- [x] Implement SYNTHESIS with strict final Output Schema validation.
- [x] Implement Tool Gateway governance foundation.
- [ ] Implement concrete governed Tool adapters.
- [x] Implement AgentState snapshots for Executor, Tool, and Synthesis transitions.
- [x] Implement Trace Span records for the current Run execution chain.
- [x] Implement Step, Tool Call, AgentState, and Trace query APIs.
- [ ] Implement SSE run status stream.

## Phase 4: Management Console

- [x] Implement login, current-tab session restoration, and protected routes.
- [x] Implement the read-only Run status and execution-detail workspace.
- [ ] Implement Agent Config management pages.
- [ ] Implement Tool Config management pages.
- [ ] Implement Agent Run creation and control pages.
- [ ] Implement Human Review pages.

## Suggested Next Codex Task

Implement the first concrete governed production Tool adapter. It must use an exact `tool_code`, a narrow typed client,
bounded timeout and response size, no generic HTTP/SQL/shell fallback, and Tool Gateway input/output Schema enforcement.
Use a controlled local fake upstream for tests before any real external credential is introduced.
