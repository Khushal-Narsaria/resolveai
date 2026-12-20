# 0004 · Sentence-BERT as the default ranker, thresholds chosen on validation, abstain when unsure

**Status:** accepted

## Context
The blueprint's central claim is that semantic matching beats a keyword baseline. A recommendation shown with low confidence costs agent time and trust.

## Decision
* Default ranker: Sentence-BERT (`all-MiniLM-L6-v2`, pinned revision) over article chunks. BM25 + Sentence-BERT reciprocal rank fusion is available with `RETRIEVAL_MODE=hybrid`.
* Every threshold (semantic, BM25, hybrid, duplicate) is selected on the validation split only (`machine_learning/artifacts/retrieval_config.json`); the test split is used once, for reporting.
* Below the threshold the API abstains (`abstained: true`) instead of showing a weak match.

## Consequences
* On the frozen test set Sentence-BERT beats TF-IDF by +0.0708 NDCG@5 (95% CI 0.0546 to 0.0879) and cuts false-positive pairs by 28.5% (CI 24.9% to 32.0%) at a validation-matched recall.
* Hybrid scored higher than Sentence-BERT alone on test (+0.0215 NDCG@5, CI 0.0142 to 0.0288). The default was not switched on that basis, to avoid choosing a model on the test set; it should be revisited with a fresh evaluation set.
* Abstention lowers coverage (96.7% of in-scope test queries receive a recommendation with Sentence-BERT), which the analytics page reports.
