"""Build and freeze the retrieval evaluation set (queries, graded relevance labels, candidate pools).

    python -m machine_learning.evaluation.build_eval_set           # build (refuses to overwrite a frozen set)
    python -m machine_learning.evaluation.build_eval_set --check   # verify the frozen files against MANIFEST.json

Labeling policy (stated before any evaluation, see data/curated/eval/LABELING_POLICY.md):
  grade 2 = directly relevant: the article's primary intent equals the query's intent
  grade 1 = partially useful: the query's intent is listed in the article's `partial_for`
  grade 0 = irrelevant: everything else (and every article for out-of-scope queries)
  Handwritten ambiguous queries carry manual per-article grades instead of the rule.
  Binary relevance for Precision/Recall/MRR is grade >= 1; NDCG uses the grades.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import pandas as pd

from machine_learning.preprocessing.articles import load_articles, load_intents

ROOT = Path(__file__).resolve().parents[2]
EVAL = ROOT / "data" / "curated" / "eval"
SEED = 7
OOS_VALIDATION = 150
OOS_TEST = 200
FILES = ("queries.jsonl", "qrels.jsonl", "candidate_pools.jsonl", "handwritten_queries.jsonl")


def rule_labels(intent: str | None, articles: list[dict[str, Any]]) -> dict[str, int]:
    labels: dict[str, int] = {}
    if intent is None:
        return labels
    for a in articles:
        if a["intent"] == intent:
            labels[a["article_id"]] = 2
        elif intent in a.get("partial_for", []):
            labels[a["article_id"]] = 1
    return labels


def hard_negatives(intent: str | None, labels: dict[str, int], articles: list[dict[str, Any]], queue_by_intent: dict[str, str]) -> list[str]:
    """Grade-0 articles from the same routing queue or from intents linked to a relevant article."""
    linked: set[str] = set()
    for a in articles:
        if a["article_id"] in labels:
            linked.add(a["intent"])
            linked.update(a.get("partial_for", []))
    queue = queue_by_intent.get(intent or "")
    out = [
        a["article_id"]
        for a in articles
        if a["article_id"] not in labels and (a["queue"] == queue or a["intent"] in linked)
    ]
    return sorted(out)


def build() -> dict[str, Any]:
    articles = load_articles()
    meta = load_intents()
    covered = set(meta["covered"])
    queue_by_intent = meta["queue_by_intent"]
    data = pd.read_parquet(ROOT / "data" / "processed" / "banking77.parquet")

    queries: list[dict[str, Any]] = []
    for split, n_oos in (("validation", OOS_VALIDATION), ("test", OOS_TEST)):
        part = data[data["split"] == split]
        inscope = part[part["intent"].isin(covered)].sort_values("id")
        oos = part[~part["intent"].isin(covered)].sample(n=n_oos, random_state=SEED).sort_values("id")
        for kind, rows in (("in_scope", inscope), ("out_of_scope", oos)):
            for r in rows.itertuples():
                queries.append({
                    "query_id": f"q-{r.id}", "text": r.text, "split": split, "kind": kind, "intent": r.intent,
                    "language": "en", "group_id": r.group_id, "provenance": f"BANKING77 {r.official_split} row {r.id}",
                })
    handwritten = [json.loads(line) for line in (EVAL / "handwritten_queries.jsonl").read_text().splitlines() if line.strip()]
    for h in handwritten:
        queries.append({
            "query_id": h["query_id"], "text": h["text"], "split": "test", "kind": h["kind"], "intent": h["intent"],
            "language": h["language"], "group_id": f"g-hand-{h['query_id']}", "provenance": "handwritten for ResolveAI evaluation",
        })

    hand_labels = {h["query_id"]: h["labels"] for h in handwritten if h["labels"]}
    qrels, pools = [], []
    for q in queries:
        if q["query_id"] in hand_labels:
            labels, annotator = hand_labels[q["query_id"]], "manual"
        else:
            labels, annotator = (rule_labels(q["intent"], articles) if q["kind"] != "out_of_scope" else {}), "rule_v1"
        for aid, grade in sorted(labels.items()):
            qrels.append({"query_id": q["query_id"], "article_id": aid, "grade": grade, "annotator": annotator})
        pools.append({"query_id": q["query_id"], "hard_negatives": hard_negatives(q["intent"], labels, articles, queue_by_intent)})

    # Paraphrase groups must not cross validation and test.
    by_split: dict[str, set[str]] = {}
    for q in queries:
        by_split.setdefault(q["split"], set()).add(q["group_id"])
    overlap = by_split.get("validation", set()) & by_split.get("test", set())
    if overlap:
        raise SystemExit(f"paraphrase groups shared by validation and test: {sorted(overlap)[:5]}")
    return {"queries": queries, "qrels": qrels, "pools": pools, "articles": articles, "kb_version": meta["kb_version"]}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(result: dict[str, Any]) -> None:
    def dump(name: str, rows: list[dict[str, Any]]) -> None:
        (EVAL / name).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")

    dump("queries.jsonl", result["queries"])
    dump("qrels.jsonl", result["qrels"])
    dump("candidate_pools.jsonl", result["pools"])
    counts: dict[str, int] = {}
    for q in result["queries"]:
        key = f"{q['split']}/{q['kind']}"
        counts[key] = counts.get(key, 0) + 1
    manifest = {
        "frozen": True,
        "kb_version": result["kb_version"],
        "corpus_articles": len(result["articles"]),
        "candidate_pool": "every query is scored against all articles of the frozen corpus; hard negatives are listed per query",
        "relevance": {"binary": "grade >= 1", "graded_metric": "NDCG uses grades 0/1/2"},
        "seed": SEED,
        "counts": dict(sorted(counts.items())),
        "qrels_nonzero": len(result["qrels"]),
        "sha256": {name: sha256(EVAL / name) for name in FILES},
        "articles_sha256": sha256(ROOT / "data" / "curated" / "articles.jsonl"),
    }
    (EVAL / "MANIFEST.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps(manifest, indent=2))


def check() -> int:
    manifest = json.loads((EVAL / "MANIFEST.json").read_text())
    bad = [n for n, h in manifest["sha256"].items() if sha256(EVAL / n) != h]
    if sha256(ROOT / "data" / "curated" / "articles.jsonl") != manifest["articles_sha256"]:
        bad.append("articles.jsonl")
    if bad:
        print(f"frozen evaluation set changed: {bad}")
        return 1
    print("evaluation set matches MANIFEST.json")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--force", action="store_true", help="rebuild even if a frozen set exists (changes results!)")
    args = parser.parse_args()
    if args.check:
        return check()
    if (EVAL / "MANIFEST.json").exists() and not args.force:
        print("evaluation set is frozen; use --check, or --force to rebuild deliberately")
        return check()
    write(build())
    return 0


if __name__ == "__main__":
    sys.exit(main())
