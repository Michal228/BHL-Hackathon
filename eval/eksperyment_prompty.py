"""Which prompt language works best? Same 20 manual messages (with gold facts), three variants:

  pl      Polish prompts, Polish in/out (current system)
  en_pl   English instructions, Polish examples, Polish in/out (no translation)
  tlum    translate to English first, English prompts, English out (from eval/ab_en.py)

Quality is measured by an independent judge on Roman's gold facts (not by the Weryfikator).
    python -m eval.eksperyment_prompty [--n 20]
"""
import argparse
import asyncio
import json
import os
import statistics
from pathlib import Path

from eval.dr_eval import _sedzia

ROOT = Path(__file__).resolve().parents[1]
VAR = ROOT / "var" / "dr"
OUT = ROOT / "eval" / "results" / "eksperyment_prompty.json"


def _jsonl(p):
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()] if p.exists() else []


async def run_variant(name: str, rows: list[dict]) -> list[dict]:
    from sedno.agents import shrink

    path = VAR / f"eksp_{name}.jsonl"
    done = {r["id"]: r for r in _jsonl(path)}
    for r in rows:
        if r["id"] in done:
            continue
        w = await shrink.skroc(r["pl"])
        rec = {"id": r["id"], "wejscie": r["pl"], "skrot": w.skrot, "wariant": w.wariant, "s": w.czasy["razem"]}
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        done[r["id"]] = rec
        print(f"[{name}] {r['id']}: {len(r['pl'].split())}→{len(w.skrot.split())} {w.wariant} | {w.skrot}", flush=True)
    return [done[r["id"]] for r in rows]


async def main(n: int) -> None:
    zestaw = [r for r in _jsonl(VAR / "zestaw.jsonl") if r.get("fakty_wzorcowe")][:n]
    wyniki = {}
    os.environ["SEDNO_PROMPTY"] = "pl_domyslne_nie_istnieje"  # force default Polish prompts
    wyniki["pl"] = await run_variant("pl", zestaw)
    os.environ["SEDNO_PROMPTY"] = "en_pl"
    wyniki["en_pl"] = await run_variant("en_pl", zestaw)
    ab = {r["id"]: r for r in _jsonl(VAR / "ab_pl_vs_en.jsonl")}
    if all(r["id"] in ab for r in zestaw):
        wyniki["tlum"] = [{"id": r["id"], "wejscie": ab[r["id"]]["pl_wejscie"], "skrot": ab[r["id"]]["en_skrot"],
                           "wariant": ab[r["id"]]["en_wariant"], "s": ab[r["id"]]["en_s"]} for r in zestaw]
    summary = {"n": len(zestaw), "warianty": {}}
    for name, res in wyniki.items():
        kept = tot = clean = 0
        for r, w in zip(zestaw, res):
            ok = await _sedzia("pl", w["skrot"], r["fakty_wzorcowe"])
            kept += sum(ok)
            tot += len(ok)
            clean += all(ok)
        red = [100 * (1 - len(w["skrot"].split()) / len(w["wejscie"].split())) for w in res]
        summary["warianty"][name] = {
            "skrocone": sum(w["wariant"] != "oryginal" for w in res),
            "redukcja_slow_pct": round(statistics.mean(red), 1),
            "bajty_utf8_skrot": round(statistics.mean(len(w["skrot"].encode()) for w in res), 1),
            "fakty_wzorcowe_zachowane_pct": round(100 * kept / tot, 1),
            "wiadomosci_bez_utraty": f"{clean}/{len(res)}",
            "czas_s_mediana": round(statistics.median(w["s"] for w in res), 1),
        }
        print(name, summary["warianty"][name], flush=True)
    OUT.write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=20)
    asyncio.run(main(ap.parse_args().n))
