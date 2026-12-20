"""ML regression checks on the committed artifacts and reports: thresholds come from validation, quality stays
above recorded floors, and the frozen evaluation set has not changed."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
ART = ROOT / "machine_learning" / "artifacts"
REP = ROOT / "reports" / "evaluation"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_frozen_eval_set_matches_manifest() -> None:
    manifest = json.loads((ROOT / "data/curated/eval/MANIFEST.json").read_text())
    for name, digest in manifest["sha256"].items():
        assert _sha(ROOT / "data/curated/eval" / name) == digest, name


def test_registry_checksums_match_artifacts() -> None:
    reg = json.loads((ART / "registry.json").read_text())
    for m in reg["models"]:
        uri = m["artifact_uri"]
        if uri.startswith("machine_learning/") and m.get("sha256"):
            assert _sha(ROOT / uri) == m["sha256"], uri


def test_retrieval_config_selected_on_validation() -> None:
    cfg = json.loads((ART / "retrieval_config.json").read_text())
    assert cfg["selected_on"] == "validation split only"
    assert 0 < cfg["semantic_threshold"] < 1 and 0 < cfg["duplicate_threshold"] < 1 and cfg["top_k"] == 5


def test_ranking_quality_floors_and_ordering() -> None:
    r = json.loads((REP / "ranking_report.json").read_text())["rankers"]
    ndcg = {k: v["in_scope"]["ndcg@5"]["mean"] for k, v in r.items()}
    assert ndcg["sbert"] > ndcg["bm25"] and ndcg["sbert"] > ndcg["tfidf"]
    assert ndcg["sbert"] >= 0.74 and r["sbert"]["in_scope"]["mrr@10"]["mean"] >= 0.90


def test_classifier_floors() -> None:
    c = json.loads((REP / "classifiers.json").read_text())
    fam = c["intent_classification"]["families"]
    sel = c["intent_classification"]["selected"]["kind"]
    assert fam[sel]["test_macro_f1"] >= 0.90 and fam[sel]["test_ece"] <= 0.05
    gate = c["intent_classification"]["routing_gate"]
    assert gate["test_accuracy_when_routed"] >= 0.94


@pytest.mark.ml
def test_live_classifier_reproduces_known_examples() -> None:
    import os  # noqa: PLC0415

    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    from app.services import inference  # noqa: PLC0415

    assert inference.predict_intent("I want to change my PIN").intent == "change_pin"
    assert inference.predict_intent("my card still hasn't arrived").intent in ("card_arrival", "card_delivery_estimate")
    v = inference.embed(["a", "b"])
    assert v.shape == (2, 384)
