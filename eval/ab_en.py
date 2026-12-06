"""A/B: Polish pipeline vs "translate to English first, then English prompts" on the same messages.

    python -m eval.ab_en [--n 20]
Uses the Polish results already in var/dr/wyniki_pl_czysta.jsonl as the A side.
"""
import argparse
import asyncio
import json
import os
import statistics
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VAR = ROOT / "var" / "dr"
OUT = ROOT / "eval" / "results" / "ab_pl_vs_en.json"
TLUMACZ = ("Translate the emergency message from Polish to English. Translate faithfully: keep every piece of "
           "information, place names and numbers unchanged, keep negations and uncertainty. Add nothing. "
           "Return JSON only.")


async def main(n: int) -> None:
    os.environ["SEDNO_LANG"] = "en"
    from sedno.agents import shrink
    from sedno.common import llm

    a = [json.loads(l) for l in (VAR / "wyniki_pl_czysta.jsonl").read_text(encoding="utf-8").splitlines()][:n]
    rows = []
    for w in a:
        t0 = time.perf_counter()
        data, _ = await llm.ask_json(TLUMACZ, w["wejscie"], {"type": "object", "properties": {"en": {"type": "string"}},
                                                             "required": ["en"]}, name="tlumacz_en")
        en = " ".join(data.get("en", "").split())
        t_tl = time.perf_counter() - t0
        b = await shrink.skroc(en)
        rows.append({"id": w["id"], "pl_wejscie": w["wejscie"], "pl_skrot": w["skrot"], "pl_wariant": w["wariant"],
                     "pl_s": w["czasy"]["razem"], "en_wejscie": en, "en_skrot": b.skrot, "en_wariant": b.wariant,
                     "en_s": t_tl + b.czasy["razem"], "en_s_tlumaczenie": t_tl})
        print(f"{w['id']}: PL {w['wariant']} {len(w['wejscie'].split())}→{len(w['skrot'].split())} | "
              f"EN {b.wariant} {len(en.split())}→{len(b.skrot.split())} | {b.skrot}", flush=True)
    red = lambda i, o: 100 * (1 - len(o.split()) / max(1, len(i.split())))  # noqa: E731
    summ = {
        "n": len(rows),
        "pl_skrocone": sum(r["pl_wariant"] != "oryginal" for r in rows),
        "en_skrocone": sum(r["en_wariant"] != "oryginal" for r in rows),
        "pl_redukcja_slow_pct": round(statistics.mean(red(r["pl_wejscie"], r["pl_skrot"]) for r in rows), 1),
        "en_redukcja_slow_pct": round(statistics.mean(red(r["en_wejscie"], r["en_skrot"]) for r in rows), 1),
        "pl_bajty_skrot_srednio": round(statistics.mean(len(r["pl_skrot"].encode()) for r in rows), 1),
        "en_bajty_skrot_srednio": round(statistics.mean(len(r["en_skrot"].encode()) for r in rows), 1),
        "pl_czas_s_mediana": round(statistics.median(r["pl_s"] for r in rows), 1),
        "en_czas_s_mediana_z_tlumaczeniem": round(statistics.median(r["en_s"] for r in rows), 1),
    }
    (VAR / "ab_pl_vs_en.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    OUT.write_text(json.dumps(summ, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(summ, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=20)
    asyncio.run(main(ap.parse_args().n))
