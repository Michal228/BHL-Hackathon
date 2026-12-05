"""Prepare blind receiver questions and score externally reviewed answer pairs.

No semantic score is inferred from string equality. Two receivers answer from
original and abbreviated texts without knowing which is which; a reviewer then
marks six answer pairs as equivalent or different in verdicts.jsonl.
"""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUMMARY = ROOT / "eval" / "results" / "summary.json"
OUT = ROOT / "eval" / "results"
QUESTIONS = [
    "Gdzie doszło do zdarzenia?",
    "Co się stało?",
    "Ile osób dotyczy zgłoszenie?",
    "Kto jest ranny i jakie są obrażenia?",
    "Kto jest szczególnie zagrożony?",
    "Czego brakuje lub czego nie wiadomo?",
]


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")


def prepare() -> None:
    rows = json.loads(SUMMARY.read_text(encoding="utf-8")).get("rows", [])
    cases, key = [], {}
    for index, row in enumerate(rows, start=1):
        for variant, text in (("original", row["original"]), ("short", row["short"])):
            case_id = f"B{index:03d}{'A' if variant == 'original' else 'B'}"
            cases.append({"case_id": case_id, "text": text, "questions": QUESTIONS})
            key[case_id] = {"id": row["id"], "variant": variant}
    random.Random(2026).shuffle(cases)
    OUT.mkdir(parents=True, exist_ok=True)
    write_jsonl(OUT / "blind_cases.jsonl", cases)
    (OUT / "blind_key.json").write_text(json.dumps(key, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Prepared {len(cases)} blinded cases from {len(rows)} measured calls.")
    print("Receivers answer the six questions in each case without seeing blind_key.json.")


def score(verdicts_path: Path) -> None:
    key = json.loads((OUT / "blind_key.json").read_text(encoding="utf-8"))
    verdicts = [json.loads(line) for line in verdicts_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    expected_ids = {entry["id"] for entry in key.values()}
    if {row.get("id") for row in verdicts} != expected_ids or len(verdicts) != len(expected_ids):
        raise ValueError("verdicts must cover each measured message exactly once")
    for row in verdicts:
        if not isinstance(row.get("equivalent"), list) or len(row["equivalent"]) != 6 or any(type(x) is not bool for x in row["equivalent"]):
            raise ValueError(f"six boolean verdicts required for {row.get('id')}")
    total = sum(len(row["equivalent"]) for row in verdicts)
    matches = sum(sum(row["equivalent"]) for row in verdicts)
    result = {"messages": len(verdicts), "questions": total, "equivalent": matches,
              "agreement_pct": round(100 * matches / total, 2)}
    (OUT / "blind_score.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["prepare", "score"])
    parser.add_argument("--verdicts", type=Path, default=OUT / "blind_verdicts.jsonl")
    args = parser.parse_args()
    if args.mode == "prepare":
        prepare()
    else:
        score(args.verdicts)


if __name__ == "__main__":
    main()
