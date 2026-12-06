# SEDNO — offline wezwania ratunkowe

Projekt na BEST Hacking League 2026: Mikołaj Grzegorzewski, Michał Jóźwik, Konrad Orlikowski, Roman Pirshtuk.

## Problem i rozwiązanie

Podczas awarii łączności chaotyczne wezwanie musi dotrzeć do ratowników przy małej przepustowości. Docelowy przepływ SEDNO: lokalny LLM skraca wypowiedź, niezależny LLM sprawdza zachowanie faktów, kod arytmetyczny kompresuje zatwierdzony tekst, a centrala i służby odpowiadają tą samą drogą. Gdy skrót nie przejdzie kontroli po dwóch rundach, pozostaje oryginał. Priorytet należy do operatora centrali.

Repozytorium zawiera lokalny prototyp kompresji, agentów ACP, centralę, symulator eteru i ekran demonstracyjny. Szczegóły danych i ograniczenia licencji opisuje [DATA.md](DATA.md).

## Demo w JetBrains Air (bez mikrofonu)

`SEDNO Węzeł` przyjmuje wpisane wezwanie, uruchamia Skracacza i Weryfikatora, pokazuje fakty oraz statystyki i pyta o zgodę na wysyłkę. `SEDNO Dyspozytor` odbiera je przez lokalny symulator eteru, proponuje priorytet i służby, pozwala zmienić decyzję i wysyła zatwierdzoną odpowiedź przez ten sam pipeline. Dyspozytor uruchamia eter i API centrali we własnym procesie Air; Węzeł może być otwarty wcześniej. Oba procesy próbują uruchomić lokalną Ollamę, jeśli nie działa. Model `qwen3:4b-internal` musi być już dostępny lokalnie.

1. Uruchom `.venv/bin/python scripts/gen_acp_json.py` i wklej wynik do **Manage Agents → Edit acp.json** w Air. Zrestartuj Air. Generator wpisuje ścieżki z bieżącego repozytorium; `--python` wskazuje inny interpreter.
2. Otwórz `SEDNO Dyspozytor`, potem `SEDNO Węzeł`. W Węźle wpisz wezwanie z adresem i zatwierdź nadanie.
3. W Dyspozytorze otwórz zgłoszenie (`otwórz 1`), zatwierdź priorytet i służby, potem napisz np. `odpowiedz jako pogotowie: karetka za 12 minut`. Węzeł odbierze odpowiedź automatycznie.

Nowe zgłoszenia i odpowiedzi są wysyłane do Air jako powiadomienia ACP poza turą, gdy klient ogłasza obsługę `session.notices`. W innych wersjach klienta agent próbuje wysłać wiadomość ACP; `/nowe` i `/odpowiedzi` pozostają dostępne. Pokazywanie powiadomień poza turą zależy od wersji Air i wymaga sprawdzenia w tej instalacji. Bez mikrofonu nie uruchamia się Whisper ani bramka audio.
W Dyspozytorze LLM z `think=false` wybiera narzędzie przez ograniczony schemat JSON dla swobodnych próśb, np. „pokaż kolejkę” → `kolejka()` i „czy są nowe zdarzenia?” → `nowe()`. Air pokazuje wybór modelu oraz wykonanie narzędzia ACP; dane pochodzą z lokalnej bazy. Polecenia ze slashem są skrótami, a parser regułowy działa awaryjnie przy niedostępnej Ollamie. Odczyt kolejki pokazuje jeden wiersz na zgłoszenie, a historii zdarzeń szukaj pod `/nowe`.

## Demo z nagrywaniem głosu

Na Macu potrzebne są `whisper-cli`, `ffmpeg` i `ffprobe`. Jeśli model Ollama nie jest jeszcze zainstalowany, przygotuj go jednorazowo:

```bash
ollama pull qwen3:4b
ollama cp qwen3:4b qwen3:4b-internal
```

Ekran i endpoint audio uruchamia jedna komenda:

```bash
.venv/bin/python -m streamlit run app/sala.py --server.port 8502
```

Ekran sam uruchamia lokalny gateway API i Ollamę. Aplikacja używa **jednego adresu API** `127.0.0.1:8093`: `POST /api/transcribe` obsługuje Whisper, a `POST /api/chat` i `GET /api/tags` są przekazywane do Ollamy. Sam proces Ollama używa wewnętrznie `127.0.0.1:11434`; gateway jest jedynym adresem API używanym przez ekran. Przy pierwszym uruchomieniu pobiera model Whisper `ggml-small.bin` (488 MB) z [repozytorium whisper.cpp](https://huggingface.co/ggerganov/whisper.cpp/blob/main/ggml-small.bin) do `resources/` i sprawdza jego SHA-256. Plik jest ignorowany przez Git. Kolejne uruchomienia działają bez internetu; można też wskazać istniejący model przez `SEDNO_WHISPER_MODEL`. Otwórz `http://127.0.0.1:8502`. W telefonie mikrofon nagrywa głos, a rozpoznany tekst trafia do edytowalnego pola. Przycisk **Wyślij** uruchamia dotychczasowy Skracacz, Weryfikator i podgląd; osobne potwierdzenie wysyła pakiet do centrali. Endpoint można sprawdzić przez `GET http://127.0.0.1:8093/health`. Audio jest przetwarzane w katalogu tymczasowym i usuwane po rozpoznaniu.

## Dane

- `data/emergency_50_en.jsonl`: 50 wybranych angielskich wiadomości ze zbioru Disaster Response Messages; plik pozostaje ignorowany przez Git ze względu na nieustaloną licencję źródła.
- `data/pl_wezwania.jsonl`: 50 polskich tłumaczeń, każda z ręczną listą `fakty`.
- `data/pl_wezwania_telefon.jsonl`: 50 syntetycznych, rozwiniętych wypowiedzi telefonicznych o tych samych ID.
- `data/fakty_50.jsonl`: same listy faktów do przeglądu i ewaluacji.

## Uruchomienie części D

Wymagany jest Python 3.11+. Skrypty części D używają biblioteki standardowej.

```bash
python3 scripts/build_corpus.py
python3 scripts/train_ac_model.py
python3 -m eval.eval
python3 -m panel.app --port 8070
```

Otwórz `http://127.0.0.1:8070`. Skrót: `bash scripts/run_demo.sh`. Panel czyta `eval/results/summary.json` co 3 sekundy i pokazuje **zmierzone/50**, ostatni tekst, fakty, redukcję bajtów i wyścig na tym samym budżecie LoRa. Wyścig używa wzoru czasu nadawania SF12/BW125/CR4/5, ramek do 51 B i 36 sekund nadawania na godzinę przy duty cycle 1%; bez ACK i strat.

`python3 -m eval.slepy_test prepare` przygotowuje ślepy formularz dla dwóch odbiorców. Wynik powstaje dopiero po ręcznym porównaniu ich odpowiedzi: `python3 -m eval.slepy_test score --verdicts eval/results/blind_verdicts.jsonl`.

## Prototyp lokalnej transmisji

`python3 -m sedno.local_demo batch` uruchamia nadawcę na `127.0.0.1:8091` i odbiorcę na `127.0.0.1:8092`, koduje 50 pełnych wypowiedzi, dekoduje pakiety i porównuje tekst znak w znak. Wynik zapisuje się w `eval/results/local_compression.json`. `--llm` uruchamia lokalny Skracacz i Weryfikator przez Ollama przed kodowaniem, a `--limit N` ogranicza liczbę wywołań; ta ścieżka jest powolna i wynik zapisuje się osobno w `local_llm_compression.json`. Można też uruchomić dwa procesy: `python3 -m sedno.local_demo receiver` i `python3 -m sedno.local_demo sender`, a następnie POST JSON `{"text":"...","shrink":false}` na port 8091.

Pakiet prototypu ma 9-bajtowy nagłówek, strumień arytmetyczny i CRC-32 (4 B). Narzut HTTP nie jest liczony jako rozmiar pakietu. To inny format niż planowany pakiet radiowy z CRC-8. Kodowanie bajtowe jest odwracalne; `lossless` w wynikach oznacza dokładność dekodowania wysłanego tekstu, a nie niezależny dowód zgodności skrótu z oryginałem.

## Zmierzone wyniki

Model `static-byte-v1` z `resources/ac_model.json` ma 256 częstości bajtów UTF-8 z pierwszych 40 polskich tłumaczeń i dostępnych zweryfikowanych skrótów. To nie jest model LLM ani docelowy model słów i bigramów. Na 50 rozwiniętych wypowiedziach: **12 649 → 8563 B** (32,30% mniej), wszystkie zdekodowane dokładnie. Na 10 odłożonych wiadomościach: **2507 → 1698 B** (32,27% mniej), bez błędów dekodowania.

Istniejący pomiar LLM obejmuje **5 z 50** wiadomości: 1319 → 554 B pakietów (58,00% mniej), 4 skróty przyjęte w rundzie 1 i 1 oryginał po odrzuceniu. To próbka o małym pokryciu, nie wynik całego zbioru; ponadto wewnętrzny Weryfikator LLM może się mylić. Liczby w panelu pochodzą z plików pomiarowych i są aktualizowane po ponownym uruchomieniu `python3 -m eval.eval`.

Testy: `python3 -m pytest -q tests/test_local_codec.py tests/test_shrink.py`.

## Źródła

- [Disaster Response Messages](https://huggingface.co/datasets/community-datasets/disaster_response_messages), pierwotnie Appen; licencja na stronie Hugging Face: `unknown`.
- [Dokumentacja API Ollama](https://docs.ollama.com/api/chat); lokalny model używany do demo: `qwen3:4b-internal` (lokalny tag modelu `qwen3:4b`).
- [Whisper](https://github.com/openai/whisper) i [whisper.cpp](https://github.com/ggml-org/whisper.cpp); lokalny, wielojęzyczny model `ggml-small.bin` do rozpoznawania mowy.
- Wzór czasu nadawania LoRa: [Semtech SX1276/77/78/79 datasheet](https://www.semtech.com/products/wireless-rf/lora-connect/sx1276).
