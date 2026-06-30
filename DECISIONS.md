# DECISIONS.md

## ADR-001: Use Spring Boot for business API

Decision: Use Spring Boot 3 for business API, including auth, Agent config, Tool config, run management, review, audit, and report management.

Reason: Enterprise backend stability, RBAC, transaction management, and deployment familiarity.

Status: Accepted.

## ADR-002: Use FastAPI for Agent Runtime

Decision: Use FastAPI for Planner, Executor, AgentState, Tool orchestration, LLM calls, and output validation.

Reason: Python ecosystem is stronger for Agent development.

Status: Accepted.

## ADR-003: Use PostgreSQL as source of truth

Decision: PostgreSQL stores Agent config, Tool config, Run, Trace, Eval, Memory, Audit, and AgentState snapshots.

Reason: JSONB support, transaction support, pgvector extensibility.

Status: Accepted.

## ADR-004: Tool calls must go through Tool Gateway

Decision: LLM can only propose tool calls. Actual execution must go through Tool Gateway.

Reason: Enterprise safety, permission control, schema validation, audit, and human review.

Status: Accepted.

## ADR-005: Use Docker Compose before Kubernetes

Decision: Use Docker Compose for the first self-hosted enterprise MVP.

Reason: The first deployment target is a rented server. Docker Compose is simpler and sufficient for initial private deployment.

Status: Accepted.
