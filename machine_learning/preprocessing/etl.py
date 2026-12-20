"""BANKING77 ETL: extract -> validate -> clean -> split -> transform, plus a data quality report.

    python -m machine_learning.preprocessing.etl

Outputs (git-ignored, reproducible from data/raw/):
  data/processed/banking77.parquet      one row per query with split, intent, cleaned text and paraphrase group
  data/processed/article_chunks.parquet curated article chunks (the frozen retrieval corpus)
  data/processed/manifest.json          dataset version, checksums, license, seed, row counts
  reports/data_quality.json             validation results and leakage checks
"""

from __future__ import annotations

import hashlib
import json
import platform
import re
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sklearn.model_selection import StratifiedGroupKFold

from machine_learning.preprocessing.articles import article_chunks, load_articles, load_intents
from machine_learning.preprocessing.text import normalize, semantic_text

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw" / "banking77"
OUT = ROOT / "data" / "processed"
REPORTS = ROOT / "reports"
SEED = 42
NEAR_DUP_THRESHOLD = 0.92  # cosine; pairs above it are treated as paraphrases and kept in one split
DATASET_VERSION = "banking77@18469841"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def label_names() -> list[str]:
    card = (RAW / "README.md").read_text(encoding="utf-8")
    names = dict(re.findall(r"'(\d+)': (\S+)", card))
    return [names[str(i)] for i in range(len(names))]


def extract() -> pd.DataFrame:
    names = label_names()
    frames = []
    for split in ("train", "test"):
        df = pd.read_parquet(RAW / f"{split}.parquet")
        df = df.rename(columns={"text": "text_raw"})
        df["official_split"] = split
        df["id"] = [f"b77-{split}-{i:05d}" for i in range(len(df))]
        frames.append(df)
    data = pd.concat(frames, ignore_index=True)
    data["intent"] = data["label"].map(lambda i: names[int(i)])
    return data


def validate(df: pd.DataFrame, n_labels: int) -> dict[str, Any]:
    def utf8_ok(t: object) -> bool:
        try:
            str(t).encode("utf-8")
            return True
        except UnicodeEncodeError:
            return False

    text = df["text_raw"].astype(str)
    norm = text.map(lambda t: normalize(t).lower())
    dup_within = int(norm.duplicated(keep=False).sum())
    train_norm = set(norm[df["official_split"] == "train"])
    test_in_train = int(norm[df["official_split"] == "test"].isin(train_norm).sum())
    checks = {
        "rows": len(df),
        "unique_ids": bool(df["id"].is_unique),
        "missing_text": int((text.str.strip() == "").sum() + df["text_raw"].isna().sum()),
        "invalid_labels": int((~df["label"].between(0, n_labels - 1)).sum()),
        "non_utf8": int((~text.map(utf8_ok)).sum()),
        "exact_duplicate_rows_after_normalization": dup_within,
        "test_rows_identical_to_a_train_row": test_in_train,
        "labels": n_labels,
    }
    if not checks["unique_ids"] or checks["missing_text"] or checks["invalid_labels"] or checks["non_utf8"]:
        raise SystemExit(f"validation failed: {checks}")
    return checks


def paraphrase_groups(texts: list[str]) -> np.ndarray:
    """Union-find over exact duplicates and Sentence-BERT near duplicates (cosine >= NEAR_DUP_THRESHOLD)."""
    from machine_learning.retrieval.encoder import cosine_matrix, encode  # noqa: PLC0415

    n = len(texts)
    parent = np.arange(n)

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return int(i)

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    seen: dict[str, int] = {}
    for i, t in enumerate(texts):
        key = t.lower()
        if key in seen:
            union(seen[key], i)
        else:
            seen[key] = i
    vectors = encode(texts)
    for start in range(0, n, 1024):
        sims = cosine_matrix(vectors[start : start + 1024], vectors)
        rows, cols = np.nonzero(sims >= NEAR_DUP_THRESHOLD)
        for r, c in zip(rows.tolist(), cols.tolist(), strict=True):
            if start + r < c:
                union(start + r, c)
    return np.array([find(i) for i in range(n)])


def cross_split_near_duplicates(df: pd.DataFrame) -> dict[str, Any]:
    from machine_learning.retrieval.encoder import cosine_matrix, encode  # noqa: PLC0415

    train = df[df["split"] == "train"]["text"].tolist()
    result = {}
    tv = encode(train)
    for split in ("validation", "test"):
        other = df[df["split"] == split]["text"].tolist()
        sims = cosine_matrix(encode(other), tv)
        result[f"{split}_rows_with_train_neighbour_cos_ge_{NEAR_DUP_THRESHOLD}"] = int((sims.max(axis=1) >= NEAR_DUP_THRESHOLD).sum())
        result[f"{split}_rows"] = len(other)
    return result


def split(df: pd.DataFrame) -> pd.DataFrame:
    """Official test untouched. Validation (~1/7 of train) is carved out with paraphrase groups kept together."""
    df = df.copy()
    df["split"] = df["official_split"]
    train_idx = df.index[df["official_split"] == "train"]
    groups = paraphrase_groups(df.loc[train_idx, "text"].tolist())
    df.loc[train_idx, "group_id"] = [f"g-train-{g}" for g in groups]
    test_idx = df.index[df["official_split"] == "test"]
    df.loc[test_idx, "group_id"] = [f"g-test-{i}" for i in range(len(test_idx))]
    sgkf = StratifiedGroupKFold(n_splits=7, shuffle=True, random_state=SEED)
    _, val_pos = next(sgkf.split(train_idx, df.loc[train_idx, "label"], groups))
    df.loc[train_idx[val_pos], "split"] = "validation"
    return df


def transform(df: pd.DataFrame) -> pd.DataFrame:
    df["text"] = df["text_raw"].astype(str).map(semantic_text)
    df["n_words"] = df["text"].str.split().str.len()
    df["n_chars"] = df["text"].str.len()
    df["exact_hash"] = df["text"].str.lower().map(lambda t: hashlib.sha1(t.encode()).hexdigest()[:16])
    return df


def build_chunks() -> pd.DataFrame:
    rows = []
    for article in load_articles():
        for c in article_chunks(article):
            rows.append(
                {
                    "chunk_id": f"{c.article_id}:v{c.article_version}:{c.chunk_no}",
                    "article_id": c.article_id,
                    "article_version": c.article_version,
                    "chunk_no": c.chunk_no,
                    "text": c.text,
                    "intent": article["intent"],
                    "visibility": article["visibility"],
                    "queue": article["queue"],
                }
            )
    return pd.DataFrame(rows)


def main() -> int:
    if not (RAW / "train.parquet").exists():
        print("data/raw/banking77 missing: run `python scripts/download_data.py` first", file=sys.stderr)
        return 1
    names = label_names()
    raw = extract()
    checks = validate(raw, len(names))
    data = split(transform(raw))
    near = cross_split_near_duplicates(data)
    chunks = build_chunks()
    OUT.mkdir(parents=True, exist_ok=True)
    REPORTS.mkdir(parents=True, exist_ok=True)
    cols = ["id", "split", "official_split", "label", "intent", "text_raw", "text", "group_id", "n_words", "n_chars", "exact_hash"]
    data[cols].to_parquet(OUT / "banking77.parquet", index=False)
    chunks.to_parquet(OUT / "article_chunks.parquet", index=False)
    checksums = json.loads((ROOT / "data" / "checksums.json").read_text())["banking77"]
    manifest = {
        "dataset_version": DATASET_VERSION,
        "source": "https://huggingface.co/datasets/PolyAI/banking77",
        "license": "CC-BY-4.0",
        "raw_sha256": checksums,
        "kb_version": load_intents()["kb_version"],
        "articles_sha256": sha256(ROOT / "data" / "curated" / "articles.jsonl"),
        "seed": SEED,
        "near_duplicate_threshold": NEAR_DUP_THRESHOLD,
        "rows": data["split"].value_counts().to_dict(),
        "paraphrase_groups_in_train_and_validation": int(data.loc[data["official_split"] == "train", "group_id"].nunique()),
        "article_chunks": len(chunks),
        "environment": {"python": platform.python_version(), "pandas": pd.__version__, "numpy": np.__version__},
    }
    manifest["processed_sha256"] = sha256(OUT / "banking77.parquet")
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    quality = {"validation": checks, "leakage": near, "split_rows": manifest["rows"], "groups": manifest["paraphrase_groups_in_train_and_validation"]}
    (REPORTS / "data_quality.json").write_text(json.dumps(quality, indent=2) + "\n")
    print(json.dumps(quality, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
