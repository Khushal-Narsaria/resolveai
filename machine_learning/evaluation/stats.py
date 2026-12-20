"""Paired statistical comparison at the query level (queries are the independent unit, not pairs)."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence

import numpy as np

N_BOOTSTRAP = 2000
N_PERMUTATIONS = 10000
SEED = 20261221


def bootstrap_ci(values: Sequence[float], n: int = N_BOOTSTRAP, seed: int = SEED, alpha: float = 0.05) -> tuple[float, float, float]:
    """Mean and percentile CI of per-query values."""
    arr = np.asarray(values, dtype=float)
    arr = arr[~np.isnan(arr)]
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(arr), size=(n, len(arr)))
    means = arr[idx].mean(axis=1)
    return float(arr.mean()), float(np.quantile(means, alpha / 2)), float(np.quantile(means, 1 - alpha / 2))


def paired_difference(a: Sequence[float], b: Sequence[float], n: int = N_BOOTSTRAP, seed: int = SEED) -> dict[str, float]:
    """b - a per query: mean, 95% bootstrap CI, paired sign-flip permutation p-value and Cohen's d_z."""
    x, y = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    keep = ~(np.isnan(x) | np.isnan(y))
    d = y[keep] - x[keep]
    mean, lo, hi = bootstrap_ci(d, n, seed)
    rng = np.random.default_rng(seed + 1)
    signs = rng.choice([-1.0, 1.0], size=(N_PERMUTATIONS, len(d)))
    null = np.abs((signs * d).mean(axis=1))
    p = float((np.sum(null >= abs(d.mean()) - 1e-12) + 1) / (N_PERMUTATIONS + 1))
    sd = float(d.std(ddof=1)) if len(d) > 1 else 0.0
    return {"n_queries": int(len(d)), "mean_difference": mean, "ci95_low": lo, "ci95_high": hi, "p_value_permutation": p,
            "effect_size_dz": mean / sd if sd > 0 else math.nan}


def bootstrap_ratio(
    per_query_baseline: Sequence[float], per_query_model: Sequence[float], fn: Callable[[float, float], float],
    n: int = N_BOOTSTRAP, seed: int = SEED,
) -> tuple[float, float, float]:
    """CI for a statistic of summed per-query counts (e.g. relative FP reduction), resampling queries."""
    base, model = np.asarray(per_query_baseline, dtype=float), np.asarray(per_query_model, dtype=float)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(base), size=(n, len(base)))
    stats = np.array([fn(base[i].sum(), model[i].sum()) for i in idx])
    stats = stats[~np.isnan(stats)]
    point = fn(base.sum(), model.sum())
    if len(stats) == 0:
        return point, math.nan, math.nan
    return point, float(np.quantile(stats, 0.025)), float(np.quantile(stats, 0.975))
