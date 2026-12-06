"""LoRa time-on-air calculation for SF12/BW125/CR4/5, explicit header + CRC."""

from __future__ import annotations

import math


def airtime_seconds(payload_bytes: int, sf: int = 12, bw_hz: int = 125_000) -> float:
    if payload_bytes < 0:
        raise ValueError("negative payload length")
    low_rate_optimization = int(sf >= 11 and bw_hz == 125_000)
    numerator = 8 * payload_bytes - 4 * sf + 28 + 16
    denominator = 4 * (sf - 2 * low_rate_optimization)
    payload_symbols = 8 + max(math.ceil(numerator / denominator) * 5, 0)
    symbol_seconds = (2**sf) / bw_hz
    return (8 + 4.25 + payload_symbols) * symbol_seconds


def frames_and_airtime(payload_bytes: int, mtu: int = 51) -> tuple[int, float]:
    if mtu <= 0:
        raise ValueError("MTU must be positive")
    frames = max(1, math.ceil(payload_bytes / mtu))
    sizes = [min(mtu, payload_bytes - i * mtu) for i in range(frames)]
    return frames, sum(airtime_seconds(size) for size in sizes)
