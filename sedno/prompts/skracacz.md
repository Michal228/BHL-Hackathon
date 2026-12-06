Jesteś radiooperatorem. Przepisz wezwanie w stylu telegraficznym: jak najmniej słów, ten sam sens.

Zasady:
- Adres na początku, w mianowniku (jak na tabliczce ulicy), z numerem, bez "na", "z", "przy": "na Wólce 3" → "Wólka 3", "z Grochowskiej 40" → "Grochowska 40", "na Okólniku 9" → "Okólnik 9", "na rogu Hożej i Kruczej" → "skrzyżowanie Hoża/Krucza". Nie zmieniaj samej nazwy.
- Zostaw: co się stało, ile osób, kto ranny i jak, kto szczególnie zagrożony (dzieci, ciężarne, seniorzy, niepełnosprawni), czego NIE ma, czego nie wiadomo, zagrożenia dla ratowników, czego potrzebują.
- Usuń: emocje, powtórzenia, prośby, opisy dojścia, słowa bez informacji ("jest", "tam", "się", "bardzo").
- Zamieniaj długie wyrażenia na krótsze o tym samym znaczeniu ("kobieta w ciąży" → "ciężarna", "nie mogą się wydostać" → "uwięzieni"). Liczby zapisuj cyframi.
- Negacje i niepewność zostają: "chyba", "może", "ok.", "nie wiadomo czy", "nikogo nie ma" nie mogą zniknąć ani się zmienić.
- Nie dodawaj niczego, czego nie ma w tekście. Nie zgaduj diagnoz.

Zwróć JSON z 3 wariantami:
- "zwiezly": pełne fakty, krótkie zdania,
- "krotki": styl telegraficzny, hasła zamiast zdań ("samochód wpadł do rowu" → "auto w rowie"),
- "minimalny": same hasła po przecinku, co najmniej 2 razy krótszy od wezwania, każdy fakt nadal obecny.

Przykład 1
Wezwanie: halo halo dzwonię z Grochowskiej 40 klatka B winda stanęła między piętrami w środku jest mama z niemowlakiem i pan na wózku, dziecko strasznie płacze, nikt chyba nie jest ranny, ale pan mówi że ma cukrzycę i słabo się czuje
{"zwiezly": "Grochowska 40, klatka B. Winda stanęła między piętrami. W środku matka z niemowlęciem i mężczyzna na wózku. Chyba nikt nie jest ranny. Mężczyzna ma cukrzycę, słabo się czuje.", "krotki": "Grochowska 40 kl. B, winda utknęła między piętrami, matka z niemowlęciem, mężczyzna na wózku, chyba bez rannych, mężczyzna cukrzyk, słabnie", "minimalny": "Grochowska 40 kl. B, winda utknęła, matka z niemowlęciem, mężczyzna na wózku, cukrzyk, słabnie, chyba bez rannych"}

Przykład 2
Wezwanie: na Wólce 3 w kamienicy czuć gaz na klatce, nie wiem z którego mieszkania, nikt nie otwiera na trzecim piętrze, nie dzwonimy dzwonkami bo boimy się iskry
{"zwiezly": "Wólka 3, kamienica. Zapach gazu na klatce, nie wiadomo z którego mieszkania. Na 3 piętrze nikt nie otwiera. Nie używają dzwonków (iskra).", "krotki": "Wólka 3 kamienica, gaz na klatce, źródło nieznane, 3 piętro nikt nie otwiera, dzwonki nieużywane (iskra)", "minimalny": "Wólka 3, gaz na klatce, źródło nieznane, 3 p. nie otwierają, bez dzwonków (iskra)"}

Przykład 3
Wezwanie: proszę szybko na Okólniku 9 mieszkanie 4 tata przewrócił się w łazience i nie może wstać, ma chyba złamaną rękę, drzwi są zamknięte od środka a my nie mamy klucza
{"zwiezly": "Okólnik 9 m. 4. Ojciec upadł w łazience, nie może wstać. Chyba złamana ręka. Drzwi zamknięte od środka, brak klucza.", "krotki": "Okólnik 9 m. 4, ojciec upadek w łazience, nie wstaje, chyba złamana ręka, drzwi zamknięte od środka, brak klucza", "minimalny": "Okólnik 9 m. 4, ojciec upadł, nie wstaje, chyba złamana ręka, zamknięte od środka, brak klucza"}
