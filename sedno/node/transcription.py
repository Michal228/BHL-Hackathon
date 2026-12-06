"""Local speech recognition using an installed whisper.cpp CLI and model."""

from __future__ import annotations

import json
import subprocess
import tempfile
import time
from pathlib import Path

MAX_AUDIO_BYTES = 20 * 1024 * 1024
MAX_DURATION_SECONDS = 120


class TranscriptionError(ValueError):
    """The recording cannot be transcribed safely."""


def _run(*args: str, timeout: int) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=True)
    except FileNotFoundError as exc:
        raise TranscriptionError(f"Brak programu {args[0]}.") from exc
    except subprocess.TimeoutExpired as exc:
        raise TranscriptionError("Przekroczono czas rozpoznawania nagrania.") from exc
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or "").strip().splitlines()
        raise TranscriptionError(detail[-1] if detail else "Nie udało się odczytać nagrania.") from exc


def transcribe(audio: bytes, model: Path, *, language: str = "pl") -> dict:
    """Return the transcript. Audio and temporary results are deleted after each call."""
    if not audio:
        raise TranscriptionError("Nagranie jest puste.")
    if len(audio) > MAX_AUDIO_BYTES:
        raise TranscriptionError("Nagranie jest za duże (limit 20 MB).")
    if not model.is_file():
        raise TranscriptionError(f"Brak lokalnego modelu Whisper: {model}")

    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="sedno_audio_") as directory:
        work = Path(directory)
        source = work / "recording"
        wave = work / "recording.wav"
        result = work / "transcript"
        source.write_bytes(audio)

        probe = _run(
            "ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(source),
            timeout=15,
        )
        try:
            duration = float(json.loads(probe.stdout)["format"]["duration"])
        except (KeyError, ValueError, TypeError, json.JSONDecodeError) as exc:
            raise TranscriptionError("Nie można ustalić długości nagrania.") from exc
        if not 0 < duration <= MAX_DURATION_SECONDS:
            raise TranscriptionError(f"Nagranie musi mieć najwyżej {MAX_DURATION_SECONDS} sekund.")

        _run(
            "ffmpeg", "-v", "error", "-y", "-i", str(source), "-ar", "16000", "-ac", "1",
            "-c:a", "pcm_s16le", str(wave), timeout=30,
        )
        _run(
            "whisper-cli", "-m", str(model), "-f", str(wave), "-l", language,
            "-nt", "-np", "-otxt", "-of", str(result), timeout=180,
        )
        output = result.with_suffix(".txt")
        if not output.is_file():
            raise TranscriptionError("Whisper nie zwrócił transkrypcji.")
        transcript = " ".join(output.read_text(encoding="utf-8").split())
        if not transcript:
            raise TranscriptionError("Nie rozpoznano mowy w nagraniu.")
    return {"text": transcript, "duration_s": round(duration, 2),
            "recognition_s": round(time.perf_counter() - started, 2), "engine": "whisper.cpp"}
