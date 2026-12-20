-- ResolveAI analytics queries (PostgreSQL 16). All timestamps are UTC.
-- The API runs the same logic in backend/app/repositories/analytics.py. Measured plans for the seeded demo data are
-- in reports/sql/explain_analyze.txt (produced by scripts/explain_queries.sh).
-- Parameters: :start, :end (timestamptz, end exclusive), :queue (int or NULL).

-- 1. Resolution time per queue: median and 90th percentile hours for tickets resolved in the period.
SELECT q.code AS queue,
       count(*) AS resolved,
       round((percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM t.resolved_at - t.created_at) / 3600))::numeric, 2) AS median_hours,
       round((percentile_cont(0.9) WITHIN GROUP (ORDER BY extract(epoch FROM t.resolved_at - t.created_at) / 3600))::numeric, 2) AS p90_hours,
       round(avg((t.resolved_at <= t.resolution_due_at)::int)::numeric, 4) AS resolution_sla_attainment
FROM tickets t
JOIN queues q ON q.id = t.queue_id
WHERE t.resolved_at IS NOT NULL
  AND t.created_at >= :start AND t.created_at < :end
GROUP BY q.code
ORDER BY median_hours DESC;

-- 2. Daily ticket volume with a 7-day rolling average. generate_series fills days without tickets with 0, so the
--    rolling window always spans seven calendar days rather than seven rows.
WITH days AS (
    SELECT generate_series(date_trunc('day', CAST(:start AS timestamptz)),
                           date_trunc('day', CAST(:end AS timestamptz) - interval '1 second'),
                           interval '1 day') AS day
), counts AS (
    SELECT date_trunc('day', created_at) AS day, count(*) AS n
    FROM tickets
    WHERE created_at >= :start AND created_at < :end
      AND (CAST(:queue AS int) IS NULL OR queue_id = :queue)
    GROUP BY 1
)
SELECT d.day::date AS day,
       coalesce(c.n, 0) AS created,
       round(avg(coalesce(c.n, 0)) OVER (ORDER BY d.day ROWS BETWEEN 6 PRECEDING AND CURRENT ROW), 2) AS rolling_7d
FROM days d
LEFT JOIN counts c ON c.day = d.day
ORDER BY d.day;

-- 3. Recommendation acceptance per model: shown, decided, accepted and the acceptance rate among decided
--    recommendations (pending ones are excluded from the denominator).
SELECT m.model_id,
       r.version AS model,
       count(*) AS shown,
       count(*) FILTER (WHERE m.decision <> 'pending') AS decided,
       count(*) FILTER (WHERE m.decision = 'accepted') AS accepted,
       round((count(*) FILTER (WHERE m.decision = 'accepted'))::numeric
             / nullif(count(*) FILTER (WHERE m.decision <> 'pending'), 0), 4) AS acceptance_rate,
       round((count(*) FILTER (WHERE m.decision = 'accepted' AND m.rank = 1))::numeric
             / nullif(count(*) FILTER (WHERE m.decision <> 'pending' AND m.rank = 1), 0), 4) AS top1_acceptance_rate
FROM semantic_matches m
JOIN model_registry r ON r.id = m.model_id
WHERE m.created_at >= :start AND m.created_at < :end
GROUP BY m.model_id, r.version
ORDER BY m.model_id;

-- 4. First-response SLA attainment by queue and priority (tickets whose first-response window has closed).
SELECT q.code AS queue, t.priority,
       count(*) AS measured,
       round(avg((t.first_response_at IS NOT NULL AND t.first_response_at <= t.first_response_due_at)::int)::numeric, 4) AS attainment
FROM tickets t
JOIN queues q ON q.id = t.queue_id
WHERE t.created_at >= :start AND t.created_at < :end
  AND (t.first_response_at IS NOT NULL OR now() > t.first_response_due_at)
GROUP BY q.code, t.priority
ORDER BY q.code, t.priority;

-- 5. Agent workload: active assignments against capacity (the routing service uses the same definition).
SELECT a.id, a.display_name, q.code AS queue, a.capacity,
       count(t.id) FILTER (WHERE t.status IN ('ASSIGNED', 'IN_PROGRESS', 'WAITING_CUSTOMER', 'ESCALATED')) AS active_load
FROM agents a
JOIN queues q ON q.id = a.queue_id
LEFT JOIN ticket_assignments x ON x.agent_id = a.id AND x.ended_at IS NULL
LEFT JOIN tickets t ON t.id = x.ticket_id
GROUP BY a.id, q.code
ORDER BY q.code, active_load DESC;

-- 6. Rejection reasons: what agents say is wrong with recommendations (feeds knowledge-base maintenance).
SELECT a.article_key, m.decision_reason, count(*) AS n
FROM semantic_matches m
JOIN knowledge_articles a ON a.id = m.article_id
WHERE m.decision = 'rejected'
GROUP BY a.article_key, m.decision_reason
ORDER BY n DESC
LIMIT 20;

-- 7. Query plans. The agent queue (index ticket_queue_status_idx) and vector retrieval (HNSW index chunks_cos_idx).
EXPLAIN (ANALYZE, BUFFERS)
SELECT id, subject, status, resolution_due_at
FROM tickets
WHERE queue_id = 1 AND status = 'IN_PROGRESS'
ORDER BY created_at DESC
LIMIT 25;

EXPLAIN (ANALYZE, BUFFERS)
SELECT id, article_id, 1 - (embedding <=> (SELECT embedding FROM article_chunks ORDER BY id LIMIT 1)) AS score
FROM article_chunks
ORDER BY embedding <=> (SELECT embedding FROM article_chunks ORDER BY id LIMIT 1)
LIMIT 5;

-- With only ~80 chunks in the demo knowledge base the planner correctly prefers a sequential scan for the query
-- above. Disabling sequential scans shows the HNSW path that larger corpora use (approximate nearest neighbours).
SET enable_seqscan = off;
EXPLAIN (ANALYZE, BUFFERS)
SELECT id, article_id
FROM article_chunks
ORDER BY embedding <=> (SELECT embedding FROM article_chunks ORDER BY id LIMIT 1)
LIMIT 5;
RESET enable_seqscan;
