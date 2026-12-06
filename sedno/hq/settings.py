"""Resolve the existing SEDNO configuration for headquarters processes."""

from sedno.common.arith import configure_model
from sedno.common.llm import ROOT, VAR, config


def api_address() -> tuple[str, int]:
    host, _, port = str(config().get("sztab_api", ":8090")).rpartition(":")
    if host not in ("", "localhost", "127.0.0.1"):
        raise ValueError("sztab_api musi wskazywać na 127.0.0.1.")
    return "127.0.0.1", int(port)


def ether_port(endpoint: str) -> int:
    defaults = {"wezel": 7001, "sztab": 7002}
    return int(config().get("eter", {}).get(f"port_{endpoint}", defaults[endpoint]))


def configure_codec() -> None:
    cfg = config()
    if not cfg.get("ac_model_sha"):
        raise ValueError("Brak ac_model_sha w konfiguracji.")
    configure_model(ROOT / cfg.get("ac_model", "resources/ac_model.json"), cfg["ac_model_sha"])


def database_path():
    return VAR / "hq" / "sedno.sqlite3"
