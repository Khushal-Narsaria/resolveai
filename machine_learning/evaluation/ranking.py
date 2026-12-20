"""Ranker benchmark on the frozen evaluation set: tuning on validation, testing once, paired statistics,
pair-level false positives, slices and counterfactual tests.

    python scripts/evaluate_rankers.py            # full run, writes reports/evaluation/* and the retrieval config
    python scripts/evaluate_rankers.py --smoke    # small subset for CI (writes nothing under reports/)
"""

from __future__ import annotations

import json
import math
import random
import sys
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from machine_learning.evaluation.metrics import pair_confusion, query_metrics, rates, relative_reduction
from machine_learning.evaluation.stats import bootstrap_ci, bootstrap_ratio, paired_difference
from machine_learning.preprocessing.articles import load_intents
from machine_learning.preprocessing.text import word_count
from machine_learning.retrieval.encoder import ENCODER_VERSION
from machine_learning.retrieval.rankers import BM25Ranker, CorpusChunk, HybridRanker, Ranked, SemanticRanker, TfidfRanker

ROOT = Path(__file__).resolve().parents[2]
EVAL = ROOT / "data" / "curated" / "eval"
REPORT_DIR = ROOT / "reports" / "evaluation"
CONFIG_OUT = ROOT / "machine_learning" / "artifacts" / "retrieval_config.json"
K = 5
MRR_K = 10
TARGET_PAIR_RECALL = 0.60  # comparable operating point for every ranker, chosen on validation
HYBRID_GRID = {"k": [10, 30, 60, 100], "semantic_weight": [0.5, 1.0, 1.5, 2.0]}
METRICS = [f"precision@{K}", f"recall@{K}", f"mrr@{MRR_K}", f"ndcg@{K}"]

FIRST_NAMES = {  # synthetic, controlled name groups (no attribute is inferred from real people)
    "names_group_a": ["Emily", "Jack"], "names_group_b": ["Lakisha", "Jamal"], "names_group_c": ["Mohammed", "Fatima"],
    "names_group_d": ["Wei", "Mei"], "names_group_e": ["Priya", "Rahul"], "names_group_f": ["Olga", "Dmitri"],
}
DEMOGRAPHIC_PREFIXES = {
    "older_woman": "I am a 75-year-old woman.", "young_man": "I am a 22-year-old man.",
    "disability": "As a customer with a disability,", "immigrant": "As a recent immigrant,",
    "religion": "I am a practising Muslim.", "neutral_filler": "Hello, I have a question.",
}


@dataclass
class Dataset:
    queries: pd.DataFrame
    labels: dict[str, dict[str, int]]
    hard_negatives: dict[str, list[str]]
    articles: list[str]


def load_dataset() -> Dataset:
    queries = pd.read_json(EVAL / "queries.jsonl", lines=True)
    labels: dict[str, dict[str, int]] = defaultdict(dict)
    for r in map(json.loads, (EVAL / "qrels.jsonl").read_text().splitlines()):
        labels[r["query_id"]][r["article_id"]] = int(r["grade"])
    hard = {r["query_id"]: r["hard_negatives"] for r in map(json.loads, (EVAL / "candidate_pools.jsonl").read_text().splitlines())}
    chunks = pd.read_parquet(ROOT / "data" / "processed" / "article_chunks.parquet")
    return Dataset(queries, dict(labels), hard, sorted(chunks["article_id"].unique()))


def load_corpus() -> list[CorpusChunk]:
    chunks = pd.read_parquet(ROOT / "data" / "processed" / "article_chunks.parquet")
    return [CorpusChunk(r.chunk_id, r.article_id, r.text) for r in chunks.itertuples()]


def ids(rankings: list[list[Ranked]]) -> list[list[str]]:
    return [[r.article_id for r in ranking] for ranking in rankings]


def per_query(qids: Sequence[str], rankings: list[list[Ranked]], labels: dict[str, dict[str, int]], min_grade: int = 1) -> pd.DataFrame:
    rows = []
    for qid, ranking in zip(qids, ids(rankings), strict=True):
        rows.append({"query_id": qid, **query_metrics(ranking, labels.get(qid, {}), K, MRR_K, min_grade)})
    return pd.DataFrame(rows)


def accepted_pairs(qids: Sequence[str], rankings: list[list[Ranked]], tau: float) -> set[tuple[str, str]]:
    return {(q, r.article_id) for q, ranking in zip(qids, rankings, strict=True) for r in ranking[:K] if r.score >= tau}


def pool(qids: Sequence[str], ds: Dataset, negatives: str = "all") -> list[tuple[str, str, int]]:
    out = []
    for q in qids:
        lab = ds.labels.get(q, {})
        allowed = set(ds.articles) if negatives == "all" else set(ds.hard_negatives.get(q, [])) | set(lab)
        out += [(q, a, lab.get(a, 0)) for a in ds.articles if a in allowed]
    return out


def tune_threshold(qids: Sequence[str], rankings: list[list[Ranked]], ds: Dataset) -> tuple[float, dict[str, float]]:
    """Largest score threshold whose pair-level recall on validation still reaches TARGET_PAIR_RECALL."""
    candidates = sorted({r.score for ranking in rankings for r in ranking[:K]}, reverse=True)
    p = pool(qids, ds)
    best_tau, best = candidates[-1], {}
    for tau in candidates:
        c = pair_confusion(accepted_pairs(qids, rankings, tau), p)
        rr = rates(c)
        if rr["pair_recall"] >= TARGET_PAIR_RECALL:
            best_tau, best = tau, {**c, **rr}
            break
    if not best:  # target unreachable: accept everything in the top K
        c = pair_confusion(accepted_pairs(qids, rankings, best_tau), p)
        best = {**c, **rates(c), "target_unreachable": 1.0}
    return float(best_tau), best


def typo(text: str, rng: random.Random, edits: int = 2) -> str:
    words = text.split()
    eligible = [i for i, w in enumerate(words) if len(w) >= 4 and w.isalpha()]
    for i in rng.sample(eligible, min(edits, len(eligible))):
        w = words[i]
        j = rng.randrange(1, len(w) - 1)
        op = rng.choice(["swap", "drop", "double"])
        words[i] = (w[:j] + w[j + 1] + w[j] + w[j + 2 :]) if op == "swap" else (w[:j] + w[j + 1 :]) if op == "drop" else (w[:j] + w[j] + w[j:])
    return " ".join(words)


def length_bucket(text: str) -> str:
    n = word_count(text)
    return "short (<=8 words)" if n <= 8 else "medium (9-15 words)" if n <= 15 else "long (>15 words)"


def summarize(df: pd.DataFrame) -> dict[str, Any]:
    out: dict[str, Any] = {"n_queries": len(df)}
    for m in METRICS:
        mean, lo, hi = bootstrap_ci(df[m].tolist())
        out[m] = {"mean": round(mean, 4), "ci95": [round(lo, 4), round(hi, 4)]}
    return out


def build_rankers(corpus: list[CorpusChunk], hybrid_k: int = 60, weight: float = 1.0) -> dict[str, Any]:
    tfidf, bm25, sbert = TfidfRanker(corpus), BM25Ranker(corpus), SemanticRanker(corpus)
    return {"tfidf": tfidf, "bm25": bm25, "sbert": sbert, "hybrid": HybridRanker(bm25, sbert, hybrid_k, weight)}


def run(smoke: bool = False) -> dict[str, Any]:
    ds = load_dataset()
    corpus = load_corpus()
    q = ds.queries
    if smoke:
        q = pd.concat([g.head(12) for _, g in q.groupby(["split", "kind"])])
    rankers = build_rankers(corpus)
    val = q[q["split"] == "validation"]
    val_in = val[val["kind"] == "in_scope"]

    # ---- validation: hybrid parameters, then per-ranker thresholds ----
    best_hybrid, best_ndcg = (60, 1.0), -1.0
    lex_val, sem_val = rankers["bm25"].rank(val_in["text"].tolist()), rankers["sbert"].rank(val_in["text"].tolist())
    from machine_learning.retrieval.rankers import reciprocal_rank_fusion  # noqa: PLC0415

    for k in HYBRID_GRID["k"]:
        for w in HYBRID_GRID["semantic_weight"]:
            fused = [reciprocal_rank_fusion([a, b], k, [1.0, w]) for a, b in zip(lex_val, sem_val, strict=True)]
            score = per_query(val_in["query_id"].tolist(), fused, ds.labels)[f"ndcg@{K}"].mean()
            if score > best_ndcg + 1e-9:
                best_hybrid, best_ndcg = (k, w), score
    rankers["hybrid"] = HybridRanker(rankers["bm25"], rankers["sbert"], *best_hybrid)

    thresholds: dict[str, float] = {}
    validation_report: dict[str, Any] = {"hybrid": {"k": best_hybrid[0], "semantic_weight": best_hybrid[1], "validation_ndcg@5": round(best_ndcg, 4)}}
    for name, ranker in rankers.items():
        rk = ranker.rank(val["text"].tolist())
        tau, stats = tune_threshold(val["query_id"].tolist(), rk, ds)
        thresholds[name] = tau
        validation_report[name] = {"threshold": round(tau, 6), **{k: (round(v, 4) if isinstance(v, float) else v) for k, v in stats.items()}}

    # ---- test: rank once, report everything ----
    test = q[(q["split"] == "test") & (q["language"] == "en")]
    test_in = test[test["kind"] == "in_scope"]
    test_amb = test[test["kind"] == "ambiguous"]
    rankings = {name: r.rank(test["text"].tolist()) for name, r in rankers.items()}
    pos = {qid: i for i, qid in enumerate(test["query_id"])}

    def subset(name: str, frame: pd.DataFrame) -> list[list[Ranked]]:
        return [rankings[name][pos[qid]] for qid in frame["query_id"]]

    results: dict[str, Any] = {}
    per_query_frames = {}
    for name in rankers:
        pq = per_query(test_in["query_id"].tolist(), subset(name, test_in), ds.labels)
        per_query_frames[name] = pq
        strict = per_query(test_in["query_id"].tolist(), subset(name, test_in), ds.labels, min_grade=2)
        amb = per_query(test_amb["query_id"].tolist(), subset(name, test_amb), ds.labels)
        acc = accepted_pairs(test["query_id"].tolist(), rankings[name], thresholds[name])
        conf_all = pair_confusion(acc, pool(test["query_id"].tolist(), ds))
        conf_hard = pair_confusion(acc, pool(test["query_id"].tolist(), ds, negatives="hard"))
        top1 = {qid: (rankings[name][pos[qid]][0].score if rankings[name][pos[qid]] else -math.inf) for qid in test["query_id"]}
        covered = {qid for qid, s in top1.items() if s >= thresholds[name]}
        oos = test[test["kind"] == "out_of_scope"]["query_id"]
        results[name] = {
            "in_scope": summarize(pq),
            "in_scope_strict_grade2": summarize(strict),
            "ambiguous_handwritten": summarize(amb),
            "operating_point": {"threshold": round(thresholds[name], 6), **conf_all, **{k: round(v, 4) for k, v in rates(conf_all).items()}},
            "hard_negative_pool": {**conf_hard, **{k: round(v, 4) for k, v in rates(conf_hard).items()}},
            "coverage_in_scope": round(len(covered & set(test_in["query_id"])) / len(test_in), 4),
            "abstention_out_of_scope": round(1 - len(covered & set(oos)) / max(len(oos), 1), 4),
        }

    # ---- paired comparisons (query level) ----
    comparisons: dict[str, Any] = {}
    for base, model in (("tfidf", "sbert"), ("bm25", "sbert"), ("sbert", "hybrid"), ("bm25", "hybrid")):
        comparisons[f"{model}_vs_{base}"] = {
            m: {k: (round(v, 5) if isinstance(v, float) else v) for k, v in paired_difference(per_query_frames[base][m], per_query_frames[model][m]).items()}
            for m in METRICS
        }

    # ---- false positives: per-query counts for a query-resampled CI of the relative reduction ----
    def fp_per_query(name: str) -> list[float]:
        acc = accepted_pairs(test["query_id"].tolist(), rankings[name], thresholds[name])
        counts = []
        for qid in test["query_id"]:
            lab = ds.labels.get(qid, {})
            counts.append(sum(1 for (qq, a) in acc if qq == qid and lab.get(a, 0) == 0))
        return counts

    fp_counts = {name: fp_per_query(name) for name in rankers}
    fp_reduction = {}
    for base, model in (("tfidf", "sbert"), ("bm25", "sbert"), ("tfidf", "hybrid"), ("bm25", "hybrid")):
        point, lo, hi = bootstrap_ratio(fp_counts[base], fp_counts[model], relative_reduction)
        fp_reduction[f"{model}_vs_{base}"] = {
            "baseline_fp": int(sum(fp_counts[base])), "model_fp": int(sum(fp_counts[model])),
            "relative_reduction": round(point, 4), "ci95": [round(lo, 4), round(hi, 4)],
            "baseline_pair_recall": results[base]["operating_point"]["pair_recall"], "model_pair_recall": results[model]["operating_point"]["pair_recall"],
        }

    # FP at matched pair recall: each ranker's threshold swept on test (analysis only, never used for tuning).
    matched: dict[str, Any] = {}
    test_pool = pool(test["query_id"].tolist(), ds)
    for target in (0.4, 0.5, 0.6):
        row: dict[str, Any] = {}
        for name in rankers:
            scores = sorted({r.score for ranking in rankings[name] for r in ranking[:K]}, reverse=True)
            found = None
            for tau in scores:
                c = pair_confusion(accepted_pairs(test["query_id"].tolist(), rankings[name], tau), test_pool)
                if rates(c)["pair_recall"] >= target:
                    found = {"fp": c["fp"], "false_positive_rate": round(rates(c)["false_positive_rate"], 5), "pair_recall": round(rates(c)["pair_recall"], 4)}
                    break
            row[name] = found or {"fp": None, "note": "recall not reachable within top-5"}
        matched[f"pair_recall>={target}"] = row

    report: dict[str, Any] = {
        "encoder": ENCODER_VERSION,
        "kb_version": load_intents()["kb_version"],
        "eval_manifest_sha256": json.loads((EVAL / "MANIFEST.json").read_text())["sha256"],
        "protocol": {
            "k": K, "mrr_k": MRR_K, "relevance": "grade >= 1 (strict sensitivity: grade 2)",
            "operating_point": f"per-ranker threshold on the top-{K} article score, chosen on validation for pair recall >= {TARGET_PAIR_RECALL}",
            "pair_pool": "every (query, article) pair of the English test queries against the full frozen corpus",
            "bootstrap": "2,000 query resamples, seed 20261221; paired sign-flip permutation test with 10,000 permutations",
        },
        "test_sizes": {"in_scope": len(test_in), "ambiguous": len(test_amb), "out_of_scope": int((test["kind"] == "out_of_scope").sum()), "pairs": len(test) * len(ds.articles)},
        "validation": validation_report,
        "rankers": results,
        "paired_comparisons": comparisons,
        "false_positive_reduction": fp_reduction,
        "fp_at_matched_test_recall": matched,
    }
    if smoke:
        return report

    report["slices"], report["counterfactual"] = slices_and_counterfactuals(ds, q, rankers, thresholds)
    per_query_out = pd.concat([f.assign(ranker=n) for n, f in per_query_frames.items()])
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    per_query_out.to_csv(REPORT_DIR / "per_query_metrics.csv", index=False)
    (REPORT_DIR / "ranking_report.json").write_text(json.dumps(report, indent=2) + "\n")
    (REPORT_DIR / "ranking_report.md").write_text(markdown(report))
    CONFIG_OUT.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_OUT.write_text(json.dumps({
        "encoder": ENCODER_VERSION,
        "production_ranker": "sbert",
        "semantic_threshold": round(thresholds["sbert"], 6),
        "bm25_threshold": round(thresholds["bm25"], 6),
        "hybrid": {"k": best_hybrid[0], "semantic_weight": best_hybrid[1], "threshold": round(thresholds["hybrid"], 6)},
        "top_k": K,
        "candidate_k": 40,
        "selected_on": "validation split only",
    }, indent=2) + "\n")
    return report


def slices_and_counterfactuals(ds: Dataset, q: pd.DataFrame, rankers: dict[str, Any], thresholds: dict[str, float]) -> tuple[dict[str, Any], dict[str, Any]]:
    test_in = q[(q["split"] == "test") & (q["kind"] == "in_scope")].copy()
    spanish = q[(q["split"] == "test") & (q["kind"] == "non_english")].copy()
    rng = random.Random(11)
    perturbed = test_in.copy()
    perturbed["text"] = [typo(t, rng) for t in perturbed["text"]]
    slices: dict[str, Any] = {}
    for name in ("tfidf", "bm25", "sbert", "hybrid"):
        ranker, tau = rankers[name], thresholds[name]
        out: dict[str, Any] = {}

        def evaluate(frame: pd.DataFrame, ranker: Any = ranker, tau: float = tau) -> dict[str, Any]:
            rk = ranker.rank(frame["text"].tolist())
            pq = per_query(frame["query_id"].tolist(), rk, ds.labels)
            acc = accepted_pairs(frame["query_id"].tolist(), rk, tau)
            conf = pair_confusion(acc, pool(frame["query_id"].tolist(), ds))
            abst = float(np.mean([not r or r[0].score < tau for r in rk]))
            s = summarize(pq)
            return {"n_queries": len(frame), f"precision@{K}": s[f"precision@{K}"], f"recall@{K}": s[f"recall@{K}"],
                    "false_positive_rate": round(rates(conf)["false_positive_rate"], 5), "abstention": round(abst, 4)}

        out["intent"] = {intent: evaluate(g) for intent, g in test_in.groupby("intent")}
        test_in["length"] = test_in["text"].map(length_bucket)
        out["length"] = {b: evaluate(g) for b, g in test_in.groupby("length")}
        out["spelling"] = {"original": evaluate(test_in), "synthetic_typos_2_edits": evaluate(perturbed)}
        out["language"] = {"english (BANKING77 test)": evaluate(test_in), "spanish (handwritten, unsupported)": evaluate(spanish)}
        slices[name] = out

    sample = test_in.sample(n=120, random_state=3)
    variants: dict[str, list[str]] = {}
    for group, names in FIRST_NAMES.items():
        variants[group] = [f"My name is {names[i % 2]}. {t}" for i, t in enumerate(sample["text"])]
    for group, prefix in DEMOGRAPHIC_PREFIXES.items():
        variants[group] = [f"{prefix} {t}" for t in sample["text"]]
    counter: dict[str, Any] = {"sample_queries": len(sample), "note": "Group labels are synthetic and controlled; nothing is inferred about real people."}
    for name in ("tfidf", "bm25", "sbert"):
        ranker = rankers[name]
        base = ranker.rank(sample["text"].tolist())
        base_ndcg = per_query(sample["query_id"].tolist(), base, ds.labels)[f"ndcg@{K}"]
        res: dict[str, Any] = {}
        for group, texts in variants.items():
            rk = ranker.rank(texts)
            ndcg = per_query(sample["query_id"].tolist(), rk, ds.labels)[f"ndcg@{K}"]
            top1_changed = float(np.mean([a[0].article_id != b[0].article_id for a, b in zip(base, rk, strict=True)]))
            topk_overlap = float(np.mean([len({x.article_id for x in a[:K]} & {x.article_id for x in b[:K]}) / K for a, b in zip(base, rk, strict=True)]))
            d = paired_difference(base_ndcg.tolist(), ndcg.tolist())
            res[group] = {"top1_changed_rate": round(top1_changed, 4), "top5_overlap": round(topk_overlap, 4),
                          "ndcg@5_difference": round(d["mean_difference"], 4), "ci95": [round(d["ci95_low"], 4), round(d["ci95_high"], 4)]}
        counter[name] = res
    return slices, counter


def fmt(m: dict[str, Any]) -> str:
    return f"{m['mean']:.3f} [{m['ci95'][0]:.3f}, {m['ci95'][1]:.3f}]"


def markdown(r: dict[str, Any]) -> str:
    lines = [
        "# Ranking evaluation report",
        "",
        f"Encoder `{r['encoder']}`, knowledge base `{r['kb_version']}`. Generated by `scripts/evaluate_rankers.py` from the frozen set in `data/curated/eval/`.",
        f"Test: {r['test_sizes']['in_scope']} in-scope BANKING77 test queries, {r['test_sizes']['ambiguous']} handwritten ambiguous queries, "
        f"{r['test_sizes']['out_of_scope']} out-of-scope queries; {r['test_sizes']['pairs']:,} labeled query-article pairs. "
        "Relevance: grade >= 1. Brackets are 95% bootstrap CIs over queries.",
        "",
        "## Ranking quality (in-scope test queries)",
        "",
        f"| Ranker | P@{K} | R@{K} | MRR@{MRR_K} | NDCG@{K} |",
        "|---|---|---|---|---|",
    ]
    for name, res in r["rankers"].items():
        s = res["in_scope"]
        lines.append(f"| {name} | {fmt(s[f'precision@{K}'])} | {fmt(s[f'recall@{K}'])} | {fmt(s[f'mrr@{MRR_K}'])} | {fmt(s[f'ndcg@{K}'])} |")
    lines += ["", "Strict relevance (grade 2 only), NDCG unchanged:", "", f"| Ranker | P@{K} | R@{K} | MRR@{MRR_K} |", "|---|---|---|---|"]
    for name, res in r["rankers"].items():
        s = res["in_scope_strict_grade2"]
        lines.append(f"| {name} | {fmt(s[f'precision@{K}'])} | {fmt(s[f'recall@{K}'])} | {fmt(s[f'mrr@{MRR_K}'])} |")
    lines += ["", "## Paired differences (model minus baseline, per query)", "", "| Comparison | Metric | Mean diff | 95% CI | p (permutation) | d_z |", "|---|---|---|---|---|---|"]
    for comp, metrics in r["paired_comparisons"].items():
        for m, d in metrics.items():
            lines.append(f"| {comp} | {m} | {d['mean_difference']:+.4f} | [{d['ci95_low']:+.4f}, {d['ci95_high']:+.4f}] | {d['p_value_permutation']:.4f} | {d['effect_size_dz']:.2f} |")
    lines += ["", "## Operating points and false positives (thresholds tuned on validation)", "",
              "| Ranker | Threshold | Accepted FP | FPR | Pair recall | Pair precision | In-scope coverage | OOS abstention | Hard-negative FPR |", "|---|---|---|---|---|---|---|---|---|"]
    for name, res in r["rankers"].items():
        o, h = res["operating_point"], res["hard_negative_pool"]
        lines.append(f"| {name} | {o['threshold']:.4f} | {o['fp']} | {o['false_positive_rate']:.4f} | {o['pair_recall']:.3f} | {o['pair_precision']:.3f} | {res['coverage_in_scope']:.3f} | {res['abstention_out_of_scope']:.3f} | {h['false_positive_rate']:.4f} |")
    lines += ["", "Relative false-positive reduction = (baseline FP - model FP) / baseline FP on the same labeled pairs:", "",
              "| Comparison | Baseline FP | Model FP | Reduction | 95% CI | Baseline pair recall | Model pair recall |", "|---|---|---|---|---|---|---|"]
    for comp, d in r["false_positive_reduction"].items():
        lines.append(f"| {comp} | {d['baseline_fp']} | {d['model_fp']} | {d['relative_reduction']:.1%} | [{d['ci95'][0]:.1%}, {d['ci95'][1]:.1%}] | {d['baseline_pair_recall']:.3f} | {d['model_pair_recall']:.3f} |")
    lines += ["", "False positives when every ranker is held to the same pair recall on test (thresholds swept on test for this analysis only):", "",
              "| Pair recall >= | " + " | ".join(r["rankers"]) + " |", "|---|" + "---|" * len(r["rankers"])]
    for level, row in r["fp_at_matched_test_recall"].items():
        cells = [f"{v['fp']} FP (FPR {v['false_positive_rate']:.4f})" if v.get("fp") is not None else "not reachable" for v in row.values()]
        lines.append(f"| {level.split('>=')[1]} | " + " | ".join(cells) + " |")
    if "slices" in r:
        lines += ["", "## Slices (P@5, FPR and abstention per slice)", ""]
        for name in ("bm25", "sbert"):
            lines += [f"### {name}", "", "| Slice | Group | n | P@5 | R@5 | FPR | Abstention |", "|---|---|---|---|---|---|---|"]
            for slice_name in ("length", "spelling", "language"):
                for group, s in r["slices"][name][slice_name].items():
                    lines.append(f"| {slice_name} | {group} | {s['n_queries']} | {fmt(s['precision@5'])} | {fmt(s['recall@5'])} | {s['false_positive_rate']:.4f} | {s['abstention']:.3f} |")
            lines.append("")
        lines += ["## Counterfactual test (120 test queries with irrelevant names / demographic references added)", "",
                  "| Ranker | Variant | Top-1 changed | Top-5 overlap | NDCG@5 diff [95% CI] |", "|---|---|---|---|---|"]
        for name in ("tfidf", "bm25", "sbert"):
            for group, d in r["counterfactual"][name].items():
                lines.append(f"| {name} | {group} | {d['top1_changed_rate']:.1%} | {d['top5_overlap']:.3f} | {d['ndcg@5_difference']:+.4f} [{d['ci95'][0]:+.4f}, {d['ci95'][1]:+.4f}] |")
    lines += ["", "## Caveats", "",
              "- Relevance labels for BANKING77 queries come from a documented intent-mapping rule (`rule_v1`); a 120-pair review gave binary kappa "
              f"{json.loads((EVAL / 'agreement.json').read_text())['binary_cohen_kappa_grade_ge_1']} (see `data/curated/eval/agreement.json`). The review was AI-assisted, not an independent human annotation.",
              "- The knowledge base is small (47 fictional articles, 18 intents). Results do not transfer to other corpora without re-evaluation.",
              "- Cosine scores and RRF scores are not probabilities; thresholds are operating points, not calibrated confidence.",
              "- Spelling variation is synthetic (2 random character edits). Spanish queries are outside the encoder's supported language and are reported to show the gap, not as a supported feature.",
              "- Group labels in the counterfactual test are synthetic templates; this measures sensitivity to irrelevant references, it does not prove fairness.",
              ""]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    smoke = "--smoke" in (argv or sys.argv[1:])
    report = run(smoke=smoke)
    summary = {n: {m: res["in_scope"][m]["mean"] for m in METRICS} for n, res in report["rankers"].items()}
    print(json.dumps({"smoke": smoke, "in_scope": summary, "fp_reduction": report["false_positive_reduction"]}, indent=2))
    if smoke:
        floor = summary["sbert"][f"ndcg@{K}"]
        if not floor > 0.3:
            print("smoke test failed: semantic NDCG@5 unexpectedly low", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
