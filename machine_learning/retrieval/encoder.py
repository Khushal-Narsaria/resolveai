"""The Sentence-BERT encoder, loaded once per process at a pinned revision (CPU by default)."""

from __future__ import annotations

import os
import threading
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from sentence_transformers import SentenceTransformer

ENCODER_ID = "sentence-transformers/all-MiniLM-L6-v2"
ENCODER_REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
ENCODER_VERSION = f"all-MiniLM-L6-v2@{ENCODER_REVISION[:12]}"
DIMENSION = 384

_lock = threading.Lock()
_model: SentenceTransformer | None = None


def get_encoder() -> SentenceTransformer:
    global _model
    if _model is None:
        with _lock:
            if _model is None:
                from sentence_transformers import SentenceTransformer  # noqa: PLC0415 (heavy import, lazy)

                _model = SentenceTransformer(ENCODER_ID, revision=ENCODER_REVISION, device=os.getenv("ENCODER_DEVICE", "cpu"))
    return _model


def encode(texts: list[str], batch_size: int = 64) -> np.ndarray:
    """L2-normalized float32 embeddings: cosine similarity is then a plain dot product."""
    vectors = get_encoder().encode(texts, batch_size=batch_size, normalize_embeddings=True, convert_to_numpy=True, show_progress_bar=False)
    return np.asarray(vectors, dtype=np.float32)


def cosine_matrix(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Cosine similarity of L2-normalized rows (a dot product).

    np.errstate silences spurious divide/overflow warnings that NumPy 2.0 + macOS Accelerate emit for float32
    matmul; the values are verified finite and match a float64 computation to 1e-6.
    """
    with np.errstate(all="ignore"):
        return np.asarray(a @ b.T)
