"""Run skroc() on a file of calls and save results: python -m sedno.node.batch [file.jsonl] [-n N]

Input: JSONL with {"id", "tekst"} (data/pl_wezwania.jsonl from D, fallback tests/fixtures).
Output: var/node/wyniki.jsonl (one WynikSkrotu + stats per line) and a summary on stderr.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import asdict
from pathlib import Path

from sedno.agents.shrink import skroc, slowa
from sedno.common.llm import ROOT, VAR

DEFAULT_INPUTS = (ROOT / "data" / "pl_wezwania.jsonl", ROOT / "tests" / "fixtures" / "wezwania.jsonl")


def load(path: Path | None) -> list[dict]:
    path = path or next(p for p in DEFAULT_INPUTS if p.exists())
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    for i, r in enumerate(rows):
        r.setdefault("id", f"w{i + 1:02d}")
        r["tekst"] = r.get("tekst") or r.get("wezwanie") or r.get("text") or ""
    return rows


async def main(path: Path | None, n: int | None, out: Path) -> None:
    rows = load(path)[:n]
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "a", encoding="utf-8") as f:
        for r in rows:
            w = await skroc(r["tekst"])
            rec = {"id": r["id"], **asdict(w)}
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            f.flush()
            zach = sum(o["ocena"] == "zachowany" for o in w.oceny.get(
                w.wariant + ("" if w.runda <= 1 else f"_r{w.runda}"), []))
            print(f"{r['id']}: {slowa(w.oryginal)}→{slowa(w.skrot)} słów · {w.wariant} r{w.runda} · "
                  f"{zach}/{len(w.fakty)} faktów · {w.czasy.get('razem', 0):.1f}s\n"
                  f"   {w.skrot}\n   odrzucone: {w.odrzucone}", file=sys.stderr)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("plik", nargs="?", type=Path)
    ap.add_argument("-n", type=int)
    ap.add_argument("-o", type=Path, default=VAR / "node" / "wyniki.jsonl")
    a = ap.parse_args()
    asyncio.run(main(a.plik, a.n, a.o))
