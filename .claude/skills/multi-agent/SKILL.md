---
name: multi-agent
description: Architecture and coding rules for this project's multi-agent system - LangGraph 1.x graph with a coordinator plus up to 3-4 agents, local Ollama model (qwen3:8b) with API fallback and cache, Pydantic-typed agent inputs/outputs with structured JSON output, deterministic tools for anything computable, step logging streamed live to Streamlit, mermaid diagram, tests. Use when creating or changing agents, tools, the graph, src/llm.py, or the agent timeline in the Streamlit app.
---

# System wieloagentowy: LangGraph + Ollama

Sprawdzone 2026-12-05 na **langgraph 1.2.25**, langchain-core 1.9.1, pydantic 2.14 (w `requirements.txt`: `langgraph>=1.2,<2`).
Dokumentacja: https://docs.langchain.com/oss/python/langgraph/ oraz https://docs.ollama.com/api/chat.
Przy wątpliwościach co do API sprawdź zainstalowaną wersję (`inspect.signature`) albo dokumentację. Nie zgaduj z pamięci, bo API LangGraph zmieniało się między wersjami 0.x i 1.x.

## Zasady
1. **Koordynator + najwyżej 3–4 agentów.** Agent to rola, która potrzebuje języka lub rozumowania (np. interpretacja, plan działań, komunikat dla ludzi).
2. **Co da się policzyć kodem lub ML, to narzędzie (tool), a nie agent.** Tak traktujemy predykcję modelem, pobieranie danych, agregacje i reguły. Narzędzia to zwykłe funkcje w `src/tools/`, wołane przez węzeł **deterministycznie z kodu**. Tool-calling przez LLM stosujemy tylko wtedy, gdy wybór narzędzia naprawdę zależy od treści, bo mały model robi to zawodnie.
3. **Każdy agent ma schemat Pydantic na wejście i wyjście.** LLM zawsze zwraca JSON zgodny ze schematem wyjścia i przed użyciem walidujemy go przez `model_validate_json`.
4. **Limity:** `recursion_limit` w konfiguracji grafu, licznik `step` w stanie, timeout na każde wywołanie LLM i najwyżej 1 ponowienie przy złym JSON.
5. **Każdy krok jest logowany** jako event `{agent, phase, message, source, ms}`. To jest „co myśli system” w demie.
6. **Demo nie może się wywalić:** każdy agent ma `fallback()`, który zwraca sensowny domyślny Output, a cały graf da się odtworzyć z zapisanego przebiegu.

## Struktura
```
src/llm.py            klient: cache, Ollama, API, wyjątek (patrz skill local-llm)
src/prompts.py        system prompty agentów (stałe)
src/tools/<name>.py   funkcje deterministyczne / ML, bez LLM
src/agents/<name>.py  Input, Output (Pydantic), SYSTEM_PROMPT, run(), fallback(), node()
src/graph.py          State, budowa grafu, build_graph(), run_stream(); __main__ wypisuje mermaid
tests/                test_agents.py (każdy agent osobno), test_graph.py (cały przepływ)
```

## `src/llm.py`: structured output
```python
def ask_structured(system: str, user: str, schema: type[T]) -> tuple[T, str]:
    """Return (validated_model, source); source in {"cache","ollama","api"}. Raises LLMError."""
```
Wywołanie Ollamy (`POST {OLLAMA_URL}/api/chat`, sprawdzone w dokumentacji):
```python
payload = {
    "model": config.OLLAMA_MODEL,            # domyślnie "qwen3:8b"
    "messages": [{"role": "system", "content": system + "\nOdpowiedz JSON-em zgodnym ze schematem."},
                 {"role": "user", "content": user}],
    "format": schema.model_json_schema(),   # JSON schema -> wymuszony structured output
    "think": False,                          # qwen3 domyślnie "myśli": wolniej i mniej stabilny JSON
    "stream": False,
    "options": {"temperature": 0},
}
text = requests.post(url, json=payload, timeout=90).json()["message"]["content"]
result = schema.model_validate_json(text)
```
- Przy `ValidationError` robimy 1 retry z komunikatem błędu dopisanym do promptu, a potem fallback na API.
- Fallback API to endpoint zgodny z OpenAI (`LLM_API_BASE_URL`, `LLM_API_MODEL`, `LLM_API_KEY` w `.env`), `response_format={"type": "json_object"}` i ta sama walidacja Pydantic.
- Cache: klucz to `sha256(model + system + user + schema_name)`. Zapisujemy tylko poprawnie zwalidowane odpowiedzi.

## Szablon agenta (`src/agents/<name>.py`)
```python
class AnalystInput(BaseModel):
    region: str
    forecast: dict[str, float]          # wynik narzędzia, nie LLM

class AnalystOutput(BaseModel):
    risk_level: Literal["low", "medium", "high"]
    reasons: list[str] = Field(max_length=5)

def run(inp: AnalystInput) -> tuple[AnalystOutput, str]:
    try:
        return llm.ask_structured(prompts.ANALYST, inp.model_dump_json(), AnalystOutput)
    except LLMError:
        return fallback(inp), "fallback"

def fallback(inp: AnalystInput) -> AnalystOutput: ...   # reguła progowa, bez LLM

def node(state: State) -> dict:                          # adapter LangGraph
    emit("analyst", "start", "Oceniam ryzyko...")
    out, source = run(AnalystInput(...from state...))
    emit("analyst", "done", f"Ryzyko: {out.risk_level}", source=source)
    return {"analysis": out.model_dump(), "steps": [...]}
```
`run()` nic nie wie o LangGraph, więc łatwo go testować. `node()` tylko mapuje stan.

## Graf (`src/graph.py`): API sprawdzone na 1.2.25
```python
import operator
from typing import Annotated, TypedDict
from langgraph.graph import StateGraph, START, END
from langgraph.config import get_stream_writer
from langgraph.errors import GraphRecursionError

class State(TypedDict, total=False):
    query: str
    analysis: dict
    step: int
    steps: Annotated[list[dict], operator.add]   # reducer: logi się dopisują, nie nadpisują

def emit(agent, phase, message, **extra):
    get_stream_writer()({"agent": agent, "phase": phase, "message": message, **extra})

def build_graph():
    g = StateGraph(State)
    g.add_node("coordinator", coordinator.node)
    g.add_node("analyst", analyst.node)
    g.add_edge(START, "coordinator")
    g.add_conditional_edges("coordinator", route, {"analyst": "analyst", "end": END})
    g.add_edge("analyst", "coordinator")
    return g.compile()
```
- Routing koordynatora najlepiej robić **w kodzie** (stała kolejność lub reguły na stanie). Jeśli decyduje LLM, to wyłącznie przez schemat z polem `next: Literal[...]`, a `route()` i tak przerywa przy `step >= MAX_STEPS`.
- Streaming dla UI: `graph.stream(inp, {"recursion_limit": 25}, stream_mode=["updates", "custom"], version="v2")`. Każdy chunk to `{"type": "updates"|"custom", "ns": (), "data": ...}`. Format `v2` wymaga LangGraph 1.1+.
- `GraphRecursionError` łapiemy i pokazujemy w UI jako „przerwano po N krokach”, a nie jako traceback.

## Streamlit: przebieg na żywo
```python
@st.cache_resource
def get_graph(): return build_graph()          # nie kompiluj przy każdym rerunie

with st.status("Agenci pracują...", expanded=True) as status:
    for chunk in get_graph().stream(inp, cfg, stream_mode=["updates", "custom"], version="v2"):
        if chunk["type"] == "custom":
            e = chunk["data"]; st.write(f"**{e['agent']}**: {e['message']}  `{e.get('source','')}`")
    status.update(label="Gotowe", state="complete")
```
- Ikona lub kolor dla każdego agenta oraz badge źródła (`ollama` / `cache` / `fallback`): jury widzi współpracę i tryb offline.
- Zapisz ostatni udany przebieg (lista eventów + wynik) do `data/sample/demo_run.json`. Przycisk „odtwórz” pokazuje go bez LLM.

## Diagram do README / prezentacji
`python -m src.graph` wypisuje `build_graph().get_graph().draw_mermaid()`. Wklej wynik do README w bloku ```` ```mermaid ````. GitHub renderuje go automatycznie. Po każdej zmianie grafu odśwież diagram.

## Testy (pytest)
- `tests/test_agents.py`: każdy agent osobno. `monkeypatch` podmienia `llm.ask_structured` na fake'a zwracającego gotowy Output. Testujemy `run()` na przykładowym wejściu oraz `fallback()` przy `LLMError`.
- `tests/test_graph.py`: cały przepływ z fake LLM. Sprawdzamy, że graf dochodzi do END, `steps` zawiera każdego agenta, a limit kroków działa.
- Opcjonalnie test z prawdziwą Ollamą: `pytest.mark.skipif`, gdy `GET /api/tags` nie odpowiada.
- Uruchomienie: `.venv/bin/python -m pytest -q`.

## Pułapki
- qwen3 bez `"think": False` zwraca myślenie w `message.thinking` i działa wolniej. Przy `format` schemat i tak obowiązuje w `content`.
- Pierwsze wywołanie ładuje model (kilka do kilkudziesięciu sekund), więc przed demem zrób rozgrzewkę. `keep_alive: "30m"` trzyma model w pamięci.
- Nie przekazuj do LLM całych DataFrame'ów, tylko zagregowane liczby z narzędzi.
- Nowe modele i biblioteki (LangGraph: MIT, Qwen3: Apache 2.0) wpisz do README w sekcji „Źródła”.
