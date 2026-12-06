# Centrala SEDNO

## Uruchomienie demo

W katalogu repozytorium użyj interpretera z zależnościami projektu. Jeśli model Ollamy ma inną nazwę niż w konfiguracji, ustaw `SEDNO_MODEL` przed wygenerowaniem wpisów Air.

1. Uruchom `python -m sedno.sim.eter --mode dobry`.
2. W drugim terminalu uruchom `python -m sedno.hq.daemon`.
3. Uruchom `python scripts/gen_acp_json.py`. W Air otwórz **Manage Agents → Edit acp.json**, dopisz wygenerowane wpisy do `agent_servers` i zrestartuj IDE.
4. Otwórz **SEDNO Węzeł**, wpisz fikcyjne zgłoszenie i zatwierdź nadanie. W **SEDNO Operator** użyj `/kolejka` i `/zgloszenie <id>`. Wybór koloru zatwierdza widoczną listę służb. Żeby ją zmienić, wybierz **Anuluj**, użyj `/sluzby PSP PRM` lub wpisz np. „dodaj policję”, a potem wybierz `/zatwierdz`.
5. W oknie przydzielonej służby użyj `/zgloszenie <id>`, wpisz tekst odpowiedzi i zatwierdź widoczny podgląd. Sprawdź `/odpowiedzi` na węźle i `/nowe` w oknie innej przydzielonej służby. Aby sprawdzić pracę z opóźnieniami i stratami, uruchom eter w trybie `lora`.

Przy niedostępnej Ollamie operator wybiera służby poleceniem `/sluzby` i kolor poleceniem `/priorytet <id> <kolor>`. Skracacz odpowiedzi może wtedy przygotować do zatwierdzenia oryginał. Po restarcie centrali zgłoszenia i przydziały pozostają w bazie. Centrala oznacza rozpoczęte, niepotwierdzone wysyłki jako niepotwierdzone i czeka na decyzję dyspozytora.

## Budowa i testy

`db` obsługuje trwałość danych. `service` stosuje reguły centrali i korzysta z istniejącego łącza. `api` udostępnia te operacje na adresie lokalnym, a procesy ACP korzystają z `client`. Moduły agentów przygotowują propozycję i podgląd odpowiedzi. `daemon` i launchery podłączają konkretne implementacje.

Baza jest domyślnie pod `var/hq/sedno.sqlite3`, a `SEDNO_VAR` pozwala uruchomić demo z osobnym stanem. Przydziały egzekwuje centrala według deklarowanych ról lokalnych procesów Air.

```text
python -m pytest -q tests/test_hq.py tests/test_hq_acp.py
```
