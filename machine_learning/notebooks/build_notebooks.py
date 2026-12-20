"""Write notebooks 01-05 from the cells below, then execute them in place so the committed copies carry real output.

    python machine_learning/notebooks/build_notebooks.py          # needs data/processed (ETL) and the cached encoder

The notebooks only read the processed data and the reports written by scripts/train_classifiers.py and
scripts/evaluate_rankers.py; nothing here changes a model or a reported number.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import nbformat
from nbconvert.preprocessors import ExecutePreprocessor

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]

SETUP = """import json, sys
from pathlib import Path
import numpy as np, pandas as pd
import matplotlib.pyplot as plt
ROOT = Path.cwd().resolve().parents[1]
sys.path.insert(0, str(ROOT))
plt.rcParams.update({"figure.dpi": 110, "axes.spines.top": False, "axes.spines.right": False})
pd.set_option("display.width", 140)"""

NOTEBOOKS: dict[str, list[tuple[str, str]]] = {
    "01_eda.ipynb": [
        ("md", "# 01 · Exploratory data analysis: BANKING77 and the knowledge base\n\nBANKING77 (PolyAI, CC BY 4.0) supplies the customer queries; the knowledge base is 81 chunks of handwritten, fictional articles in `data/curated/articles.jsonl`. Inputs come from the checksum-verified ETL (`python -m machine_learning.preprocessing.etl`)."),
        ("code", SETUP),
        ("code", 'df = pd.read_parquet(ROOT / "data/processed/banking77.parquet")\nchunks = pd.read_parquet(ROOT / "data/processed/article_chunks.parquet")\nquality = json.loads((ROOT / "reports/data_quality.json").read_text())\nprint(df.shape, chunks.shape)\ndf.split.value_counts()'),
        ("md", "## Split and leakage checks\nThe validation split is carved from the official train split by paraphrase group (`group_id`), so near-duplicate wordings never sit on both sides. The official test split is untouched."),
        ("code", 'pd.Series({k: v for k, v in quality.items() if not isinstance(v, (dict, list))})'),
        ("code", 'groups = df.groupby("group_id").split.nunique()\nprint("paraphrase groups spanning more than one split:", int((groups > 1).sum()))\nprint("exact text duplicates across official train/test (present in the source; official test kept untouched):", len(set(df[df.split=="train"].exact_hash) & set(df[df.split=="test"].exact_hash)))'),
        ("md", "## Class balance"),
        ("code", 'counts = df[df.split == "train"].intent.value_counts()\nfig, ax = plt.subplots(figsize=(10, 3))\nax.bar(range(len(counts)), counts.values, color="#3b7d6e")\nax.set_xticks([]); ax.set_xlabel("77 intents, sorted"); ax.set_ylabel("training queries")\nax.set_title(f"Training queries per intent (min {counts.min()}, max {counts.max()})")\nplt.show()'),
        ("md", "## Query length"),
        ("code", 'fig, ax = plt.subplots(figsize=(7, 3))\nax.hist(df.n_words, bins=40, color="#64748b")\nax.set_xlabel("words per query"); ax.set_ylabel("queries")\nplt.show()\ndf.n_words.describe().round(1)'),
        ("md", "## Knowledge base coverage\nWhich intents each article chunk is written for, and how chunks split between public and internal visibility."),
        ("code", 'print(chunks.groupby("visibility").size())\nprint("intents covered by at least one chunk:", chunks.intent.nunique())\nchunks.groupby("queue").article_id.nunique().rename("articles")'),
    ],
    "02_baselines.ipynb": [
        ("md", "# 02 · Baselines\n\nThe comparison every claim in this project is measured against: TF-IDF and BM25 for ranking, TF-IDF + logistic regression for intent classification. This notebook refits the classification baseline from scratch on the training split and checks it against the stored report."),
        ("code", SETUP),
        ("code", 'from sklearn.metrics import f1_score\nfrom machine_learning.training.classifiers import TfidfLogReg\n\n# the exact baseline class the training script uses (unigrams + bigrams of the lexical tokens, C=10)\ndf = pd.read_parquet(ROOT / "data/processed/banking77.parquet")\ntrain, val = df[df.split == "train"], df[df.split == "validation"]\nmodel = TfidfLogReg(10.0).fit(train.text.tolist(), train.label.to_numpy())\nval_f1 = f1_score(val.label, model.predict_proba(val.text.tolist()).argmax(1), average="macro")\nstored = json.loads((ROOT / "reports/evaluation/classifiers.json").read_text())["intent_classification"]["families"]["tfidf_logreg"]\nprint(f"refit validation macro-F1 {val_f1:.4f}  |  stored {stored[\'validation_macro_f1\']:.4f}")'),
        ("md", "## Lexical ranking baselines on the frozen evaluation set\nFrom `reports/evaluation/ranking_report.json` (720 in-scope test queries, 95% bootstrap CIs)."),
        ("code", 'report = json.loads((ROOT / "reports/evaluation/ranking_report.json").read_text())\nrows = []\nfor name in ["tfidf", "bm25"]:\n    m = report["rankers"][name]["in_scope"]\n    rows.append({"ranker": name, **{k: f"{m[k][\'mean\']:.3f} [{m[k][\'ci95\'][0]:.3f}, {m[k][\'ci95\'][1]:.3f}]" for k in ["precision@5", "recall@5", "mrr@10", "ndcg@5"]}})\npd.DataFrame(rows).set_index("ranker")'),
        ("md", "Both lexical rankers fail on paraphrases that share few words with the article (for example *\"my card never showed up\"* against *\"Where is my new card? Delivery times\"*). That gap is what notebook 03 tests."),
    ],
    "03_semantic_search.ipynb": [
        ("md", "# 03 · Semantic search with Sentence-BERT\n\n`all-MiniLM-L6-v2` at a pinned revision, CPU, 384-dimensional L2-normalised vectors. The app stores the same vectors in pgvector with an HNSW cosine index; here the search runs in memory over the 81 chunks."),
        ("code", SETUP),
        ("code", 'from machine_learning.retrieval.encoder import ENCODER_VERSION, cosine_matrix, encode\nchunks = pd.read_parquet(ROOT / "data/processed/article_chunks.parquet")\nvectors = encode(chunks.text.tolist())\nprint(ENCODER_VERSION, vectors.shape, "norms:", np.round(np.linalg.norm(vectors, axis=1)[:3], 4))'),
        ("code", 'def search(query, k=3):\n    scores = cosine_matrix(encode([query]), vectors)[0]\n    top = np.argsort(-scores)[:k]\n    return pd.DataFrame({"article": chunks.article_id.iloc[top].values, "score": scores[top].round(3), "chunk": chunks.text.iloc[top].str.slice(0, 70).values})\n\nfor q in ["my card never showed up", "I was charged twice for one purchase", "why is the exchange rate so bad"]:\n    print(q); display(search(q))'),
        ("md", "## Threshold\nThe production threshold was selected on the validation split (lowest threshold with precision at or above the target), never on test."),
        ("code", 'cfg = json.loads((ROOT / "machine_learning/artifacts/retrieval_config.json").read_text())\ncfg'),
        ("code", 'df = pd.read_parquet(ROOT / "data/processed/banking77.parquet")\nsample = df[df.split == "validation"].sample(300, random_state=20261221)\nbest = cosine_matrix(encode(sample.text.tolist()), vectors).max(axis=1)\nfig, ax = plt.subplots(figsize=(7, 3))\nax.hist(best, bins=30, color="#3b7d6e")\nthr = cfg["semantic_threshold"]\nif thr: ax.axvline(thr, color="#b45309", ls="--", label=f"threshold {thr}"); ax.legend()\nax.set_xlabel("best cosine similarity per validation query"); plt.show()'),
    ],
    "04_evaluation.ipynb": [
        ("md", "# 04 · Evaluation: semantic vs lexical\n\nPaired comparison on the same 720 frozen test queries: bootstrap 95% CIs and a permutation test on per-query differences. These are offline benchmark results, not live business impact."),
        ("code", SETUP),
        ("code", 'report = json.loads((ROOT / "reports/evaluation/ranking_report.json").read_text())\nrows = []\nfor name, r in report["rankers"].items():\n    m = r["in_scope"]\n    rows.append({"ranker": name, **{k: m[k]["mean"] for k in ["precision@5", "recall@5", "mrr@10", "ndcg@5"]}})\ntable = pd.DataFrame(rows).set_index("ranker")\ntable'),
        ("code", 'ax = table.plot.bar(figsize=(8, 3.2), rot=0, color=["#94a3b8", "#64748b", "#3b7d6e", "#7c3aed"])\nax.set_ylim(0, 1); ax.legend(ncol=4, fontsize=8); ax.set_title("In-scope test queries (n=720)"); plt.show()'),
        ("md", "## Paired differences"),
        ("code", 'pd.DataFrame(report["paired_comparisons"]["sbert_vs_tfidf"]).T'),
        ("code", 'per_query = pd.read_csv(ROOT / "reports/evaluation/per_query_metrics.csv")\nwide = per_query.pivot(index="query_id", columns="ranker", values="ndcg@5")\ndiff = wide["sbert"] - wide["tfidf"]\nfig, ax = plt.subplots(figsize=(7, 3))\nax.hist(diff, bins=41, color="#3b7d6e"); ax.axvline(0, color="k", lw=0.8)\nax.set_xlabel("per-query NDCG@5: Sentence-BERT minus TF-IDF"); plt.show()\nprint(f"better {int((diff > 0).sum())}, same {int((diff == 0).sum())}, worse {int((diff < 0).sum())}")'),
        ("md", "## False positives at matched operating points"),
        ("code", 'pd.DataFrame(report["false_positive_reduction"]).T'),
        ("code", 'cls = json.loads((ROOT / "reports/evaluation/classifiers.json").read_text())\nfam = cls["intent_classification"]["families"]\npd.DataFrame({k: {m: v.get(m) for m in ["validation_macro_f1", "test_macro_f1", "test_accuracy"]} for k, v in fam.items()}).T'),
    ],
    "05_bias_analysis.ipynb": [
        ("md", "# 05 · Bias and robustness analysis\n\nThe platform stores no protected attributes, so fairness is tested offline with controlled counterfactuals: the same query with an inserted name or demographic phrase. Group labels are synthetic; nothing is inferred about real people. Slices cover intent, length, spelling noise and language."),
        ("code", SETUP),
        ("code", 'report = json.loads((ROOT / "reports/evaluation/ranking_report.json").read_text())\nsl = report["slices"]["sbert"]\nrows = []\nfor slice_name in ["length", "spelling", "language"]:\n    for group, m in sl[slice_name].items():\n        rows.append({"slice": slice_name, "group": group, "n": m["n_queries"], "recall@5": m["recall@5"]["mean"], "ci_low": m["recall@5"]["ci95"][0], "ci_high": m["recall@5"]["ci95"][1], "abstention": m.get("abstention")})\nslices = pd.DataFrame(rows)\nslices'),
        ("code", 'fig, ax = plt.subplots(figsize=(8, 3.2))\nlabels = slices.slice + ": " + slices.group\nax.errorbar(slices["recall@5"], range(len(slices)), xerr=[slices["recall@5"] - slices.ci_low, slices.ci_high - slices["recall@5"]], fmt="o", color="#3b7d6e")\nax.set_yticks(range(len(slices)), labels, fontsize=8); ax.set_xlabel("Sentence-BERT recall@5 (95% CI)"); plt.show()'),
        ("md", "## Worst intents\nIntent slices with the lowest recall: where the knowledge base or the encoder needs work."),
        ("code", 'intent = pd.DataFrame({k: {"n": v["n_queries"], "recall@5": v["recall@5"]["mean"], "fp_rate": v["false_positive_rate"]} for k, v in sl["intent"].items()}).T\nintent.sort_values("recall@5").head(8)'),
        ("md", "## Counterfactual perturbations"),
        ("code", 'cf = report["counterfactual"]\nprint(cf["note"], "| sample queries:", cf["sample_queries"])\npd.DataFrame(cf["sbert"]).T'),
        ("md", "Read the table as: how often the top article changes, how much of the top 5 stays the same, and the NDCG@5 change with its CI. A CI that crosses zero means no measurable effect at this sample size, not proof of no effect."),
    ],
}


def build() -> list[Path]:
    paths = []
    for name, cells in NOTEBOOKS.items():
        nb = nbformat.v4.new_notebook()
        nb.metadata["kernelspec"] = {"name": "python3", "display_name": "Python 3", "language": "python"}
        nb.cells = [nbformat.v4.new_markdown_cell(src) if kind == "md" else nbformat.v4.new_code_cell(src) for kind, src in cells]
        path = HERE / name
        nbformat.write(nb, path)
        paths.append(path)
    return paths


def execute(paths: list[Path]) -> None:
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    for path in paths:
        nb = nbformat.read(path, as_version=4)
        ExecutePreprocessor(timeout=600, kernel_name="python3").preprocess(nb, {"metadata": {"path": str(HERE)}})
        nbformat.write(nb, path)
        print(f"executed {path.relative_to(ROOT)}")


if __name__ == "__main__":
    execute(build())
    sys.exit(0)
