import hashlib
from pathlib import Path

import pytest

from sedno.common import arith
from sedno.common.arith import model


@pytest.fixture
def ac_model(monkeypatch):
    path = Path(__file__).with_name("fixtures") / "ac_model.json"
    monkeypatch.setattr(model, "_configured_model", None)
    arith.configure_model(path, hashlib.sha256(path.read_bytes()).hexdigest())
    return path
