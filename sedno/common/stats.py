"""Per-message statistics (architecture §5.1). Computed by code from real measurements (N5).

`staty(w, pakiet)` -> dict with every number on the card; `karta(s)` -> the card as text.
LoRa airtime uses the Semtech SX127x formula (AN1200.13), SF12 / BW125 kHz / CR 4/5,
explicit header, CRC on, low data-rate optimisation on (required at SF12/BW125).
"""
from __future__ import annotations

import math

MTU = 51  # bytes per LoRa frame (architecture §3, §6)


def lora_airtime(n_bytes: int, sf: int = 12, bw: int = 125_000, cr: int = 1,
                 preamble: int = 8, crc: bool = True, implicit_header: bool = False) -> float:
    """Time on air in seconds of ONE LoRa frame with n_bytes of payload."""
    t_sym = (2 ** sf) / bw
    de = 1 if t_sym > 0.016 else 0          # low data-rate optimisation
    ih = 1 if implicit_header else 0
    num = 8 * n_bytes - 4 * sf + 28 + 16 * int(crc) - 20 * ih
    n_payload = 8 + max(math.ceil(num / (4 * (sf - 2 * de))) * (cr + 4), 0)
    return (preamble + 4.25) * t_sym + n_payload * t_sym


def ramki(n_bytes: int, mtu: int = MTU) -> list[int]:
    """Frame payload sizes when n_bytes is split into frames of at most mtu bytes."""
    if n_bytes <= 0:
        return [0]
    full, rest = divmod(n_bytes, mtu)
    return [mtu] * full + ([rest] if rest else [])


def czas_lora(n_bytes: int) -> tuple[float, int]:
    """(total airtime in seconds, number of frames) for a message of n_bytes."""
    fr = ramki(n_bytes)
    return sum(lora_airtime(b) for b in fr), len(fr)


def _pct(new: float, old: float) -> int:
    return round(100 * (new - old) / old) if old else 0


def _klucz_wariantu(w) -> str:
    return w.wariant if w.runda <= 1 else f"{w.wariant}_r{w.runda}"


def staty(w, pakiet: bytes) -> dict:
    """All numbers of the §5.1 card for one WynikSkrotu and its encoded packet."""
    org_slowa, org_znaki = len(w.oryginal.split()), len(w.oryginal)
    org_bajty = len(w.oryginal.encode("utf-8"))
    sk_slowa, sk_znaki = len(w.skrot.split()), len(w.skrot)
    pk = len(pakiet)
    t_utf8, n_utf8 = czas_lora(org_bajty)
    t_sedno, n_sedno = czas_lora(pk)

    oceny = w.oceny.get(_klucz_wariantu(w), [])
    zachowane = sum(o["ocena"] == "zachowany" for o in oceny)
    if w.wariant == "oryginal":
        zachowane = len(w.fakty)  # the original trivially keeps every fact
    return {
        "oryginal": {"slowa": org_slowa, "znaki": org_znaki, "bajty_utf8": org_bajty},
        "skrot": {"slowa": sk_slowa, "znaki": sk_znaki, "redukcja_slow_pct": _pct(sk_slowa, org_slowa)},
        "pakiet": {
            "bajty": pk,
            "redukcja_vs_utf8_pct": _pct(pk, org_bajty),
            "bity_na_znak": round(8 * pk / sk_znaki, 2) if sk_znaki else 0.0,
        },
        "lora": {"sf": 12, "s_sedno": round(t_sedno, 2), "ramki_sedno": n_sedno,
                 "s_utf8": round(t_utf8, 2), "ramki_utf8": n_utf8},
        "zgodnosc": {
            "zachowane": zachowane, "fakty": len(w.fakty),
            "pct": round(100 * zachowane / len(w.fakty)) if w.fakty else 0,
            "dodane": [o for o in w.odrzucone.get(_klucz_wariantu(w), []) if o.startswith("dodane")],
            "runda": w.runda, "wariant": w.wariant,
        },
        "odrzucone": {k: v for k, v in w.odrzucone.items()},
        "czasy": {k: round(v, 2) for k, v in w.czasy.items()},
    }


def _f(x: float) -> str:
    return f"{x:.1f}".replace(".", ",")


def _zgubil(problemy: list[str]) -> str:
    parts = []
    for p in problemy:
        kind, _, what = p.partition(": ")
        verb = {"brak": "zgubił", "zmieniony": "zmienił", "dodane": "dodał"}.get(kind, kind)
        parts.append(f"{verb} „{what}”")
    return ", ".join(parts)


def karta(s: dict) -> str:
    """The §5.1 card as plain text (Air message and panel)."""
    o, sk, pk, lo, zg, cz = s["oryginal"], s["skrot"], s["pakiet"], s["lora"], s["zgodnosc"], s["czasy"]
    wariant = "oryginał (żaden skrót nie przeszedł)" if zg["wariant"] == "oryginal" else f"wariant „{zg['wariant']}”"
    lines = [
        f"📝 Oryginał   {o['slowa']} słów · {o['znaki']} znaków · {o['bajty_utf8']} B UTF-8",
        f"✂️ Skrót      {sk['slowa']} słów ({sk['redukcja_slow_pct']:+d}%) · {sk['znaki']} znaków",
        f"📦 Pakiet     {pk['bajty']} B ({pk['redukcja_vs_utf8_pct']:+d}% vs UTF-8) · "
        f"{_f(pk['bity_na_znak'])} bita/znak",
        f"📡 LoRa SF12  {_f(lo['s_sedno'])} s zamiast {_f(lo['s_utf8'])} s · "
        f"{lo['ramki_sedno']} {'ramka' if lo['ramki_sedno'] == 1 else 'ramki'} zamiast {lo['ramki_utf8']}",
        f"✅ Zgodność   {zg['zachowane']}/{zg['fakty']} faktów · "
        f"{'nic nie dodano' if not zg['dodane'] else 'dodano: ' + '; '.join(zg['dodane'])} · "
        f"runda {zg['runda']} · {wariant}",
    ]
    rejected = {k: v for k, v in s["odrzucone"].items() if not k.startswith("_")}
    if rejected:
        lines.append("❌ Odrzucone  " + " · ".join(f"„{k}”: {_zgubil(v)}" for k, v in rejected.items()))
    if "_blad" in s["odrzucone"]:
        lines.append("⚠️ Błąd LLM   " + "; ".join(s["odrzucone"]["_blad"]) + " → wysłano oryginał")
    agenci = []
    if "skracacz" in cz:
        agenci.append(f"Skracacz {_f(cz['skracacz'])} s ‖ Fakty {_f(cz.get('fakty', 0))} s")
    if "porownanie" in cz:
        agenci.append(f"Porównanie {_f(cz['porownanie'])} s")
    if "skracacz_r2" in cz:
        agenci.append(f"runda 2: {_f(cz['skracacz_r2'] + cz.get('porownanie_r2', 0))} s")
    if agenci:
        lines.append("⏱️ Agenci     " + " → ".join(agenci) + f" · razem {_f(cz.get('razem', 0))} s")
    return "\n".join(lines)
