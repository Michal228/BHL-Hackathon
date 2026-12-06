"""Start a local Ollama daemon only when the SEDNO demo needs one."""

from __future__ import annotations

import atexit
import os
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request

OLLAMA_URL = "http://127.0.0.1:11434/api/tags"
_LOCK = threading.Lock()
_PROCESS: subprocess.Popen | None = None


def _ready() -> bool:
    try:
        with urllib.request.urlopen(OLLAMA_URL, timeout=1) as response:
            return response.status == 200
    except (OSError, urllib.error.URLError):
        return False


def _stop_owned() -> None:
    if _PROCESS is not None and _PROCESS.poll() is None:
        _PROCESS.terminate()
        try:
            _PROCESS.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _PROCESS.kill()


def ensure_local_ollama() -> None:
    """Use an existing daemon or start one for the lifetime of this UI process."""
    global _PROCESS
    with _LOCK:
        if _ready():
            return
        if shutil.which("ollama") is None:
            raise RuntimeError("Brak programu ollama.")
        if _PROCESS is None or _PROCESS.poll() is not None:
            env = {**os.environ, "OLLAMA_HOST": "127.0.0.1:11434"}
            _PROCESS = subprocess.Popen(["ollama", "serve"], env=env,
                                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL)
            atexit.register(_stop_owned)
        for _ in range(60):
            if _ready():
                return
            if _PROCESS.poll() is not None:
                raise RuntimeError("Nie udało się uruchomić Ollamy.")
            time.sleep(0.25)
        raise RuntimeError("Ollama nie odpowiada po uruchomieniu.")
