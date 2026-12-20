"""Heuristic negative-sentiment flag (demo, lexicon based).

This is NOT a trained sentiment model. It flags messages for human review only; it never sets priority or
urgency. Its accuracy on a small handwritten set is reported in reports/evaluation/classifiers.json.
"""

from __future__ import annotations

import re

from machine_learning.preprocessing.text import normalize

HEURISTIC_VERSION = "lexicon-v1"

NEGATIVE_TERMS = {
    "angry", "annoyed", "annoying", "appalling", "awful", "disgusted", "disgusting", "disappointed", "disappointing",
    "frustrated", "frustrating", "furious", "fed up", "hate", "horrible", "ridiculous", "rubbish", "scam", "shocking",
    "terrible", "unacceptable", "unhappy", "upset", "useless", "worst", "pathetic", "outraged", "fuming", "sick of",
    "tired of", "joke", "nightmare", "incompetent", "complaint", "complain", "stressed", "worried", "panicking",
}
INTENSIFIERS = {"still", "again", "yet again", "third time", "nobody", "no one", "never", "asap", "urgent", "!!"}
_word = re.compile(r"[a-z']+|!!+")


def negative_sentiment(text: str) -> tuple[str, float, list[str]]:
    """Returns (label, score in [0, 1], matched cues). label is 'negative' or 'neutral'."""
    clean = normalize(text).lower()
    tokens = _word.findall(clean)
    joined = " ".join(tokens)
    cues = sorted({t for t in NEGATIVE_TERMS if (f" {t} " in f" {joined} ")})
    boost = sorted({t for t in INTENSIFIERS if (f" {t} " in f" {joined} ") or (t == "!!" and "!!" in clean)})
    score = min(1.0, 0.45 * len(cues) + 0.15 * len(boost) + (0.1 if clean.isupper() and len(clean) > 10 else 0.0))
    label = "negative" if cues and score >= 0.45 else "neutral"
    return label, round(score, 2), cues + boost
