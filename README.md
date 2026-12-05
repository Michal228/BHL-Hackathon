# SEDNO — offline wezwania ratunkowe

Projekt na BEST Hacking League 2026: Mikołaj Grzegorzewski, Michał Jóźwik, Konrad Orlikowski, Roman Pirshtuk.

## Problem i rozwiązanie

Podczas awarii łączności chaotyczne wezwanie musi dotrzeć do ratowników przy małej przepustowości. Docelowy przepływ SEDNO: lokalny LLM skraca wypowiedź, niezależny LLM sprawdza zachowanie faktów, kod arytmetyczny kompresuje zatwierdzony tekst, a centrala i służby odpowiadają tą samą drogą. Gdy skrót nie przejdzie kontroli po dwóch rundach, pozostaje oryginał. Priorytet należy do operatora centrali.

Ten checkout ma gotowy **lokalny prototyp kompresji** i część D: dane, korpus, statystyki, panel oraz narzędzia ewaluacji. Nie zawiera jeszcze pełnej integracji ACP, centrali ani fizycznego łącza. Szczegóły danych i ograniczenia licencji opisuje [DATA.md](DATA.md).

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
- [Dokumentacja API Ollama](https://docs.ollama.com/api/chat); lokalny model dostępny w środowisku testowym: `qwen3.5:4b-q4_K_M`.
- Wzór czasu nadawania LoRa: [Semtech SX1276/77/78/79 datasheet](https://www.semtech.com/products/wireless-rf/lora-connect/sx1276).
