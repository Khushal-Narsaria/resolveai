# 0001 · Modular monolith with a separate worker

**Status:** accepted

## Context
One developer, one database and a workload of a few hundred tickets a day in the demo. Ticket analysis (encoding, classification, retrieval) is CPU-heavy and must not block HTTP requests.

## Decision
One FastAPI codebase split into routes, services, repositories and workers, deployed as three processes from the same image: the API, a Celery worker pool and exactly one Celery beat scheduler. The ML code is a shared package (`machine_learning/`) imported by both the services and the offline scripts, so training, evaluation and serving use the same text normalisation and encoder.

## Consequences
* One deployable, one migration history, transactions across tickets, audit and outbox.
* Heavy work moves to the worker; the API keeps a bounded semaphore for the few synchronous predictions it serves.
* Splitting a service out later (for example retrieval) means extracting a module that already has a clear interface, not untangling a shared database.
