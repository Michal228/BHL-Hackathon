"""Per-message statistics card (docs §5.1). Everything is measured by code, not by the model (N5)."""
from __future__ import annotations

import math

LORA_MTU = 51  # bytes per frame (SF12/BW125 limit used in the design)


def lora_airtime_s(payload_bytes: int, sf: int = 12, bw_hz: int = 125_000, cr: int = 1,
                   preamble: int = 8, explicit_header: bool = True, crc: bool = True) -> float:
    """Time on air of ONE LoRa frame, Semtech AN1200.13 / SX1276 datasheet formula.

    cr=1 means coding rate 4/5. Low data rate optimisation is on for SF11/12 at 125 kHz.
    """
    t_sym = (2 ** sf) / bw_hz
    de = 1 if (sf >= 11 and bw_hz <= 125_000) else 0
    ih = 0 if explicit_header else 1
    num = 8 * payload_bytes - 4 * sf + 28 + 16 * int(crc) - 20 * ih
    n_payload = 8 + max(math.ceil(num / (4 * (sf - 2 * de))) * (cr + 4), 0)
    return (preamble + 4.25) * t_sym + n_payload * t_sym


def lora_frames(n_bytes: int, mtu: int = LORA_MTU) -> list[int]:
    """Split a message into frame payload sizes (≤ mtu)."""
    if n_bytes <= 0:
        return [0]
    full, rest = divmod(n_bytes, mtu)
    return [mtu] * full + ([rest] if rest else [])


def lora_message_airtime_s(n_bytes: int) -> tuple[float, int]:
    frames = lora_frames(n_bytes)
    return sum(lora_airtime_s(f) for f in frames), len(frames)


def _pct_less(new: float, old: float) -> float:
    return round(100 * (1 - new / old), 1) if old else 0.0


def staty(w, pakiet: bytes) -> dict:
    """All numbers from §5.1 for one WynikSkrotu `w` and its encoded packet."""
    orig_words, short_words = len(w.oryginal.split()), len(w.skrot.split())
    orig_bytes = len(w.oryginal.encode("utf-8"))
    utf8_s, utf8_frames = lora_message_airtime_s(orig_bytes)
    pkt_s, pkt_frames = lora_message_airtime_s(len(pakiet))

    rows = w.oceny.get(w.wariant, [])
    kept = sum(1 for r in rows if r["ocena"] == "zachowany")
    return {
        "oryginal": {"slowa": orig_words, "znaki": len(w.oryginal), "bajty_utf8": orig_bytes},
        "skrot": {"slowa": short_words, "znaki": len(w.skrot), "redukcja_slow_pct": _pct_less(short_words, orig_words)},
        "pakiet": {
            "bajty": len(pakiet),
            "redukcja_vs_utf8_pct": _pct_less(len(pakiet), orig_bytes),
            "bity_na_znak": round(8 * len(pakiet) / len(w.skrot), 2) if w.skrot else 0.0,
        },
        "lora": {"czas_s": round(pkt_s, 2), "ramki": pkt_frames,
                 "czas_utf8_s": round(utf8_s, 2), "ramki_utf8": utf8_frames},
        "zgodnosc": {"zachowane": kept, "fakty": len(w.fakty), "dodane": 0 if w.wariant != "oryginal" else None,
                     "runda": w.runda, "wariant": w.wariant},
        "odrzucone": {k: v for k, v in w.odrzucone.items() if not k.startswith("_")},
        "powod_oryginalu": w.odrzucone.get("_powod", [None])[0],
        "czasy": {k: round(v, 2) for k, v in w.czasy.items()},
    }


def _fmt(x: float) -> str:
    return f"{x:.1f}".replace(".", ",")


def _change(reduction_pct: float) -> str:
    """'−54,5%' for a reduction, '+2,0%' when the result got bigger (never '−-2,0%')."""
    return f"−{_fmt(reduction_pct)}%" if reduction_pct >= 0 else f"+{_fmt(-reduction_pct)}%"


def _frames(n: int) -> str:
    """Polish plural: 1 ramka, 2-4 ramki, 5+ ramek (12-14 ramek)."""
    if n == 1:
        return "1 ramka"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return f"{n} ramki"
    return f"{n} ramek"


def karta(s: dict) -> str:
    """Human-readable card exactly like §5.1 (Polish number format)."""
    o, k, p, l, z, c = s["oryginal"], s["skrot"], s["pakiet"], s["lora"], s["zgodnosc"], s["czasy"]
    lines = [
        f"📝 Oryginał   {o['slowa']} słów · {o['znaki']} znaków · {o['bajty_utf8']} B UTF-8",
        f"✂️ Skrót      {k['slowa']} słów ({_change(k['redukcja_slow_pct'])}) · {k['znaki']} znaków",
        f"📦 Pakiet     {p['bajty']} B ({_change(p['redukcja_vs_utf8_pct'])} vs UTF-8) · {_fmt(p['bity_na_znak'])} bita/znak",
        f"📡 LoRa SF12  {_fmt(l['czas_s'])} s zamiast {_fmt(l['czas_utf8_s'])} s · "
        f"{_frames(l['ramki'])} zamiast {l['ramki_utf8']}",
    ]
    if z["wariant"] == "oryginal":
        lines.append(f"⚠️ Wysłano oryginał · {s['powod_oryginalu']}")
    else:
        lines.append(f"✅ Zgodność   {z['zachowane']}/{z['fakty']} faktów · nic nie dodano · "
                     f"runda {z['runda']} · wariant „{z['wariant']}”")
    for name, problems in s["odrzucone"].items():
        lines.append(f"❌ Odrzucone  „{name}”: {'; '.join(problems)}")
    agents = [f"Skracacz {_fmt(c['skracacz'])} s" if "skracacz" in c else "",
              f"Fakty {_fmt(c['fakty'])} s" if "fakty" in c else ""]
    head = " ‖ ".join(a for a in agents if a)
    if "porownanie" in c:
        head += f" → Porównanie {_fmt(c['porownanie'])} s"
    if head:
        lines.append(f"⏱️ Agenci     {head}")
    return "\n".join(lines)
