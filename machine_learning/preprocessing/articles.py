"""Curated knowledge articles: loading, rendering to text and splitting into overlapping chunks."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from machine_learning.preprocessing.text import normalize

ROOT = Path(__file__).resolve().parents[2]
ARTICLES_FILE = ROOT / "data" / "curated" / "articles.jsonl"
INTENTS_FILE = ROOT / "data" / "curated" / "intents.json"

CHUNK_WORDS = 80
CHUNK_OVERLAP = 20


@dataclass(frozen=True)
class Chunk:
    article_id: str
    article_version: int
    chunk_no: int
    text: str


def load_articles(path: Path = ARTICLES_FILE) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def load_intents(path: Path = INTENTS_FILE) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def render_body(article: dict[str, Any]) -> str:
    """Plain-text article body (stored in the database; rendered as text, never as HTML)."""
    lines = [f"Scope: {article['scope']}"]
    if article.get("prerequisites"):
        lines.append("Prerequisites: " + "; ".join(article["prerequisites"]) + ".")
    lines.append("Steps:")
    lines += [f"{i}. {step}" for i, step in enumerate(article["steps"], 1)]
    if article.get("notes"):
        lines.append(f"Note: {article['notes']}")
    return "\n".join(lines)


def chunk_text(title: str, body: str, *, size: int = CHUNK_WORDS, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """Overlapping word-bounded windows; each chunk is prefixed with the title for context.

    80 words + title stays well under the encoder's 256 word-piece limit, so nothing is silently truncated.
    """
    if overlap >= size:
        raise ValueError("overlap must be smaller than chunk size")
    words = normalize(body).split()
    if not words:
        return [normalize(title)]
    chunks, start = [], 0
    while True:
        window = words[start : start + size]
        chunks.append(f"{normalize(title)}. {' '.join(window)}")
        if start + size >= len(words):
            break
        start += size - overlap
    return chunks


def article_chunks(article: dict[str, Any]) -> list[Chunk]:
    body = render_body(article)
    return [
        Chunk(article["article_id"], int(article["version"]), i, text)
        for i, text in enumerate(chunk_text(article["title"], body))
    ]
