"""Print the two SEDNO entries (help point + operator) to merge into JetBrains Air's acp.json."""

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROLES = {
    "SEDNO Węzeł": None,
    "SEDNO Dyspozytor": "OPER",
}


def default_python() -> Path:
    for candidate in (ROOT / ".venv" / "bin" / "python", ROOT / ".venv" / "Scripts" / "python.exe"):
        if candidate.is_file():
            return candidate
    return Path(sys.executable)


def generate(python: Path) -> dict:
    # Keep the virtual environment path even when its executable is a symlink.
    executable = str(python.absolute())
    agents = {}
    for name, role in ROLES.items():
        env = {"PYTHONPATH": str(ROOT)}
        if role:
            env["SEDNO_ROLA"] = role
        for key in ("SEDNO_CONFIG", "SEDNO_VAR", "SEDNO_WEZEL", "SEDNO_MODEL", "SEDNO_OLLAMA"):
            if value := os.getenv(key):
                env[key] = str(Path(value).absolute()) if key in ("SEDNO_CONFIG", "SEDNO_VAR") else value
        agents[name] = {
            "command": executable,
            "args": ["-m", "sedno.hq.air_launcher" if role else "sedno.hq.node_launcher"],
            "env": env,
            "use_idea_mcp": False,
            "use_custom_mcp": False,
        }
    return {"agent_servers": agents}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python", type=Path, default=default_python(),
                        help="Interpreter agenta; domyślnie .venv, jeśli istnieje")
    args = parser.parse_args()
    if not args.python.is_file():
        parser.error("Podaj ścieżkę do interpretera Python.")
    # ASCII escapes are valid JSON and work under any Windows console code page.
    print(json.dumps(generate(args.python), indent=2))


if __name__ == "__main__":
    main()
