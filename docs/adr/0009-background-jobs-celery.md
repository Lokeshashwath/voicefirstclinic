# ADR-0009: Celery + Redis for background processing

- **Status:** Accepted
- **Date:** 2026-11-27

## Context
Scribe extraction, discharge drafting, PDF rendering, EHR sync and retention purges must run outside the request cycle, with retries and scheduling.

## Decision
Celery with Redis as broker, queues `ai`, `pdf`, `sync`, `maintenance`, and Celery beat for schedules. Durable state (jobs, outbox) lives in PostgreSQL. Redis holds only transient messages, so a Redis loss cannot lose clinical work. Tasks carry `organization_id` and set the tenant context.

## Alternatives considered
- **RQ / Dramatiq / arq:** lighter, but Celery's routing, beat and ecosystem fit better.
- **Postgres-only queue:** used for sync outbox polling (`FOR UPDATE SKIP LOCKED`) anyway. Celery triggers it.

## Consequences
- One more process type to run and monitor.
