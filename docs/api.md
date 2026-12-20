# API reference

Base path `/api/v1`. The full machine-readable contract is [`openapi.json`](openapi.json) (also served live at `/api/v1/docs`).

## Conventions

* **Auth.** `POST /auth/login` returns a 15-minute access token (send as `Authorization: Bearer ...`) and sets an HttpOnly refresh cookie plus a CSRF token. `POST /auth/refresh` and `/auth/logout` need the `X-CSRF-Token` header. Refresh tokens rotate on every use.
* **Errors.** Every error has one shape: `{"error": {"code": "INVALID_TRANSITION", "message": "...", "request_id": "..."}}`. Objects outside the caller's scope return 404, not 403.
* **Concurrency.** Ticket writes carry the ticket's `version`; a stale version returns 409 `VERSION_CONFLICT` so two agents never overwrite each other.
* **Idempotency.** `POST /tickets` accepts an `Idempotency-Key` header; a retry with the same key and body returns the original ticket.
* **Pagination.** List endpoints are cursor-based: pass `limit` and the previous page's `next_cursor`.
* **Rate limits.** Fixed windows per user or IP; exceeding one returns 429 with `Retry-After`.
* **Live updates.** WebSocket `/events`; the first message must be `{"token": "<access token>"}`.
* **Recommendations abstain.** Search and match responses include `abstained: true` when nothing clears the validation-selected confidence threshold.

## Endpoints

### Auth

| Method | Path | Purpose |
|---|---|---|
| POST | `/auth/register` | Self-service sign-up creates a CUSTOMER account only; staff accounts are created by administrators. |
| POST | `/auth/login` | Login |
| POST | `/auth/refresh` | Refresh |
| POST | `/auth/logout` | Logout |
| GET | `/me` | Me |

### Tickets

| Method | Path | Purpose |
|---|---|---|
| POST | `/tickets` | Create Ticket |
| GET | `/tickets` | List Tickets |
| GET | `/tickets/{ticket_id}` | Get Ticket |
| PATCH | `/tickets/{ticket_id}` | Patch Ticket |
| POST | `/tickets/{ticket_id}/transition` | Transition |
| POST | `/tickets/{ticket_id}/assign` | Assign |
| GET | `/tickets/{ticket_id}/messages` | Messages |
| POST | `/tickets/{ticket_id}/messages` | Post Message |
| POST | `/tickets/{ticket_id}/attachments` | Upload |
| GET | `/attachments/{attachment_id}/url` | Attachment Url |
| POST | `/tickets/{ticket_id}/feedback` | Feedback |
| GET | `/tickets/{ticket_id}/matches` | Matches |
| GET | `/matches/{match_id}/explain` | Explain |
| POST | `/matches/{match_id}/decision` | Decision |
| GET | `/tickets/{ticket_id}/duplicates` | Ticket Duplicates |
| POST | `/duplicates/{duplicate_id}/decision` | Duplicate Decision |

### Knowledge

| Method | Path | Purpose |
|---|---|---|
| GET | `/knowledge/articles` | List Articles |
| POST | `/knowledge/articles` | Create Article |
| GET | `/knowledge/articles/{article_id}` | Get Article |
| PATCH | `/knowledge/articles/{article_id}` | Patch Article |
| POST | `/knowledge/articles/{article_id}/submit` | Submit |
| POST | `/knowledge/articles/{article_id}/publish` | Review decision on the version in review: approve publishes it (and queues indexing), otherwise it is rejected. |
| POST | `/knowledge/articles/{article_id}/retire` | Retire |
| GET | `/knowledge/articles/{article_id}/versions` | Versions |
| GET | `/knowledge/articles/{article_id}/versions/{version}` | Version Body |

### Search

| Method | Path | Purpose |
|---|---|---|
| POST | `/search/semantic` | Customers search PUBLIC articles; agents also INTERNAL ones and RESTRICTED articles of their queue. |
| POST | `/search/keyword` | Keyword |
| POST | `/predict/category` | Predict Category |
| POST | `/predict/sentiment` | Predict Sentiment |
| POST | `/detect/duplicates` | Open tickets of the same customer that are probably the same issue (threshold tuned for precision >= 0.90). |

### Analytics

| Method | Path | Purpose |
|---|---|---|
| GET | `/analytics/overview` | Overview |
| GET | `/analytics/agents` | Agents |
| GET | `/analytics/bias` | Bias |
| GET | `/models/evaluation` | Model Evaluation |
| POST | `/reports` | Create Report |
| GET | `/reports` | List Reports |
| GET | `/reports/{report_id}` | Get Report |
| GET | `/reports/{report_id}/download` | Download Report |

### Notifications

| Method | Path | Purpose |
|---|---|---|
| GET | `/notifications` | List Notifications |
| POST | `/notifications/{notification_id}/read` | Mark Read |
| POST | `/notifications/read-all` | Mark All Read |
| GET | `/notifications/preferences` | Get Preferences |
| PUT | `/notifications/preferences` | Put Preferences |

### Admin

| Method | Path | Purpose |
|---|---|---|
| GET | `/users` | List Users |
| POST | `/users` | Create User |
| PATCH | `/users/{user_id}` | Update User |
| GET | `/queues` | Customers see the categories they can pick; staff see every queue with its SLA policy. |
| GET | `/intents` | Intents |
| GET | `/agents` | Agents |
| GET | `/audit-logs` | Audit Logs |
| GET | `/jobs/failed` | Failed Jobs |
| POST | `/jobs/failed/{job_id}/replay` | Replay |

### Health

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Liveness: the process is up. |
| GET | `/ready` | Readiness: database, Redis and (when ML is enabled) model artifacts. No secrets or versions of infrastructure. |
| GET | `/metrics` | Get Metrics |
