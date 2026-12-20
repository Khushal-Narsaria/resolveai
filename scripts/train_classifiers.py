"""Train and evaluate the intent classifiers, duplicate detection thresholds and the sentiment heuristic.

    python scripts/train_classifiers.py   # writes machine_learning/artifacts/* and reports/evaluation/classifiers.json
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from machine_learning.training.classifiers import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
