# Dane do prób SEDNO

## 50 wiadomości alarmowych

Plik `data/emergency_50_en.jsonl` zawiera 50 wybranych wiadomości z części `train` zbioru [Disaster Response Messages](https://huggingface.co/datasets/community-datasets/disaster_response_messages). Każdy rekord zachowuje angielską treść `text`, identyfikator, numer wiersza źródła i wybrane etykiety oryginalnego zbioru. Tekstów nie poprawiano ani nie uzupełniano; błędy, niepewność i brak lokalizacji pozostają częścią danych testowych.

Dobór był ręczny spośród bezpośrednich wiadomości oznaczonych jako związane z katastrofą (`genre=direct`, `related=1`, `PII=0`), z naciskiem na prośby o ratunek, pomoc medyczną, pożary oraz pilne braki wody i żywności. Etykiety zbioru pomagały znaleźć kandydatów, ale same nie oznaczają priorytetu wezwania. Ten wybór nie jest losową ani reprezentatywną próbką, więc wyników ewaluacji na nim nie należy uogólniać na cały zbiór.

Na stronie zbioru licencja jest oznaczona jako **unknown**. Przed publicznym rozpowszechnianiem kopii wiadomości trzeba wyjaśnić warunki wykorzystania u dostawcy danych. Plik w `data/` jest domyślnie ignorowany przez repozytorium. Zbiór zawiera tłumaczenia na angielski wiadomości z różnych katastrof; karta ostrzega, że tłumaczenia mogą nie oddawać dokładnie pierwotnego znaczenia.

Ręczne polskie tłumaczenia tych samych 50 wiadomości znajdują się w `data/pl_wezwania.jsonl`. Rozwinięte monologi w stylu rozmowy telefonicznej są w `data/pl_wezwania_telefon.jsonl`. Rekordy łączą się przez `id`. Wersje telefoniczne to **syntetyczne symulacje mowy**, a nie autentyczne nagrania ani transkrypcje: dodają wahania, powtórzenia, emocje i prośby bez zamierzonej zmiany faktów. Powstały ręcznie, więc przed użyciem jako wzorzec należy je przejrzeć. Adnotacje redakcyjne ze źródła, takie jak brak lokalizacji na mapie lub urwanie wiadomości, nie są wypowiadane przez rozmówcę.

## Fakty i podział do ewaluacji

`data/fakty_50.jsonl` zawiera ręcznie przygotowane listy faktów dla 50 wiadomości. Te same listy są w polu `fakty` pliku `data/pl_wezwania.jsonl`; nie pochodzą z modelu. Trzeba je jeszcze poddać niezależnemu przeglądowi przed traktowaniem jako złoty standard, zwłaszcza w niejednoznacznych źródłach. Pierwszych 40 ID tworzy zbiór treningowy, a ostatnich 10 pozostaje odłożonych. `scripts/build_corpus.py` dopisuje tylko skróty z pomiaru oznaczone jako zweryfikowane i pochodzące z pierwszych 40 ID; nie miesza tekstów odłożonych z korpusem treningowym.

`resources/ac_model.json` jest statyczną tablicą 256 częstości bajtów UTF-8 dla obecnego kodera arytmetycznego (`static-byte-v1`). Jest trenowana z `data/korpus/train.txt`. Nie jest modelem LLM, modelem słów ani bigramów planowanym w specyfikacji. Wyniki byte-modelu i wynik LLM są raportowane osobno.

## Ślepy test

`python3 -m eval.slepy_test prepare` tworzy przemieszane przypadki z oryginału i skrótu oraz osobny klucz. Odbiorcy odpowiadają na sześć pytań, nie widząc klucza. Dopiero po zebraniu odpowiedzi recenzent porównuje pary i przygotowuje `blind_verdicts.jsonl` z sześcioma wartościami logicznymi `equivalent` na ID. `python3 -m eval.slepy_test score` liczy wynik z tych werdyktów. Bez zebranych odpowiedzi wynik ślepego testu nie jest podawany.
