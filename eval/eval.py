"""Summarize measured packets and LLM verdicts; never invent missing runs."""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path

from eval.airtime import frames_and_airtime
from sedno.local.packet import decode_text, encode_text, load_model

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA = ROOT / "data" / "pl_wezwania_telefon.jsonl"
DEFAULT_RUN = ROOT / "eval" / "results" / "local_llm_compression.json"
MODEL = ROOT / "resources" / "ac_model.json"


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def summarize(data: list[dict], measurements: list[dict]) -> dict:
    originals = {row["id"]: row["tekst"] for row in data}
    if len(originals) != len(data):
        raise ValueError("duplicate dataset ID")
    seen: set[str] = set()
    rows = []
    for measurement in measurements:
        id_ = measurement["id"]
        if id_ not in originals or id_ in seen:
            raise ValueError(f"unknown or duplicate measured ID: {id_}")
        seen.add(id_)
        original = originals[id_]
        raw = len(original.encode("utf-8"))
        if raw != measurement["raw_utf8_bytes"]:
            raise ValueError(f"measurement is stale for {id_}; re-run the benchmark")
        packet = measurement["packet_bytes"]
        if not measurement["lossless"]:
            raise ValueError(f"byte-level loss detected for {id_}")
        shortened = measurement.get("short_text") or original
        preserved = sum(x.get("ocena") == "zachowany" for x in measurement.get("grades", {}).get(measurement.get("variant"), []))
        total_facts = len(measurement.get("facts", []))
        raw_frames, raw_airtime = frames_and_airtime(raw)
        packet_frames, packet_airtime = frames_and_airtime(packet)
        rows.append({
            "id": id_, "original": original, "short": shortened,
            "original_words": len(original.split()), "short_words": len(shortened.split()),
            "original_bytes": raw, "packet_bytes": packet,
            "word_reduction_pct": round(100 * (1 - len(shortened.split()) / len(original.split())), 2),
            "byte_reduction_pct": round(100 * (1 - packet / raw), 2),
            "fact_preservation": (preserved / total_facts if total_facts and measurement.get("semantic_verified") else None),
            "fact_count": total_facts, "variant": measurement.get("variant", "oryginal"),
            "round": measurement.get("round"), "rejected": measurement.get("rejected", {}),
            "agent_seconds": measurement.get("agent_seconds", {}),
            "utf8_frames": raw_frames, "sedno_frames": packet_frames,
            "utf8_airtime_s": round(raw_airtime, 3), "sedno_airtime_s": round(packet_airtime, 3),
        })
    if not rows:
        return {"total_dataset": len(data), "measured": 0, "rows": []}
    raw_sum = sum(r["original_bytes"] for r in rows)
    packet_sum = sum(r["packet_bytes"] for r in rows)
    times = [sum(r["agent_seconds"].values()) for r in rows if r["agent_seconds"]]
    scores = [r["fact_preservation"] for r in rows if r["fact_preservation"] is not None]
    counts = {
        "round_1": sum(r["round"] == 1 and r["variant"] != "oryginal" for r in rows),
        "round_2": sum(r["round"] == 2 and r["variant"] != "oryginal" for r in rows),
        "original_fallback": sum(r["variant"] == "oryginal" for r in rows),
    }
    return {
        "total_dataset": len(data), "measured": len(rows), "coverage_pct": round(100 * len(rows) / len(data), 2),
        "raw_utf8_bytes": raw_sum, "packet_bytes": packet_sum,
        "byte_reduction_pct": round(100 * (1 - packet_sum / raw_sum), 2),
        "mean_word_reduction_pct": round(statistics.mean(r["word_reduction_pct"] for r in rows), 2),
        "mean_fact_preservation_pct": round(100 * statistics.mean(scores), 2) if scores else None,
        "utf8_airtime_s": round(sum(r["utf8_airtime_s"] for r in rows), 3),
        "sedno_airtime_s": round(sum(r["sedno_airtime_s"] for r in rows), 3),
        "utf8_frames": sum(r["utf8_frames"] for r in rows),
        "sedno_frames": sum(r["sedno_frames"] for r in rows),
        "time_p50_s": round(statistics.median(times), 2) if times else None,
        "time_p95_s": round(sorted(times)[math_index(len(times))], 2) if times else None,
        "rounds": counts,
        "rows": rows,
    }


def math_index(length: int) -> int:
    import math
    return min(length - 1, math.ceil(0.95 * length) - 1)


def benchmark_model(data: list[dict]) -> dict:
    counts, model_id = load_model(MODEL)
    groups = {"all": data, "held_out": data[40:]}
    result = {}
    for name, rows in groups.items():
        raw_total = packet_total = 0
        for row in rows:
            text = row["tekst"]
            packet = encode_text(text, counts, model_id)
            if decode_text(packet, counts, model_id) != text:
                raise ValueError(f"codec loss for {row['id']}")
            raw_total += len(text.encode("utf-8"))
            packet_total += len(packet)
        result[name] = {"messages": len(rows), "raw_utf8_bytes": raw_total,
                        "packet_bytes": packet_total,
                        "byte_reduction_pct": round(100 * (1 - packet_total / raw_total), 2),
                        "decode_errors": 0}
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--run", type=Path, default=DEFAULT_RUN)
    parser.add_argument("--out", type=Path, default=ROOT / "eval" / "results" / "summary.json")
    args = parser.parse_args()
    measurements = json.loads(args.run.read_text(encoding="utf-8"))["rows"]
    data = load_jsonl(args.data)
    result = summarize(data, measurements)
    result["byte_model_benchmark"] = benchmark_model(data)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in result.items() if key != "rows"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
