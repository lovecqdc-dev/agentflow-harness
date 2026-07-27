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
- [x] Implement Runtime resume/cancel APIs.
- [x] Implement Planner.
- [x] Implement Executor start contract and first AgentState snapshot.
- [x] Execute one READY Tool step through the governed Tool Gateway.
- [x] Implement Executor step execution loop.
- [x] Implement SYNTHESIS with strict final Output Schema validation.
- [x] Implement Tool Gateway governance foundation.
- [x] Implement the first concrete governed Tool adapter (`policy_lookup`).
- [ ] Implement additional concrete governed Tool adapters.
- [x] Implement AgentState snapshots for Executor, Tool, and Synthesis transitions.
- [x] Implement Trace Span records for the current Run execution chain.
- [x] Implement Step, Tool Call, AgentState, and Trace query APIs.
- [x] Implement SSE run status stream.
- [x] Implement Human Review processing foundation.

## Phase 4: Management Console

- [x] Implement login, current-tab session restoration, and protected routes.
- [x] Implement the read-only Run status and execution-detail workspace.
- [ ] Implement Agent Config management pages.
- [ ] Implement Tool Config management pages.
- [ ] Implement Agent Run creation and control pages.
- [ ] Implement Human Review pages.

## Suggested Next Codex Task

Implement the Human Review management page. Show the current tenant's pending reviews and safe review detail,
support approve/reject with explicit confirmation and controlled comments, refresh Run status after a decision,
and keep JWTs, Tool inputs/outputs, prompts, idempotency keys, claims, leases, and internal service credentials out
of URLs and browser logs.
