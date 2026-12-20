"""Text cleaning shared by the ETL, the offline experiments and the API/worker.

Two preprocessing paths, as the blueprint requires:
* semantic_text(): light cleaning for Sentence-BERT (keeps word order, negation, numbers and casing context).
* lexical_tokens(): aggressive normalization for TF-IDF / BM25 (lowercase, stop words removed, Porter stems).
Both run redact_pii() first, so personal identifiers never reach embeddings, logs or exports.
"""

from __future__ import annotations

import html
import re
import unicodedata

from nltk.stem import PorterStemmer

# Order matters: the most specific patterns run first.
_PII_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("[EMAIL]", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")),
    ("[IBAN]", re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}(?:[ ]?[A-Z0-9]{1,4})?\b")),
    ("[CARD_NUMBER]", re.compile(r"\b(?:\d[ -]?){13,19}\b")),
    ("[CREDENTIAL]", re.compile(r"(?i)\b(password|passcode|pin|cvv|cvc|otp)\s*(?:is|was|=|:)\s*\S+")),
    ("[PHONE]", re.compile(r"(?<!\w)\+?\d[\d ()-]{7,}\d\b")),
    ("[ACCOUNT_NUMBER]", re.compile(r"(?i)\b(?:account|acct|a/c)(?:\s*(?:no\.?|number|#))?\s*[:#]?\s*\d{6,12}\b")),
    ("[SORT_CODE]", re.compile(r"\b\d{2}-\d{2}-\d{2}\b")),
]
_TAG = re.compile(r"<[^>]{1,200}>")
_WS = re.compile(r"\s+")
_TOKEN = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")

# Small, explicit stop list. Negations ("not", "no", "never", "didn't") are deliberately kept.
STOP_WORDS = frozenset(
    """a an the and or but if then so of to in on at by for with from as is are was were be been being am
    i me my mine we our you your he she it its they them their this that these those there here
    do does did doing have has had having can could would should will shall may might must
    what which who whom when where why how please hi hello thanks thank just also very really
    get got about into over again some any all""".split()
)
_stemmer = PorterStemmer()


def normalize(text: str) -> str:
    """Unicode NFKC, HTML entities decoded, markup stripped, whitespace collapsed."""
    text = unicodedata.normalize("NFKC", text)
    text = html.unescape(text)
    text = _TAG.sub(" ", text)
    text = text.replace("\u200b", "")
    return _WS.sub(" ", text).strip()


def redact_pii(text: str) -> str:
    """Replace e-mails, card/account numbers, IBANs, phone numbers and credentials with placeholders."""
    for placeholder, pattern in _PII_PATTERNS:
        if placeholder == "[CREDENTIAL]":
            text = pattern.sub(lambda m: f"{m.group(1)} [CREDENTIAL]", text)
        else:
            text = pattern.sub(placeholder, text)
    return text


def semantic_text(text: str) -> str:
    """Input for the Sentence-BERT encoder: normalized and redacted, otherwise unchanged."""
    return redact_pii(normalize(text))


def lexical_tokens(text: str) -> list[str]:
    """Input for TF-IDF and BM25: lowercase word tokens, stop words removed, Porter-stemmed."""
    clean = semantic_text(text).lower().replace("\u2019", "'")
    out = []
    for raw in _TOKEN.findall(clean):
        if raw.endswith("n't"):  # "didn't" -> "did", "not": the negation survives
            parts = [raw[:-3], "not"]
        else:
            parts = [raw.split("'")[0]]
        for tok in parts:
            if tok and tok not in STOP_WORDS:
                out.append(_stemmer.stem(tok))
    return out


def concept_terms(text: str) -> set[str]:
    """Stemmed content terms used to show 'shared issue concepts' in match explanations."""
    return {t for t in lexical_tokens(text) if len(t) > 2 and not t.isdigit()}


def word_count(text: str) -> int:
    return len(normalize(text).split())
