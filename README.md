# SEDNO: wezwanie ratunkowe, które przechodzi przez blackout

**BEST Hacking League 2026, kategoria AI, temat BLACKOUT.**
Zespół: Mikołaj Grzegorzewski, Michał Jóźwik, Konrad Orlikowski, Roman Pirshtuk.

> Gdy nie ma prądu, GSM i internetu, zostaje radio o bardzo małej przepustowości (LoRa: kilkadziesiąt bajtów
> na ramkę, 1% czasu nadawania). SEDNO zamienia chaotyczne wezwanie o pomoc w **sedno sprawy**: lokalne agenty AI
> skracają je bez utraty faktów, a nasz własny koder arytmetyczny ściska je do pakietu radiowego. Centrala
> dostaje wezwanie **2× szybciej** i może obsłużyć **2× więcej wezwań na godzinę** z jednego punktu.
> Wszystko działa offline na laptopie, a każdą decyzję zatwierdza człowiek.

## Problem

Podczas blackoutu, takiego jak na Półwyspie Iberyjskim w 2025 r., sieci komórkowe padają po kilku godzinach.
Punkty pomocy z radiem LoRa nadal działają, ale jedna wiadomość o długości SMS-a nadaje się kilka sekund,
a prawo pozwala nadawać tylko 36 s na godzinę (duty cycle 1%). Ludzie w stresie mówią długo i chaotycznie:
powtarzają się, zaczynają od nieistotnych szczegółów, a adres podają na końcu. Każdy zbędny bajt odbiera
czas antenowy następnemu wezwaniu.

## Rozwiązanie na jednym przykładzie

Mieszkaniec mówi do telefonu w punkcie pomocy (Whisper zamienia mowę na tekst lokalnie):

> pomocy jesteśmy na Tamce 12 autobus wjechał do wody jest tam kobieta w ciąży i starsza pani na wózku
> kierowca uderzył się w głowę i krwawi ludzie nie mogą wyjść drzwi się zablokowały

Agenci AI skracają wezwanie, a Weryfikator sprawdza każdy fakt:

> tamka 12. autobus wjechał do wody. w środku ciężarna i seniorka na wózku. kierowca krwawi z głowy.
> drzwi zablokowane, ludzie nie mogą wyjść.

| | zwykły tekst | SEDNO |
|---|---|---|
| bajty w eterze | 196 B | **68 B** |
| ramki LoRa | 4 | **2** |
| czas nadawania (SF12, 125 kHz) | 9,5 s | **3,8 s** |

Zgłaszający widzi skrót i fakty, zanim cokolwiek wyjdzie w eter, i sam zatwierdza nadanie. W centrali
Agent Operatora proponuje priorytet (🔴), służby (Straż i Pogotowie) oraz miejsce (Tamka 12). Operator
zatwierdza propozycję albo ją zmienia, a potem odpowiada („straż i karetka za 8 minut”). Odpowiedź wraca do
punktu tą samą skompresowaną drogą.

## Rola AI

AI wykonuje tu pracę, której nie da się zapisać regułami: rozumie chaotyczną mowę, oddziela fakty od szumu
i proponuje decyzję. Wszystko, co da się policzyć, liczy kod.

| Komponent | Rodzaj | Co robi |
|---|---|---|
| **Whisper** (whisper.cpp, `ggml-small`) | model mowy, lokalnie | zamienia nagranie na tekst; zgłaszający może go poprawić przed wysłaniem |
| **Skracacz** | agent LLM | tworzy dwa warianty skrótu (zwięzły i minimalny) i usuwa szum („oglądałem YouTube…”) |
| **Weryfikator-fakty** | agent LLM, niezależny | wypisuje z oryginału fakty z wagami (kluczowy / pomocniczy) i dosłownym cytatem |
| **Weryfikator-porównanie** | agent LLM | dla każdego faktu sprawdza, czy skrót go zachowuje |
| **Strażnicy w kodzie** | deterministyczne | wykrywają zgubioną negację, zmienione i dopisane liczby, utraconą lub zmyśloną niepewność, brak adresu i fałszywe cytaty |
| **Agent Operatora** | agent LLM | proponuje priorytet, służby i miejsce, odpowiada na pytania o sytuację tylko na podstawie bazy |
| **Autorski koder arytmetyczny** | własny model statystyczny | słowa, bigramy i kontekst bajtów wytrenowane na korpusie polskich wezwań, plus pakiet z CRC |

Model językowy: **Qwen3 4B Instruct** przez **Ollamę**, lokalnie, z `think=false` i odpowiedziami w ograniczonym
schemacie JSON. Ten sam proces działa bez internetu.

## Architektura

```text
 PUNKT POMOCY (telefon)                     ETER                     CENTRALA (jeden operator)
 ┌──────────────────────────────┐                          ┌──────────────────────────────────┐
 │ mowa ─► Whisper ─► tekst     │                          │ odbiór ─► baza SQLite (kolejka)   │
 │ Skracacz ‖ Weryfikator-fakty │   pakiet: nagłówek 4 B,  │ Agent Operatora: priorytet,       │
 │ Weryfikator-porównanie       │   treść arytmetyczna,    │   służby, miejsce (propozycja)    │
 │ strażnicy w kodzie           │ ─► CRC; ramki LoRa ─────►│ OPERATOR zatwierdza / zmienia     │
 │ ZGODA zgłaszającego ─► koder │   SF12/BW125, 1% czasu   │ tablica sytuacji, zakończenie     │
 │ odbiór odpowiedzi ◄──────────│◄──── ta sama droga ──────│ odpowiedź ─► Skracacz+Weryfikator │
 └──────────────────────────────┘                          └──────────────────────────────────┘
```

**Przepływ skracania:** Skracacz i Weryfikator-fakty działają równolegle. Porównanie ocenia każdy wariant,
a kod wybiera najkrótszy, który zachowuje wszystkie kluczowe fakty. Jeśli żaden nie przejdzie, następuje
runda poprawek z listą braków. Gdy i ta nie przejdzie, **wysyłany jest oryginał** (zasada: nic nie ginie).

**Dwa interfejsy, jeden kod:**
- `app/sala.py` to ekran dla jury w Streamlit: telefon zgłaszającego, oś czasu pracy agentów i centrala;
- agenci ACP w JetBrains Air: `SEDNO Węzeł` (punkt pomocy) i `SEDNO Dyspozytor` (operator).

Oba korzystają z tych samych modułów: `sedno/agents` (agenci), `sedno/common` (LLM, koder, statystyki),
`sedno/link` i `sedno/sim` (łącze i symulator eteru LoRa) oraz `sedno/hq` (baza i reguły centrali).

## Człowiek zachowuje kontrolę, a wynik da się sprawdzić

- **Nic nie wychodzi bez zgody.** Zgłaszający widzi skrót, listę faktów i liczby bajtów, po czym zatwierdza
  nadanie. Operator zatwierdza każdą decyzję i każdą odpowiedź.
- **Brak adresu blokuje nadanie.** Telefon dopytuje o miejsce. Wysłanie bez adresu wymaga świadomej decyzji
  człowieka (`/bez_adresu`).
- **Weryfikacja jest niezależna od Skracacza.** Fakty wypisuje osobny agent, każdy z dosłownym cytatem z
  oryginału. Kod odrzuca cytaty, których w oryginale nie ma.
- **Bezpieczny fallback.** Gdy skrót nie przejdzie kontroli, idzie oryginał. Gdy Ollama nie działa, centrala
  przechodzi na parser reguł, a telefon wysyła oryginał.
- **Pełna przejrzystość.** Oś czasu pokazuje każdy krok agentów z czasem i źródłem. Centrala trzyma pełną
  historię zdarzeń, także po zakończeniu interwencji.
- **Dopytywanie.** Agent podpowiada pytania uzupełniające („Czy poszkodowany oddycha?”), ale nie dopisuje ich
  do treści wezwania.

## Wyniki

Wszystkie liczby pochodzą z prawdziwych przebiegów lokalnego modelu, a skrypty, które je liczą, są w repozytorium.

**Scenariusze demo** (`prezentacja/`, 11 wezwań, [pełna tabela](prezentacja/PODSUMOWANIE.md)):
- **52% mniej bajtów** w eterze (średnio 155 B → 75 B);
- **3,9 s zamiast 7,7 s** nadawania na wezwanie;
- **2,0× więcej wezwań na godzinę** z jednego punktu LoRa (4,7 → 9,1);
- 9 z 10 wezwań skróconych, 1 wysłane jako oryginał, 1 zablokowane do czasu podania adresu.

**Ewaluacja na Disaster Response Messages** ([raport](docs/ewaluacja_dr.md), 68 wiadomości):
- redukcja bajtów pakietu względem UTF-8: **45,1%**;
- **0** skrótów ze zmyśloną liczbą;
- zgodność kategorii pomocy (oryginał ↔ skrót, ślepy klasyfikator): **93,5%**;
- w 24% przypadków system świadomie wysłał oryginał zamiast ryzykować utratę informacji.

**Autorski koder arytmetyczny** (`eval/kompresja.py`, teksty rozłączne z korpusem treningowym):
- 4,85 bitu na znak wobec 8,4 dla UTF-8 i 7,95 dla zlib;
- 28/28 wiadomości zdekodowanych bezbłędnie, około 1,5 ms na wiadomość.

**Testy:** 131 testów, w tym 5 z prawdziwym lokalnym modelem. Obejmują koder, łącze, agentów, centralę, ACP i Whisper.

## Decyzje techniczne

- **Mały lokalny model (4B) zamiast chmury.** W blackoucie nie ma chmury, a model działa na zwykłym laptopie.
  Słabości małego modelu kompensujemy podziałem pracy na wąskie zadania, schematami JSON i strażnikami w kodzie.
- **Dwa niezależne agenty zamiast jednego.** Skracacz nie ocenia sam siebie. Fakty z oryginału wypisuje
  osobny Weryfikator.
- **Własny koder zamiast zlib.** Ogólne kompresory nie radzą sobie z krótkimi tekstami (zlib powiększa
  70-bajtowy skrót). Model wytrenowany na polskich wezwaniach daje 42% mniej bajtów niż UTF-8.
- **Prompty po polsku.** Sprawdziliśmy tłumaczenie na angielski przed skracaniem (`eval/ab_en.py`) i je
  odrzuciliśmy: zmieniało znaczenie („zemdlał” → „passed away”).
- **Jeden operator.** Służby są celami przydziału w bazie, a nie osobnymi agentami, co daje prostszy model i
  jedną osobę odpowiedzialną.

## Możliwości i ograniczenia

- Łącze LoRa jest **symulowane** (`sedno/sim/eter.py`) zgodnie ze wzorem Semtech na czas nadawania i limitem
  1%. Pakiety mieszczą się w ramkach radiowych, ale nie testowaliśmy ich na fizycznym sprzęcie.
- Mały model czasem gubi fakty pomocnicze. Kod dopuszcza brak najwyżej 2 faktów pomocniczych, a fakty kluczowe
  (adres, zagrożenie życia, liczby, negacje) są chronione. Gdy pewności brak, idzie oryginał.
- Czas pracy agentów to kilkanaście–dwadzieścia sekund na laptopie (mediana 20 s). To mniej niż różnica w
  kolejce do jednego punktu LoRa, ale nie jest to czas rzeczywisty.
- Rozpoznawanie mowy wymaga `whisper-cli`, `ffmpeg` i `ffprobe`. Bez nich wezwanie można wpisać ręcznie.
- Licencja zbioru Disaster Response jest oznaczona jako *unknown*, dlatego surowe wiadomości i tłumaczenia
  zostają lokalnie, a w repozytorium są tylko zagregowane wyniki ([DATA.md](DATA.md)).

## Jak uruchomić

Wymagania: Python 3.11+, [Ollama](https://ollama.com) i model:

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
ollama pull qwen3:4b-instruct
ollama cp qwen3:4b-instruct qwen3:4b-internal
```

**Ekran demo (zgłaszający, agenci, centrala):**

```bash
.venv/bin/streamlit run app/sala.py
```

Ekran sam uruchamia Ollamę i lokalną bramkę API `127.0.0.1:8093`: `POST /api/transcribe` obsługuje Whisper, a
`/api/chat` i `/api/tags` przekazuje do Ollamy. Przy pierwszym starcie pobiera model `ggml-small.bin`
(488 MB) do `resources/` i sprawdza jego SHA-256. Kolejne uruchomienia działają bez internetu. Do nagrywania
głosu potrzebne są `whisper-cli`, `ffmpeg` i `ffprobe`.

**Agenci w JetBrains Air:**
1. Uruchom `.venv/bin/python scripts/gen_acp_json.py` i wklej wynik w **Manage Agents → Edit acp.json**, potem zrestartuj Air.
2. Otwórz `SEDNO Dyspozytor` (uruchamia eter i API centrali), potem `SEDNO Węzeł`. Wpisz wezwanie z adresem i zatwierdź nadanie.
3. W Dyspozytorze pisz zwyczajnie: „pokaż kolejkę”, „otwórz 1”, „1 czerwony straż i pogotowie”,
   „kto gdzie jedzie”, „odpowiedz jako pogotowie: karetka za 12 minut”, „zakończ 1”. Szczegóły:
   [sedno/hq/README.md](sedno/hq/README.md).

**Pozostałe narzędzia:**

```bash
.venv/bin/streamlit run symulator.py            # prosty symulator punktu pomocy
.venv/bin/python prezentacja/generuj.py         # dane i wykresy do prezentacji (prawdziwy pipeline)
.venv/bin/python -m eval.dr_eval report         # raport ewaluacji Disaster Response
.venv/bin/python -m eval.kompresja              # porównanie koderów
bash scripts/run_demo.sh                        # panel pomiarów kompresji (port 8070)
.venv/bin/python -m sedno.local_demo batch      # nadawca i odbiorca przez HTTP, dekodowanie znak w znak
```

**Testy:**

```bash
.venv/bin/python -m pytest -q                                   # 131 testów; 5 z modelem pomijanych bez Ollamy
.venv/bin/python -m pytest -q tests/test_verifier_real.py      # tylko testy z prawdziwą Ollamą
```

Zmienne środowiskowe opisuje [.env.example](.env.example).

## Struktura repozytorium

```text
app/sala.py            ekran demo dla jury (Streamlit)
sedno/agents/          Skracacz, Weryfikator (pakiet shortening/), Agent Operatora, profile języka
sedno/prompts/         prompty agentów
sedno/common/          klient LLM, autorski koder arytmetyczny, pakiet, CRC, statystyki LoRa
sedno/link/, sim/      łącze, ramki, czas nadawania, symulator eteru
sedno/node/            Węzeł: serwer ACP, Whisper, bramka API, symulator
sedno/hq/              Centrala: baza SQLite, reguły, API, serwer ACP Dyspozytora, rozmowa
eval/                  ewaluacje i wyniki (eval/results/)
prezentacja/           wyniki 11 scenariuszy, podsumowanie i wykresy
docs/                  format modelu kodera, łącze, raport ewaluacji
tests/                 testy pytest
```

## Źródła i licencje

- [Qwen3](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507) (4B Instruct), Apache 2.0; lokalny tag `qwen3:4b-internal`.
- [Ollama](https://github.com/ollama/ollama), MIT; [dokumentacja API](https://docs.ollama.com/api/chat).
- [Whisper](https://github.com/openai/whisper), MIT, i [whisper.cpp](https://github.com/ggml-org/whisper.cpp), MIT; model [`ggml-small.bin`](https://huggingface.co/ggerganov/whisper.cpp/blob/main/ggml-small.bin).
- [Disaster Response Messages](https://huggingface.co/datasets/community-datasets/disaster_response_messages), pierwotnie Appen; licencja na karcie zbioru: *unknown* (patrz [DATA.md](DATA.md)).
- [Agent Client Protocol](https://agentclientprotocol.com) (`agent-client-protocol`, Apache 2.0) i JetBrains Air jako klient.
- [Streamlit](https://streamlit.io), Apache 2.0; [matplotlib](https://matplotlib.org), licencja PSF-based; httpx, PyYAML, pydantic, pytest i Playwright na licencjach open source.
- Wzór czasu nadawania LoRa: [Semtech SX1276/77/78/79 datasheet](https://www.semtech.com/products/wireless-rf/lora-connect/sx1276).

Polskie wezwania testowe (`data/pl_wezwania*.jsonl`) i korpus kodera przygotował zespół. Wersje „telefoniczne”
to syntetyczne symulacje mowy, a nie prawdziwe nagrania. Kod powstał w trakcie BEST Hacking League 2026;
przebieg prac pokazuje historia git.
