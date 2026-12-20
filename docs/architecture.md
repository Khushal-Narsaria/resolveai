# Architecture

ResolveAI is a modular monolith: one FastAPI application, one Celery worker pool, one Celery beat scheduler,
PostgreSQL 16 with pgvector as the system of record and Redis for the broker, cache, rate limits and live hints.
The machine-learning code lives in `machine_learning/` and is shared by the offline scripts and the services.

```mermaid
flowchart LR
  subgraph Browser
    C[Customer portal]
    A[Agent workspace]
    M[Admin: analytics, evaluation, settings]
  end
  C & A & M -- HTTPS JSON /api/v1 --> API[FastAPI API]
  C & A & M -- WebSocket /api/v1/events --> API
  API -- SQL, row locks, outbox rows --> PG[(PostgreSQL 16 + pgvector)]
  API -- cache, rate limits, pub/sub --> R[(Redis)]
  B[Celery beat] -- every 1 s: dispatch outbox --> R
  R -- tasks --> W[Celery worker]
  W -- embeddings, intent, routing, indexing, SLA, reports --> PG
  W -- publish live hints --> R
  W -. loads .-> ML[Sentence-BERT all-MiniLM-L6-v2 + intent classifier artifacts]
  API -. loads .-> ML
```

## Modules

| Area | Code | Responsibility |
|---|---|---|
| Routes | `backend/app/routes/` | HTTP and WebSocket handlers; validation with Pydantic; no business rules |
| Services | `backend/app/services/` | Ticket state machine, routing, retrieval, inference, knowledge lifecycle, reports, security, audit |
| Repositories | `backend/app/repositories/` | Query composition (filters, cursor pagination, batch loading, analytics SQL) |
| Workers | `backend/app/workers/` | Outbox dispatch, ticket analysis, article indexing, attachment scan, SLA sweep, auto-close, reports, housekeeping |
| ML | `machine_learning/` | ETL, text normalisation and PII redaction, encoders and rankers, training, evaluation and statistics |

## Ticket flow

1. **Create.** The customer posts a ticket. In one transaction the API stores the ticket, its first message (PII-redacted copy for analysis), a history row, an audit row and an `outbox` row (`ticket.created`). An `Idempotency-Key` header makes retries safe.
2. **Dispatch.** Beat runs `outbox.dispatch` every second; it claims outbox rows with `FOR UPDATE SKIP LOCKED` and enqueues Celery tasks. A crash between commit and enqueue loses nothing: the row is still there.
3. **Analyse.** The worker embeds the redacted text (384-d, L2-normalised), predicts the intent with the registered classifier (low confidence routes to manual triage), scores sentiment with a lexicon heuristic (flag only), stores the embedding, retrieves the top 5 authorised article chunks through the HNSW index and records duplicate candidates above the validation-selected threshold. Every prediction and match references the `model_registry` entry that produced it.
4. **Route.** Skill- and capacity-aware: eligible agents are active, in the queue and below capacity; ties break on skill level, then load ratio, then time since last assignment. A partial unique index guarantees one active assignment per ticket.
5. **Work.** Agents see recommendations with scores, the supporting passage, shared concepts and the threshold; they accept or reject (with a reason), reply, change state and pick the resolution article. Every write takes the row lock and checks the client's `version` (optimistic concurrency).
6. **Close the loop.** Resolution notifies the customer, who can rate it (CSAT) or reopen within 7 days. Beat closes resolved tickets after 7 days and sweeps SLAs every 5 minutes.

## Ticket state machine

```mermaid
stateDiagram-v2
  [*] --> OPEN
  OPEN --> ASSIGNED: routing or manual assignment
  ASSIGNED --> IN_PROGRESS
  IN_PROGRESS --> WAITING_CUSTOMER
  WAITING_CUSTOMER --> IN_PROGRESS
  IN_PROGRESS --> RESOLVED: summary required
  RESOLVED --> CLOSED
  RESOLVED --> OPEN: reopen within 7 days
  OPEN --> ESCALATED: reason required
  ASSIGNED --> ESCALATED
  IN_PROGRESS --> ESCALATED
  WAITING_CUSTOMER --> ESCALATED
  ESCALATED --> ASSIGNED
  CLOSED --> [*]
```

Anything else returns `409 INVALID_TRANSITION`. The API also returns `allowed_transitions` for the caller, so the UI only offers moves the server will accept.

## Data model (34 tables)

* **Identity and access:** `users`, `roles`, `permissions`, `user_roles`, `role_permissions`, `customers`, `agents`, `agent_skills`, `refresh_tokens`, `idempotency_keys`, `notification_preferences`.
* **Tickets:** `queues`, `intents`, `tickets`, `ticket_messages`, `ticket_assignments`, `ticket_history`, `ticket_attachments`, `customer_feedback`, `ticket_embeddings`, `duplicate_tickets`.
* **Knowledge:** `knowledge_articles`, `article_versions` (immutable bodies), `article_chunks` (vector(384) + HNSW cosine index).
* **ML governance:** `model_registry`, `model_metrics`, `semantic_matches`, `classification_predictions`, `bias_analysis`.
* **Operations:** `notifications`, `outbox`, `failed_jobs`, `report_jobs`, `audit_logs` (append-only by trigger).

The schema is created by Alembic migrations (`backend/migrations/`). `database/schema.sql` is the generated DDL; `database/views.sql` holds the `authorized_active_chunks` view and the audit trigger; `database/analytics_queries.sql` holds the reporting SQL with `EXPLAIN ANALYZE` output in `reports/sql/explain_analyze.txt`.

## Security

* Argon2id passwords; 15-minute HS256 access tokens kept in memory; opaque refresh tokens stored as SHA-256 hashes, rotated on every use, sent in an HttpOnly SameSite cookie with a double-submit CSRF token. Re-use of a rotated token revokes the session family.
* RBAC with permissions (`tickets.claim`, `knowledge.publish`, `analytics.read`, ...) plus object-level scope: customers see their own tickets, agents their queue's or their assignments, admins everything. Out-of-scope objects return 404.
* Retrieval respects article visibility (PUBLIC, INTERNAL, RESTRICTED per queue) inside SQL, through the view.
* Attachments: 5 MB limit, type sniffed from content (PNG, JPEG, PDF, text), scanned by a worker before release, served only through short-lived HMAC-signed URLs.
* Fixed-window rate limits in Redis (login per IP and per email, register, refresh, search, predict, ticket creation, upload, reports, writes) return 429 with `Retry-After`.
* Logs are structured JSON with request IDs; message text is PII-redacted before logging or analysis.
* Model artifacts are unpickled only after their SHA-256 matches the registry entry.

## Caching and live updates

* Dashboard aggregates (30 s) and search results (5 min) are cached in Redis under versioned scope keys; writes bump the version so stale entries are never read. PostgreSQL stays authoritative and a Redis outage only disables caching.
* The WebSocket `/api/v1/events` authenticates with a first message `{"token": ...}` (tokens never travel in URLs). It pushes small hints named after the outbox event (`ticket.created`, `ticket.assigned`, `ticket.status_changed`, `message.created`, `ticket.analyzed`, ...); the browser then refetches through the normal, authorised API. The client reconnects with exponential backoff and shows its live state.

## Failure behaviour

* `ML_ENABLED=false` or a missing artifact: prediction endpoints answer 503, keyword search (`/search/keyword`) keeps working and new tickets go to manual triage; the ticket workflow keeps working.
* Task failures retry with backoff; exhausted tasks land in `failed_jobs`, visible and replayable from Settings.
* `/api/v1/health` (liveness), `/api/v1/ready` (database and Redis), `/api/v1/metrics` (per-instance request counts, error rate and latency percentiles by route).
