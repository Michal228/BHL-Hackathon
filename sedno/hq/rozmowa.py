"""Deterministic fallback for headquarters chat when the local model is unavailable.

"3 czerwony straż i pogotowie" -> open #3, red, PSP+PRM, ask for approval
"dodaj policję" / "bez policji" / "zatwierdź" / "co nowego" / "kto gdzie jedzie" ...
The normal Air route asks the model to choose an action from a constrained schema.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .models import Priority, Role

_FOLD = str.maketrans("ąćęłńóśźż", "acelnoszz")


def _f(text: str) -> str:
    return text.casefold().translate(_FOLD)


SLUZBY = {  # stem (no diacritics) -> service
    "straz": Role.PSP, "strazak": Role.PSP, "psp": Role.PSP, "pozarn": Role.PSP,
    "pogotow": Role.PRM, "karetk": Role.PRM, "prm": Role.PRM, "ratownik": Role.PRM, "medyk": Role.PRM,
    "lekarz": Role.PRM, "polic": Role.POL, "pol": Role.POL, "radiowoz": Role.POL, "patrol": Role.POL,
}
KOLORY = {"czerwon": Priority.RED, "zolt": Priority.YELLOW, "zielon": Priority.GREEN, "pilne": Priority.RED}
USUN = ("bez", "usun", "zabierz", "nie trzeba", "niepotrzebn", "odwolaj", "wycofaj")
ZATWIERDZ = ("zatwierdz", "potwierdz", "akceptuj", "zgoda", "wysylaj", "wyslij", "dysponuj", "jedz")
TAK = {"tak", "ok", "okej", "dobra", "zgoda", "potwierdzam", "zatwierdzam"}
PYTANIA = ("ile", "kto", "gdzie", "kiedy", "czy", "jak dlugo", "co z", "jaki", "ktore", "ktora", "dlaczego")


@dataclass
class Intencja:
    akcja: str = "nieznane"        # kolejka | tablica | otworz | decyzja | zatwierdz | nowe | statystyki
                                   # | pytanie | odpowiedz | nieznane
    zgloszenie: int | None = None
    priorytet: Priority | None = None
    dodaj: list[Role] = field(default_factory=list)
    usun: list[Role] = field(default_factory=list)
    zatwierdz: bool = False
    tresc: str = ""                # text of a reply to the help point


def _sluzby_w(fragment: str) -> list[Role]:
    out = []
    for word in re.findall(r"[a-z]+", fragment):
        for stem, role in SLUZBY.items():
            if word.startswith(stem) and (stem != "pol" or word in ("pol", "pol.")) and role not in out:
                out.append(role)
    return out


def rozpoznaj(text: str, rola: Role = Role.OPER) -> Intencja:
    t = _f(text).strip().rstrip(".!")
    i = Intencja()
    if not t:
        return i
    words = t.split()

    m = re.search(r"(?:#|\bnr\.?\s*|\bzgloszeni\w*\s+|\botworz\s+|\bsprawa\s+|\bzakoncz\w*\s+(?:interwencj\w*\s+)?"
                  r"|\bzamknij\s+(?:interwencj\w*\s+)?|^)(\d{1,6})\b", t)
    if m:
        i.zgloszenie = int(m.group(1))

    for stem, color in KOLORY.items():
        if re.search(rf"\b{stem}", t):
            i.priorytet = color

    # services: "bez policji" removes, everything else adds
    usun_m = re.search(rf"\b({'|'.join(USUN)})\b(.*)", t)
    if usun_m:
        i.usun = _sluzby_w(usun_m.group(2))
        i.dodaj = [s for s in _sluzby_w(t[:usun_m.start()]) if s not in i.usun]
    else:
        i.dodaj = _sluzby_w(t)

    i.zatwierdz = any(re.search(rf"\b{w}", t) for w in ZATWIERDZ) or t in TAK

    # "odpowiedz: karetka za 10 minut" / "odpowiedz jako pogotowie: ..." -> reply to the help point
    m_odp = re.match(r"^\s*(odpowiedz|odpowiedz|odpisz|przekaz wezlowi|do wezla)\b(.*)$", t)
    if m_odp and rola == Role.OPER:
        raw = text.strip()
        body = raw.split(":", 1)[1] if ":" in raw else raw.split(maxsplit=1)[1] if len(raw.split()) > 1 else ""
        head = t.split(":", 1)[0] if ":" in raw else ""
        i.akcja, i.tresc = "odpowiedz", body.strip()
        i.dodaj = _sluzby_w(head)
        return i

    if rola != Role.OPER:
        if re.search(r"\b(kolejk|lista|co mamy|moje sprawy)", t):
            i.akcja = "kolejka"
        elif re.search(r"\b(co nowego|nowe|nowosci)\b", t):
            i.akcja = "nowe"
        elif re.search(r"\b(statystyk)", t):
            i.akcja = "statystyki"
        elif i.zgloszenie and len(words) <= 3:
            i.akcja = "otworz"
        else:
            i.akcja = "odpowiedz"  # free text from a service is its reply to the open case
        return i

    if re.search(r"\b(zakoncz|zamknij|koniec interwencji|interwencja zakonczona)", t) and i.zgloszenie:
        i.akcja = "zakoncz"
        return i
    if re.search(r"\b(kolejk|lista zgloszen|co (mamy|czeka)|pokaz zgloszenia)", t) and not i.zgloszenie:
        i.akcja = "kolejka"
    elif re.search(r"\b(tablic|sytuacj|kto gdzie|kogo gdzie|gdzie (jedzie|jada|sa)|stan sluzb|podsumuj)", t):
        i.akcja = "tablica"
    elif re.search(r"\b(co nowego|nowosci)\b", t) or t == "nowe":
        i.akcja = "nowe"
    elif re.search(r"\b(statystyk)", t):
        i.akcja = "statystyki"
    elif t.endswith("?") or words[0] in PYTANIA or any(t.startswith(p + " ") for p in PYTANIA):
        i.akcja = "pytanie"  # before decisions: "co z pogotowiem?" names a service but asks
    elif i.priorytet or i.dodaj or i.usun:
        i.akcja = "decyzja"
    elif i.zatwierdz:
        i.akcja = "zatwierdz"
    elif i.zgloszenie and len(words) <= 3:
        i.akcja = "otworz"
    return i


def z_modelu(data: dict) -> Intencja:
    """Intent returned by the model (fallback) -> the same structure."""
    def roles(xs):
        return [Role(x) for x in xs or [] if x in ("PSP", "PRM", "POL")]
    try:
        color = Priority(data.get("priorytet")) if data.get("priorytet") else None
    except ValueError:
        color = None
    nr = data.get("zgloszenie")
    return Intencja(akcja=str(data.get("akcja") or "nieznane"), zgloszenie=nr if type(nr) is int and nr > 0 else None,
                    priorytet=color, dodaj=roles(data.get("dodaj")), usun=roles(data.get("usun")),
                    zatwierdz=data.get("akcja") == "zatwierdz", tresc=str(data.get("tresc") or ""))


def policz(text: str, board: dict) -> str | None:
    """Counting questions answered straight from the board ("ile czeka na decyzję?", "ile ma straż?")."""
    t = _f(text)
    if not re.search(r"\bile\b", t):
        return None
    if re.search(r"(decyzj|czeka|nieprzydziel|bez przydzial)", t):
        n = board["waiting_for_decision"]
        return f"Na decyzję czeka {n} zgłoszeń." if n != 1 else "Na decyzję czeka 1 zgłoszenie."
    for stem, color in KOLORY.items():
        if stem in t:
            return f"Zgłoszeń w kolorze {color}: {board['by_priority'].get(str(color), 0)}."
    sl = _sluzby_w(t)
    if len(sl) == 1:
        names = {Role.PSP: "Straż", Role.PRM: "Pogotowie", Role.POL: "Policja"}
        return f"{names[sl[0]]} ma przydzielonych zgłoszeń: {board['by_service'].get(str(sl[0]), 0)}."
    if re.search(r"(zgloszen|spraw|wszystk|aktywn)", t):
        return f"Aktywnych zgłoszeń: {len(board['cases'])}."
    return None
