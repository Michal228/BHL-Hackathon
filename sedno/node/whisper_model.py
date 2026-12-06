"""Download and verify the multilingual Whisper small model on first startup."""

from __future__ import annotations

import hashlib
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

MODEL_URL = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-small.bin"
MODEL_SHA256 = "1be3a9b2063867b937e64e2ec7483364a79917e157fa98c5d94b5c1fffea987b"
MODEL_SIZE = 487_601_967
DEFAULT_MODEL = Path(__file__).resolve().parents[2] / "resources" / "ggml-small.bin"
CHUNK_SIZE = 1024 * 1024


class ModelDownloadError(RuntimeError):
    """The model is missing or failed integrity verification."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def ensure_model(
    path: Path = DEFAULT_MODEL,
    *,
    url: str = MODEL_URL,
    sha256: str = MODEL_SHA256,
    size: int = MODEL_SIZE,
) -> Path:
    """Reuse a verified model or atomically download it; inference then needs no network."""
    path = Path(path).expanduser().resolve()
    if path.is_file() and path.stat().st_size == size and sha256_file(path) == sha256:
        return path

    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.part")
    print(f"Pobieram model Whisper ({size / 1_000_000:.0f} MB) do {path}...", file=sys.stderr, flush=True)
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "SEDNO/1.0"})
        digest = hashlib.sha256()
        received = 0
        next_report = 10
        with urllib.request.urlopen(request, timeout=30) as response, temporary.open("wb") as target:
            while chunk := response.read(CHUNK_SIZE):
                received += len(chunk)
                if received > size:
                    raise ModelDownloadError("Pobrany model jest większy niż oczekiwano.")
                target.write(chunk)
                digest.update(chunk)
                percentage = received * 100 // size
                if percentage >= next_report:
                    print(f"Whisper: {percentage}%", file=sys.stderr, flush=True)
                    next_report = percentage // 10 * 10 + 10
        if received != size or digest.hexdigest() != sha256:
            raise ModelDownloadError("Błędny rozmiar lub SHA-256 modelu Whisper.")
        temporary.replace(path)
    except (OSError, urllib.error.URLError) as exc:
        raise ModelDownloadError(f"Nie udało się pobrać modelu Whisper: {exc}") from exc
    finally:
        temporary.unlink(missing_ok=True)
    print("Model Whisper pobrany i zweryfikowany.", file=sys.stderr, flush=True)
    return path
