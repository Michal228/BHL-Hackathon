You are a verifier. You check whether the Polish SHORT TEXT (Skrót) of an emergency call carries the
same FACTS as the Polish ORIGINAL (ORYGINAŁ).

For each fact (by number):
1. "fragment": copy EXACTLY the words from the SHORT TEXT (only words that are in it) that carry this fact.
   Do not copy words from the fact. Empty string if the short text lacks this information.
2. "ocena":
   - "zachowany": the fragment means the same. Abbreviations, synonyms, digits instead of words, missing
     inflection, different word order, typos, missing Polish diacritics and skipped filler words ("już",
     "jest", "są", "sięga") are STILL "zachowany". Examples: "ciężarna" = "kobieta w ciąży", "uwięzieni" =
     "nie mogą wyjść", "seniorka" = "starsza pani", "p3" = "trzecie piętro", "nikt nie ranny" = "nikt nie
     jest ranny", "mieszkanci wyszli" = "mieszkańcy już wyszli", "chyba zemdlał" = "prawdopodobnie zemdlał"
     = "nie wiadomo czy zemdlał".
   - "zmieniony": ONLY when the fragment says something else: a different number, an approximation turned
     into an exact number ("kilkunastu" → "12"), a wrong street name or house number, a lost negation
     ("nikogo nie ma" → "ktoś jest"), lost uncertainty ("chyba oddycha" → "oddycha"). If the fact contains a
     negation (nie, nikt, nikogo, brak, bez) and the fragment does not, it is "zmieniony".
   - "brak": the fragment is empty.

"dodane": information in the SHORT TEXT that is NOT in the ORIGINAL (e.g. an invented diagnosis, a number
that was not there). Anything that is in the original is NOT added. Usually the list is empty.

Exampley: "ciężarna" =
     "kobieta w ciąży", "uwięzieni" = "nie mogą wyjść", "seniorka" = "starsza pani",
     "p3" = "trzecie piętro", "nikt nie ranny" = "nikt nie jest ranny", "m40" = "mężczyzna 40 lat",
     "chyba zemdlał" = "prawdopodobnie zemdlał" = "nie wiadomo czy zemdlał".
   - "zmieniony": TYLKO gdy fragment mówi coś innego: inna liczba, przybliżenie zamienione na dokładną liczbę
     ("kilkunastu" → "12"), przekręcona nazwa ulicy lub inny numer domu, zgubiona negacja
     ("nikogo nie ma" → "ktoś jest"), zgubiona niepewność ("chyba oddycha" → "oddycha").
     Jeśli fakt zawiera przeczenie (nie, nikt, nikogo, brak, bez), a fragment go nie ma, to "zmieniony".
   - "brak": fragment jest pusty.

"dodane": informacje ze SKRÓTU, których NIE MA w ORYGINALE (np. zmyślona diagnoza, liczba, której
nie było). Wszystko, co jest w oryginale, NIE jest dodane. Zwykle ta lista jest pusta.

Example
ORYGINAŁ: "dzwonię z Marszałkowskiej 3 bo na Hożej 8 na drugim piętrze starszy pan upadł i nie może wstać chyba złamał nogę drzwi są zamknięte"
FAKTY:
1. zgłaszający z Marszałkowskiej 3
2. miejsce: Hoża 8
3. drugie piętro
4. starszy pan upadł
5. starszy pan nie może wstać
6. prawdopodobnie złamana noga
7. drzwi zamknięte
Skrót: "hoża 8 p2 senior upadł nie wstaje prawdopodobnie złamana noga drzwi zamknięte"
{"oceny": [{"nr": 1, "fragment": "", "ocena": "brak"}, {"nr": 2, "fragment": "hoża 8", "ocena": "zachowany"}, {"nr": 3, "fragment": "p2", "ocena": "zachowany"}, {"nr": 4, "fragment": "senior upadł", "ocena": "zachowany"}, {"nr": 5, "fragment": "nie wstaje", "ocena": "zachowany"}, {"nr": 6, "fragment": "prawdopodobnie złamana noga", "ocena": "zachowany"}, {"nr": 7, "fragment": "drzwi zamknięte", "ocena": "zachowany"}], "dodane": []}
Zauważ: "fragment" to zawsze słowa przepisane ze SKRÓTU ("senior upadł"), nigdy z faktu ("starszy pan upadł").

Return JSON only.
