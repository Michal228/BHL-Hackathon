---
name: blackout-context
description: Domain knowledge for the BHL 2026 BLACKOUT challenge - Polish power system (KSE/PSE), public energy and weather data sources (PSE API, ENTSO-E, Open-Meteo, NASA Black Marble), the 2025 Iberian blackout case, and offline-first design rules. Use when choosing or fetching data, designing features or models related to power grids, outages, energy demand or generation, or writing domain text for the README or pitch.
---

# Kontekst domenowy: BLACKOUT

## Pojęcia
- **KSE**: Krajowy System Elektroenergetyczny. **PSE** (Polskie Sieci Elektroenergetyczne) to operator systemu przesyłowego (OSP / TSO).
- Operatorzy dystrybucyjni (OSD): PGE Dystrybucja, Tauron, Enea, Energa, Stoen. Planowane wyłączenia publikują na swoich stronach, a format każdy ma inny.
- Bilans mocy: zapotrzebowanie (`demand`) = generacja krajowa + saldo wymiany transgranicznej. Kluczowe wielkości to rezerwa mocy, częstotliwość 50 Hz i udział OZE (PV, wiatr).
- Blackout zwykle zaczyna się kaskadowo: utrata źródła lub linii, spadek częstotliwości, wyłączenia zabezpieczeń, rozpad systemu. Potem następuje odbudowa (black start).

## Źródła danych (tylko publiczne)

### PSE: API raportów (bez klucza)
- Baza: `https://api.raporty.pse.pl/api/<raport>`. To wersja v2 obowiązująca od 15.06.2025. Interfejs OData: `$filter`, `$select`, `$first`, paginacja przez pole `nextLink` w odpowiedzi.
- Przykład (raport `his-wlk-cal`, wielkości w KSE co 15 min, sprawdzony):
  ```bash
  curl -G "https://api.raporty.pse.pl/api/his-wlk-cal" \
    --data-urlencode "\$filter=business_date eq '2025-04-28'" \
    --data-urlencode "\$select=dtime,demand,pv,wi,jg,swm_p,swm_np"
  ```
  Pola: `demand` (zapotrzebowanie, MW), `pv` (fotowoltaika), `wi` (wiatr), `jg` (jednostki wytwórcze), `swm_p` / `swm_np` (saldo wymiany równoległej i nierównoległej), `dtime` (czas lokalny), `dtime_utc`.
- Odpowiedź: `{"value": [...], "nextLink": "..."}`. Pobieraj w pętli, dopóki jest `nextLink`.
- Listy raportów nie zgaduj. Sprawdź ją w dokumentacji na raporty.pse.pl albo zapytaj człowieka.

### ENTSO-E Transparency Platform
- Dane europejskie: obciążenie, generacja wg typu, przepływy, awarie jednostek (outages).
- **Wymaga tokenu API** (darmowa rejestracja). Token trzymaj w `.env` jako `ENTSOE_API_KEY`, nigdy w kodzie. Klient w Pythonie: `entsoe-py`.
- Bez tokenu nie blokuj pracy: użyj PSE albo zapisanego CSV.

### Open-Meteo (bez klucza)
- `https://api.open-meteo.com/v1/forecast?latitude=52.23&longitude=21.01&hourly=temperature_2m,wind_speed_10m`
- Dane historyczne: `https://archive-api.open-meteo.com/v1/archive?...&start_date=...&end_date=...`
- Przydatne cechy: temperatura (zapotrzebowanie), wiatr (generacja i zagrożenie dla linii), promieniowanie (PV), opad i oblodzenie, burze.

### NASA Black Marble (VNP46)
- Nocne światła z satelity VIIRS. Pozwala wykryć obszary bez prądu (spadek jasności po awarii).
- Dostęp przez NASA Earthdata (darmowe konto). Pliki są duże, więc pobieraj wycinek regionu raz i trzymaj w `data/`.

## Przypadek referencyjny: Hiszpania i Portugalia, 28.04.2025
- Około 12:33 CEST nastąpił niemal całkowity blackout Półwyspu Iberyjskiego, a odbudowa trwała do kolejnego dnia.
- To przykład **kaskadowej awarii**: seria utrat generacji i zaburzenia napięcia doprowadziły do odłączenia od systemu europejskiego.
- Raport ENTSO-E opisuje przyczyny. Cytując go, podawaj źródło i nie dopowiadaj szczegółów z pamięci.
- Wnioski do pitchu: niska inercja przy wysokim udziale OZE, znaczenie wczesnego ostrzegania oraz komunikacja z ludźmi bez internetu i komórek.

## Zasady projektowe
1. **Offline-first**: podczas blackoutu nie ma sieci. Rozwiązanie i demo muszą działać bez internetu:
   - dane pobieramy skryptem do `data/` (lub `data/sample/`) i aplikacja czyta lokalne pliki;
   - LLM działa lokalnie przez Ollamę, a odpowiedzi trzymamy w cache (patrz skill `local-llm`);
   - każde wywołanie zewnętrznego API ma timeout i fallback na plik.
2. **Słabe łącze**: małe payloady, brak ciężkich zasobów z CDN tam, gdzie się da, i jasny komunikat „tryb offline” w UI.
3. **Tylko publiczne dane i modele** z poszanowaniem licencji. Każde źródło dopisujemy do README w sekcji „Źródła”: nazwa, URL, licencja i do czego użyte.
4. Strefy czasowe: PSE podaje czas lokalny i UTC. Do łączenia z pogodą używaj UTC.
