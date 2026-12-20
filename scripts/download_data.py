"""Download the public inputs at pinned revisions and verify their SHA-256 checksums.

    python scripts/download_data.py            # BANKING77 (needed for ETL, training and evaluation)
    python scripts/download_data.py --model    # also the Sentence-BERT encoder (all-MiniLM-L6-v2)
    python scripts/download_data.py --verify   # only verify files that are already present
    python scripts/download_data.py --ubuntu   # optional Ubuntu Dialogue Corpus (several GB; separate experiment)

Nothing here is committed to Git: data/raw/ and the encoder cache are ignored.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"

BANKING77_REVISION = "1846984189f2bc0ac51c6fc3a600fa9e1714e0c6"
BANKING77 = {
    "train.parquet": f"https://huggingface.co/datasets/PolyAI/banking77/resolve/{BANKING77_REVISION}/data/train-00000-of-00001.parquet",
    "test.parquet": f"https://huggingface.co/datasets/PolyAI/banking77/resolve/{BANKING77_REVISION}/data/test-00000-of-00001.parquet",
    "README.md": f"https://huggingface.co/datasets/PolyAI/banking77/resolve/{BANKING77_REVISION}/README.md",
}
CHECKSUMS_FILE = ROOT / "data" / "checksums.json"

ENCODER_ID = "sentence-transformers/all-MiniLM-L6-v2"
ENCODER_REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"

# Ubuntu Dialogue Corpus v1.0 (Lowe et al., 2015). Large; only for the separate response-selection experiment.
UBUNTU_URL = "https://www.cs.mcgill.ca/~jpineau/datasets/ubuntu-corpus-1.0/ubuntu_dialogs.tgz"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def expected() -> dict[str, str]:
    return json.loads(CHECKSUMS_FILE.read_text())["banking77"] if CHECKSUMS_FILE.exists() else {}


def fetch(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "resolveai-data-downloader"})
    with urllib.request.urlopen(req, timeout=60) as resp, tmp.open("wb") as fh:  # noqa: S310 (fixed https URLs)
        while chunk := resp.read(1 << 20):
            fh.write(chunk)
    tmp.replace(dest)


def banking77(verify_only: bool) -> bool:
    sums = expected()
    ok = True
    for name, url in BANKING77.items():
        dest = RAW / "banking77" / name
        if not dest.exists():
            if verify_only:
                print(f"missing  {dest.relative_to(ROOT)}")
                ok = False
                continue
            print(f"download {url}")
            fetch(url, dest)
        digest = sha256(dest)
        want = sums.get(name)
        if want is None:
            print(f"unpinned {name} sha256={digest}")
        elif digest != want:
            print(f"MISMATCH {name}: expected {want}, got {digest}")
            ok = False
        else:
            print(f"ok       {name}")
    return ok


def encoder() -> None:
    from huggingface_hub import snapshot_download  # noqa: PLC0415 (installed with sentence-transformers)

    path = snapshot_download(ENCODER_ID, revision=ENCODER_REVISION, allow_patterns=["*.json", "*.txt", "*.safetensors", "1_Pooling/*"])
    print(f"encoder  {ENCODER_ID}@{ENCODER_REVISION[:12]} -> {path}")


def ubuntu() -> None:
    dest = RAW / "ubuntu" / "ubuntu_dialogs.tgz"
    print(f"download {UBUNTU_URL} (several GB) -> {dest.relative_to(ROOT)}")
    fetch(UBUNTU_URL, dest)
    print(f"sha256   {sha256(dest)}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--verify", action="store_true", help="verify present files only")
    parser.add_argument("--model", action="store_true", help="also download the pinned Sentence-BERT encoder")
    parser.add_argument("--ubuntu", action="store_true", help="download the optional Ubuntu Dialogue Corpus")
    args = parser.parse_args()
    ok = banking77(args.verify)
    if args.model and not args.verify:
        encoder()
    if args.ubuntu and not args.verify:
        ubuntu()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
