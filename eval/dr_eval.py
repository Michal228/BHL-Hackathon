"""Evaluation of Skracacz + Weryfikator on Disaster Response Messages (Appen, via Hugging Face).

    python -m eval.dr_eval build                 # 50 manual PL (Roman) + 150 sampled test messages
    python -m eval.dr_eval translate             # EN -> PL for the sampled ones (machine, marked)
    python -m eval.dr_eval run --lang pl --wersja czysta [--n 200]
    python -m eval.dr_eval run --lang pl --wersja telefon          # 50 phone-style monologues
    python -m eval.dr_eval run --lang pl --wersja szum --n 100     # typos, no diacritics
    python -m eval.dr_eval run --lang en --wersja czysta --n 100   # English pipeline (no translation)
    python -m eval.dr_eval judge --lang pl --wersja czysta
    python -m eval.dr_eval report

Licence of the source data is "unknown" on the dataset card (DATA.md): raw messages and per-message
results stay in var/dr/ (not committed); only aggregated numbers go to eval/results/dr_summary.json.
Every stage is resumable: messages already processed are skipped.

Two measures that do not reuse the Weryfikator (it would grade its own work):
- gold facts (the 50 manual lists by Roman): an independent judge prompt answers, per fact, whether
  it follows from the text; asked for the original (baseline) and for the short text;
- categories: a blind classifier labels the original and the short text with the dataset's own
  categories; we compare the two with each other and with the human labels.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import statistics
import time
import zlib
from dataclasses import asdict
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
VAR = ROOT / "var" / "dr"
SUMMARY = ROOT / "eval" / "results" / "dr_summary.json"

KATEGORIE = {  # dataset label -> (Polish description, English description)
    "medical_help": ("potrzebna pomoc medyczna, ranni lub chorzy", "medical help needed, injured or sick people"),
    "search_and_rescue": ("poszukiwanie lub ratowanie ludzi, uwięzieni", "search and rescue, trapped people"),
    "water": ("brak wody pitnej", "drinking water needed"),
    "food": ("brak jedzenia, głód", "food needed, hunger"),
    "shelter": ("brak schronienia, namioty, bezdomni", "shelter or tents needed"),
    "death": ("ofiary śmiertelne, zmarli", "people dead or killed"),
    "security": ("zagrożenie bezpieczeństwa, przemoc, grabieże", "security threat, violence, looting"),
    "missing_people": ("zaginieni ludzie", "missing people"),
    "fire": ("pożar", "fire"),
    "buildings": ("zniszczone lub zawalone budynki", "damaged or collapsed buildings"),
}


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()] if path.exists() else []


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")


def _append(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


# --- build -----------------------------------------------------------------------------------

def build(n_extra: int = 150, seed: int = 0) -> None:
    train = pd.read_parquet(VAR / "train.parquet")
    test = pd.read_parquet(VAR / "test.parquet")
    labels = lambda row: {k: int(row[k]) for k in KATEGORIE}  # noqa: E731
    out = []
    manual = {r["id"]: r for r in _jsonl(ROOT / "data" / "pl_wezwania.jsonl")}
    phone = {r["id"]: r["tekst"] for r in _jsonl(ROOT / "data" / "pl_wezwania_telefon.jsonl")}
    for i, (rid, r) in enumerate(manual.items()):
        row = train.iloc[int(rid.split("-")[-1])]
        out.append({"id": rid, "zrodlo": "reczne", "en": row.message, "pl": r["tekst"], "pl_telefon": phone.get(rid),
                    "fakty_wzorcowe": r["fakty"], "etykiety": labels(row), "odlozone": i >= 40})
    cand = test[(test.genre == "direct") & (test.request == 1) & (test.related == 1) & (test.PII == 0)
                & test.message.str.len().between(40, 320)]
    idx = sorted(random.Random(seed).sample(list(cand.index), n_extra))
    for i in idx:
        row = test.loc[i]
        out.append({"id": f"DRM-TEST-{i}", "zrodlo": "maszynowe", "en": row.message, "pl": None,
                    "etykiety": labels(row), "odlozone": True})
    _write_jsonl(VAR / "zestaw.jsonl", out)
    print(f"zestaw: {len(out)} wiadomości ({len(manual)} ręcznych, {n_extra} z części test)")


# --- translate -------------------------------------------------------------------------------

TLUMACZ = (
    "Przetłumacz wiadomość z angielskiego na polski. Tłumacz wiernie: zachowaj wszystkie informacje, "
    "nazwy miejsc i liczby bez zmian, niepewność i przeczenia. Nie dodawaj niczego i nie poprawiaj sensu. "
    "Pisz jak zgłaszający, w pierwszej osobie, jeśli tak jest w oryginale. Zwróć tylko JSON."
)


async def translate() -> None:
    from sedno.common import llm

    rows = _jsonl(VAR / "zestaw.jsonl")
    todo = [r for r in rows if not r["pl"]]
    schema = {"type": "object", "properties": {"pl": {"type": "string"}}, "required": ["pl"]}
    sem = asyncio.Semaphore(2)

    async def one(r):
        async with sem:
            data, _ = await llm.ask_json(TLUMACZ, r["en"], schema, name="tlumacz")
            r["pl"] = " ".join(data.get("pl", "").split()) or None

    for i in range(0, len(todo), 10):
        await asyncio.gather(*(one(r) for r in todo[i:i + 10]))
        _write_jsonl(VAR / "zestaw.jsonl", rows)
        print(f"przetłumaczono {min(i + 10, len(todo))}/{len(todo)}", flush=True)


# --- noise -----------------------------------------------------------------------------------

_FOLD = str.maketrans("ąćęłńóśźżĄĆĘŁŃÓŚŹŻ", "acelnoszzACELNOSZZ")


def zaszum(tekst: str, seed: int) -> str:
    """Realistic typing noise: no diacritics in ~60% of words, a swapped letter pair in ~10%,
    no punctuation, lowercase. Deterministic per message."""
    rnd = random.Random(seed)
    out = []
    for w in tekst.lower().split():
        w = "".join(c for c in w if c.isalnum())
        if not w:
            continue
        if rnd.random() < 0.6:
            w = w.translate(_FOLD)
        if len(w) > 3 and rnd.random() < 0.1:
            i = rnd.randrange(len(w) - 1)
            w = w[:i] + w[i + 1] + w[i] + w[i + 2:]
        out.append(w)
    return " ".join(out)


def tekst_wejsciowy(r: dict, lang: str, wersja: str) -> str | None:
    if lang == "en":
        base = r["en"]
    else:
        base = r["pl_telefon"] if wersja == "telefon" else r["pl"]
    if base and wersja == "szum":
        return zaszum(base, zlib.crc32(r["id"].encode()))
    return base


# --- run -------------------------------------------------------------------------------------

def _plik(lang: str, wersja: str, rodzaj: str = "wyniki") -> Path:
    return VAR / f"{rodzaj}_{lang}_{wersja}.jsonl"


async def run(lang: str, wersja: str, n: int | None) -> None:
    os.environ["SEDNO_LANG"] = lang
    from sedno.agents import shrink
    from sedno.node.acp_server import encode_packet
    from sedno.common.models import Typ, Wiadomosc

    rows = [r for r in _jsonl(VAR / "zestaw.jsonl") if tekst_wejsciowy(r, lang, wersja)]
    if wersja == "szum":  # same subset every time: manual ones first, then sampled
        rows = rows[:n or len(rows)]
    rows = rows[:n] if n else rows
    out = _plik(lang, wersja)
    done = {r["id"] for r in _jsonl(out)}
    for k, r in enumerate(rows, 1):
        if r["id"] in done:
            continue
        tekst = tekst_wejsciowy(r, lang, wersja)
        ev: dict = {}

        def on_event(e):
            if e["krok"] == "fakty" and e.get("faza") == "koniec":
                ev.update(prywatne=e.get("prywatne"), dopytaj=e.get("dopytaj"))

        w = await shrink.skroc(tekst, on_event=on_event)
        pakiet, kodek = encode_packet(Wiadomosc(typ=Typ.ZGL, wezel=1, nr=0, tekst=w.skrot,
                                                oryginal=w.wariant == "oryginal"))
        _append(out, {"id": r["id"], "lang": lang, "wersja": wersja, "wejscie": tekst, **asdict(w), **ev,
                      "bajty_pakiet": len(pakiet), "kodek": kodek,
                      "bajty_utf8_wejscie": len(tekst.encode("utf-8")),
                      "liczby_zmyslone": shrink.dodane_liczby(tekst, w.skrot)})
        print(f"[{lang}/{wersja}] {k}/{len(rows)} {r['id']}: {len(tekst.split())}→{len(w.skrot.split())} "
              f"{w.wariant} r{w.runda} {w.czasy.get('razem', 0):.0f}s", flush=True)


# --- judge -----------------------------------------------------------------------------------

SEDZIA_FAKTY = {
    "pl": ("Jesteś niezależnym sędzią. Dla każdego stwierdzenia odpowiedz, czy WYNIKA ono z TEKSTU "
           "(także wyrażone innymi słowami lub skrótem). Liczby, przeczenia i niepewność muszą się zgadzać. "
           "Zwróć tylko JSON."),
    "en": ("You are an independent judge. For each statement answer whether it FOLLOWS from the TEXT "
           "(also when phrased differently or abbreviated). Numbers, negations and uncertainty must match. "
           "Return JSON only."),
}
KLASYFIKATOR = {
    "pl": "Zaznacz, których kategorii dotyczy zgłoszenie. Oceniaj tylko to, co jest w tekście. Zwróć tylko JSON.",
    "en": "Mark which categories the message is about. Judge only what is in the text. Return JSON only.",
}


async def _sedzia(lang: str, tekst: str, fakty: list[str]) -> list[bool]:
    from sedno.common import llm

    schema = {"type": "object", "properties": {"odpowiedzi": {"type": "array", "items": {
        "type": "object", "properties": {"nr": {"type": "integer"}, "wynika": {"type": "boolean"}},
        "required": ["nr", "wynika"]}}}, "required": ["odpowiedzi"]}
    user = f'TEKST: "{tekst}"\n\n' + "\n".join(f"{i}. {f}" for i, f in enumerate(fakty, 1))
    data, _ = await llm.ask_json(SEDZIA_FAKTY[lang], user, schema, name="sedzia")
    by = {o.get("nr"): bool(o.get("wynika")) for o in data.get("odpowiedzi", []) if isinstance(o, dict)}
    return [by.get(i, False) for i in range(1, len(fakty) + 1)]


async def _klasyfikuj(lang: str, tekst: str) -> dict[str, int]:
    from sedno.common import llm

    j = 0 if lang == "pl" else 1
    schema = {"type": "object", "properties": {k: {"type": "boolean", "description": v[j]} for k, v in KATEGORIE.items()},
              "required": list(KATEGORIE)}
    user = "Kategorie:\n" + "\n".join(f"- {k}: {v[j]}" for k, v in KATEGORIE.items()) + f'\n\nTekst: "{tekst}"'
    data, _ = await llm.ask_json(KLASYFIKATOR[lang], user, schema, name="klasyfikator")
    return {k: int(bool(data.get(k))) for k in KATEGORIE}


async def judge(lang: str, wersja: str) -> None:
    zestaw = {r["id"]: r for r in _jsonl(VAR / "zestaw.jsonl")}
    out = _plik(lang, wersja, "ocena")
    done = {r["id"] for r in _jsonl(out)}
    wyniki = _jsonl(_plik(lang, wersja))
    for k, w in enumerate(wyniki, 1):
        if w["id"] in done:
            continue
        r = zestaw[w["id"]]
        row = {"id": w["id"]}
        row["kat_oryginal"], row["kat_skrot"] = await asyncio.gather(
            _klasyfikuj(lang, w["wejscie"]), _klasyfikuj(lang, w["skrot"]))
        if r.get("fakty_wzorcowe") and lang == "pl":
            row["fakty_oryginal"], row["fakty_skrot"] = await asyncio.gather(
                _sedzia(lang, w["wejscie"], r["fakty_wzorcowe"]), _sedzia(lang, w["skrot"], r["fakty_wzorcowe"]))
        _append(out, row)
        print(f"[ocena {lang}/{wersja}] {k}/{len(wyniki)}", flush=True)


# --- report ----------------------------------------------------------------------------------

def _p(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(q * len(xs)))], 1) if xs else 0.0


def _f1(pred: list[dict], gold: list[dict]) -> float:
    tp = sum(p[k] and g[k] for p, g in zip(pred, gold) for k in KATEGORIE)
    fp = sum(p[k] and not g[k] for p, g in zip(pred, gold) for k in KATEGORIE)
    fn = sum(g[k] and not p[k] for p, g in zip(pred, gold) for k in KATEGORIE)
    return round(2 * tp / (2 * tp + fp + fn), 3) if tp else 0.0


def raport_jednego(lang: str, wersja: str, zestaw: dict) -> dict | None:
    wyniki = _jsonl(_plik(lang, wersja))
    if not wyniki:
        return None
    oceny = {r["id"]: r for r in _jsonl(_plik(lang, wersja, "ocena"))}
    n = len(wyniki)
    skrocone = [w for w in wyniki if w["wariant"] != "oryginal"]
    red = lambda ws: [100 * (1 - len(w["skrot"].split()) / len(w["wejscie"].split())) for w in ws]  # noqa: E731
    red_b = [100 * (1 - w["bajty_pakiet"] / w["bajty_utf8_wejscie"]) for w in wyniki]
    out = {
        "n": n,
        "runda_1": sum(w["wariant"] != "oryginal" and w["runda"] == 1 for w in wyniki),
        "runda_2": sum(w["wariant"] != "oryginal" and w["runda"] == 2 for w in wyniki),
        "oryginal": n - len(skrocone),
        "bledy_llm": sum("_blad" in w["odrzucone"] for w in wyniki),
        "redukcja_slow_pct_srednia": round(statistics.mean(red(wyniki)), 1),
        "redukcja_slow_pct_srednia_skroconych": round(statistics.mean(red(skrocone)), 1) if skrocone else 0,
        "redukcja_bajtow_pct_srednia": round(statistics.mean(red_b), 1),
        "slowa_wejscie_srednio": round(statistics.mean(len(w["wejscie"].split()) for w in wyniki), 1),
        "slowa_skrot_srednio": round(statistics.mean(len(w["skrot"].split()) for w in wyniki), 1),
        "czas_s_p50": _p([w["czasy"].get("razem", 0) for w in wyniki], 0.5),
        "czas_s_p95": _p([w["czasy"].get("razem", 0) for w in wyniki], 0.95),
        "zmyslone_liczby": sum(bool(w.get("liczby_zmyslone")) for w in wyniki),
        "z_pytaniami_dopytaj": sum(bool(w.get("dopytaj")) for w in wyniki),
        "z_usunietym_szumem": sum(bool(w.get("prywatne")) for w in wyniki),
        "kodek": wyniki[-1].get("kodek", ""),
    }
    oc = [(w, oceny[w["id"]]) for w in wyniki if w["id"] in oceny]
    if oc:
        gold = [zestaw[w["id"]]["etykiety"] for w, _ in oc]
        ko = [o["kat_oryginal"] for _, o in oc]
        ks = [o["kat_skrot"] for _, o in oc]
        agree = sum(a[k] == b[k] for a, b in zip(ko, ks) for k in KATEGORIE) / (len(oc) * len(KATEGORIE))
        out["kategorie"] = {
            "n": len(oc),
            "zgodnosc_oryginal_vs_skrot_pct": round(100 * agree, 1),
            "identyczny_zestaw_kategorii_pct": round(100 * sum(a == b for a, b in zip(ko, ks)) / len(oc), 1),
            "f1_vs_etykiety_oryginal": _f1(ko, gold),
            "f1_vs_etykiety_skrot": _f1(ks, gold),
        }
        fo = [(o["fakty_oryginal"], o["fakty_skrot"]) for _, o in oc if "fakty_skrot" in o]
        if fo:
            tot = sum(len(a) for a, _ in fo)
            # facts the judge finds in the original; of those, how many survive in the short text
            in_org = sum(x for a, _ in fo for x in a)
            kept = sum(x and y for a, b in fo for x, y in zip(a, b))
            out["fakty_wzorcowe"] = {
                "wiadomosci": len(fo), "fakty": tot,
                "sedzia_znajduje_w_oryginale_pct": round(100 * in_org / tot, 1),
                "zachowane_w_skrocie_pct": round(100 * kept / in_org, 1) if in_org else 0,
                "wiadomosci_bez_utraty_pct": round(100 * sum(all(y for x, y in zip(a, b) if x) for a, b in fo) / len(fo), 1),
            }
    return out


def report() -> None:
    zestaw = {r["id"]: r for r in _jsonl(VAR / "zestaw.jsonl")}
    summary = {"zrodlo": "Disaster Response Messages (Appen) via Hugging Face; licencja: unknown",
               "model": None, "przebiegi": {}}
    from sedno.common.llm import config
    summary["model"] = config()["model"]
    for lang in ("pl", "en"):
        for wersja in ("czysta", "telefon", "szum"):
            r = raport_jednego(lang, wersja, zestaw)
            if r:
                summary["przebiegi"][f"{lang}_{wersja}"] = r
    SUMMARY.parent.mkdir(parents=True, exist_ok=True)
    SUMMARY.write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    dokument(summary)


NAZWY = {"pl_czysta": "PL, tekst", "pl_telefon": "PL, monolog telefoniczny", "pl_szum": "PL, zaszumiony",
         "en_czysta": "EN, tekst (bez tłumaczenia)"}


def dokument(summary: dict) -> None:
    """docs/ewaluacja_dr.md: the same numbers as dr_summary.json, as tables."""
    pr = summary["przebiegi"]
    kol = [k for k in NAZWY if k in pr]
    def wiersz(nazwa, f):
        return f"| {nazwa} | " + " | ".join(f(pr[k]) for k in kol) + " |"
    pct = lambda a, b: f"{a} ({round(100 * a / b)}%)" if b else "–"  # noqa: E731
    lines = [
        "# Ewaluacja Skracacza i Weryfikatora na Disaster Response Messages",
        "",
        f"Model: `{summary['model']}`, lokalnie przez Ollama. Źródło: {summary['zrodlo']}. Opis zestawu, "
        "podziału i zastrzeżeń licencyjnych: `DATA.md`. Liczby generuje `python -m eval.dr_eval report` "
        "z prawdziwych przebiegów; tekstów wiadomości nie ma w repozytorium.",
        "",
        "## Skracanie",
        "",
        "| | " + " | ".join(NAZWY[k] for k in kol) + " |",
        "|---|" + "---|" * len(kol),
        wiersz("wiadomości", lambda r: str(r["n"])),
        wiersz("skrócone w rundzie 1", lambda r: pct(r["runda_1"], r["n"])),
        wiersz("skrócone w rundzie 2", lambda r: pct(r["runda_2"], r["n"])),
        wiersz("wysłany oryginał (bezpieczny fallback)", lambda r: pct(r["oryginal"], r["n"])),
        wiersz("słowa: wejście → skrót (średnio)", lambda r: f"{r['slowa_wejscie_srednio']} → {r['slowa_skrot_srednio']}"),
        wiersz("redukcja słów, wszystkie", lambda r: f"{r['redukcja_slow_pct_srednia']}%"),
        wiersz("redukcja słów, tylko skrócone", lambda r: f"{r['redukcja_slow_pct_srednia_skroconych']}%"),
        wiersz("redukcja bajtów pakietu vs UTF-8", lambda r: f"{r['redukcja_bajtow_pct_srednia']}%"),
        wiersz("czas p50 / p95", lambda r: f"{r['czas_s_p50']} s / {r['czas_s_p95']} s"),
        wiersz("skróty ze zmyśloną liczbą", lambda r: str(r["zmyslone_liczby"])),
        wiersz("z pytaniami „dopytaj”", lambda r: pct(r["z_pytaniami_dopytaj"], r["n"])),
        wiersz("z usuniętym szumem", lambda r: pct(r["z_usunietym_szumem"], r["n"])),
        "",
        "## Czy skrót znaczy to samo (miary niezależne od Weryfikatora)",
        "",
        "**Kategorie.** Ślepy klasyfikator (osobny prompt) przypisuje oryginałowi i skrótowi 10 kategorii "
        "ze zbioru (pomoc medyczna, ratowanie, woda, jedzenie, schronienie, ofiary, bezpieczeństwo, "
        "zaginieni, pożar, budynki). Porównujemy wyniki ze sobą i z etykietami ludzi.",
        "",
        "| | " + " | ".join(NAZWY[k] for k in kol) + " |",
        "|---|" + "---|" * len(kol),
    ]
    k_kol = [k for k in kol if "kategorie" in pr[k]]
    if k_kol:
        kk = lambda f: "| " + " | ".join(f(pr[k]["kategorie"]) if k in k_kol else "–" for k in kol) + " |"  # noqa: E731
        lines += [
            "| zgodność etykiet oryginał ↔ skrót " + kk(lambda c: f"{c['zgodnosc_oryginal_vs_skrot_pct']}%"),
            "| identyczny zestaw kategorii " + kk(lambda c: f"{c['identyczny_zestaw_kategorii_pct']}%"),
            "| F1 vs etykiety ludzi: oryginał " + kk(lambda c: str(c["f1_vs_etykiety_oryginal"])),
            "| F1 vs etykiety ludzi: skrót " + kk(lambda c: str(c["f1_vs_etykiety_skrot"])),
        ]
    lines += ["", "**Fakty wzorcowe** (50 ręcznych list faktów; niezależny sędzia sprawdza każdy fakt w "
              "oryginale i w skrócie; liczymy tylko fakty, które sędzia znajduje w oryginale).", ""]
    for k in kol:
        f = pr[k].get("fakty_wzorcowe")
        if f:
            lines.append(f"- {NAZWY[k]}: {f['zachowane_w_skrocie_pct']}% faktów zachowanych w skrócie, "
                         f"{f['wiadomosci_bez_utraty_pct']}% wiadomości bez żadnej utraty "
                         f"({f['wiadomosci']} wiadomości, {f['fakty']} faktów; sędzia znajduje w oryginale "
                         f"{f['sedzia_znajduje_w_oryginale_pct']}%).")
    doc = ROOT / "docs" / "ewaluacja_dr.md"
    doc.parent.mkdir(parents=True, exist_ok=True)
    doc.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"zapisano {doc.relative_to(ROOT)}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["build", "translate", "run", "judge", "report"])
    ap.add_argument("--lang", default="pl", choices=["pl", "en"])
    ap.add_argument("--wersja", default="czysta", choices=["czysta", "telefon", "szum"])
    ap.add_argument("--n", type=int)
    a = ap.parse_args()
    if a.cmd == "build":
        build()
    elif a.cmd == "translate":
        asyncio.run(translate())
    elif a.cmd == "run":
        asyncio.run(run(a.lang, a.wersja, a.n))
    elif a.cmd == "judge":
        asyncio.run(judge(a.lang, a.wersja))
    else:
        report()


if __name__ == "__main__":
    main()
