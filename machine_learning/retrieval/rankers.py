"""Article rankers evaluated on the same frozen corpus and query sets.

Every ranker scores chunks, aggregates them to article level (max chunk score), deduplicates and returns
articles with their supporting passage. Scores are comparable only within one ranker and are not probabilities.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from rank_bm25 import BM25Okapi
from sklearn.feature_extraction.text import TfidfVectorizer

from machine_learning.preprocessing.text import lexical_tokens, semantic_text


@dataclass(frozen=True)
class CorpusChunk:
    chunk_id: str
    article_id: str
    text: str


@dataclass(frozen=True)
class Ranked:
    article_id: str
    score: float
    chunk_id: str
    rank: int


def aggregate(chunks: Sequence[CorpusChunk], chunk_scores: np.ndarray, k: int | None) -> list[Ranked]:
    """Chunk scores -> best chunk per article, sorted by score (ties broken by article id for determinism)."""
    best: dict[str, tuple[float, str]] = {}
    for chunk, score in zip(chunks, chunk_scores.tolist(), strict=True):
        current = best.get(chunk.article_id)
        if current is None or score > current[0]:
            best[chunk.article_id] = (float(score), chunk.chunk_id)
    ordered = sorted(best.items(), key=lambda kv: (-kv[1][0], kv[0]))
    if k is not None:
        ordered = ordered[:k]
    return [Ranked(aid, s, cid, i + 1) for i, (aid, (s, cid)) in enumerate(ordered)]


class Ranker:
    name = "base"

    def __init__(self, chunks: Sequence[CorpusChunk]):
        self.chunks = list(chunks)

    def chunk_scores(self, queries: Sequence[str]) -> np.ndarray:
        raise NotImplementedError

    def rank(self, queries: Sequence[str], k: int | None = None) -> list[list[Ranked]]:
        scores = self.chunk_scores(queries)
        return [aggregate(self.chunks, row, k) for row in scores]


def _identity(tokens: list[str]) -> list[str]:
    return tokens


class TfidfRanker(Ranker):
    """Keyword baseline: TF-IDF fitted on the allowed corpus only (never on queries or labels) + cosine."""

    name = "tfidf"

    def __init__(self, chunks: Sequence[CorpusChunk]):
        super().__init__(chunks)
        self.vectorizer = TfidfVectorizer(analyzer=_identity, sublinear_tf=True, norm="l2")
        self.matrix = self.vectorizer.fit_transform([lexical_tokens(c.text) for c in self.chunks])

    def chunk_scores(self, queries: Sequence[str]) -> np.ndarray:
        q = self.vectorizer.transform([lexical_tokens(t) for t in queries])
        return np.asarray((q @ self.matrix.T).todense(), dtype=np.float64)


class BM25Ranker(Ranker):
    """Lexical baseline: Okapi BM25 over the same chunk tokens."""

    name = "bm25"

    def __init__(self, chunks: Sequence[CorpusChunk], k1: float = 1.5, b: float = 0.75):
        super().__init__(chunks)
        self.bm25 = BM25Okapi([lexical_tokens(c.text) or ["_"] for c in self.chunks], k1=k1, b=b)

    def chunk_scores(self, queries: Sequence[str]) -> np.ndarray:
        return np.vstack([self.bm25.get_scores(lexical_tokens(q)) for q in queries]).astype(np.float64)


class SemanticRanker(Ranker):
    """Sentence-BERT embeddings + cosine similarity (dot product of normalized vectors)."""

    name = "sbert"

    def __init__(self, chunks: Sequence[CorpusChunk], chunk_vectors: np.ndarray | None = None):
        super().__init__(chunks)
        from machine_learning.retrieval.encoder import cosine_matrix, encode  # noqa: PLC0415

        self._encode, self._cos = encode, cosine_matrix
        self.vectors = chunk_vectors if chunk_vectors is not None else encode([semantic_text(c.text) for c in self.chunks])

    def encode_queries(self, queries: Sequence[str]) -> np.ndarray:
        return self._encode([semantic_text(q) for q in queries])

    def chunk_scores(self, queries: Sequence[str], query_vectors: np.ndarray | None = None) -> np.ndarray:
        qv = query_vectors if query_vectors is not None else self.encode_queries(queries)
        return np.asarray(self._cos(qv, self.vectors), dtype=np.float64)


def reciprocal_rank_fusion(rankings: Sequence[list[Ranked]], k: int = 60, weights: Sequence[float] | None = None) -> list[Ranked]:
    """RRF over article rankings: sum_i w_i / (k + rank_i). The passage comes from the first ranking that has it."""
    weights = weights or [1.0] * len(rankings)
    fused: dict[str, float] = {}
    passage: dict[str, str] = {}
    for ranking, w in zip(rankings, weights, strict=True):
        for item in ranking:
            fused[item.article_id] = fused.get(item.article_id, 0.0) + w / (k + item.rank)
            passage.setdefault(item.article_id, item.chunk_id)
    ordered = sorted(fused.items(), key=lambda kv: (-kv[1], kv[0]))
    return [Ranked(aid, s, passage[aid], i + 1) for i, (aid, s) in enumerate(ordered)]


class HybridRanker:
    """Reciprocal rank fusion of BM25 and Sentence-BERT article rankings (parameters chosen on validation)."""

    name = "hybrid"

    def __init__(self, lexical: Ranker, semantic: SemanticRanker, k: int = 60, semantic_weight: float = 1.0):
        self.lexical, self.semantic, self.k, self.semantic_weight = lexical, semantic, k, semantic_weight

    def rank(self, queries: Sequence[str], k: int | None = None) -> list[list[Ranked]]:
        lex = self.lexical.rank(queries)
        sem = self.semantic.rank(queries)
        out = [reciprocal_rank_fusion([a, b], self.k, [1.0, self.semantic_weight]) for a, b in zip(lex, sem, strict=True)]
        return [r[:k] if k else r for r in out]
