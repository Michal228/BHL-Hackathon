# SEDNO: dane do prezentacji

11 różnych wezwań przeszło przez prawdziwy system: lokalny model `qwen3:4b-internal` (Skracacz + Weryfikator), nasz autorski model kompresji arytmetycznej i wzór Semtech na czas nadawania LoRa (SF12, 125 kHz). Wygenerowane przez `prezentacja/generuj.py`; nic nie jest wpisane ręcznie.

## Najważniejsze liczby

- **52% mniej bajtów w eterze** (średnio 155 B → 75 B)
  - agenci AI: −26%, a autorski koder ściska resztę do pakietu
- **34% mniej słów** w skróconych wezwaniach
- **3,9 s zamiast 7,7 s** w eterze na wezwanie (średnio)
- **2,0× więcej wezwań na godzinę** z jednego punktu LoRa przy limicie 1% czasu nadawania (4,7 → 9,1 wezwań/h)
- skrócone: 9 z 10 wysłanych; pozostałe poszły jako oryginał, bo Weryfikator nie przepuścił skrótu (zasada: nic nie ginie)
- zablokowane do czasu podania adresu: 1
- czas pracy agentów: mediana 20 s na laptopie bez internetu

## Wezwanie po wezwaniu

| scenariusz | słowa | bajty: tekst → agenci → pakiet | LoRa | skrót |
|---|---|---|---|---|
| Autobus w wodzie | 33 → 23 | 196 → 149 → **68 B** | 9,5 s → **3,8 s** | tamka 12. autobus wjechał do wody. w środku ciężarna i seniorka na wózku. kierowca krwawi z głowy. drzwi zablokowane, ludzie nie mogą wyjść. |
| Respirator bez prądu | 27 → 14 | 168 → 86 → **70 B** | 8,6 s → **3,8 s** | oboźna 7, p3, brak prądu, tata pod respiratorem, bateria 2 godziny, nie ma agregatu. |
| Drzewo i zerwane kable | 29 → 18 | 189 → 138 → **86 B** | 9,4 s → **4,3 s** | solec 40, drzewo na samochód, w środku nikogo. linię energetyczną zerwane, kable na chodniku, ludzie podchodzą, trzeba zabezpieczyć. |
| Nieprzytomny mężczyzna | 30 → 21 | 197 → 157 → **101 B** | 9,5 s → **4,8 s** | wybrzeż kościuszkowski, most świętokrzyski, mężczyzna ok 40 lat, nieprzytomny, chyba oddycha, nie wiadomo puls. obok butelka, nie wiadomo co pił. sam. |
| Wypadek, zgłasza z innego adresu | 34 → 18 | 204 → 125 → **79 B** | 9,9 s → **4,1 s** | książęca, przy szpitalu, dwa samochody zderzyły się. osoba w aucie, nie czuje nóg. osoba chodzi, dobrze. wyciek paliwa. |
| Bójka z kijami | 30 → 22 | 170 → 143 → **112 B** | 8,7 s → **5,9 s** | smolna 10, kilkunastu, bije, kije. chłopak leży, krwawi z nosa. sklep obok, wybita szyba. nie wiadomo czy ktoś ma nóż. ochroniarz uciekł. |
| Zalana piwnica | 24 → 21 | 149 → 143 → **81 B** | 7,2 s → **4,1 s** | lipowa 3, piwnica, zalana woda, sięga do kolan. w piwnicy skrzynka elektryczna. mieszkańcy już wyszli, wszyscy na zewnątrz. nikt nie ranny. |
| Czad i szum (YouTube) | 22 → 12 | 139 → 77 → **57 B** | 6,9 s → **3,5 s** | dobra 5, p3, otruł się czadem, boli mu głowa, brak łączności internetu. |
| Profesor na wykładzie | 8 → 8 | 74 → 74 → **55 B** | 4,0 s → **3,3 s** | profesor politechnika warszawska chyba zemdlał mamy wykład programowania |
| Złamana noga | 10 → 9 | 62 → 54 → **37 B** | 3,6 s → **2,0 s** | hożej 8, 2 piętro, złamał nogę, nie może wstać. |
| Bez adresu (blokada) | 11 | — | — | ⛔ brak adresu: telefon dopytuje, nic nie wychodzi bez decyzji człowieka |

## Wykresy

![wykres_bajty.png](wykres_bajty.png)
![wykres_lejek.png](wykres_lejek.png)
![wykres_wezwania_na_godzine.png](wykres_wezwania_na_godzine.png)

Kolory jak w aplikacji: czerwony = zwykły tekst, pomarańczowy = po agentach AI, zielony = pakiet SEDNO.
