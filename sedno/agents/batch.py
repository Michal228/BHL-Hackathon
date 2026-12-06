"""Run skroc() on many calls and save results - acceptance check for person B (docs §10 "Gotowe").

    python -m sedno.agents.batch data/pl_wezwania.jsonl --limit 15
    python -m sedno.agents.batch tests/fixtures/wezwania_b.jsonl

Input: JSONL with the call text under "tekst" (or "wezwanie"). Output: var/node/wyniki.jsonl + summary.
"""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from sedno.agents.shrink import save_result, skroc, word_count
from sedno.common import llm


def load_calls(path: Path, limit: int | None) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return rows[:limit] if limit else rows


async def run(path: Path, limit: int | None) -> None:
    calls = load_calls(path, limit)
    print(f"model: {llm.SETTINGS['model']} · dostępny: {llm.is_available()} · wezwań: {len(calls)}\n")
    summary = []
    for i, row in enumerate(calls, 1):
        tekst = row.get("tekst") or row.get("wezwanie") or ""
        w = await skroc(tekst)
        save_result(w)
        before, after = word_count(w.oryginal), word_count(w.skrot)
        summary.append((w.wariant, w.runda, before, after, w.czasy.get("razem", 0.0)))
        print(f"[{i}/{len(calls)}] {row.get('id', i)} · {w.wariant} · runda {w.runda} · "
              f"{before}→{after} słów · {w.czasy.get('razem', 0):.1f} s")
        print(f"   ✂️ {w.skrot}")
        for name, problems in w.odrzucone.items():
            print(f"   ❌ {name}: {'; '.join(problems)}")
    n = len(summary)
    if n:
        orig = sum(1 for s in summary if s[0] == "oryginal")
        avg_red = sum(1 - s[3] / s[2] for s in summary if s[2]) / n * 100
        times = sorted(s[4] for s in summary)
        print(f"\nRazem: {n} · wysłano oryginał {orig} · runda 2: {sum(1 for s in summary if s[1] == 2)} · "
              f"średnia redukcja słów {avg_red:.0f}% · czas p50 {times[n // 2]:.1f} s · max {times[-1]:.1f} s")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("plik", type=Path)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    asyncio.run(run(args.plik, args.limit))
