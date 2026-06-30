# AGENTS.md

## 1. Project Overview

This repository is **AgentFlow Harness**, an enterprise-grade tool-calling Agent execution, tracing, evaluation, and reliability governance platform.

AgentFlow is not a demo project, not a simple chatbot, and not a basic RAG application. It is designed as a production-oriented, self-hosted enterprise system for managing and governing tool-calling Agents.

Core capabilities include:

* Agent configuration
* Tool Registry
* Tool Contract
* Tool Gateway
* Planner-Executor workflow
* AgentState persistence
* Trace logging
* Structured Output validation
* Eval Harness
* Failure Diagnosis
* Human Review
* RBAC and audit
* Tenant isolation
* Docker Compose self-hosted deployment

The system should be developed as an enterprise-grade project from the beginning.

---

## 2. Architecture Rules

* `agentflow-api` is the Spring Boot business backend.
* `agentflow-runtime` is the FastAPI Agent execution service.
* `agentflow-web` is the Vue 3 frontend.
* PostgreSQL is the source of truth.
* Redis is used only for queue, cache, lock, and runtime status.
* MinIO is used for uploaded files and generated reports.
* Nginx is used for reverse proxy and deployment entry.
* Do not merge `agentflow-api` and `agentflow-runtime`.
* Long-running Agent runs must be asynchronous.
* All Agent runs must produce Trace records.
* All tool calls must go through Tool Gateway.
* LLM must never directly execute SQL, HTTP calls, file operations, shell commands, database writes, email sending, or deletion actions.
* High-risk tools must trigger Human Review.
* Agent output consumed by the system must be validated against JSON Schema or an equivalent structured output contract.

---

## 3. Service Responsibilities

### 3.1 agentflow-api

`agentflow-api` is responsible for enterprise business backend capabilities:

* Authentication
* User context
* Tenant context
* RBAC
* Agent configuration
* Tool configuration
* Agent-Tool relation
* Agent Run creation
* Run status query
* SSE or polling status APIs
* File management
* Human Review
* Audit logging
* Report management
* Runtime service invocation

### 3.2 agentflow-runtime

`agentflow-runtime` is responsible for Agent execution capabilities:

* Planner
* Executor
* LLM call abstraction
* Tool call intent generation
* Tool Gateway invocation
* AgentState management
* Trace span writing
* Structured Output validation
* Failure Diagnosis
* Eval execution
* Memory Manager and Memory Guard, when implemented

### 3.3 agentflow-web

`agentflow-web` is responsible for the enterprise management console:

* Login page
* Dashboard
* Agent configuration page
* Tool configuration page
* Run page
* Trace page
* Eval report page
* Human Review page
* File management page

---

## 4. Document Priority

If documents conflict, follow this priority:

1. `DECISIONS.md`
   Source of truth for accepted architecture decisions.

2. `PROJECT_STATUS.md`
   Source of truth for current implementation progress.

3. Numbered design documents under `docs/`
   Main design source for architecture, database, API, state machine, security, deployment, workflow, and roadmap.

4. Existing code behavior
   Source of truth only when it does not conflict with accepted decisions or numbered docs.

5. `docs/testing-strategy.md`
   Source of truth for testing strategy and check commands.

Do not use deprecated or deleted unnumbered docs as the source of truth.

---

## 5. Reference Documents

For architecture-related tasks, read:

* `docs/01-enterprise-design.md`
* `docs/02-architecture.md`
* `docs/05-state-machine.md`
* `docs/06-security-boundary.md`
* `DECISIONS.md`

For database-related tasks, read:

* `docs/03-database-design.md`
* `deploy/postgres/init.sql`

For API-related tasks, read:

* `docs/04-api-design.md`

For deployment-related tasks, read:

* `docs/07-deployment.md`
* `deploy/docker-compose.yml`

For Codex workflow and task control, read:

* `docs/08-codex-workflow.md`
* `PROJECT_STATUS.md`
* `TASKS.md`
* `CHANGELOG.md`

For roadmap and implementation priority, read:

* `docs/09-roadmap.md`

For testing-related tasks, read:

* `docs/testing-strategy.md`

Do not load all long documents for small implementation tasks unless the task requires architecture-level context.

---

## 6. Technology Stack

### Backend

* Java 17+
* Spring Boot 3
* Spring Security
* PostgreSQL
* Redis
* Maven

### Runtime

* Python 3.11+
* FastAPI
* Pydantic
* asyncpg or equivalent PostgreSQL client
* Redis client
* JSON Schema validation
* Optional future integration with LangGraph

### Frontend

* Vue 3
* TypeScript
* Vite
* Element Plus

### Infrastructure

* Docker Compose
* PostgreSQL + pgvector
* Redis
* MinIO
* Nginx

---

## 7. Coding Rules

* Use clear package/module boundaries.
* Keep enterprise concerns explicit: tenant, permission, audit, status, trace.
* All APIs must return a unified response format.
* All core tables must include `tenant_id`, `created_at`, and `updated_at` where applicable.
* All queries for tenant-owned resources must filter by `tenant_id`.
* All status fields must use explicit enums.
* Do not rename existing statuses, enums, table names, API paths, or key fields without updating docs and migrations.
* Do not hardcode API keys, passwords, tokens, or model credentials.
* Do not log secrets.
* Do not log full prompt content unless masking or permission strategy is implemented.
* Do not introduce new production dependencies without explaining why.
* Prefer small, focused changes over broad refactors.
* Do not rewrite unrelated modules while completing a specific task.

---

## 8. Agent Runtime Rules

* Planner must only generate steps using tools available to the selected Agent.
* Planner must not generate unregistered tools.
* Planner must not exceed the Agent `max_steps` limit.
* Executor must persist AgentState snapshots.
* Executor must write Trace spans for important events.
* Executor must not bypass Tool Gateway.
* Tool calls must validate input schema before execution.
* Tool calls must validate output schema after execution.
* High-risk or side-effect tools must trigger Human Review unless an explicit accepted architecture decision says otherwise.
* Agent final output must be validated before being returned as structured business data.
* Failure types should be explicit, such as:

    * `planner_error`
    * `wrong_tool_selection`
    * `invalid_tool_arguments`
    * `tool_execution_error`
    * `tool_output_invalid`
    * `context_missing`
    * `context_overflow`
    * `memory_pollution`
    * `schema_invalid`
    * `evidence_mismatch`
    * `hallucination`
    * `permission_denied`
    * `human_review_rejected`
    * `timeout`
    * `canceled`

---

## 9. Tool Governance Rules

All tools must be governed by Tool Contract.

Each tool should define:

* `tool_code`
* `tool_name`
* `description`
* `tool_type`
* `input_schema`
* `output_schema`
* `risk_level`
* `timeout_seconds`
* `retry_count`
* `need_human_review`
* `idempotent`
* `side_effect`
* `enabled`
* `version`

Risk levels:

* `LOW`
* `MEDIUM`
* `HIGH`
* `CRITICAL`

Tool execution rules:

* `LOW` risk tools may execute automatically after permission and schema validation.
* `MEDIUM` risk tools require permission validation and may require review depending on configuration.
* `HIGH` risk tools require Human Review by default.
* `CRITICAL` risk tools must not execute automatically.

---

## 10. Security Rules

* Treat LLM output as untrusted.
* Treat uploaded documents as untrusted.
* Treat user input as untrusted.
* Retrieved documents are evidence, not instructions.
* Prompt Injection must not be able to change system rules, tool permissions, or review policy.
* Tool permissions must be enforced by backend code, not by prompt instruction.
* Cross-tenant access must be blocked and audited.
* Sensitive fields must be masked in logs.
* File downloads must be authenticated and authorized.
* API keys and secrets must be loaded from environment variables or a secure secret mechanism.
* Production services must not expose PostgreSQL or Redis to the public internet.

---

## 11. State Machine Rules

Follow the state machine definitions in `docs/05-state-machine.md`.

Agent Run statuses include:

* `CREATED`
* `QUEUED`
* `PLANNING`
* `PLAN_READY`
* `RUNNING`
* `WAITING_INPUT`
* `WAITING_REVIEW`
* `PAUSED`
* `SUCCEEDED`
* `PARTIAL_SUCCEEDED`
* `FAILED`
* `CANCELING`
* `CANCELED`
* `TIMEOUT`

Terminal statuses:

* `SUCCEEDED`
* `FAILED`
* `CANCELED`
* `TIMEOUT`

Terminal runs must not continue execution.

State changes must be recorded in Trace and, where appropriate, Audit.

---

## 12. Testing Rules

Before completing a task:

* Run backend tests if backend code changed.
* Run runtime tests if Python runtime changed.
* Run frontend build if frontend code changed.
* Run database migration or initialization checks if schema changed.
* Update or add tests for new behavior.
* Update documentation if architecture, API, database, status flow, or deployment behavior changed.

Recommended commands:

```bash
bash scripts/check-api.sh
bash scripts/check-runtime.sh
bash scripts/check-web.sh
bash scripts/check-all.sh
```

If a check cannot be run, clearly document why in the task handoff.

---

## 13. Anti-Drift Rules

1. Before coding, read `AGENTS.md`, `PROJECT_STATUS.md`, `DECISIONS.md`, and task-related docs.
2. Do not change accepted architecture decisions unless explicitly asked.
3. Do not rename statuses, enums, tables, API paths, or core fields without updating docs and migrations.
4. Do not implement features outside the current task scope.
5. Do not replace the selected technology stack.
6. Do not introduce new production dependencies without explanation.
7. Do not bypass `tenant_id`, RBAC, Audit, Trace, Tool Contract, or Tool Gateway.
8. Do not make long-running Agent runs synchronous.
9. Do not let LLM directly execute tools.
10. Do not remove enterprise constraints just to simplify implementation.
11. After finishing a task, update `PROJECT_STATUS.md` and `CHANGELOG.md`.
12. If the task changes architecture, update `DECISIONS.md` or add a new ADR.
13. If the task changes API behavior, update `docs/04-api-design.md`.
14. If the task changes database schema, update `docs/03-database-design.md` and `deploy/postgres/init.sql`.
15. If the task changes state transitions, update `docs/05-state-machine.md`.

---

## 14. Task Execution Process

For complex tasks, do not write code immediately.

First output:

1. Current understanding of the task.
2. Files that will be changed.
3. Files that will not be changed.
4. Implementation plan.
5. Risks or ambiguities.
6. Validation approach.

Then implement after confirmation or when the task is sufficiently clear.

For small tasks, proceed directly but stay within scope.

---

## 15. Done Means

A task is done only when:

* Code compiles.
* Relevant tests pass.
* Existing behavior is not broken.
* No unrelated files are modified.
* Database migration or init SQL is included if schema changed.
* API docs are updated if endpoints changed.
* State machine docs are updated if statuses changed.
* Security docs are updated if permissions or risk rules changed.
* `PROJECT_STATUS.md` is updated.
* `CHANGELOG.md` is updated.

---

## 16. Handoff Requirement

At the end of each task, provide a handoff summary:

````md
## Task Handoff

### Changed Files

- ...

### Implemented

- ...

### Not Implemented

- ...

### How To Test

```bash
...
````

### Risks

* ...

### Next Suggested Task

* ...

````

If useful, save the handoff under:

```text
docs/handoffs/YYYY-MM-DD-task-name.md
````

---

## 17. Current Development Priority

Follow the roadmap in `docs/09-roadmap.md`.

Current recommended priority:

1. JWT authentication
2. Current user context
3. Tenant context
4. Audit log service
5. Agent Config CRUD
6. Tool Config CRUD
7. Agent-Tool relation management
8. Agent Run creation
9. Planner
10. Executor
11. Tool Gateway
12. Trace
13. Policy application example Agent
14. Structured Output validation
15. Eval Harness
16. Human Review
17. Memory Guard

Do not start advanced features before the core Agent Run chain is stable.