---
name: demo-check
description: Pre-demo gate for the hackathon Streamlit app - installs check, starts the app, runs a headless Playwright smoke test (page loads, no Streamlit exceptions, screenshot), verifies offline/LLM fallbacks and README. Use when the user asks to check if the demo works, before a demo/jury test, or before the 12:00 deadline.
disable-model-invocation: true
---

# Demo check

Cel: upewnić się, że jury przy stole zobaczy działające demo. Nie naprawiaj niczego po cichu. Najpierw raport, potem poprawki po akceptacji (chyba że user prosi o naprawę od razu). **Żadnych komend git.**

## 1. Środowisko
```bash
.venv/bin/python -c "import sys; print(sys.version)"
uv pip install --python .venv/bin/python -r requirements.txt --dry-run   # czy wszystko zainstalowane
```
- Każdy import z `src/` i `app/` jest w `requirements.txt`.
- `.env.example` zawiera wszystkie zmienne używane w `src/config.py` (bez wartości).

## 2. Smoke test UI (Playwright, headless)
```bash
.venv/bin/python .claude/skills/demo-check/smoke_test.py            # startuje app na porcie 8599
.venv/bin/python .claude/skills/demo-check/smoke_test.py --url http://localhost:8501   # już działająca app
```
Skrypt:
- uruchamia `streamlit run app/main.py --server.headless true`;
- czeka na `/_stcore/health` i wyrenderowanie strony;
- szuka elementów `stException` i komunikatów o błędach;
- robi zrzut do `cache/demo_check.png`. **Obejrzyj go** (Read na PNG).
- Kod wyjścia 0 oznacza OK, 1 oznacza problem (szczegóły na stdout).

Jeśli app ma wiele stron lub zakładek albo kluczowe przyciski, dopisz w skrypcie kroki w `SCENARIO` (kliknięcie, sprawdzenie tekstu). Szczegóły Playwrighta są w skillu `webapp-testing`.

## 3. Tryb offline / fallbacki
- Wyłącz Ollamę lub ustaw `OLLAMA_URL=http://localhost:1` i uruchom smoke test. UI nie może pokazać tracebacka, ma się pojawić cache lub tekst zastępczy.
- Sprawdź, że dane demo są lokalnie (`data/` lub `data/sample/`) i app nie pobiera ich z sieci przy starcie.
- Odpowiedzi LLM dla scenariusza demo są w cache (patrz skill `local-llm`).

## 4. Treść
- README: problem, rozwiązanie, jak uruchomić (kroki działają na czystym klonie), architektura, **Źródła** (każde źródło danych i model z licencją).
- Brak sekretów w repo: `grep -rnE "(api[_-]?key|token|secret)\s*=\s*['\"][^'\"]+" src app` ma zwracać pusto.
- W UI nie ma „TODO”, „lorem”, angielskich placeholderów ani martwych przycisków na ścieżce demo.

## 5. Raport
Tabela `| krok | wynik (OK/PROBLEM) | szczegóły |`, lista problemów od najpoważniejszego, dokładne komendy uruchomienia demo i ścieżka do zrzutu ekranu.
