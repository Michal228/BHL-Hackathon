# Dane do prób SEDNO

## 50 wiadomości alarmowych

Plik `data/emergency_50_en.jsonl` zawiera 50 wybranych wiadomości z części `train` zbioru [Disaster Response Messages](https://huggingface.co/datasets/community-datasets/disaster_response_messages). Każdy rekord zachowuje angielską treść `text`, identyfikator, numer wiersza źródła i wybrane etykiety oryginalnego zbioru. Tekstów nie poprawiano ani nie uzupełniano; błędy, niepewność i brak lokalizacji pozostają częścią danych testowych.

Dobór był ręczny spośród bezpośrednich wiadomości oznaczonych jako związane z katastrofą (`genre=direct`, `related=1`, `PII=0`), z naciskiem na prośby o ratunek, pomoc medyczną, pożary oraz pilne braki wody i żywności. Etykiety zbioru pomagały znaleźć kandydatów, ale same nie oznaczają priorytetu wezwania. Ten wybór nie jest losową ani reprezentatywną próbką, więc wyników ewaluacji na nim nie należy uogólniać na cały zbiór.

Na stronie zbioru licencja jest oznaczona jako **unknown**. Przed publicznym rozpowszechnianiem kopii wiadomości trzeba wyjaśnić warunki wykorzystania u dostawcy danych. Plik w `data/` jest domyślnie ignorowany przez repozytorium. Zbiór zawiera tłumaczenia na angielski wiadomości z różnych katastrof; karta ostrzega, że tłumaczenia mogą nie oddawać dokładnie pierwotnego znaczenia.

Ręczne polskie tłumaczenia tych samych 50 wiadomości znajdują się w `data/pl_wezwania.jsonl`. Rozwinięte monologi w stylu rozmowy telefonicznej są w `data/pl_wezwania_telefon.jsonl`. Rekordy łączą się przez `id`. Wersje telefoniczne to **syntetyczne symulacje mowy**, a nie autentyczne nagrania ani transkrypcje: dodają wahania, powtórzenia, emocje i prośby bez zamierzonej zmiany faktów. Powstały ręcznie, więc przed użyciem jako wzorzec należy je przejrzeć. Adnotacje redakcyjne ze źródła, takie jak brak lokalizacji na mapie lub urwanie wiadomości, nie są wypowiadane przez rozmówcę.

## Fakty i podział do ewaluacji

`data/fakty_50.jsonl` zawiera ręcznie przygotowane listy faktów dla 50 wiadomości. Te same listy są w polu `fakty` pliku `data/pl_wezwania.jsonl`; nie pochodzą z modelu. Trzeba je jeszcze poddać niezależnemu przeglądowi przed traktowaniem jako złoty standard, zwłaszcza w niejednoznacznych źródłach. Pierwszych 40 ID tworzy zbiór treningowy, a ostatnich 10 pozostaje odłożonych. `scripts/build_corpus.py` dopisuje tylko skróty z pomiaru oznaczone jako zweryfikowane i pochodzące z pierwszych 40 ID; nie miesza tekstów odłożonych z korpusem treningowym.

`resources/ac_model_v1.json` to model kodera arytmetycznego używany przez węzeł i centralę (`ac_model` i `ac_model_sha` w `config.yaml`). Zawiera słowa, bigramy i kontekst bajtów wytrenowane na korpusie `data/korpus/train.txt` (`eval/kompresja.py`, format w [docs/ac_model_format.md](docs/ac_model_format.md)). Teksty testowe porównania koderów są rozłączne z korpusem. Starszy model `resources/ac_model.json` (`static-byte-v1`, 256 częstości bajtów) obsługuje tylko prototyp `sedno.local_demo` i panel pomiarów. Wyniki obu modeli i wynik LLM są raportowane osobno.

## Ślepy test

`python3 -m eval.slepy_test prepare` tworzy przemieszane przypadki z oryginału i skrótu oraz osobny klucz. Odbiorcy odpowiadają na sześć pytań, nie widząc klucza. Dopiero po zebraniu odpowiedzi recenzent porównuje pary i przygotowuje `blind_verdicts.jsonl` z sześcioma wartościami logicznymi `equivalent` na ID. `python3 -m eval.slepy_test score` liczy wynik z tych werdyktów. Bez zebranych odpowiedzi wynik ślepego testu nie jest podawany.

## Ewaluacja Skracacza i Weryfikatora na Disaster Response (`eval/dr_eval.py`)

Zestaw ma 200 wiadomości:
- 50 ręcznych polskich tłumaczeń z faktami wzorcowymi, opisanych wyżej (`zrodlo: reczne`); pierwsze 40
  służą też do strojenia promptów i trenowania kodera, ostatnie 10 są odłożone;
- 150 wiadomości wylosowanych (ziarno 0) z części `test` zbioru spośród `genre=direct`, `request=1`,
  `related=1`, `PII=0` o długości 40–320 znaków (`zrodlo: maszynowe`). Przetłumaczył je na polski lokalny
  model (`qwen3:4b-instruct`), więc tłumaczenia są **maszynowe** i miejscami toporne. Wszystkie 150 są
  odłożone: nie służyły do strojenia promptów ani trenowania kodera.

Wersje wejścia: `czysta` (tekst), `telefon` (monologi z `pl_wezwania_telefon.jsonl`, tylko 50 ręcznych),
`szum` (deterministyczne zaszumienie: brak polskich znaków w ok. 60% słów, przestawione litery w ok. 10%,
bez interpunkcji) oraz `en` (oryginalna angielska treść, bez tłumaczenia).

Licencja źródła jest na karcie zbioru oznaczona jako **unknown**, a strona źródłowa Appen nie jest już
dostępna. Dlatego surowe pliki zbioru, tłumaczenia maszynowe i wyniki per wiadomość zostają lokalnie w
`var/dr/` (poza repozytorium). Do repozytorium trafiają tylko zagregowane liczby
(`eval/results/dr_summary.json`, `eval/results/kompresja_porownanie.json`).
