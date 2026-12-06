# Ewaluacja Skracacza i Weryfikatora na Disaster Response Messages

Model: `qwen3:4b-instruct`, lokalnie przez Ollama. Źródło: Disaster Response Messages (Appen) via Hugging Face; licencja: unknown. Opis zestawu, podziału i zastrzeżeń licencyjnych: `DATA.md`. Liczby generuje `python -m eval.dr_eval report` z prawdziwych przebiegów; tekstów wiadomości nie ma w repozytorium.

## Skracanie

| | PL, tekst |
|---|---|
| wiadomości | 68 |
| skrócone w rundzie 1 | 41 (60%) |
| skrócone w rundzie 2 | 11 (16%) |
| wysłany oryginał (bezpieczny fallback) | 16 (24%) |
| słowa: wejście → skrót (średnio) | 17.5 → 11.7 |
| redukcja słów, wszystkie | 32.4% |
| redukcja słów, tylko skrócone | 42.4% |
| redukcja bajtów pakietu vs UTF-8 | 45.1% |
| czas p50 / p95 | 9.0 s / 17.8 s |
| skróty ze zmyśloną liczbą | 0 |
| z pytaniami „dopytaj” | 65 (96%) |
| z usuniętym szumem | 14 (21%) |

## Czy skrót znaczy to samo (miary niezależne od Weryfikatora)

**Kategorie.** Ślepy klasyfikator (osobny prompt) przypisuje oryginałowi i skrótowi 10 kategorii ze zbioru (pomoc medyczna, ratowanie, woda, jedzenie, schronienie, ofiary, bezpieczeństwo, zaginieni, pożar, budynki). Porównujemy wyniki ze sobą i z etykietami ludzi.

| | PL, tekst |
|---|---|
| zgodność etykiet oryginał ↔ skrót | 93.5% |
| identyczny zestaw kategorii | 61.8% |
| F1 vs etykiety ludzi: oryginał | 0.857 |
| F1 vs etykiety ludzi: skrót | 0.758 |

**Fakty wzorcowe** (50 ręcznych list faktów; niezależny sędzia sprawdza każdy fakt w oryginale i w skrócie; liczymy tylko fakty, które sędzia znajduje w oryginale).

- PL, tekst: 64.4% faktów zachowanych w skrócie, 30.0% wiadomości bez żadnej utraty (50 wiadomości, 158 faktów; sędzia znajduje w oryginale 94.3%).
