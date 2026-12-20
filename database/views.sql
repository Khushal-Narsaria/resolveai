-- Views and triggers (migration 0002_reference_data_views_triggers.py).

-- Retrieval reads only from this view: chunks of the version that is both PUBLISHED and fully indexed.
-- Visibility (PUBLIC / INTERNAL / RESTRICTED + queue) is applied by the query that reads the view, before ranking,
-- so text a caller may not read never enters their candidate set.
CREATE VIEW authorized_active_chunks AS
SELECT c.id, c.article_id, c.article_version, c.chunk_no, c.text, c.embedding, c.embedding_model,
       a.article_key, a.title, a.visibility, a.restricted_queue_id, a.intent_id
FROM article_chunks c
JOIN knowledge_articles a ON a.id = c.article_id AND c.article_version = a.indexed_version
WHERE a.status = 'PUBLISHED';

-- Audit rows can be inserted but never changed or removed.
CREATE FUNCTION audit_logs_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_logs is append-only';
END $$;

CREATE TRIGGER audit_logs_no_update_delete BEFORE UPDATE OR DELETE ON audit_logs
FOR EACH ROW EXECUTE FUNCTION audit_logs_append_only();

-- Example: semantic retrieval for an agent of queue :queue_id (cosine distance; HNSW index chunks_cos_idx).
-- SET LOCAL hnsw.ef_search = 100;
-- SELECT id, article_key, title, 1 - (embedding <=> :query_vector) AS score
-- FROM authorized_active_chunks
-- WHERE embedding_model = :model
--   AND visibility IN ('PUBLIC', 'INTERNAL', 'RESTRICTED')
--   AND (visibility <> 'RESTRICTED' OR restricted_queue_id = :queue_id)
-- ORDER BY embedding <=> :query_vector
-- LIMIT 40;
