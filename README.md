# ResolveAI · Customer support and article search

[Quick start](#quick-start) · [What it does](#what-it-does) · [Portfolio](https://khushal-narsaria.github.io/)

Follow a ticket from the customer portal to the agent queue. Open the explanation for a suggested article, then compare search quality across the evaluation slices.

ResolveAI is a full-stack support platform. Customers open and follow tickets. Agents work a routed queue, and each
ticket comes with ranked, explainable knowledge-base recommendations. Administrators manage articles, users and
SLAs, and see operational and model analytics. Recommendations come from Sentence-BERT embeddings stored in
PostgreSQL with pgvector, and they are measured against TF-IDF and BM25 baselines on a frozen evaluation set
with confidence intervals.

**Stack:** React 19, TypeScript, Vite, Tailwind, TanStack Query, Recharts · FastAPI, SQLAlchemy 2, Alembic,
Pydantic · PostgreSQL 16 + pgvector (HNSW) · Redis · Celery worker + beat · Sentence-BERT (`all-MiniLM-L6-v2`),
scikit-learn, XGBoost, SHAP · Docker Compose · GitHub Actions · Playwright · Locust

> **Data honesty.** Customer queries come from the public BANKING77 dataset. Knowledge-base articles are fictional
> and written for this project. Customers, agents, tickets, timings and feedback in the demo are **synthetic**
> (seeded, flagged `is_synthetic` and labelled in the UI). Model numbers below are offline benchmark results on
> held-out data, not live business impact. The project has not been deployed.

![Agent ticket workspace with ranked recommendations](docs/screenshots/03-ticket-workspace.jpg)

## What it does

| Role | Screens |
|---|---|
| Customer | Create a ticket, follow its status timeline, reply, attach files, search public help articles, rate the resolution (CSAT), reopen within 7 days |
| Agent | Queue filtered by status, category, priority, SLA and assignment; claim; ticket workspace with conversation, state transitions, related and duplicate tickets, and recommendations with rationale (accept, reject with reason, use in resolution) |
| Admin | Overview (volume, backlog, resolution time, SLA breaches, first response time, agent capacity, CSAT, duplicate rate); knowledge editor (draft, review, publish, retire, versions, indexing status); evaluation and fairness (baselines vs semantic with CIs, slices, counterfactuals, model registry); users, audit history, failed jobs, CSV reports |
| Everyone | Notifications with unread badge and preferences; live updates over WebSocket |

New tickets are analysed in the background: the text is PII-redacted and embedded, the intent is predicted (low
confidence goes to manual triage), sentiment is flagged, matching articles and possible duplicates are stored, and
the ticket is routed to an agent by queue, skill and capacity.

## Architecture

```mermaid
flowchart LR
  UI[React SPA] -- REST /api/v1 --> API[FastAPI]
  UI -- WebSocket /events --> API
  API --> PG[(PostgreSQL 16 + pgvector)]
  API --> R[(Redis)]
  Beat[Celery beat] --> R --> W[Celery worker]
  W --> PG
  W -- live hints --> R
```

Modular monolith: routes, services, repositories and workers in one codebase; API, worker and scheduler run from
one image. Ticket writes add an outbox row in the same transaction; the worker turns it into analysis, routing,
notifications and live hints. Details: [docs/architecture.md](docs/architecture.md), decisions in
[docs/decisions/](docs/decisions/), endpoints in [docs/api.md](docs/api.md) (60 operations, OpenAPI in
[docs/openapi.json](docs/openapi.json)).

## Model results (measured)

All numbers come from `reports/evaluation/` and were produced by `scripts/evaluate_rankers.py` and
`scripts/train_classifiers.py`. Thresholds were selected on the validation split; the test split was used once.
Brackets are 95% bootstrap confidence intervals (2,000 query resamples).

### Article ranking (720 in-scope test queries, 81 article chunks, KB `kb-2026.12-v1`)

| Ranker | Precision@5 | Recall@5 | MRR@10 | NDCG@5 | Coverage |
|---|---|---|---|---|---|
| TF-IDF (baseline) | 0.494 [0.478, 0.508] | 0.668 [0.648, 0.688] | 0.857 [0.836, 0.876] | 0.698 [0.678, 0.718] | 99.9% |
| BM25 (baseline) | 0.481 [0.466, 0.496] | 0.653 [0.632, 0.673] | 0.843 [0.821, 0.863] | 0.687 [0.665, 0.707] | 99.9% |
| **Sentence-BERT (default)** | 0.519 [0.507, 0.530] | 0.705 [0.688, 0.722] | 0.935 [0.921, 0.948] | **0.769 [0.753, 0.784]** | 96.7% |
| Hybrid (BM25 + SBERT, RRF) | 0.545 [0.532, 0.558] | 0.737 [0.719, 0.754] | 0.938 [0.924, 0.951] | 0.791 [0.774, 0.806] | 100% |

* **Sentence-BERT vs TF-IDF, paired:** +0.0708 NDCG@5 [0.0546, 0.0879], permutation p = 0.0001.
* **False positives at the validation-chosen operating point:** 28.5% fewer wrong query-article pairs than TF-IDF [24.9%, 32.0%] (1,748 vs 2,445 of 44,368 pairs), at slightly lower pair recall (0.594 vs 0.624).
* **Abstention:** Sentence-BERT withholds a recommendation for 22% of out-of-scope queries; the lexical baselines withhold none.
* Hybrid scored higher than Sentence-BERT on test (+0.0215 NDCG@5 [0.0142, 0.0288]); it is available with `RETRIEVAL_MODE=hybrid`. The default was not switched on a test-set result ([ADR 0004](docs/decisions/0004-ranker-thresholds-and-abstention.md)).

### Intent classification (BANKING77, 77 intents, official test split: 3,080 queries)

| Model | Validation macro-F1 | Test macro-F1 | Test accuracy |
|---|---|---|---|
| TF-IDF + logistic regression (baseline) | 0.842 | 0.873 | 0.873 |
| Sentence-BERT + XGBoost | 0.843 | 0.892 | 0.893 |
| **Sentence-BERT + logistic regression (selected on validation)** | 0.893 | **0.925** | 0.925 |

### Duplicate detection (same-intent query pairs as a stand-in for duplicate tickets)

At the TF-IDF test recall (0.515), Sentence-BERT produced 27 false positives against TF-IDF's 73: a 63.0%
reduction [47.1%, 76.0%]. (The SBERT threshold for this comparison was swept on test, for analysis only; the
production threshold, 0.50, was chosen on validation.)

### Fairness and robustness

The platform stores no protected attributes. Offline, the same queries were re-run with inserted names and
demographic phrases (synthetic, controlled groups) and sliced by intent, length, spelling noise and language. The
Evaluation page and [notebook 05](machine_learning/notebooks/05_bias_analysis.ipynb) show every slice with its CI.
Known weakness: 18 handwritten Spanish queries are out of the model's language and it abstains on all of them.

### Sentiment

A lexicon heuristic, not a trained model: 86.7% accuracy on 60 handwritten fictional messages. It only flags
messages for review and never sets priority.

![Evaluation: baselines vs semantic](docs/screenshots/06-evaluation.jpg)

## Quick start

Needs Docker. The image build downloads the pinned encoder (about 90 MB); seeding downloads BANKING77 (about 400 KB, checksum-verified).

```bash
cp .env.example .env
# set JWT_SECRET and ATTACHMENT_SIGNING_SECRET, e.g. python -c "import secrets; print(secrets.token_urlsafe(48))"
docker compose up --build -d
docker compose exec api sh -c "python scripts/download_data.py && python -m machine_learning.preprocessing.etl && python scripts/seed_demo.py"
```

Open http://localhost:5176. API docs: http://localhost:8000/api/v1/docs.

### Demo accounts (synthetic)

Password for all: the `SEED_PASSWORD` used when seeding, default `ResolveAI-demo-2026` (local demo only).

| Role | Email |
|---|---|
| Customer | `customer@resolveai.demo` |
| Agent (cards queue) | `agent.cards1@resolveai.demo` (also `agent.payments1`, `agent.cash1`, `agent.transfers1`, `agent.account1`, `agent.escalations1`) |
| Administrator | `admin@resolveai.demo` |
| Second administrator (article review) | `reviewer@resolveai.demo` |

### Running the app processes without Docker

```bash
python3.11 -m venv .venv && . .venv/bin/activate
pip install -r backend/requirements-dev.txt -r machine_learning/requirements.txt
docker compose up -d postgres redis
python scripts/download_data.py --model && python -m machine_learning.preprocessing.etl
alembic -c backend/alembic.ini upgrade head && python scripts/seed_demo.py
cd backend && HF_HUB_OFFLINE=1 uvicorn app.main:app --port 8000           # API
cd backend && HF_HUB_OFFLINE=1 celery -A app.workers.celery_app worker    # worker (add --pool=threads on macOS)
cd backend && celery -A app.workers.celery_app beat                       # scheduler (exactly one)
cd frontend && npm ci && npm run dev                                      # web on :5176, proxies /api to :8000
```

## Demo scenario

1. Sign in as the customer, search help articles ("I was charged twice"), then open a ticket: *"Card not delivered"*.
2. Within seconds the worker analyses and routes it; the customer's timeline shows *Open → Assigned* without a reload.
3. Sign in as `agent.cards1`. The ticket shows its predicted intent, SLA state and ranked articles. *Why?* shows the cosine score, the validation threshold, the supporting passage and shared concepts. Accept one, start work, reply, pick it as the resolution article and resolve.
4. Back as the customer: the reply and resolution are there; rate it.
5. Sign in as admin: overview charts, agent capacity, recommendation acceptance and rejection reasons, the evaluation page, audit history.

| | |
|---|---|
| ![Customer portal](docs/screenshots/01-customer-portal.jpg) | ![Agent queue](docs/screenshots/02-agent-queue.jpg) |
| ![Recommendation explanation](docs/screenshots/04-recommendation-explanation.jpg) | ![Admin overview](docs/screenshots/05-admin-overview.jpg) |
| ![Fairness slices](docs/screenshots/07-fairness-slices.jpg) | ![Knowledge base](docs/screenshots/08-knowledge-base.jpg) |

## Testing and quality

| Suite | Where | What |
|---|---|---|
| Backend: 70 tests | `backend/tests/` | Unit (state machine, SLA states, routing order, CSV-injection guard, file sniffing, tokens, idempotency hashing, PII redaction); integration against PostgreSQL + Redis (ticket lifecycle with analysis, routing and feedback; escalation; object-level permissions; filters and keyset pagination; search scopes and abstention; two-person article review and indexing; restricted articles; analytics cache and reports; WebSocket auth; attachments and signed URLs); database (one active assignment, check constraints, append-only audit log, HNSW index use, vector norms); security (invalid, forged and expired tokens, logout CSRF, cookie flags, injection, security headers and error envelope, secret redaction, no self-assigned staff roles); ML regression (data and artifact checksums, quality floors) |
| Frontend: 8 unit tests | `frontend/src/**/*.test.ts` | Formatting, live-update backoff and cache keys, password rule |
| End-to-end: 2 Playwright tests | `frontend/tests/e2e/` | Customer → agent → customer → admin acceptance flow on a live seeded stack; customers blocked from staff pages |
| Load | `backend/tests/load/locustfile.py` | Locust scenario for customers and agents (provided; no load results are reported here) |
| Evaluation smoke | `scripts/evaluate_rankers.py --smoke` | Ranking pipeline on a subset, fails on a quality drop |

CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs ruff, mypy, the migration test
(upgrade → downgrade → upgrade, `alembic check`), backend tests, the evaluation smoke test, frontend lint,
types, tests and build, Playwright, container builds and a gated deploy ([docs/deployment.md](docs/deployment.md)).

## Data and ML pipeline

```bash
python scripts/download_data.py --model          # BANKING77 at a pinned revision + SHA-256 check; pinned encoder
python -m machine_learning.preprocessing.etl     # validate, clean, split by paraphrase group, data quality report
python scripts/train_classifiers.py              # intent models, duplicate thresholds, SHAP, model registry
python scripts/evaluate_rankers.py               # TF-IDF, BM25, SBERT, hybrid with CIs, slices, counterfactuals
python scripts/ingest_articles.py                # (re)index the curated articles through the API workflow
python machine_learning/notebooks/build_notebooks.py   # rebuild and execute notebooks 01-05
```

Notebooks: [01 EDA](machine_learning/notebooks/01_eda.ipynb) ·
[02 baselines](machine_learning/notebooks/02_baselines.ipynb) ·
[03 semantic search](machine_learning/notebooks/03_semantic_search.ipynb) ·
[04 evaluation](machine_learning/notebooks/04_evaluation.ipynb) ·
[05 bias analysis](machine_learning/notebooks/05_bias_analysis.ipynb).

**Ubuntu Dialogue Corpus (separate experiment, not run).**
`machine_learning/experiments/ubuntu_response_selection.py` implements 1-in-10 response selection (TF-IDF vs
Sentence-BERT, Recall@1/2/5 with CIs) and `python scripts/download_data.py --ubuntu` fetches the corpus. The
corpus is several GB and was **not downloaded or run** for this repository; no result in this README comes from it.

## SQL and analytics

* [`database/schema.sql`](database/schema.sql): DDL generated from the Alembic migrations (34 tables).
* [`database/views.sql`](database/views.sql): the `authorized_active_chunks` view and the append-only audit trigger.
* [`database/analytics_queries.sql`](database/analytics_queries.sql): resolution time per queue, daily volume with a rolling average, recommendation acceptance, first-response SLA, agent workload, rejection reasons and authorised vector search, with `EXPLAIN ANALYZE` captured in [`reports/sql/explain_analyze.txt`](reports/sql/explain_analyze.txt) by `scripts/explain_queries.sh` (the queue filter uses `ticket_queue_status_idx`; the forced vector plan uses the HNSW index `chunks_cos_idx`).

## Repository layout

```
backend/            FastAPI app (routes, services, repositories, workers), Alembic migrations, tests, Dockerfile
frontend/           React SPA (components, pages, hooks, api, routes, types), Playwright tests, Dockerfile
machine_learning/   preprocessing, retrieval, training, evaluation, notebooks, experiments, artifacts
database/           schema.sql, views.sql, analytics_queries.sql, docker-init
data/               curated articles, intents and evaluation set (raw and processed data are downloaded/derived)
scripts/            download_data, seed_demo, ingest_articles, evaluate_rankers, train_classifiers, explain_queries
reports/            evaluation reports, data quality, SQL plans
docs/               architecture, API, ADRs, deployment, OpenAPI, screenshots
```

## Resume descriptions

Every number below was measured in this repository. Demo operational data is synthetic.

**SDE / Full-Stack.** *AI-Powered Customer Support Platform | React, TypeScript, FastAPI, PostgreSQL, pgvector, Redis, Celery, Docker*
- Built a customer, agent and admin support platform with a 7-state ticket workflow, SLA tracking and 60 REST operations plus a WebSocket channel for live updates.
- Implemented Argon2 passwords, short-lived JWTs with rotating refresh cookies and CSRF protection, role- and object-level authorization, rate limits, idempotency keys and optimistic locking.
- Processed ticket analysis, routing and notifications asynchronously through a transactional outbox, Celery workers and Redis pub/sub, with retries and a replayable failed-jobs queue.
- Covered it with 70 backend tests, 8 frontend unit tests, a Playwright end-to-end flow and GitHub Actions gates for lint, types, migrations, tests and builds.

**ML / Data Scientist.** *Semantic Ticket Resolution Engine | Python, Sentence-BERT, scikit-learn, XGBoost, pgvector, SQL*
- Built semantic article retrieval with Sentence-BERT and pgvector HNSW search, and evaluated it against TF-IDF and BM25 on 720 frozen BANKING77 test queries with bootstrap confidence intervals.
- Improved NDCG@5 from 0.698 (TF-IDF) to 0.769 (+0.071, 95% CI 0.055 to 0.088) and cut false-positive matches by 28.5% (CI 24.9% to 32.0%) at a validation-chosen threshold.
- Trained a 77-intent classifier (Sentence-BERT + logistic regression) reaching 0.925 test macro-F1 against a 0.873 TF-IDF baseline; at matched recall, embedding-based duplicate detection had 63% fewer false positives.
- Audited fairness and robustness with counterfactual name and demographic insertions and slice metrics by intent, length, spelling noise and language.

## Limitations

- Operational data is synthetic, so dashboard values say nothing about real support teams.
- Relevance judgements are rule-based from BANKING77 intents, with a reviewed sample; they are not independent human labels for every pair.
- The knowledge base is small (81 chunks); HNSW recall and latency at larger scale were not measured.
- English only: the encoder is English, and the system abstains on other languages.
- Sentiment is a lexicon heuristic. The Ubuntu experiment was not run. Load testing is provided but no results are reported.
- Not deployed; see the deployment plan.

## Data and licences

BANKING77 (Casanueva et al., 2020, PolyAI) is used under CC BY 4.0, at a pinned Hugging Face revision.
`all-MiniLM-L6-v2` (sentence-transformers) is Apache 2.0. The Ubuntu Dialogue Corpus (Lowe et al., 2015) is
referenced by the optional experiment only.
