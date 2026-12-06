"""Build a reproducible Polish corpus without leaking the 10 held-out calls."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "pl_wezwania.jsonl"
RESULTS = ROOT / "eval" / "results" / "local_llm_compression.json"
OUT = ROOT / "data" / "korpus"


def build() -> dict:
    rows = [json.loads(line) for line in DATA.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != 50 or len({row["id"] for row in rows}) != 50:
        raise ValueError("expected 50 unique Polish source calls")
    train_ids = {row["id"] for row in rows[:40]}
    verified = {}
    if RESULTS.exists():
        for result in json.loads(RESULTS.read_text(encoding="utf-8")).get("rows", []):
            if result.get("semantic_verified") and result.get("short_text") and result["id"] in train_ids:
                verified[result["id"]] = result["short_text"]
    train = [row["tekst"] for row in rows[:40]] + list(verified.values())
    held_out = [row["tekst"] for row in rows[40:]]
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "train.txt").write_text("\n".join(train) + "\n", encoding="utf-8")
    (OUT / "held_out.txt").write_text("\n".join(held_out) + "\n", encoding="utf-8")
    manifest = {
        "source": "data/pl_wezwania.jsonl",
        "train_ids": [row["id"] for row in rows[:40]],
        "held_out_ids": [row["id"] for row in rows[40:]],
        "verified_short_ids": list(verified),
        "train_lines": len(train), "held_out_lines": len(held_out),
        "note": "40 Polish translations plus verified LLM abbreviations; no held-out text in training",
    }
    (OUT / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


if __name__ == "__main__":
    print(json.dumps(build(), ensure_ascii=False, indent=2))
