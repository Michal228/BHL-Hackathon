"""Fair comparison of the two arithmetic coders, trained on the SAME corpus, tested on the SAME texts.

    python -m eval.kompresja [--zapisz-model]

A  = sedno.common.arith (codec owner): word unigram + bigram model, escaped words as order-2 bytes.
R  = sedno.local (Roman): static order-0 byte model (256 counts).
Baselines: raw UTF-8 and zlib (level 9).

Train: data/korpus/train.txt, examples/arithmetic/polish_corpus.txt, var/dr/korpus_extra.txt, and from
the evaluation run only the 40 TRAIN messages (input + short text). Test: short texts and inputs of the
held-out messages (10 manual held-out + the sampled test-split ones). No test text is in the corpus.
--zapisz-model writes the A-format model trained on the full corpus to resources/ac_model_v1.json.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import time
import zlib
from pathlib import Path

from examples.arithmetic.train_model import train_model
from sedno.common import arith
from sedno.common.codec import encode as codec_encode
from sedno.common.models import Typ, Wiadomosc
from sedno.local.arith import decode_bytes, encode_bytes
from sedno.local.packet import encode_text as r_packet

ROOT = Path(__file__).resolve().parents[1]
VAR = ROOT / "var" / "dr"
OUT = ROOT / "eval" / "results" / "kompresja_porownanie.json"
MODEL_V1 = ROOT / "resources" / "ac_model_v1.json"


def _lines(p: Path) -> list[str]:
    return [l.strip() for l in p.read_text(encoding="utf-8").splitlines() if l.strip()] if p.exists() else []


def _jsonl(p: Path) -> list[dict]:
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()] if p.exists() else []


def korpus_i_test() -> tuple[list[str], dict[str, list[str]]]:
    zestaw = {r["id"]: r for r in _jsonl(VAR / "zestaw.jsonl")}
    wyniki = _jsonl(VAR / "wyniki_pl_czysta.jsonl")
    train = (_lines(ROOT / "data" / "korpus" / "train.txt") + _lines(ROOT / "examples" / "arithmetic" / "polish_corpus.txt")
             + _lines(VAR / "korpus_extra.txt"))
    test_skroty, test_wejscia = [], []
    for w in wyniki:
        if not zestaw.get(w["id"], {}).get("odlozone", True):
            train += [w["wejscie"], w["skrot"]]
        else:
            test_wejscia.append(w["wejscie"])
            if w["wariant"] != "oryginal":
                test_skroty.append(w["skrot"])
    held_out = set(test_skroty) | set(test_wejscia)
    train = [t for t in train if t not in held_out]  # guard against leakage
    return train, {"skroty": test_skroty, "wejscia": test_wejscia}


def model_a(train: list[str], path: Path) -> str:
    data = json.dumps(train_model(train), ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    sha = hashlib.sha256(data).hexdigest()
    arith.configure_model(path, sha)
    return sha


def model_r(train: list[str]) -> list[int]:
    counts = [1] * 256  # same recipe as scripts/train_ac_model.py
    for t in train:
        for b in (t + "\n").encode("utf-8"):
            counts[b] += 1
    return counts


def zmierz(teksty: list[str], counts: list[int]) -> dict:
    rows = {"utf8": [], "zlib": [], "A": [], "R": [], "A_pakiet": [], "R_pakiet": []}
    ok = {"A": 0, "R": 0}
    t = {"A": 0.0, "R": 0.0}
    znaki = 0
    for s in teksty:
        znaki += len(s)
        raw = s.encode("utf-8")
        rows["utf8"].append(len(raw))
        rows["zlib"].append(len(zlib.compress(raw, 9)))
        t0 = time.perf_counter()
        pa = arith.encode_text(s)
        ok["A"] += arith.decode_text(pa, len(s.split())) == s
        t["A"] += time.perf_counter() - t0
        rows["A"].append(len(pa))
        rows["A_pakiet"].append(len(codec_encode(Wiadomosc(typ=Typ.ZGL, wezel=1, nr=0, tekst=s))))
        t0 = time.perf_counter()
        pr = encode_bytes(raw, counts)
        ok["R"] += decode_bytes(pr, len(raw), counts) == raw
        t["R"] += time.perf_counter() - t0
        rows["R"].append(len(pr))
        rows["R_pakiet"].append(len(r_packet(s, counts, b"\0\0\0\0")))
    n = len(teksty)
    return {
        "n": n,
        "srednio_bajtow": {k: round(statistics.mean(v), 1) for k, v in rows.items()},
        "mediana_bajtow": {k: statistics.median(v) for k, v in rows.items()},
        "bity_na_znak": {k: round(8 * sum(v) / znaki, 2) for k, v in rows.items() if k in ("utf8", "zlib", "A", "R")},
        "dekodowanie_poprawne": {k: f"{v}/{n}" for k, v in ok.items()},
        "ms_na_wiadomosc": {k: round(1000 * v / n, 2) for k, v in t.items()},
        "A_lepszy_od_R_w_pct_wiadomosci": round(100 * sum(a < r for a, r in zip(rows["A"], rows["R"])) / n, 1),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zapisz-model", action="store_true")
    a = ap.parse_args()
    train, test = korpus_i_test()
    sha = model_a(train, VAR / "ac_model_A_test.json")
    counts = model_r(train)
    wynik = {
        "korpus_treningowy": {"linie": len(train), "bajty": sum(len(t.encode()) for t in train)},
        "skroty": zmierz(test["skroty"], counts),
        "wejscia": zmierz(test["wejscia"], counts),
        "uwagi": "A i R trenowane na tym samym korpusie; teksty testowe rozłączne z korpusem. "
                 "Bajty 'A'/'R' to sama treść arytmetyczna; '_pakiet' to pełny pakiet z nagłówkiem i CRC "
                 "(A: kontrakt §9.1, 4 B; R: format sedno.local, 13 B).",
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(wynik, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(wynik, ensure_ascii=False, indent=1))
    if a.zapisz_model:
        full = train + test["skroty"] + test["wejscia"]  # production model may use everything
        sha = model_a(full, MODEL_V1)
        print(f"zapisano {MODEL_V1.relative_to(ROOT)} sha256={sha}")


if __name__ == "__main__":
    main()
