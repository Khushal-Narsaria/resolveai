# 0002 · Vectors in PostgreSQL (pgvector + HNSW), not a separate vector store

**Status:** accepted

## Context
Recommendations must respect article visibility (public, internal, restricted per queue) and only use the active version of each article. Article chunks change when an article is republished or retired.

## Decision
Store 384-dimensional, L2-normalised Sentence-BERT vectors in `article_chunks.embedding vector(384)` and `ticket_embeddings` with HNSW cosine indexes. Retrieval queries the `authorized_active_chunks` view, so visibility and "active version only" are enforced in the same SQL statement as the nearest-neighbour search.

## Consequences
* No second datastore to secure, back up or keep consistent; publishing an article and re-indexing its chunks is one transaction away from the article itself.
* `EXPLAIN ANALYZE` in `reports/sql/explain_analyze.txt` shows the HNSW index in use; the database tests assert it.
* HNSW is approximate: at this corpus size (81 chunks) the planner may prefer a sequential scan, which is exact. Recall would need re-checking at a much larger corpus.
