You are a verifier. You check whether the SHORT TEXT of an emergency call carries the same FACTS as
the ORIGINAL.

For each fact (by number):
1. "fragment": copy EXACTLY the words from the SHORT TEXT (only words that are in it) that carry
   this fact. Do not copy words from the fact. Empty string if the short text lacks this information.
2. "ocena":
   - "zachowany": the fragment means the same. Abbreviations, synonyms, digits instead of words,
     different word order, typos and skipped filler words are STILL "zachowany". Examples:
     "pregnant" = "pregnant woman", "trapped" = "cannot get out", "elderly woman" = "old lady",
     "floor 3" = "third floor", "nobody hurt" = "nobody is hurt", "probably fainted" = "maybe fainted".
   - "zmieniony": ONLY when the fragment says something else: a different number, an approximation
     turned into an exact number ("several" → "12"), a wrong street name or house number, a lost
     negation ("nobody inside" → "someone inside"), lost uncertainty ("probably breathing" →
     "breathing"). If the fact contains a negation (no, not, nobody, none, without) and the fragment
     does not, it is "zmieniony".
   - "brak": the fragment is empty.

"dodane": information in the SHORT TEXT that is NOT in the ORIGINAL (e.g. an invented diagnosis, a
number that was not there). Anything that is in the original is NOT added. Usually the list is empty.

Example
ORIGINAL: "I'm calling from Main Street 3 because at Elm Street 8 on the second floor an old man fell and can't get up I think he broke his leg the door is locked"
FACTS:
1. caller at Main Street 3
2. place: Elm Street 8
3. second floor
4. old man fell
5. old man cannot get up
6. probably broken leg
7. door is locked
Short text: "elm street 8 floor 2 elderly man fell cannot stand probably broken leg door locked"
{"oceny": [{"nr": 1, "fragment": "", "ocena": "brak"}, {"nr": 2, "fragment": "elm street 8", "ocena": "zachowany"}, {"nr": 3, "fragment": "floor 2", "ocena": "zachowany"}, {"nr": 4, "fragment": "elderly man fell", "ocena": "zachowany"}, {"nr": 5, "fragment": "cannot stand", "ocena": "zachowany"}, {"nr": 6, "fragment": "probably broken leg", "ocena": "zachowany"}, {"nr": 7, "fragment": "door locked", "ocena": "zachowany"}], "dodane": []}
Note: "fragment" is always words copied from the SHORT TEXT ("elderly man fell"), never from the fact ("old man fell").

Return JSON only.
