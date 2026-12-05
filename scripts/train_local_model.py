"""Build the static byte model for the localhost arithmetic-coding demo.

The first 40 phone messages are training data; the last 10 stay held out for
the compression benchmark. No LLM or network access is needed.
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "data" / "pl_wezwania_telefon.jsonl"
OUTPUT = ROOT / "resources" / "local_ac_model.json"


def main() -> None:
    rows = [json.loads(line) for line in SOURCE.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != 50:
        raise ValueError(f"expected 50 messages, got {len(rows)}")
    counts = [1] * 256  # Every possible UTF-8 byte remains decodable.
    for row in rows[:40]:
        for byte in row["tekst"].encode("utf-8"):
            counts[byte] += 1
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps({"kind": "static-byte-v1", "training_ids": [r["id"] for r in rows[:40]], "counts": counts},
                   ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {OUTPUT} from 40 training messages; 10 remain held out")


if __name__ == "__main__":
    main()
