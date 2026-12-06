"""Shortcut: streamlit run app/main.py opens the SEDNO demo screen (app/sala.py)."""
import runpy
from pathlib import Path

runpy.run_path(str(Path(__file__).resolve().parent / "sala.py"), run_name="__main__")
