"""The one-time model download must be verified before it replaces a local file."""

import hashlib

import pytest

from sedno.node.whisper_model import ModelDownloadError, ensure_model


def test_download_once_then_start_offline(tmp_path):
    payload = b"verified local model"
    source = tmp_path / "source.bin"
    target = tmp_path / "models" / "ggml-small.bin"
    source.write_bytes(payload)
    expected = hashlib.sha256(payload).hexdigest()

    assert ensure_model(target, url=source.as_uri(), sha256=expected, size=len(payload)) == target
    source.unlink()
    assert ensure_model(target, url=source.as_uri(), sha256=expected, size=len(payload)) == target
    assert target.read_bytes() == payload


def test_bad_download_never_replaces_existing_file(tmp_path):
    source = tmp_path / "source.bin"
    target = tmp_path / "ggml-small.bin"
    source.write_bytes(b"incorrect")
    target.write_bytes(b"old file")

    with pytest.raises(ModelDownloadError, match="SHA-256"):
        ensure_model(target, url=source.as_uri(), sha256=hashlib.sha256(b"correct!!").hexdigest(),
                     size=len(b"incorrect"))

    assert target.read_bytes() == b"old file"
    assert not list(tmp_path.glob("*.part"))
