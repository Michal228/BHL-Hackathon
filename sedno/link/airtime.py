"""Semtech SX1276 time on air for the SEDNO LoRa profile."""

import math


def airtime_seconds(payload_bytes: int) -> float:
    if not 1 <= payload_bytes <= 255:
        raise ValueError("LoRa airtime requires 1 to 255 payload bytes")
    spreading_factor = 12
    symbol_seconds = (1 << spreading_factor) / 125_000
    # Explicit header, radio CRC enabled, low data rate optimization, CR 4/5.
    coded_groups = math.ceil((8 * payload_bytes - 4 * spreading_factor + 28 + 16) / 40)
    payload_symbols = 8 + max(coded_groups * 5, 0)
    return (8 + 4.25 + payload_symbols) * symbol_seconds
