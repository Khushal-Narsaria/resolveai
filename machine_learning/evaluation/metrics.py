"""Ranking and classification metrics (pure functions, unit tested).

Conventions (fixed before evaluation):
* Binary relevance is grade >= min_grade (default 1); NDCG uses the graded labels 0/1/2.
* Precision@K divides by K even when fewer than K items are returned (missing slots count as misses).
* MRR@K is 0 when no relevant item appears in the top K.
* Queries without any relevant article (out-of-scope) are excluded from P/R/MRR/NDCG and evaluated through
  abstention and the pair-level false-positive rate instead.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

import numpy as np


def precision_at_k(ranked: Sequence[str], labels: Mapping[str, int], k: int, min_grade: int = 1) -> float:
    return sum(1 for a in ranked[:k] if labels.get(a, 0) >= min_grade) / k


def recall_at_k(ranked: Sequence[str], labels: Mapping[str, int], k: int, min_grade: int = 1) -> float:
    relevant = {a for a, g in labels.items() if g >= min_grade}
    if not relevant:
        return math.nan
    return len(relevant.intersection(ranked[:k])) / len(relevant)


def mrr_at_k(ranked: Sequence[str], labels: Mapping[str, int], k: int, min_grade: int = 1) -> float:
    for i, a in enumerate(ranked[:k], 1):
        if labels.get(a, 0) >= min_grade:
            return 1.0 / i
    return 0.0


def dcg(gains: Sequence[float]) -> float:
    return float(sum((2**g - 1) / math.log2(i + 2) for i, g in enumerate(gains)))


def ndcg_at_k(ranked: Sequence[str], labels: Mapping[str, int], k: int) -> float:
    ideal = dcg(sorted(labels.values(), reverse=True)[:k])
    if ideal == 0:
        return math.nan
    return dcg([labels.get(a, 0) for a in ranked[:k]]) / ideal


def query_metrics(ranked: Sequence[str], labels: Mapping[str, int], k: int = 5, mrr_k: int = 10, min_grade: int = 1) -> dict[str, float]:
    return {
        f"precision@{k}": precision_at_k(ranked, labels, k, min_grade),
        f"recall@{k}": recall_at_k(ranked, labels, k, min_grade),
        f"mrr@{mrr_k}": mrr_at_k(ranked, labels, mrr_k, min_grade),
        f"ndcg@{k}": ndcg_at_k(ranked, labels, k),
    }


def pair_confusion(accepted: set[tuple[str, str]], pool: Sequence[tuple[str, str, int]], min_grade: int = 1) -> dict[str, int]:
    """Confusion counts over a fixed labeled (query, article, grade) pool: accepted = recommended to the agent."""
    tp = fp = tn = fn = 0
    for q, a, g in pool:
        relevant = g >= min_grade
        hit = (q, a) in accepted
        if hit and relevant:
            tp += 1
        elif hit:
            fp += 1
        elif relevant:
            fn += 1
        else:
            tn += 1
    return {"tp": tp, "fp": fp, "tn": tn, "fn": fn}


def rates(c: Mapping[str, int]) -> dict[str, float]:
    def div(a: float, b: float) -> float:
        return a / b if b else math.nan

    return {
        "false_positive_rate": div(c["fp"], c["fp"] + c["tn"]),
        "pair_recall": div(c["tp"], c["tp"] + c["fn"]),
        "pair_precision": div(c["tp"], c["tp"] + c["fp"]),
    }


def relative_reduction(baseline: float, model: float) -> float:
    """(baseline - model) / baseline. Undefined (NaN) when the baseline is 0, as the blueprint requires."""
    return math.nan if baseline == 0 else (baseline - model) / baseline


def expected_calibration_error(probabilities: np.ndarray, y_true: np.ndarray, bins: int = 15) -> float:
    """Top-label ECE with equal-width confidence bins."""
    conf = probabilities.max(axis=1)
    correct = probabilities.argmax(axis=1) == y_true
    edges = np.linspace(0.0, 1.0, bins + 1)
    ece = 0.0
    for lo, hi in zip(edges[:-1], edges[1:], strict=True):
        mask = (conf > lo) & (conf <= hi)
        if mask.any():
            ece += mask.mean() * abs(correct[mask].mean() - conf[mask].mean())
    return float(ece)
