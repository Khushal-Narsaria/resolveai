# Deployment plan

Locally, everything runs with Docker Compose (`docker compose up --build`). For a hosted deployment the services
map to providers as below. **This repository has not been deployed to any provider.** The plan and the CI deploy
gate are ready, but hosting needs accounts and secrets that are not part of the code.

| Service | Suggested hosting | Notes |
|---|---|---|
| Frontend | Vercel, or any static/container host | Static Vite build (`frontend/Dockerfile` serves it with nginx). `VITE_API_URL` is baked in at build time. |
| API | Render web service, or AWS (ECS / App Runner) | `backend/Dockerfile`; `uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port $PORT`. Health `/api/v1/health`, readiness `/api/v1/ready`. Needs WebSocket support. |
| Worker | Render background worker, or an ECS service | Same image; `celery --workdir backend -A app.workers.celery_app worker`. Loads the encoder in each process. |
| Scheduler | Exactly one instance | Same image; `celery --workdir backend -A app.workers.celery_app beat`. A second scheduler would double-dispatch; handlers are idempotent, so it wastes work but does not corrupt data. |
| PostgreSQL | Supabase, Neon or another managed PostgreSQL 16 **with pgvector** | Migration 0001 creates the `vector` and `pgcrypto` extensions; the provider must allow them. Enable automated backups. |
| Redis | Managed Redis (Upstash, Render Key Value, ElastiCache) | Broker, cache, rate limits and pub/sub. Use persistence so queued tasks survive restarts. |
| Encoder | Baked into the image at build time | `all-MiniLM-L6-v2` at a pinned revision, about 90 MB; containers run with `HF_HUB_OFFLINE=1`. |
| Model artifacts | In the image (`machine_learning/artifacts`, about 3.5 MB) | SHA-256 verified against the registry before loading. |
| Attachments and reports | Persistent volume or private object storage | `ATTACHMENT_DIR`, `REPORT_DIR`; files are served only through short-lived signed URLs. |
| CI/CD | GitHub Actions (`.github/workflows/ci.yml`) | lint, type-check, migration test, tests, eval smoke test, frontend build, E2E, container build, gated deploy |

## Deploy gate

The `deploy` job runs only on a push to `main`, only after every other job has passed, and only when the
repository variable `DEPLOY_ENABLED` is `true`. It applies Alembic migrations to the production database, then
calls the provider deploy hooks. It reads these secrets from the `production` environment:

| Secret | Purpose |
|---|---|
| `PRODUCTION_DATABASE_URL` | `postgresql+psycopg://...` of the managed database |
| `PRODUCTION_JWT_SECRET`, `PRODUCTION_ATTACHMENT_SIGNING_SECRET` | the same values the API uses |
| `RENDER_API_DEPLOY_HOOK`, `RENDER_WORKER_DEPLOY_HOOK`, `RENDER_BEAT_DEPLOY_HOOK` | Render deploy hook URLs |
| `VERCEL_DEPLOY_HOOK` | Vercel deploy hook URL |

## Production environment variables

Set these on the API, worker and beat (every variable is listed in `.env.example`):

```
ENVIRONMENT=production
DATABASE_URL=...          REDIS_URL=...          CELERY_BROKER_URL=...
JWT_SECRET=<48+ random bytes from a secret store>
ATTACHMENT_SIGNING_SECRET=<a different 48+ random bytes>
CORS_ORIGINS=https://<web origin>          # exact origins, no wildcard
COOKIE_SECURE=true
COOKIE_SAMESITE=none                       # web and API on different sites; keep lax when they share a site
HF_HUB_OFFLINE=1
ATTACHMENT_DIR=<persistent path>           REPORT_DIR=<persistent path>
```

`scripts/seed_demo.py` refuses to run when `ENVIRONMENT=production`. Demo accounts are for local use only.

## Checks before going live

- **Memory.** Measured locally, the API process used about 460 MB resident after loading the encoder and serving searches; plan for 1 GB per API and worker container (compose sets `mem_limit: 2g`). Free tiers with 512 MB are too tight. `ML_ENABLED=false` runs the ticket workflow without the models (keyword search, manual triage) if memory is the constraint.
- **pgvector.** Confirm the managed database offers the extension at version 0.5 or later (HNSW).
- **WebSockets.** The provider must support them, and its idle timeout must suit long-lived connections. The client reconnects with backoff.
- **Workers.** Background workers and a single scheduler must be supported (some free tiers sleep).
- **Durability.** Redis persistence, database backups, and attachment storage that survives deploys.
- **Secrets** live in the provider and GitHub environments, never in the repository.

## Release steps (manual, without the gate)

```bash
alembic -c backend/alembic.ini upgrade head        # against the production DATABASE_URL
docker build -f backend/Dockerfile -t resolveai-api .
docker build --build-arg VITE_API_URL=https://api.example.com -t resolveai-web frontend
# push both images to the provider's registry, then restart api, worker and beat
```
