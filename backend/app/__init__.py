"""ResolveAI backend. The repository root is put on sys.path so the shared `machine_learning` package
(text cleaning, chunking, rankers, encoder) is the same code offline and in the API/worker."""

import sys
from pathlib import Path

_ROOT = str(Path(__file__).resolve().parents[2])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
