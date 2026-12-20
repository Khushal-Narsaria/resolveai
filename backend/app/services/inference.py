"""Model loading and inference: Sentence-BERT embeddings, the intent classifier and the sentiment heuristic.

* Artifacts are loaded lazily, once per process, and the joblib file is only unpickled after its SHA-256 matches
  the registry entry (joblib/pickle executes code, so only verified, self-produced artifacts are loaded).
* CPU-heavy work runs behind a bounded semaphore so a burst of requests cannot starve the API workers.
* When ML is disabled or an artifact is missing, callers get ServiceUnavailable (prediction endpoints answer 503)
  and ticket analysis falls back to manual triage; ticket handling itself never depends on the models.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core import metrics
from app.core.errors import ServiceUnavailable
from app.models import ModelRegistry

log = logging.getLogger("resolveai.inference")
_lock = threading.Lock()


@lru_cache
def _semaphore() -> threading.BoundedSemaphore:
    return threading.BoundedSemaphore(max(1, get_settings().inference_concurrency))


@dataclass
class Store:
    registry: dict[str, Any] = field(default_factory=dict)
    retrieval: dict[str, Any] = field(default_factory=dict)
    intent: dict[str, Any] | None = None
    loaded: bool = False


STORE = Store()


def _sha256(path: Any) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def ml_enabled() -> bool:
    return get_settings().ml_enabled


def load() -> Store:
    if STORE.loaded:
        return STORE
    with _lock:
        if STORE.loaded:
            return STORE
        if not ml_enabled():
            raise ServiceUnavailable("Machine-learning features are disabled", code="ML_DISABLED")
        model_dir = get_settings().model_dir
        try:
            registry = json.loads((model_dir / "registry.json").read_text())
            retrieval = json.loads((model_dir / "retrieval_config.json").read_text())
            entry = next(m for m in registry["models"] if m["task"] == "intent" and m["is_active"])
            artifact = model_dir / "intent_classifier.joblib"
            if _sha256(artifact) != entry["sha256"]:
                raise ServiceUnavailable("Model artifact checksum mismatch", code="MODEL_INTEGRITY")
            import joblib  # noqa: PLC0415

            bundle = joblib.load(artifact)
        except (FileNotFoundError, StopIteration, KeyError) as exc:
            log.warning("model artifacts unavailable: %s", type(exc).__name__)
            raise ServiceUnavailable("Model artifacts are not available", code="MODEL_UNAVAILABLE") from None
        STORE.registry, STORE.retrieval, STORE.intent = registry, retrieval, {**bundle, "version": entry["version"]}
        STORE.loaded = True
        log.info("models loaded", extra={"intent": entry["version"], "retrieval": retrieval.get("production_ranker")})
    return STORE


def retrieval_config() -> dict[str, Any]:
    return load().retrieval


def encoder_version() -> str:
    from machine_learning.retrieval.encoder import ENCODER_VERSION  # noqa: PLC0415

    return ENCODER_VERSION


def embed(texts: list[str]) -> np.ndarray:
    """Redacted, normalized text -> L2-normalized 384-d vectors."""
    load()
    from machine_learning.preprocessing.text import semantic_text  # noqa: PLC0415
    from machine_learning.retrieval.encoder import encode  # noqa: PLC0415

    started = time.perf_counter()
    with _semaphore():
        vectors = encode([semantic_text(t) for t in texts])
    metrics.observe_inference((time.perf_counter() - started) * 1000)
    return vectors


@dataclass(frozen=True)
class IntentPrediction:
    intent: str
    confidence: float
    top_k: list[dict[str, Any]]
    routed: bool
    threshold: float
    model_version: str


def predict_intent(text: str, vector: np.ndarray | None = None, k: int = 3) -> IntentPrediction:
    store = load()
    bundle = store.intent
    assert bundle is not None
    started = time.perf_counter()
    if bundle["kind"] == "tfidf_logreg":
        with _semaphore():
            probs = bundle["model"].predict_proba([text])[0]
    else:
        vec = vector if vector is not None else embed([text])[0]
        with _semaphore():
            probs = bundle["model"].predict_proba(np.asarray([vec]))[0]
    metrics.observe_inference((time.perf_counter() - started) * 1000)
    order = np.argsort(-probs)[:k]
    labels = bundle["labels"]
    top = [{"intent": labels[i], "probability": round(float(probs[i]), 4)} for i in order]
    threshold = float(bundle["triage_threshold"])
    confidence = float(probs[order[0]])
    return IntentPrediction(top[0]["intent"], round(confidence, 4), top, confidence >= threshold, threshold, bundle["version"])


@dataclass(frozen=True)
class SentimentResult:
    label: str
    score: float
    cues: list[str]
    version: str


def sentiment(text: str) -> SentimentResult:
    """Lexicon heuristic (documented as a demo heuristic, not a trained model). It only flags messages for an agent's
    attention; it never sets priority."""
    from machine_learning.preprocessing.sentiment import HEURISTIC_VERSION, negative_sentiment  # noqa: PLC0415

    label, score, cues = negative_sentiment(text)
    return SentimentResult(label, round(float(score), 4), cues, HEURISTIC_VERSION)


def model_id(db: Session, version: str) -> int:
    """Database id of a registry entry (written by scripts/seed_demo.py from machine_learning/artifacts/registry.json)."""
    mid = db.scalar(select(ModelRegistry.id).where(ModelRegistry.version == version))
    if mid is None:
        raise ServiceUnavailable(f"Model {version} is not registered; run scripts/seed_demo.py", code="MODEL_UNREGISTERED")
    return mid


def loaded_versions() -> list[str]:
    if not STORE.loaded:
        return []
    return [m["version"] for m in STORE.registry.get("models", []) if m.get("is_active")]
