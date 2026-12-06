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

### Graf agentów SEDNO (LangGraph, `sedno/agents/graph.py`)
Skracacz i Weryfikator „fakty” pracują równolegle (Weryfikator nie widzi wariantów). Porównanie robi LLM,
a wybór najkrótszego zgodnego wariantu robi kod. Gdy nic nie przejdzie, następuje runda 2 („poprawka”).
Gdy i to zawiedzie albo LLM nie działa, wysyłamy oryginał (N2).
Diagram odświeżysz poleceniem `.venv/bin/python -m sedno.agents.graph`.

```mermaid
graph TD;
	__start__([start]) --> skracacz;
	__start__ --> fakty;
	skracacz --> porownanie;
	fakty --> porownanie;
	poprawka --> porownanie;
	porownanie --> wybor;
	wybor -. koniec .-> __end__([koniec]);
	wybor -. runda 2 .-> poprawka;
	wybor -. nic nie przeszło / LLM niedostępny .-> oryginal;
	oryginal --> __end__;
```

Podgląd pracy agentów na żywo: `.venv/bin/streamlit run app/agents_live.py`. Graf jest narysowany w React Flow
(`streamlit-flow-component`), więc można go przybliżać, przesuwać, przeciągać węzły i klikać w nie. Pracujący agent
świeci na pomarańczowo i widać tekst, który model właśnie pisze (strumień tokenów), a także czas i liczbę tokenów.
Po krawędziach płyną animowane kreski, a podpisy mówią, co przekazano („3 warianty”, „5 faktów”, „✓ ✓ ✗”).
Po zakończeniu dostępne są suwak „Krok” (cofanie przebiegu), szczegóły każdego węzła, karta statystyk
oraz przycisk 📼, który odtwarza ostatni przebieg bez LLM.

## Narzędzia dla agentów AI (`.claude/skills/`)
Skille są w jednej kopii w `.claude/skills/` (Claude Code). Codex czyta je przez symlinki w `.agents/skills/`,
a zasady projektu przez `AGENTS.md` (symlink do `CLAUDE.md`). Na Windowsie bez WSL symlinki wymagają
`git config core.symlinks true` i trybu dewelopera.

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
- Qwen3 4B (`qwen3:4b`, domyślny w SEDNO) i Qwen3 1.7B (`qwen3:1.7b`, szybszy na CPU) przez Ollama: https://ollama.com/library/qwen3 (Apache 2.0)

### Narzędzia
- LangGraph: https://github.com/langchain-ai/langgraph (MIT)
- streamlit-flow-component (React Flow w Streamlit): https://github.com/dkapur17/streamlit-flow (MIT według repozytorium, do potwierdzenia); React Flow: https://github.com/xyflow/xyflow (MIT)
- Ollama: https://github.com/ollama/ollama (MIT)
- anthropics/skills, `webapp-testing`: https://github.com/anthropics/skills (Apache 2.0)
