"""Streamlit demo entry point. Run: streamlit run app/main.py"""
import sys
from pathlib import Path

import streamlit as st

# Make `src` importable when running from the repo root
sys.path.append(str(Path(__file__).resolve().parents[1]))

from src import config  # noqa: E402

st.set_page_config(page_title="BLACKOUT - BHL 2026", layout="wide")

st.title("BLACKOUT")
st.caption("BEST Hacking League 2026, kategoria AI")

st.info("Szkielet aplikacji działa. Logika zostanie dodana po zatwierdzeniu planu.")

with st.sidebar:
    st.header("Konfiguracja")
    st.write(f"Ollama: `{config.OLLAMA_URL}`")
    st.write(f"Model: `{config.OLLAMA_MODEL}`")
