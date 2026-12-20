# 0003 · Transactional outbox, and live updates as hints

**Status:** accepted

## Context
A ticket write must reliably trigger analysis, routing, notifications and live updates. Enqueuing a Celery task inside the request can lose work (crash after commit, before enqueue) or run on uncommitted data (enqueue before commit).

## Decision
Writes insert an `outbox` row in the same transaction. Beat runs `outbox.dispatch` every second, which claims rows with `FOR UPDATE SKIP LOCKED`, creates notifications, schedules follow-up tasks after commit and publishes a small hint to Redis pub/sub. The WebSocket forwards hints only (event type and ids); browsers refetch through the normal authorised API. Exhausted retries go to `failed_jobs`, which admins can replay.

## Consequences
* At-least-once delivery: handlers are idempotent (unique constraints on ticket revision and model, deduplicated notifications).
* Live data never bypasses authorisation, because the hint carries no ticket content.
* Up to about a second of latency between a write and its side effects.
