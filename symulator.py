"""Shortcut: .venv/bin/streamlit run symulator.py  (the app lives in sedno/node/symulator.py)."""
import runpy
from pathlib import Path

runpy.run_path(str(Path(__file__).resolve().parent / "sedno" / "node" / "symulator.py"), run_name="__main__")
