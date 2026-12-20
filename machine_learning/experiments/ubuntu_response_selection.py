"""Separate experiment: multi-turn response selection on the Ubuntu Dialogue Corpus v1.0 (Lowe et al., 2015).

NOT RUN for the results in this repository. The corpus is several GB and was deliberately not downloaded; nothing
in the README, the reports or the app comes from it. It is kept apart from the BANKING77 benchmark because it
measures a different task (pick the true next utterance of a technical-support chat among 10 candidates) on
different data (IRC chats, not banking tickets).

    python scripts/download_data.py --ubuntu                                   # fetch data/raw/ubuntu/ubuntu_dialogs.tgz
    python -m machine_learning.experiments.ubuntu_response_selection           # 2,000 test contexts, seed 20261221
    python -m machine_learning.experiments.ubuntu_response_selection --contexts 500 --rankers tfidf

Protocol (fixed before any run):
  * Dialogues with at least 3 turns between exactly two speakers; consecutive messages by one speaker are merged.
  * Split by dialogue (80/20, seeded) so no conversation contributes to both fit and test.
  * Each test context = all turns before a randomly chosen turn t >= 2; the positive is turn t. Nine negatives are
    responses drawn from other test dialogues (the "1-in-10" setting of the original paper).
  * Metrics: Recall@1, Recall@2, Recall@5 of 10, with 95% bootstrap confidence intervals (1,000 resamples).
  * Rankers: TF-IDF (fit on the training split) and Sentence-BERT (the same pinned all-MiniLM-L6-v2 as the app;
    contexts are truncated to their last 3 turns to fit its 256-token window).

Output: reports/evaluation/ubuntu_response_selection.json (only when actually run).
"""

from __future__ import annotations

import argparse
import json
import sys
import tarfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / "data" / "raw" / "ubuntu" / "ubuntu_dialogs.tgz"
OUT = ROOT / "reports" / "evaluation" / "ubuntu_response_selection.json"
SEED = 20261221
CANDIDATES = 10


def read_dialogues(archive: Path, limit: int) -> Iterator[list[str]]:
    """Yield dialogues as lists of turns. Each .tsv row is: time, sender, recipient, text."""
    with tarfile.open(archive, "r:gz") as tar:
        found = 0
        for member in tar:
            if not member.isfile() or not member.name.endswith(".tsv"):
                continue
            fh = tar.extractfile(member)
            if fh is None:
                continue
            turns: list[tuple[str, str]] = []
            for raw in fh.read().decode("utf-8", errors="replace").splitlines():
                parts = raw.split("\t")
                if len(parts) < 4 or not parts[3].strip():
                    continue
                sender, text = parts[1].strip(), parts[3].strip()
                if turns and turns[-1][0] == sender:
                    turns[-1] = (sender, f"{turns[-1][1]} {text}")
                else:
                    turns.append((sender, text))
            if len(turns) >= 3 and len({s for s, _ in turns}) == 2:
                yield [t for _, t in turns]
                found += 1
                if found >= limit:
                    return


def build_examples(dialogues: list[list[str]], n_contexts: int, rng: np.random.Generator) -> list[dict[str, Any]]:
    pool = [turn for d in dialogues for turn in d[1:]]
    picks = rng.choice(len(dialogues), size=min(n_contexts, len(dialogues)), replace=False)
    examples = []
    for i in picks:
        dialogue = dialogues[int(i)]
        t = int(rng.integers(2, len(dialogue))) if len(dialogue) > 2 else len(dialogue) - 1
        positive = dialogue[t]
        own = set(dialogue)
        negatives: list[str] = []
        while len(negatives) < CANDIDATES - 1:
            cand = pool[int(rng.integers(len(pool)))]
            if cand not in own and cand not in negatives:
                negatives.append(cand)
        examples.append({"context": dialogue[:t], "candidates": [positive, *negatives]})  # index 0 is the true response
    return examples


def rank_of_positive(scores: np.ndarray) -> int:
    """1-based rank of candidate 0; ties count against the positive."""
    return int(1 + np.sum(scores[1:] >= scores[0]))


def score_tfidf(train: list[list[str]], examples: list[dict[str, Any]]) -> list[int]:
    from sklearn.feature_extraction.text import TfidfVectorizer  # noqa: PLC0415

    vec = TfidfVectorizer(sublinear_tf=True, min_df=2, ngram_range=(1, 2)).fit([t for d in train for t in d])
    ranks = []
    for ex in examples:
        ctx = vec.transform([" ".join(ex["context"])])
        cands = vec.transform(ex["candidates"])
        ranks.append(rank_of_positive((cands @ ctx.T).toarray().ravel()))
    return ranks


def score_sbert(examples: list[dict[str, Any]]) -> list[int]:
    from machine_learning.retrieval.encoder import encode  # noqa: PLC0415

    contexts = encode([" ".join(ex["context"][-3:]) for ex in examples])
    ranks = []
    for ex, ctx in zip(examples, contexts, strict=True):
        cands = encode(ex["candidates"])
        ranks.append(rank_of_positive(cands @ ctx))
    return ranks


def recall_at(ranks: list[int], k: int, rng: np.random.Generator, resamples: int = 1000) -> dict[str, float]:
    hits = (np.asarray(ranks) <= k).astype(float)
    boots = [hits[rng.integers(0, len(hits), len(hits))].mean() for _ in range(resamples)]
    return {"estimate": round(float(hits.mean()), 4), "ci_low": round(float(np.percentile(boots, 2.5)), 4),
            "ci_high": round(float(np.percentile(boots, 97.5)), 4), "n": len(hits)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--archive", type=Path, default=ARCHIVE)
    parser.add_argument("--dialogues", type=int, default=50_000, help="dialogues to read from the archive")
    parser.add_argument("--contexts", type=int, default=2_000, help="test contexts to score")
    parser.add_argument("--rankers", default="tfidf,sbert")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args(argv)

    if not args.archive.exists():
        print(f"{args.archive} not found. Run: python scripts/download_data.py --ubuntu", file=sys.stderr)
        return 2

    rng = np.random.default_rng(SEED)
    dialogues = list(read_dialogues(args.archive, args.dialogues))
    order = rng.permutation(len(dialogues))
    cut = int(0.8 * len(dialogues))
    train = [dialogues[i] for i in order[:cut]]
    test = [dialogues[i] for i in order[cut:]]
    examples = build_examples(test, args.contexts, rng)

    results: dict[str, Any] = {}
    for name in [r.strip() for r in args.rankers.split(",") if r.strip()]:
        ranks = score_tfidf(train, examples) if name == "tfidf" else score_sbert(examples)
        results[name] = {f"recall@{k}_of_{CANDIDATES}": recall_at(ranks, k, np.random.default_rng(SEED)) for k in (1, 2, 5)}
        print(name, json.dumps(results[name]))

    report = {"dataset": "Ubuntu Dialogue Corpus v1.0", "archive": str(args.archive.relative_to(ROOT)) if args.archive.is_relative_to(ROOT) else str(args.archive),
              "dialogues_read": len(dialogues), "train_dialogues": len(train), "test_dialogues": len(test),
              "contexts": len(examples), "candidates": CANDIDATES, "seed": SEED, "results": results}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
