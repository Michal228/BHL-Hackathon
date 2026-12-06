"""Train the existing static byte arithmetic model from corpus/train.txt.

This is the currently implemented codec format. Word-bigram model integration
requires the separate codec owner's model format, which is not yet in repo.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "data" / "korpus" / "train.txt"
MODEL = ROOT / "resources" / "ac_model.json"


def train() -> dict:
    if not CORPUS.exists():
        raise FileNotFoundError("run python3 scripts/build_corpus.py first")
    data = CORPUS.read_bytes()
    counts = [1] * 256
    for byte in data:
        counts[byte] += 1
    payload = {"kind": "static-byte-v1", "counts": counts, "training_bytes": len(data)}
    MODEL.parent.mkdir(parents=True, exist_ok=True)
    MODEL.write_text(json.dumps(payload, separators=(",", ":")) + "\n", encoding="utf-8")
    return {"path": str(MODEL), "sha256": hashlib.sha256(MODEL.read_bytes()).hexdigest(),
            "training_bytes": len(data)}


if __name__ == "__main__":
    print(json.dumps(train(), indent=2))
