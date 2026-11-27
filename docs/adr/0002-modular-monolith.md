# ADR-0002: Modular monolith: FastAPI backend + Next.js frontend

- **Status:** Accepted
- **Date:** 2026-11-27

## Context
A small team, VPS deployment, strong transactional needs (approval + version + outbox in one transaction), and a Python-centric AI ecosystem.

## Decision
One FastAPI application split into domain modules (`app/modules/*`, `app/ai`, `app/integrations`, `app/realtime`), with Celery workers from the same image. Next.js (App Router, TypeScript strict) frontend. Module boundaries are enforced with import-linter contracts. The OpenAPI schema is the contract, and the TypeScript client is generated from it.

## Alternatives considered
- **Microservices:** operational overhead and distributed transactions with no benefit at this stage.
- **Node.js backend:** weaker fit for audio/AI tooling, and Python was specified.

## Consequences
- Simple deployment with Docker Compose, plus ACID across clinical operations.
- The realtime gateway and integration engine are the first candidates to extract into services if scale demands it. Keep their interfaces narrow.
