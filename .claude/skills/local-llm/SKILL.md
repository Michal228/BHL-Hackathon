---
name: local-llm
description: How this project calls LLMs - local Ollama via HTTP (/api/chat) first, optional external API fallback with key from .env, and an on-disk response cache so the demo works without network. Use when adding, changing or debugging any LLM call, prompt, or AI-generated text in src/ or app/.
---

# Lokalny LLM (Ollama) z fallbackiem i cache

Structured output (JSON schema w `format`, `think: False` dla qwen3) i wywołania z agentów: patrz skill `multi-agent`.

## Zasady
- Całą komunikację z LLM trzymamy w **jednym module**: `src/llm.py`. Ani UI, ani inne moduły nie wołają HTTP bezpośrednio.
- Kolejność prób: **cache, potem Ollama, potem zewnętrzne API (jeśli jest klucz), potem tekst zastępczy.** Demo nigdy nie może rzucić wyjątku z powodu LLM.
- Konfiguracja pochodzi z `src/config.py`, czyli z `.env`: `OLLAMA_URL` (domyślnie `http://localhost:11434`), `OLLAMA_MODEL` (domyślnie `qwen3:8b`), `LLM_API_BASE_URL`, `LLM_API_MODEL`, `LLM_API_KEY`. Nowe zmienne dopisuj do `.env.example` bez wartości.
- Klucze nigdy nie trafiają do kodu, logów ani do cache.

## Ollama: wywołanie
```python
import requests

resp = requests.post(
    f"{config.OLLAMA_URL}/api/chat",
    json={
        "model": config.OLLAMA_MODEL,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "stream": False,
        "options": {"temperature": 0.2},
        # "format": "json",  # gdy chcemy JSON; potem json.loads + walidacja
    },
    timeout=60,
)
resp.raise_for_status()
text = resp.json()["message"]["content"]
```
- Sprawdzenie, czy Ollama działa: `GET {OLLAMA_URL}/api/tags` z timeoutem 2 s.
- Instalacja (człowiek): `curl -fsSL https://ollama.com/install.sh | sh`, potem `ollama pull <model>`. Model wybieramy mały (np. 3–8B), żeby działał na laptopie.

## Cache odpowiedzi
- Klucz to `sha256` z `model + system_prompt + user_prompt`. Plik: `cache/llm/<hash>.json` zawiera `{"model", "prompt", "response", "created_at"}`.
- `cache/` jest w `.gitignore`. Odpowiedzi, które mają zadziałać na demie, kopiujemy do `data/sample/llm_cache/` i ładujemy jako drugi poziom cache. Przed demem uruchom scenariusz demo raz z działającym LLM, żeby wypełnić cache.
- Przy błędzie nie zapisuj do cache tekstu zastępczego.

## Szkic interfejsu `src/llm.py`
```python
def ask(user_prompt: str, system_prompt: str = DEFAULT_SYSTEM, use_cache: bool = True) -> LLMResult:
    """Return LLMResult(text, source) where source in {"cache", "ollama", "api", "fallback"}."""
```
- UI pokazuje `source`, np. mały badge „offline / cache”. Na jury to plus: widać, że system działa bez sieci.
- Timeouty: Ollama 60 s, API 30 s. Bez ponawiania w pętli; najwyżej 1 retry.

## Prompty
- Prompty trzymamy jako stałe w `src/prompts.py` (wersjonowane w repo), nie w środku funkcji UI.
- Do LLM wysyłamy tylko potrzebny kontekst (np. zagregowane liczby, a nie cały DataFrame).
- Gdy wynik idzie dalej do kodu, prosimy o JSON (`"format": "json"`) i walidujemy. Przy złym JSON używamy fallbacku.
- Odpowiedzi dla użytkownika mają być po polsku: krótkie, konkretne, bez zmyślonych liczb (liczby podajemy w prompcie).

## Fallback na zewnętrzne API
- Tylko jeśli `LLM_API_KEY` jest ustawiony. Używaj publicznie dostępnego modelu i wpisz go do README („Źródła”).
- Brak klucza to nie błąd: przechodzimy po cichu do tekstu zastępczego.

## Checklist po zmianie
- [ ] Działa z włączoną Ollamą.
- [ ] Działa z wyłączoną Ollamą (cache lub fallback, bez tracebacka w UI).
- [ ] Nowy model lub API jest dopisany do README.
