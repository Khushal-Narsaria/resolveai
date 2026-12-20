"""Evaluate TF-IDF, BM25, Sentence-BERT and hybrid ranking on the frozen evaluation set.

    python scripts/evaluate_rankers.py           # writes reports/evaluation/ and machine_learning/artifacts/retrieval_config.json
    python scripts/evaluate_rankers.py --smoke   # quick CI smoke test on a small subset
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from machine_learning.evaluation.ranking import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
