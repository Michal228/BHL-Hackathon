"""Filter, classify and complete the facts extracted from an original call."""

from sedno.agents.jezyk import aktywny as language

from .text import fold, has_negation, is_negative_word, normalize, numbers, stem, tokens

WYMAGANE = ("adres",)
_SERVICE_WORDS = (
    "polic", "straż", "straz", "strażak", "lekarz", "karetk", "pogotow", "ratownik", "medyczn", "szpital",
    "wydoby", "ewakuac", "police", "fire", "doctor", "ambulance", "medical", "hospital", "rescue", "evacuat",
)


def kluczowy_z_urzedu(fakt: str) -> bool:
    """Facts that stay required regardless of the model's classification."""
    folded = fold(fakt)
    profile = language()
    return (
        folded.startswith(fold(profile.miejsce))
        or any(char.isdigit() for char in folded)
        or bool(numbers(fakt))
        or has_negation(fakt)
        or any(fold(marker) in folded for marker in profile.niepewnosc_fakt)
        or any(fold(word) in folded for word in _SERVICE_WORDS)
    )


def brak_informacji(fakt: str) -> bool:
    """Recognize a missing-address marker such as 'miejsce: nieznane'."""
    words = tokens(fakt)
    profile = language()
    return (len(words) <= 3
            and any(word.startswith(profile.nieznane) for word in words)
            and any(word in profile.slowa_adresu for word in words))


def _places(facts: list[str]) -> list[str]:
    prefix = language().miejsce
    return [fact for fact in facts if fact.lower().startswith(prefix)]


def brakujace_wymagane(lista_faktow: list[str]) -> list[str]:
    """A general place is enough to pass the required-address check."""
    return [] if _places(lista_faktow) else list(WYMAGANE)


def uzupelnij(tekst: str, odpowiedzi: dict[str, str]) -> str:
    """Append answers before the call is processed again."""
    labels = {"adres": "Adres" if language().kod == "pl" else "Address"}
    additions = [f"{labels.get(key, key)}: {normalize(value)}."
                 for key, value in odpowiedzi.items() if normalize(value)]
    return normalize(tekst.rstrip(".") + ". " + " ".join(additions)) if additions else tekst


def _is_uncertain(fact: str) -> bool:
    return any(marker in fact.lower() for marker in language().niepewnosc_fakt)


def _uncertainty_free_stems(fact: str) -> set[str]:
    profile = language()
    ignored = profile.nieznaczace | profile.ogolne | profile.slowa_niepewnosci
    return {stem(word) for word in tokens(fact) if word not in ignored}


def _duplicates_uncertain_fact(fact: str, existing: list[str]) -> bool:
    if not _is_uncertain(fact):
        return False
    stems = _uncertainty_free_stems(fact)
    return bool(stems) and any(
        _is_uncertain(previous) and stems <= (_uncertainty_free_stems(previous) | {"niew", "unkn"})
        for previous in existing
    )


def usun_duplikaty_niepewnosci(lista: list[str]) -> list[str]:
    """Keep the first of two uncertainty facts describing the same content."""
    unique: list[str] = []
    for fact in lista:
        if not _duplicates_uncertain_fact(fact, unique):
            unique.append(fact)
    return unique


def fakt_z_wezwania(fakt: str, oryginal: str) -> bool:
    """Require a word from the original to corroborate a negation or uncertain fact."""
    if not (has_negation(fakt) or _is_uncertain(fakt)):
        return True
    profile = language()
    ignored = profile.nieznaczace | profile.ogolne | profile.negacje
    fact_stems = {stem(word) for word in tokens(fakt) if word not in ignored and not is_negative_word(word)}
    return not fact_stems or bool(fact_stems & {stem(word) for word in tokens(oryginal)})


def zmyslona_niepewnosc(fakt: str, oryginal: str) -> bool:
    """Find uncertainty in a fact when the original has no uncertainty markers."""
    profile = language()
    fact, original = fold(fakt), fold(oryginal)
    return (any(fold(marker) in fact for marker in profile.niepewnosc_fakt)
            and not any(fold(marker) in original for marker in profile.niepewnosc_wezwanie))


def zbedne_tresci(skrot: str, prywatne: list[str]) -> list[str]:
    """Find parts of the call marked as noise that survived shortening."""
    profile = language()
    ignored = profile.nieznaczace | profile.prywatne_ogolne | profile.negacje
    variant_stems = {stem(word) for word in tokens(skrot)}
    return [noise for noise in prywatne
            if any(stem(word) in variant_stems for word in tokens(noise) if word not in ignored)]


def _location_question(facts: list[str], missing_address: bool) -> str | None:
    places = _places(facts)
    if missing_address or not places:
        return language().pytanie_adres
    if not any(char.isdigit() for place in places for char in place):
        return language().pytanie_miejsce
    return None


def _follow_up_questions(raw_questions: list[str], location_question: str | None) -> list[str]:
    questions = [normalize(question) for question in raw_questions if normalize(question)][:3]
    if not location_question:
        return questions
    location_words = language().slowa_pytan_o_miejsce
    other_questions = [question for question in questions if not any(
        word in question.lower() for word in location_words
    )]
    return [location_question, *other_questions[:2]]


def _fact_fields(item) -> tuple[str, str | None, bool]:
    # Older responses may contain strings instead of structured facts.
    if isinstance(item, dict):
        return normalize(item.get("fakt", "")), item.get("waga"), item.get("rodzaj") in ("szum", "prywatny")
    return normalize(item), None, False


def analyze_facts(data: dict, original: str) -> tuple[list[str], list[str], list[str], set[str]]:
    facts, noise, secondary = [], [], set()
    missing_address = False
    for item in data.get("fakty", []):
        fact, weight, is_noise = _fact_fields(item)
        if not fact:
            continue
        if is_noise:
            noise.append(fact)
        elif brak_informacji(fact):
            missing_address = True
        elif not zmyslona_niepewnosc(fact, original) and fakt_z_wezwania(fact, original):
            facts.append(fact)
            if weight == "pomocniczy" and not kluczowy_z_urzedu(fact):
                secondary.add(fact)

    facts = usun_duplikaty_niepewnosci(list(dict.fromkeys(facts)))
    # Repair a place that the model quoted but omitted the "miejsce:" prefix
    # for. A literal check prevents this repair from inventing an address.
    place = normalize(data.get("miejsce", ""))
    if (fold(place).startswith("chyba ") and fold(place) not in fold(original)
            and not any(fold(marker) in fold(original) for marker in language().niepewnosc_wyrazna)):
        # The model sometimes copies "chyba" from the prompt example even when
        # the caller supplied a definite address. Never transmit invented doubt.
        place = place.split(maxsplit=1)[1]
    if place and fold(place) != fold(language().nieznane) and fold(place) in fold(original):
        if not _places(facts):
            facts.insert(0, f"{language().miejsce}: {place}")
        missing_address = False
    questions = _follow_up_questions(data.get("dopytaj", []), _location_question(facts, missing_address))
    return facts, noise, questions, secondary.intersection(facts)
