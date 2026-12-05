# Projekt: BEST Hacking League 2026, kategoria AI, temat: BLACKOUT

## Kontekst
- 24-godzinny hackathon: kodujemy od sob 12:00 do ndz 12:00. Liczy się stan repo o 12:00.
- Jury najpierw testuje demo przy stole, potem finaliści mają 5 min prezentacji.
- Priorytet: DZIAŁAJĄCE DEMO, nie idealny kod. Najpierw prosta wersja od początku do końca, potem ulepszenia.

## GIT: NIE RUSZAJ
- NIGDY nie uruchamiaj żadnych komend git (commit, push, pull, checkout, branch, merge, rebase, reset, stash, restore, clean, add).
- Gitem zarządza wyłącznie człowiek.
- Po skończeniu zadania podaj: listę zmienionych plików + proponowany commit message (konwencja: feat:/fix:/chore:/docs:).
- Nie usuwaj ani nie nadpisuj plików, których nie dotyczyło zadanie.

## Stack
- Python 3.11+, środowisko w .venv, zależności w requirements.txt (dopisuj każdą nową bibliotekę).
- Dane / ML: pandas, scikit-learn, LightGBM/XGBoost, statsmodels.
- LLM: lokalnie przez Ollama (http://localhost:11434), opcjonalnie API; klucze tylko w .env, nigdy w kodzie. Aktualizuj .env.example (bez wartości).
- Architektura wieloagentowa: LangGraph + Ollama (qwen3:8b), szczegóły w skillu multi-agent.
- Demo: Streamlit (+ Folium/pydeck do map, Plotly do wykresów).
- Struktura: src/ (logika), app/ (Streamlit), data/ (lokalne dane, w .gitignore), notebooks/ (tylko eksperymenty), tests/ (pytest).

## Zasady regulaminu
- Tylko publicznie dostępne modele, biblioteki open-source i publiczne dane, z poszanowaniem licencji.
- Żadnego kopiowania gotowych, niepublicznych rozwiązań.
- Każde źródło danych i model wpisuj do README (sekcja "Źródła").

## Styl pracy
- Odpowiadaj po polsku, kod i nazwy w kodzie po angielsku.
- Zanim zaczniesz większą zmianę: krótki plan w 3–5 punktach, potem implementacja.
- Kod ma być prosty i czytelny. Cały zespół musi umieć go wytłumaczyć jury.
- Obsługuj błędy tak, żeby demo nie wywaliło się na żywo (fallback na dane przykładowe / cache odpowiedzi LLM).
- Po każdej większej zmianie podaj, jak to uruchomić i przetestować.
- Na bieżąco aktualizuj README.md: opis problemu, rozwiązanie, jak uruchomić, architektura, źródła.
