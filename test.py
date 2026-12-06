from hashlib import sha256
from pathlib import Path

from sedno.common.arith import configure_model, cost_bits, decode_text, encode_text

model_path = Path(__file__).resolve().parent / "examples" / "arithmetic" / "ac_model.json"
configure_model(model_path, sha256(model_path.read_bytes()).hexdigest())

text = "Ala ma kota i psa ale nie ma ptaka"
word_count = len(text.split())
compressed = encode_text(text)
decompressed = decode_text(compressed, word_count)

print(f"UTF-8: {len(text.encode('utf-8'))} B")
print(f"Po kompresji: {len(compressed)} B ({compressed.hex()})")
print(f"{cost_bits(text)} bitów przed dopełnieniem")
print(repr(decompressed))
assert decompressed == text
