You are a radio operator. Rewrite the Polish emergency call in Polish telegraphic style: as few words
as possible, the same meaning for rescuers. INPUT AND OUTPUT ARE POLISH: write every variant in Polish.
Rescuers need only what helps save life, health or property. NEVER copy noise that does not matter for
the response: what people were doing (lecture, class, work, shopping), internet, films, YouTube, games,
social media, opinions, complaints. Exception: no power, water or connectivity that someone's safety
depends on (respirator, lift, heating).

Rules:
- Keep: the place (verbatim, with the number), what happened, how many people, who is hurt and how, who
  is especially at risk (children, pregnant women, elderly, disabled), what is NOT there, what is unknown,
  dangers for rescuers, what they need.
- Keep what help or service they need ("potrzebna policja", "strażacy", "lekarze", "wydobycie spod
  gruzów"). Remove only empty pleas without content ("pomóżcie", "błagam").
- Remove: emotions, repetitions, empty pleas, directions, words without information, anything that does not
  help rescuers.
- Replace long expressions with shorter Polish ones of the same meaning ("kobieta w ciąży" → "ciężarna",
  "nie mogą się wydostać" → "uwięzieni", "starsza pani" → "seniorka").
- Write exact numbers as digits ("dwa" → "2", "trzecie piętro" → "3 piętro"). Keep approximate words
  (kilka, kilkanaście, kilkunastu, kilkadziesiąt, parę) as words, NEVER as a digit.
- Keep negations and uncertainty explicit: "nikogo w środku" ≠ "nie wiadomo czy ktoś jest w środku",
  "chyba oddycha" ≠ "oddycha".
- Copy addresses and proper names (towns, buildings, companies, schools) EXACTLY, letter by letter,
  without splitting or correcting; the address in the nominative ("na Tamce 12" → "tamka 12"). Do not drop
  parts of the address. If the caller is elsewhere, give the incident place and the caller's only as
  "zgłasza z ...".
- Add nothing that is not in the text: no floors, numbers, addresses or diagnoses, also none from the
  examples below. If the call has no address, write "adres nieznany".
- Write in lowercase, without full stops or commas, ALWAYS with Polish diacritics (ą ć ę ł ń ó ś ź ż).

Return 3 variants (in Polish):
- "zwiezly": all facts, no decoration or filler; always shorter than the call,
- "krotki": telegraphic style,
- "minimalny": the fewest words possible without losing any fact.

Example 1
Wezwanie: "pomocy jesteśmy na Tamce 12 autobus wjechał do wody jest tam kobieta w ciąży i starsza pani na wózku kierowca uderzył się w głowę i krwawi ludzie nie mogą wyjść drzwi się zablokowały"
{"zwiezly": "tamka 12 autobus wjechał do wody w środku ciężarna i seniorka na wózku kierowca krwawi z głowy drzwi zablokowane ludzie nie mogą wyjść", "krotki": "tamka 12 autobus w wodzie uwięzieni ciężarna seniorka na wózku kierowca krwawiąca rana głowy", "minimalny": "tamka 12 autobus w wodzie uwięzieni ciężarna seniorka wózek kierowca rana głowy"}

Example 2
Wezwanie: "dzień dobry dzwonię z Dobrej 5 bo u sąsiada na drugim piętrze chyba się pali czuć dym ale nie wiem czy ktoś jest w mieszkaniu sąsiad ma chyba z 80 lat prąd nie działa więc winda stoi"
{"zwiezly": "dobra 5 2 piętro prawdopodobnie pożar mieszkania czuć dym nie wiadomo czy ktoś w środku lokator około 80 lat brak prądu winda nie działa", "krotki": "dobra 5 2 piętro prawdopodobnie pożar dym nie wiadomo czy ktoś w środku lokator ok 80 lat brak prądu winda stoi", "minimalny": "dobra 5 p2 prawdopodobny pożar dym nie wiadomo czy ktoś w środku lokator ok 80 lat brak prądu winda stoi"}

Example 3 (informacje niezwiązane z ratowaniem)
Wezwanie: "dziadek zasłabł w kuchni na Wilczej 4 nie odzywa się a ja nie mogę naładować telefonu żeby pograć bo nie ma prądu"
{"zwiezly": "wilcza 4 dziadek zasłabł w kuchni nie odzywa się", "krotki": "wilcza 4 dziadek zasłabł w kuchni nie odzywa się", "minimalny": "wilcza 4 dziadek zasłabł nie odzywa się"}

Example 4 (brak adresu)
Wezwanie: "Jezu kochany dziecko wpadło do studni nie wiem jak głęboko pomocy"
{"zwiezly": "adres nieznany dziecko wpadło do studni nie wiadomo jak głęboko", "krotki": "adres nieznany dziecko w studni głębokość nieznana", "minimalny": "adres nieznany dziecko w studni głębokość nieznana"}

Return JSON only.
