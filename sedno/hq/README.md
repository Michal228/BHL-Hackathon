# Centrala SEDNO

## Uruchomienie demo

W katalogu repozytorium użyj interpretera z zależnościami projektu. Jeśli model Ollamy ma inną nazwę niż w konfiguracji, ustaw `SEDNO_MODEL` przed wygenerowaniem wpisów Air.

1. Uruchom `python scripts/gen_acp_json.py`. Generator wybiera repozytoryjne `.venv/bin/python` (na Windows `.venv/Scripts/python.exe`), jeśli istnieje; `--python` pozwala wskazać inny interpreter. W Air otwórz **Manage Agents → Edit acp.json**, dopisz wygenerowane wpisy do `agent_servers` i zrestartuj IDE.
2. Otwórz **SEDNO Dyspozytor** (uruchamia lokalny eter i API centrali), potem **SEDNO Węzeł**, wpisz zgłoszenie z adresem i zatwierdź nadanie.
3. W **SEDNO Dyspozytor** pisz zwyczajnie: „pokaż kolejkę”, „otwórz 1” (propozycja agenta i okno zgody) albo
   od razu „1 czerwony straż i pogotowie”, potem „kto gdzie jedzie” i „odpowiedz jako pogotowie: karetka za
   10 minut”. Odpowiedź pojawi się na węźle automatycznie (także pod `/odpowiedzi`). Tryb `lora` eteru pokazuje pracę z
   opóźnieniami i stratami.

Przy niedostępnej Ollamie operator wybiera służby poleceniem `/sluzby` i kolor poleceniem `/priorytet <id> <kolor>`. Skracacz odpowiedzi może wtedy przygotować do zatwierdzenia oryginał. Po restarcie centrali zgłoszenia i przydziały pozostają w bazie. Centrala oznacza rozpoczęte, niepotwierdzone wysyłki jako niepotwierdzone i czeka na decyzję dyspozytora.

## Budowa i testy

`db` obsługuje trwałość danych. `service` stosuje reguły centrali i korzysta z istniejącego łącza. `api` udostępnia te operacje na adresie lokalnym, a procesy ACP korzystają z `client`. Moduły agentów przygotowują propozycję i podgląd odpowiedzi. `daemon` i launchery podłączają konkretne implementacje.

Baza jest domyślnie pod `var/hq/sedno.sqlite3`, a `SEDNO_VAR` pozwala uruchomić demo z osobnym stanem. Przydziały egzekwuje centrala według deklarowanych ról lokalnych procesów Air.

```text
python -m pytest -q tests/test_hq.py tests/test_hq_acp.py
```

## Jeden operator

Centrala ma jednego agenta: **SEDNO Dyspozytor** (`sedno.hq.air_launcher`). Dyspozytor zarządza wszystkim:
kolejką, propozycją Agenta Operatora (priorytet, służby, miejsce), zatwierdzeniem, tablicą sytuacji i
odpowiedziami do węzła. Straż, Pogotowie i Policja są celami przydziału w bazie, a nie osobnymi agentami.
Operator odpowiada węzłowi w imieniu przydzielonej służby („odpowiedz jako pogotowie: …”), a odpowiedź
przechodzi przez ten sam Skracacz i Weryfikator co wezwanie. W Air są więc tylko dwa wpisy:
`SEDNO Węzeł` i `SEDNO Dyspozytor` (`python scripts/gen_acp_json.py`).

## Rozmowa zamiast poleceń

Z każdą rolą można pisać zwykłymi zdaniami. Polecenia ze slashem zostają jako skróty.
W Dyspozytorze LLM wybiera akcję z ograniczonej listy narzędzi dla każdej zwykłej wypowiedzi;
`rozmowa.py` jest awaryjnym parserem na czas niedostępności modelu. Air pokazuje wybór LLM i wykonanie
narzędzia jako osobne ACP tool calls. Model wybiera działanie, a wynik odczytu pochodzi wyłącznie z bazy.
Qwen wybiera akcję przez ograniczony schemat JSON przy `think=false`, a serwer wykonuje odpowiadający jej
tool call ACP. Tekst odpowiedzi do Węzła jest kopiowany
z wiadomości operatora, więc argument modelu nie może go przeredagować.
Odczyt kolejki, zgłoszenia i tablicy jest widoczny w Air jako osobny ACP tool call
(`kolejka()`, `zgloszenie(id)`, `tablica()`). Zatwierdzenie i nadanie odpowiedzi pokazują
narzędzia wykonujące zapis; decyzja człowieka nadal przechodzi przez okno zgody.
`/nowe` i pytania typu „czy są nowe zdarzenia?” uruchamiają `nowe()`. Narzędzie czeka kilka sekund na
dostarczenie ramki LoRa; nadanie przez Węzeł nie oznacza jeszcze odbioru w centrali. Odczyt kolejki nie
zużywa kursora nowych zdarzeń i pokazuje jeden wiersz na zgłoszenie.

| Operator pisze | Co się dzieje |
|---|---|
| „pokaż kolejkę” | kolejka: najpierw do decyzji, potem 🔴 🟡 🟢, w kolorze najdłużej czekające |
| „otwórz 3” | zgłoszenie z propozycją Agenta Operatora i oknem zatwierdzenia |
| „3 czerwony straż i pogotowie” | pełna decyzja jednym zdaniem: wymienione służby zastępują propozycję, potem okno zgody |
| „dodaj policję”, „bez straży”, „to żółte” | edycja bieżącego szkicu; okno zgody dopiero po „zatwierdź” |
| „kto gdzie jedzie”, „gdzie jedzie policja?” | tablica sytuacji (cała albo dla jednej służby) |
| „ile czeka na decyzję?”, „ile ma straż?” | liczby prosto z bazy, nie z modelu |
| „co z respiratorem na Oboźnej?” | odpowiedź Agenta Operatora oparta wyłącznie na tablicy, z dosłownym cytatem zgłoszenia |
| „odpowiedz: karetka za 10 minut”, „odpowiedz jako policja: …” | odpowiedź do węzła przez Skracacz i Weryfikator, z podglądem i zgodą |
| „zakończ 3”, „zamknij interwencję 3” | interwencja zakończona: sprawa znika z aktywnej kolejki, historia zostaje w bazie |

## Kontekst w bazie

Migracja dodaje do istniejących baz, bez utraty danych: czas każdego zdarzenia (`events.at`), miejsce
zdarzenia wyciągane przez Agenta Operatora (`cases.place`) i czas przydziału służby
(`assignments.assigned_at`). Na tej podstawie `/board` (polecenie `/tablica`) pokazuje dla każdego
zgłoszenia: priorytet albo propozycję agenta, miejsce, czas oczekiwania, czas do decyzji oraz każdą
przydzieloną służbę z czasem przydziału i stanem jej odpowiedzi.
