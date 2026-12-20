"""Intent classification, duplicate detection and the sentiment heuristic: train, select on validation,
test once, explain, and register versioned artifacts.

    python scripts/train_classifiers.py
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
import torch  # noqa: F401  (load PyTorch's OpenMP runtime before XGBoost's; the reverse order segfaults on macOS)
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, confusion_matrix, f1_score, precision_recall_fscore_support
from xgboost import XGBClassifier

from machine_learning.evaluation.metrics import expected_calibration_error, relative_reduction
from machine_learning.evaluation.stats import bootstrap_ratio
from machine_learning.preprocessing.articles import load_intents
from machine_learning.preprocessing.sentiment import HEURISTIC_VERSION, negative_sentiment
from machine_learning.preprocessing.text import lexical_tokens
from machine_learning.retrieval.encoder import ENCODER_VERSION, encode

ROOT = Path(__file__).resolve().parents[2]
ART = ROOT / "machine_learning" / "artifacts"
REPORT = ROOT / "reports" / "evaluation"
SEED = 42
TRIAGE_TARGET_ACCURACY = 0.95  # routing is automatic only above the confidence that reaches this on validation
DUPLICATE_TARGET_PRECISION = 0.90  # a duplicate suggestion costs reviewer time, so the threshold favours precision


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _identity(tokens: list[str]) -> list[str]:
    return tokens


def lexical_bigrams(text: str) -> list[str]:
    toks = lexical_tokens(text)
    return toks + [f"{a}_{b}" for a, b in zip(toks, toks[1:], strict=False)]


class TfidfLogReg:
    """TF-IDF (unigrams + bigrams of the lexical tokens) + multinomial logistic regression."""

    kind = "tfidf_logreg"

    def __init__(self, c: float):
        self.c = c
        self.vectorizer = TfidfVectorizer(analyzer=_identity, sublinear_tf=True, min_df=2)
        self.model = LogisticRegression(C=c, max_iter=3000, random_state=SEED)

    def fit(self, texts: list[str], y: np.ndarray) -> TfidfLogReg:
        self.model.fit(self.vectorizer.fit_transform([lexical_bigrams(t) for t in texts]), y)
        return self

    def predict_proba(self, texts: list[str]) -> np.ndarray:
        return self.model.predict_proba(self.vectorizer.transform([lexical_bigrams(t) for t in texts]))


class EmbeddingClassifier:
    """Sentence-BERT embedding features + logistic regression or XGBoost."""

    def __init__(self, kind: str, params: dict[str, Any]):
        self.kind, self.params = kind, params
        if kind == "sbert_logreg":
            self.model: Any = LogisticRegression(C=params["C"], max_iter=3000, random_state=SEED)
        else:
            self.model = XGBClassifier(objective="multi:softprob", tree_method="hist", random_state=SEED, n_jobs=4, **params)

    def fit(self, x: np.ndarray, y: np.ndarray) -> EmbeddingClassifier:
        self.model.fit(x, y)
        return self

    def predict_proba(self, x: np.ndarray) -> np.ndarray:
        return np.asarray(self.model.predict_proba(x))


def macro_f1(y: np.ndarray, proba: np.ndarray) -> float:
    return float(f1_score(y, proba.argmax(axis=1), average="macro"))


def triage_threshold(y: np.ndarray, proba: np.ndarray) -> tuple[float, float]:
    """Smallest confidence threshold whose accepted predictions reach the target accuracy on validation."""
    conf, correct = proba.max(axis=1), proba.argmax(axis=1) == y
    for t in np.round(np.arange(0.05, 1.0, 0.01), 2):
        mask = conf >= t
        if mask.any() and correct[mask].mean() >= TRIAGE_TARGET_ACCURACY:
            return float(t), float(mask.mean())
    return 0.99, float((conf >= 0.99).mean())


def train_intent(data: pd.DataFrame, names: list[str]) -> dict[str, Any]:
    tr, va, te = (data[data["split"] == s] for s in ("train", "validation", "test"))
    ytr, yva, yte = (d["label"].to_numpy() for d in (tr, va, te))
    t0 = time.time()
    emb = {s: encode(d["text"].tolist()) for s, d in (("train", tr), ("validation", va), ("test", te))}
    embed_seconds = time.time() - t0

    candidates: list[dict[str, Any]] = []
    for c in (2.0, 5.0, 10.0, 20.0):
        m = TfidfLogReg(c).fit(tr["text"].tolist(), ytr)
        candidates.append({"kind": "tfidf_logreg", "params": {"C": c}, "model": m, "val": m.predict_proba(va["text"].tolist())})
    for c in (1.0, 5.0, 20.0, 50.0):
        m2 = EmbeddingClassifier("sbert_logreg", {"C": c}).fit(emb["train"], ytr)
        candidates.append({"kind": "sbert_logreg", "params": {"C": c}, "model": m2, "val": m2.predict_proba(emb["validation"])})
    for params in ({"n_estimators": 300, "max_depth": 4, "learning_rate": 0.1}, {"n_estimators": 300, "max_depth": 6, "learning_rate": 0.1}):
        m3 = EmbeddingClassifier("sbert_xgboost", params).fit(emb["train"], ytr)
        candidates.append({"kind": "sbert_xgboost", "params": params, "model": m3, "val": m3.predict_proba(emb["validation"])})

    for cand in candidates:
        cand["val_macro_f1"] = macro_f1(yva, cand["val"])
    per_family: dict[str, dict[str, Any]] = {}
    for cand in candidates:
        best = per_family.get(cand["kind"])
        if best is None or cand["val_macro_f1"] > best["val_macro_f1"]:
            per_family[cand["kind"]] = cand

    results: dict[str, Any] = {}
    for kind, cand in per_family.items():
        x_test = te["text"].tolist() if kind == "tfidf_logreg" else emb["test"]
        proba = cand["model"].predict_proba(x_test)
        results[kind] = {
            "params": cand["params"], "validation_macro_f1": round(cand["val_macro_f1"], 4),
            "test_macro_f1": round(macro_f1(yte, proba), 4), "test_accuracy": round(float(accuracy_score(yte, proba.argmax(1))), 4),
            "test_ece": round(expected_calibration_error(proba, yte), 4),
        }
        cand["test"] = proba
    selected_kind = max(per_family, key=lambda k: per_family[k]["val_macro_f1"])
    selected = per_family[selected_kind]
    threshold, val_coverage = triage_threshold(yva, selected["val"])
    proba = selected["test"]
    conf = proba.max(axis=1)
    mask = conf >= threshold
    p, r, f, s = precision_recall_fscore_support(yte, proba.argmax(1), labels=range(len(names)), zero_division=0)
    per_class = pd.DataFrame({"intent": names, "precision": p.round(4), "recall": r.round(4), "f1": f.round(4), "support": s})
    REPORT.mkdir(parents=True, exist_ok=True)
    per_class.to_csv(REPORT / "intent_per_class.csv", index=False)
    pd.DataFrame(confusion_matrix(yte, proba.argmax(1), labels=range(len(names))), index=names, columns=names).to_csv(REPORT / "intent_confusion_matrix.csv")

    bundle = {
        "kind": selected_kind, "model": selected["model"].model if selected_kind != "tfidf_logreg" else selected["model"],
        "labels": names, "encoder": ENCODER_VERSION, "triage_threshold": threshold, "trained_at": datetime.now(UTC).isoformat(),
    }
    ART.mkdir(parents=True, exist_ok=True)
    joblib.dump(bundle, ART / "intent_classifier.joblib", compress=3)
    tfidf = per_family["tfidf_logreg"]["model"]
    joblib.dump({"kind": "tfidf_logreg", "model": tfidf, "labels": names}, ART / "intent_tfidf_logreg.joblib", compress=3)

    worst = per_class.sort_values("f1").head(5)[["intent", "f1", "support"]].to_dict("records")
    return {
        "dataset": "BANKING77 (77 intents); train/validation from the official train split, official test untouched",
        "sizes": {"train": len(tr), "validation": len(va), "test": len(te)},
        "families": results,
        "selected": {"kind": selected_kind, "params": selected["params"], "selected_by": "validation macro F1"},
        "routing_gate": {"confidence_threshold": threshold, "validation_coverage": round(val_coverage, 4),
                         "test_coverage": round(float(mask.mean()), 4),
                         "test_accuracy_when_routed": round(float((proba.argmax(1) == yte)[mask].mean()), 4),
                         "rule": f"automatic routing only when confidence >= threshold (validation accuracy >= {TRIAGE_TARGET_ACCURACY}); otherwise manual triage"},
        "lowest_f1_intents": worst,
        "embedding_seconds_cpu": round(embed_seconds, 1),
        "_tfidf_model": tfidf, "_test_frame": te, "_val_frame": va, "_emb": emb,
    }


def explain_tfidf(model: TfidfLogReg, data: pd.DataFrame, names: list[str]) -> dict[str, Any]:
    """SHAP for the (separate, interpretable) TF-IDF + LR classifier, plus a stability check across retrains.

    SHAP here explains this classifier's token features only. It does not explain embedding cosine similarity.
    """
    import shap  # noqa: PLC0415

    tr = data[data["split"] == "train"]
    te = data[data["split"] == "test"]
    vocab = model.vectorizer.get_feature_names_out()
    x_bg = model.vectorizer.transform([lexical_bigrams(t) for t in tr["text"].sample(300, random_state=SEED)])
    x_te = model.vectorizer.transform([lexical_bigrams(t) for t in te["text"].sample(400, random_state=SEED)])
    explainer = shap.LinearExplainer(model.model, x_bg)
    values = explainer.shap_values(x_te)
    arr = np.asarray(values)  # (samples, features, classes) or list per class
    if arr.ndim == 3 and arr.shape[0] == x_te.shape[0]:
        arr = np.transpose(arr, (2, 0, 1))
    covered = load_intents()["covered"]
    top: dict[str, list[dict[str, Any]]] = {}
    for intent in covered:
        k = names.index(intent)
        imp = np.abs(arr[k]).mean(axis=0)
        idx = np.argsort(-imp)[:8]
        top[intent] = [{"token": str(vocab[i]), "mean_abs_shap": round(float(imp[i]), 5)} for i in idx if imp[i] > 0]

    # Stability: retrain on bootstrap samples, compare top-10 coefficients per covered intent (Jaccard).
    rng = np.random.default_rng(SEED)
    tops: list[dict[str, set[str]]] = []
    for _ in range(5):
        sample = tr.iloc[rng.integers(0, len(tr), len(tr))]
        m = TfidfLogReg(model.c).fit(sample["text"].tolist(), sample["label"].to_numpy())
        voc = m.vectorizer.get_feature_names_out()
        classes = list(m.model.classes_)
        tops.append({i: {str(voc[j]) for j in np.argsort(-m.model.coef_[classes.index(names.index(i))])[:10]} for i in covered})
    jac = []
    for i in covered:
        for a in range(len(tops)):
            for b in range(a + 1, len(tops)):
                sa, sb = tops[a][i], tops[b][i]
                jac.append(len(sa & sb) / len(sa | sb))
    return {
        "model": "tfidf_logreg (interpretable comparison model)",
        "method": "shap.LinearExplainer, 300 training rows as background, 400 test rows explained",
        "top_tokens_by_intent": top,
        "stability_top10_jaccard_across_5_bootstrap_retrains": {"mean": round(float(np.mean(jac)), 3), "min": round(float(np.min(jac)), 3)},
        "caveat": "Token attributions explain the TF-IDF classifier only; they are not an explanation of Sentence-BERT similarity scores.",
    }


def duplicates(intent: dict[str, Any], data: pd.DataFrame) -> dict[str, Any]:
    """Labeled pairs: same intent = duplicate issue (positive). Pairs never cross splits; paraphrase groups stay in one split."""
    queues = load_intents()["queue_by_intent"]
    tfidf_vec = TfidfVectorizer(analyzer=_identity, sublinear_tf=True).fit([lexical_tokens(t) for t in data[data["split"] == "train"]["text"]])

    def pairs(frame: pd.DataFrame, n: int, seed: int) -> pd.DataFrame:
        rng = np.random.default_rng(seed)
        frame = frame.reset_index(drop=True)
        by_intent = {k: v.index.to_numpy() for k, v in frame.groupby("intent")}
        intents = list(by_intent)
        rows = []
        for _ in range(n):  # positives
            it = intents[rng.integers(len(intents))]
            a, b = rng.choice(by_intent[it], 2, replace=False)
            rows.append((a, b, 1, "same_intent"))
        for i in range(n):  # negatives: half from the same routing queue (hard), half random
            a = int(rng.integers(len(frame)))
            ia = frame.at[a, "intent"]
            if i % 2 == 0:
                same_q = [k for k in intents if k != ia and queues.get(k) == queues.get(ia)]
                ib = same_q[rng.integers(len(same_q))] if same_q else intents[rng.integers(len(intents))]
                kind = "hard_negative"
            else:
                ib = ia
                while ib == ia:
                    ib = intents[rng.integers(len(intents))]
                kind = "random_negative"
            b = int(rng.choice(by_intent[ib]))
            rows.append((a, b, 0, kind))
        p = pd.DataFrame(rows, columns=["a", "b", "label", "kind"])
        p["a_id"], p["b_id"] = frame.loc[p["a"], "id"].to_numpy(), frame.loc[p["b"], "id"].to_numpy()
        return p

    out: dict[str, Any] = {"definition": "positive pair = two queries with the same BANKING77 intent (same issue); a stand-in for duplicate tickets"}
    scores: dict[str, dict[str, np.ndarray]] = {}
    labeled: dict[str, pd.DataFrame] = {}
    for split, seed in (("validation", 1), ("test", 2)):
        frame = data[data["split"] == split].reset_index(drop=True)
        p = pairs(frame, 1500, seed)
        labeled[split] = p
        vec = intent["_emb"][split]
        sb = np.einsum("ij,ij->i", vec[p["a"]], vec[p["b"]])
        tf = tfidf_vec.transform([lexical_tokens(t) for t in frame["text"]])
        tfs = np.asarray(tf[p["a"].to_numpy()].multiply(tf[p["b"].to_numpy()]).sum(axis=1)).ravel()
        scores[split] = {"sbert": sb, "tfidf": tfs}
    for name in ("sbert", "tfidf"):
        yv = labeled["validation"]["label"].to_numpy()
        chosen, val_stats = None, {}
        for t in np.round(np.arange(0.10, 0.99, 0.01), 2):
            pred = scores["validation"][name] >= t
            if pred.sum() == 0:
                break
            prec = float((pred & (yv == 1)).sum() / pred.sum())
            if prec >= DUPLICATE_TARGET_PRECISION:
                chosen = float(t)
                val_stats = {"validation_precision": round(prec, 4), "validation_recall": round(float((pred & (yv == 1)).sum() / (yv == 1).sum()), 4)}
                break
        best_t = chosen if chosen is not None else 0.99
        yt = labeled["test"]["label"].to_numpy()
        pred = scores["test"][name] >= best_t
        tp, fp = int((pred & (yt == 1)).sum()), int((pred & (yt == 0)).sum())
        fn, tn = int((~pred & (yt == 1)).sum()), int((~pred & (yt == 0)).sum())
        out[name] = {"threshold": best_t, "rule": f"lowest threshold with validation precision >= {DUPLICATE_TARGET_PRECISION}", **val_stats,
                     "test_precision": round(tp / max(tp + fp, 1), 4), "test_recall": round(tp / max(tp + fn, 1), 4),
                     "test_f1": round(2 * tp / max(2 * tp + fp + fn, 1), 4), "test_fp": fp,
                     "test_false_positive_rate": round(fp / max(fp + tn, 1), 4), "test_pairs": len(yt)}
    # Matched recall: hold SBERT to the recall TF-IDF reached on test and count false positives (analysis only).
    t = labeled["test"]
    yt = t["label"].to_numpy()
    target = out["tfidf"]["test_recall"]
    sb_scores = scores["test"]["sbert"]
    order = np.sort(np.unique(sb_scores))[::-1]
    matched_t = float(order[-1])
    for thr in order:
        if ((sb_scores >= thr) & (yt == 1)).sum() / (yt == 1).sum() >= target:
            matched_t = float(thr)
            break
    neg = yt == 0
    fp_s = (sb_scores >= matched_t) & neg
    fp_t = (scores["test"]["tfidf"] >= out["tfidf"]["threshold"]) & neg
    grouped = pd.DataFrame({"anchor": t["a_id"], "s": fp_s, "t": fp_t}).groupby("anchor").sum()
    point, lo, hi = bootstrap_ratio(grouped["t"].tolist(), grouped["s"].tolist(), relative_reduction)
    out["sbert_vs_tfidf_at_matched_recall"] = {
        "recall": round(target, 4), "tfidf_fp": int(fp_t.sum()), "sbert_fp": int(fp_s.sum()),
        "relative_fp_reduction": round(point, 4), "ci95": [round(lo, 4), round(hi, 4)],
        "note": "SBERT threshold swept on test to match TF-IDF test recall (analysis only); CI resamples anchor queries",
    }
    return out


def sentiment_eval() -> dict[str, Any]:
    rows = [json.loads(line) for line in (ROOT / "data" / "curated" / "sentiment_eval.jsonl").read_text().splitlines() if line.strip()]
    y = np.array([r["label"] == "negative" for r in rows])
    pred = np.array([negative_sentiment(r["text"])[0] == "negative" for r in rows])
    tp, fp, fn = int((pred & y).sum()), int((pred & ~y).sum()), int((~pred & y).sum())
    return {"version": HEURISTIC_VERSION, "type": "lexicon heuristic (demo), not a trained model",
            "eval_set": f"{len(rows)} handwritten fictional messages (data/curated/sentiment_eval.jsonl)",
            "accuracy": round(float((pred == y).mean()), 4), "precision_negative": round(tp / max(tp + fp, 1), 4),
            "recall_negative": round(tp / max(tp + fn, 1), 4),
            "use": "flags messages for review only; never sets urgency or priority"}


def main() -> int:
    import warnings  # noqa: PLC0415

    # NumPy 2.0 + macOS Accelerate emit spurious matmul warnings; results are finite and verified.
    warnings.filterwarnings("ignore", message=".*encountered in matmul", category=RuntimeWarning)
    data = pd.read_parquet(ROOT / "data" / "processed" / "banking77.parquet")
    names = [n for _, n in sorted(set(zip(data["label"], data["intent"], strict=True)))]
    intent = train_intent(data, names)
    explain = explain_tfidf(intent["_tfidf_model"], data, names)
    dup = duplicates(intent, data)
    senti = sentiment_eval()
    manifest = json.loads((ROOT / "data" / "processed" / "manifest.json").read_text())
    report = {k: v for k, v in intent.items() if not k.startswith("_")}
    full = {"intent_classification": report, "explainability": explain, "duplicate_detection": dup, "sentiment": senti,
            "data_hash": manifest["processed_sha256"], "encoder": ENCODER_VERSION}
    REPORT.mkdir(parents=True, exist_ok=True)
    (REPORT / "classifiers.json").write_text(json.dumps(full, indent=2) + "\n")

    retrieval = json.loads((ART / "retrieval_config.json").read_text())
    retrieval["duplicate_threshold"] = dup["sbert"]["threshold"]
    (ART / "retrieval_config.json").write_text(json.dumps(retrieval, indent=2) + "\n")
    ranking = json.loads((REPORT / "ranking_report.json").read_text())
    write_registry(report, dup, senti, ranking, manifest["processed_sha256"])
    print(json.dumps({"intent": report["families"], "selected": report["selected"], "gate": report["routing_gate"],
                      "duplicates": {k: dup[k] for k in ("sbert", "tfidf", "sbert_vs_tfidf_at_matched_recall")}, "sentiment": senti,
                      "shap_stability": explain["stability_top10_jaccard_across_5_bootstrap_retrains"]}, indent=2))
    return 0


def write_registry(intent: dict[str, Any], dup: dict[str, Any], senti: dict[str, Any], ranking: dict[str, Any], data_hash: str) -> None:
    sel = intent["selected"]["kind"]
    sb = ranking["rankers"]["sbert"]
    models = [
        {"task": "embedding", "name": "sentence-bert", "version": ENCODER_VERSION, "artifact_uri": "hf://sentence-transformers/all-MiniLM-L6-v2@1110a243fdf4706b3f48f1d95db1a4f5529b4d41",
         "sha256": json.loads((ROOT / "data" / "checksums.json").read_text())["encoder"]["model.safetensors"], "data_hash": None, "is_active": True,
         "metrics": [{"metric": m, "value": sb["in_scope"][m]["mean"], "split": "test", "sample_count": sb["in_scope"]["n_queries"]} for m in ("precision@5", "recall@5", "mrr@10", "ndcg@5")]
         + [{"metric": "false_positive_rate", "value": sb["operating_point"]["false_positive_rate"], "split": "test", "sample_count": ranking["test_sizes"]["pairs"]}]},
        {"task": "intent", "name": sel, "version": f"intent-{sel}-v1", "artifact_uri": "machine_learning/artifacts/intent_classifier.joblib",
         "sha256": sha256_file(ART / "intent_classifier.joblib"), "data_hash": data_hash, "is_active": True,
         "metrics": [{"metric": "macro_f1", "value": intent["families"][sel]["test_macro_f1"], "split": "test", "sample_count": intent["sizes"]["test"]},
                     {"metric": "accuracy", "value": intent["families"][sel]["test_accuracy"], "split": "test", "sample_count": intent["sizes"]["test"]},
                     {"metric": "ece", "value": intent["families"][sel]["test_ece"], "split": "test", "sample_count": intent["sizes"]["test"]},
                     {"metric": "macro_f1", "value": intent["families"][sel]["validation_macro_f1"], "split": "validation", "sample_count": intent["sizes"]["validation"]}]},
        {"task": "retrieval_config", "name": "thresholds", "version": "retrieval-v1", "artifact_uri": "machine_learning/artifacts/retrieval_config.json",
         "sha256": sha256_file(ART / "retrieval_config.json"), "data_hash": data_hash, "is_active": True,
         "metrics": [{"metric": "duplicate_f1", "value": dup["sbert"]["test_f1"], "split": "test", "sample_count": dup["sbert"]["test_pairs"]},
                     {"metric": "duplicate_false_positive_rate", "value": dup["sbert"]["test_false_positive_rate"], "split": "test", "sample_count": dup["sbert"]["test_pairs"]}]},
        {"task": "sentiment", "name": "lexicon-heuristic", "version": HEURISTIC_VERSION, "artifact_uri": "machine_learning/preprocessing/sentiment.py",
         "sha256": sha256_file(ROOT / "machine_learning" / "preprocessing" / "sentiment.py"), "data_hash": None, "is_active": True,
         "metrics": [{"metric": "accuracy", "value": senti["accuracy"], "split": "handwritten", "sample_count": 60}]},
    ]
    (ART / "registry.json").write_text(json.dumps({"generated_at": datetime.now(UTC).isoformat(), "models": models}, indent=2) + "\n")


if __name__ == "__main__":
    sys.exit(main())
