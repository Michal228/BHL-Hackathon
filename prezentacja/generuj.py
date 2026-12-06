"""Presentation data: 12 varied emergency calls through the REAL pipeline, numbers + charts.

    .venv/bin/python prezentacja/generuj.py

For every call: Skracacz + Weryfikator (local model), the codec with our trained arithmetic model,
LoRa airtime from the Semtech formula (SF12/BW125). Writes into prezentacja/:
wyniki.csv, wyniki.json, PODSUMOWANIE.md and charts (PNG) in the app's colours.
"""
from __future__ import annotations

import asyncio
import csv
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sedno.agents.shrink import skroc  # noqa: E402
from sedno.common import codec, stats  # noqa: E402
from sedno.common.llm import config  # noqa: E402
from sedno.common.models import Typ, Wiadomosc  # noqa: E402
from sedno.node.acp_server import wczytaj_model_ac  # noqa: E402

OUT = Path(__file__).resolve().parent
DUTY_S_PER_H = 36.0  # EU 868 MHz: 1% duty cycle = 36 s of airtime per hour

SCENARIUSZE = [
    ("Autobus w wodzie", "pomocy jesteśmy na Tamce 12 autobus wjechał do wody jest tam kobieta w ciąży i starsza pani "
     "na wózku kierowca uderzył się w głowę i krwawi ludzie nie mogą wyjść drzwi się zablokowały"),
    ("Respirator bez prądu", "proszę przyjechać na Oboźną 7 trzecie piętro nie ma prądu od rana mój tata jest pod "
     "respiratorem domowym bateria wystarczy na jakieś 2 godziny nie mamy agregatu"),
    ("Drzewo i zerwane kable", "halo tu Solec 40 przewróciło się drzewo na samochód w środku nikogo nie ma ale drzewo "
     "zerwało linię energetyczną i kable leżą na chodniku ludzie podchodzą trzeba to zabezpieczyć"),
    ("Nieprzytomny mężczyzna", "jestem na Wybrzeżu Kościuszkowskim przy moście Świętokrzyskim mężczyzna około 40 lat "
     "leży nieprzytomny chyba oddycha ale nie wiem czy ma puls obok leży butelka nie wiem co pił jestem sam"),
    ("Wypadek, zgłasza z innego adresu", "dzwonię z Kruczej 21 ale wypadek jest na Książęcej przy szpitalu dwa samochody "
     "się zderzyły jedna osoba siedzi w aucie i krzyczy że nie czuje nóg druga osoba chodzi i wygląda dobrze wyciek paliwa"),
    ("Bójka z kijami", "na Smolnej 10 grupa kilkunastu osób się bije mają kije jeden chłopak leży i krwawi z nosa sklep "
     "obok ma wybitą szybę nie wiem czy ktoś ma nóż ochroniarz uciekł"),
    ("Zalana piwnica", "Lipowa 3 piwnica zalana woda sięga do kolan w piwnicy jest skrzynka elektryczna mieszkańcy już "
     "wyszli wszyscy są na zewnątrz nikt nie jest ranny"),
    ("Czad i szum (YouTube)", "Otrułem się czadem na Dobrej 5 mieszkanie 3, boli mnie głowa, chce żeby internet wrócił "
     "nie moge obejrzec swoich filmików w YouTubie"),
    ("Profesor na wykładzie", "profesor politechnika warszawska chyba zemdlał mamy wykład programowania"),
    ("Złamana noga", "złamałem nogę na Hożej 8, drugie piętro, nie mogę wstać"),
    ("Bez adresu (blokada)", "rolnik spadł z drabiny i lezy pod drabina o matko boska"),
]
# Not used: texts from the codec's training corpus (e.g. Disaster Response translations in data/korpus) would
# show memorised, unrealistically small packets. Every call above is outside that corpus.


async def jeden(nazwa: str, tekst: str) -> dict:
    info: dict = {}

    def on_event(e):
        if e["krok"] == "fakty" and e.get("faza") == "koniec":
            info.update(e)

    t0 = time.perf_counter()
    w = await skroc(tekst, on_event=on_event)
    pakiet = codec.encode(Wiadomosc(Typ.ZGL, 1, 1, w.skrot, oryginal=w.wariant == "oryginal"))
    s = stats.staty(w, pakiet)
    return {
        "scenariusz": nazwa, "wezwanie": tekst, "skrot": w.skrot, "wariant": w.wariant, "runda": w.runda,
        "slowa_wezwanie": s["oryginal"]["slowa"], "slowa_skrot": s["skrot"]["slowa"],
        "bajty_tekst": s["oryginal"]["bajty_utf8"], "bajty_po_agentach": len(w.skrot.encode("utf-8")),
        "bajty_pakiet": s["pakiet"]["bajty"],
        "lora_s_tekst": s["lora"]["s_utf8"], "lora_s_sedno": s["lora"]["s_sedno"],
        "ramki_tekst": s["lora"]["ramki_utf8"], "ramki_sedno": s["lora"]["ramki_sedno"],
        "fakty": len(w.fakty), "szum_usuniety": "; ".join(info.get("prywatne") or []),
        "brakuje": ", ".join(info.get("brakuje") or []), "dopytaj": " ".join(info.get("dopytaj") or []),
        "czas_agentow_s": round(time.perf_counter() - t0, 1),
    }


def wykresy(rows: list[dict]) -> list[str]:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    bg, fg, muted, grid = "#111113", "#f4f4f5", "#a1a1aa", "#2e2e33"
    red, amber, green = "#e5484d", "#f59e0b", "#22c55e"  # same three colours as the app's bars
    plt.rcParams.update({"figure.facecolor": bg, "axes.facecolor": bg, "axes.edgecolor": grid, "axes.labelcolor": muted,
                         "xtick.color": muted, "ytick.color": fg, "text.color": fg, "font.size": 11,
                         "axes.spines.top": False, "axes.spines.right": False})
    pliki = []

    # 1. bytes per call: text vs after agents vs packet
    names = [r["scenariusz"] for r in rows][::-1]
    fig, ax = plt.subplots(figsize=(11, 6.5))
    y = range(len(names))
    h = 0.26
    for off, key, col, lab in ((h, "bajty_tekst", red, "Zwykły tekst"), (0, "bajty_po_agentach", amber, "Po agentach AI"),
                               (-h, "bajty_pakiet", green, "Pakiet SEDNO (autorski koder)")):
        vals = [r[key] for r in rows][::-1]
        ax.barh([i + off for i in y], vals, height=h - 0.03, color=col, label=lab)
    for i, r in zip(y, rows[::-1]):
        ax.text(r["bajty_pakiet"] + 3, i - h, f"{r['bajty_pakiet']} B", va="center", fontsize=9, color=green)
    ax.set_yticks(list(y), names)
    ax.set_xlabel("bajty w eterze")
    ax.grid(axis="x", color=grid, linewidth=0.6)
    ax.legend(frameon=False, loc="lower right", labelcolor=fg)
    ax.set_title("Ile bajtów wysyłamy dla każdego wezwania", loc="left", fontsize=15, fontweight="bold")
    fig.tight_layout()
    p = OUT / "wykres_bajty.png"
    fig.savefig(p, dpi=160)
    plt.close(fig)
    pliki.append(p.name)

    # 2. average funnel
    avg = [statistics.mean(r[k] for r in rows) for k in ("bajty_tekst", "bajty_po_agentach", "bajty_pakiet")]
    fig, ax = plt.subplots(figsize=(10, 3.2))
    labels = ["Zwykły tekst", "Po agentach AI", "Pakiet SEDNO"]
    ax.barh(labels[::-1], avg[::-1], color=[green, amber, red], height=0.6)
    for i, v in enumerate(avg[::-1]):
        ax.text(v + 2, i, f"{v:.0f} B", va="center", fontweight="bold")
    ax.set_xlim(0, max(avg) * 1.15)
    ax.set_xticks([])
    ax.spines["bottom"].set_visible(False)
    ax.set_title(f"Średnio na wezwanie: {avg[0]:.0f} B → {avg[2]:.0f} B ({100 * (1 - avg[2] / avg[0]):.0f}% mniej)",
                 loc="left", fontsize=15, fontweight="bold")
    fig.tight_layout()
    p = OUT / "wykres_lejek.png"
    fig.savefig(p, dpi=160)
    plt.close(fig)
    pliki.append(p.name)

    # 3. calls per hour within the LoRa duty cycle
    t_txt = statistics.mean(r["lora_s_tekst"] for r in rows)
    t_sed = statistics.mean(r["lora_s_sedno"] for r in rows)
    per_h = [DUTY_S_PER_H / t_txt, DUTY_S_PER_H / t_sed]
    fig, ax = plt.subplots(figsize=(10, 3.2))
    ax.barh(["SEDNO", "Zwykły tekst"], per_h[::-1], color=[green, red], height=0.6)
    for i, v in enumerate(per_h[::-1]):
        ax.text(v + 0.2, i, f"{v:.1f} wezwań / h", va="center", fontweight="bold")
    ax.set_xlim(0, max(per_h) * 1.3)
    ax.set_xticks([])
    ax.spines["bottom"].set_visible(False)
    ax.set_title(f"Jeden punkt LoRa, limit 1% czasu nadawania: {per_h[1] / per_h[0]:.1f}× więcej wezwań",
                 loc="left", fontsize=15, fontweight="bold")
    fig.tight_layout()
    p = OUT / "wykres_wezwania_na_godzine.png"
    fig.savefig(p, dpi=160)
    plt.close(fig)
    pliki.append(p.name)
    return pliki


def podsumowanie(rows: list[dict], pliki: list[str]) -> str:
    wyslane = [r for r in rows if not r["brakuje"]]
    sk = [r for r in wyslane if r["wariant"] != "oryginal"]
    m = lambda k, rs=wyslane: statistics.mean(r[k] for r in rs)  # noqa: E731
    t_txt, t_sed = m("lora_s_tekst"), m("lora_s_sedno")
    red_bytes = 100 * (1 - m("bajty_pakiet") / m("bajty_tekst"))
    red_agents = 100 * (1 - m("bajty_po_agentach") / m("bajty_tekst"))
    red_words = 100 * (1 - m("slowa_skrot", sk) / m("slowa_wezwanie", sk)) if sk else 0
    lines = [
        "# SEDNO: dane do prezentacji",
        "",
        f"{len(rows)} różnych wezwań przeszło przez prawdziwy system: lokalny model `{config()['model']}` "
        "(Skracacz + Weryfikator), nasz autorski model kompresji arytmetycznej i wzór Semtech na czas nadawania "
        "LoRa (SF12, 125 kHz). Wygenerowane przez `prezentacja/generuj.py`; nic nie jest wpisane ręcznie.",
        "",
        "## Najważniejsze liczby",
        "",
        f"- **{red_bytes:.0f}% mniej bajtów w eterze** (średnio {m('bajty_tekst'):.0f} B → {m('bajty_pakiet'):.0f} B)",
        f"  - agenci AI: −{red_agents:.0f}%, a autorski koder ściska resztę do pakietu",
        f"- **{red_words:.0f}% mniej słów** w skróconych wezwaniach",
        f"- **{t_sed:.1f} s zamiast {t_txt:.1f} s** w eterze na wezwanie (średnio)",
        f"- **{t_txt / t_sed:.1f}× więcej wezwań na godzinę** z jednego punktu LoRa przy limicie 1% czasu nadawania "
        f"({DUTY_S_PER_H / t_txt:.1f} → {DUTY_S_PER_H / t_sed:.1f} wezwań/h)",
        f"- skrócone: {len(sk)} z {len(wyslane)} wysłanych; pozostałe poszły jako oryginał, bo Weryfikator nie "
        "przepuścił skrótu (zasada: nic nie ginie)",
        f"- zablokowane do czasu podania adresu: {len(rows) - len(wyslane)}",
        f"- czas pracy agentów: mediana {statistics.median(r['czas_agentow_s'] for r in rows):.0f} s na laptopie bez internetu",
        "",
        "## Wezwanie po wezwaniu",
        "",
        "| scenariusz | słowa | bajty: tekst → agenci → pakiet | LoRa | skrót |",
        "|---|---|---|---|---|",
    ]
    for r in rows:
        if r["brakuje"]:
            lines.append(f"| {r['scenariusz']} | {r['slowa_wezwanie']} | — | — | ⛔ brak adresu: telefon dopytuje, "
                         "nic nie wychodzi bez decyzji człowieka |")
            continue
        lines.append(f"| {r['scenariusz']} | {r['slowa_wezwanie']} → {r['slowa_skrot']} | "
                     f"{r['bajty_tekst']} → {r['bajty_po_agentach']} → **{r['bajty_pakiet']} B** | "
                     f"{r['lora_s_tekst']:.1f} s → **{r['lora_s_sedno']:.1f} s** | {r['skrot']} |")
    lines += ["", "## Wykresy", ""] + [f"![{p}]({p})" for p in pliki]
    lines += ["", "Kolory jak w aplikacji: czerwony = zwykły tekst, pomarańczowy = po agentach AI, zielony = pakiet SEDNO."]
    import re
    return re.sub(r"(\d)\.(\d)", r"\1,\2", "\n".join(lines)) + "\n"  # Polish decimal commas


async def main() -> None:
    if blad := wczytaj_model_ac():
        raise SystemExit(f"Kodek: {blad}")
    if "--z-pliku" in sys.argv:  # rebuild summary and charts from saved results, no model calls
        nazwy = {n for n, _ in SCENARIUSZE}
        rows = [r for r in json.loads((OUT / "wyniki.json").read_text(encoding="utf-8")) if r["scenariusz"] in nazwy]
        zapisz(rows)
        return
    rows = []
    for nazwa, tekst in SCENARIUSZE:
        r = await jeden(nazwa, tekst)
        rows.append(r)
        print(f"{nazwa}: {r['bajty_tekst']} → {r['bajty_po_agentach']} → {r['bajty_pakiet']} B · "
              f"{r['wariant']} · {r['czas_agentow_s']} s", flush=True)
    zapisz(rows)


def zapisz(rows: list[dict]) -> None:
    (OUT / "wyniki.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    with open(OUT / "wyniki.csv", "w", newline="", encoding="utf-8") as f:
        wr = csv.DictWriter(f, fieldnames=list(rows[0]))
        wr.writeheader()
        wr.writerows(rows)
    pliki = wykresy([r for r in rows if not r["brakuje"]])
    (OUT / "PODSUMOWANIE.md").write_text(podsumowanie(rows, pliki), encoding="utf-8")
    print("gotowe:", ", ".join(["wyniki.csv", "wyniki.json", "PODSUMOWANIE.md", *pliki]))


if __name__ == "__main__":
    asyncio.run(main())
