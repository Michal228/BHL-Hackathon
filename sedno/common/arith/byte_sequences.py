"""Code UTF-8 bytes for escaped words and whitespace-preserving messages."""

from .coder import Decoder, Encoder
from .model import BYTE_CONTEXT_LENGTH, BYTE_END, FrequencyModel


def write_bytes(encoder: Encoder, model: FrequencyModel, data: bytes) -> None:
    context = b""
    for byte in data:
        encoder.write(model.byte_table(context), byte)
        context = (context + bytes([byte]))[-BYTE_CONTEXT_LENGTH:]
    encoder.write(model.byte_table(context), BYTE_END)


def read_bytes(decoder: Decoder, model: FrequencyModel, byte_budget: int) -> bytes:
    data = bytearray()
    context = b""
    while True:
        symbol = decoder.read(model.byte_table(context))
        if symbol == BYTE_END:
            return bytes(data)
        if len(data) >= byte_budget:
            raise ValueError("decoded text exceeds its size limit")
        data.append(symbol)
        context = (context + bytes([symbol]))[-BYTE_CONTEXT_LENGTH:]
