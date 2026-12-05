# BHL-Hackathon
1) Mikołaj Grzegorzewski
2) Michał Jóźwik
3) Konrad Orlikowski
4) Roman Pirshtuk
# BLACKOUT (BEST Hacking League 2026, kategoria AI)

## Problem
_TODO: opis problemu._

## Rozwiązanie
_TODO: co budujemy, dla kogo i po co._

## Jak uruchomić
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # opcjonalnie uzupełnij wartości
streamlit run app/main.py
```

Bez `python3-venv` (np. świeży Ubuntu/WSL) można użyć `uv`:
```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt
.venv/bin/streamlit run app/main.py
```

## Architektura
```
src/        logika (dane, model, LLM)
app/        demo w Streamlit
data/       dane lokalne (poza repo)
notebooks/  eksperymenty
tests/      testy (pytest)
```

### Graf agentów
_TODO: wkleić wynik `python -m src.graph` (mermaid)._

## Narzędzia dla agentów AI (`.claude/skills/`)
- `blackout-context`: wiedza domenowa (KSE/PSE, źródła danych, zasada offline-first).
- `multi-agent`: architektura LangGraph + Ollama, schematy Pydantic, streaming kroków do UI, testy.
- `local-llm`: jak wołamy Ollamę, fallback na API, cache odpowiedzi.
- `demo-check`: test przed demem: `.venv/bin/python .claude/skills/demo-check/smoke_test.py`
  (wymaga `playwright install chromium`).
- `webapp-testing`: skill Anthropic (Apache 2.0, licencja w folderze skilla).
- `developing-with-streamlit`: skill dołączony do Streamlit, nie jest w repo; każdy instaluje go u siebie:
  `.venv/bin/streamlit skills --yes`.

## Źródła
### Dane (planowane, do potwierdzenia)
- PSE: API raportów, https://api.raporty.pse.pl/api/ (dane publiczne)
- Open-Meteo: https://open-meteo.com (CC BY 4.0)

### Modele
- Qwen3 8B (`qwen3:8b`) przez Ollama: https://ollama.com/library/qwen3 (Apache 2.0)

### Narzędzia
- LangGraph: https://github.com/langchain-ai/langgraph (MIT)
- Ollama: https://github.com/ollama/ollama (MIT)
- anthropics/skills, `webapp-testing`: https://github.com/anthropics/skills (Apache 2.0)
