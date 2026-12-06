"""Validate the verifier's ratings, quotes and reported additions."""

from collections.abc import Callable

from sedno.agents.jezyk import aktywny as language

from .text import dodane_liczby, normalize, stem, tokens, zgubiona_negacja, zgubiona_niepewnosc

OCENY = ("zachowany", "zmieniony", "brak")


def _content_stems(text: str) -> set[str]:
    ignored = language().nieznaczace
    return {stem(word) for word in tokens(text) if word not in ignored}


def fakt_doslownie_w_skrocie(fakt: str, skrot: str) -> list[str]:
    """Return matching words from the variant only when every meaningful word is present."""
    needed = _content_stems(fakt)
    if not needed:
        return []
    words = tokens(skrot)
    if not needed.issubset(stem(word) for word in words):
        return []
    return [word for word in words if stem(word) in needed]


def cytat_jest_w_skrocie(fragment: str, skrot: str, prog: float = 0.6) -> bool:
    """Check that the evidence quotes the variant with the required overlap."""
    words = tokens(fragment)
    if not words:
        return False
    variant_stems = {stem(word) for word in tokens(skrot)}
    return sum(stem(word) in variant_stems for word in words) / len(words) >= prog


def _other_fact_claims_quote(ratings: list[dict], index: int, quote_stems: set[str]) -> bool:
    own_fact = _content_stems(ratings[index]["fakt"])
    return any(
        other_index != index
        and other["ocena"] == "zachowany"
        # two facts about the same thing ("starsza pani" / "starsza pani na wózku") may share a quote
        and not own_fact & _content_stems(other["fakt"])
        and quote_stems & _content_stems(other["fragment"])
        and quote_stems & _content_stems(other["fakt"])
        for other_index, other in enumerate(ratings)
    )


def przypisz_dowody(oceny: list[dict]) -> None:
    """Remove a quote that only supports another fact. Update the ratings in place."""
    for index, rating in enumerate(oceny):
        if rating["ocena"] != "zachowany":
            continue
        quote_stems = _content_stems(rating["fragment"])
        if quote_stems & _content_stems(rating["fakt"]):
            continue
        if _other_fact_claims_quote(oceny, index, quote_stems):
            rating["ocena"], rating["fragment"] = "brak", ""


def _ratings_by_number(ratings: list[dict]) -> dict[int, dict]:
    indexed = {}
    for rating in ratings:
        try:
            indexed.setdefault(int(rating.get("nr")), rating)
        except (TypeError, ValueError):
            continue
    return indexed


def _check_rating(fact: str, rating: dict, variant: str, literal_words: list[str]) -> dict[str, str]:
    status = rating.get("ocena")
    if status not in OCENY:
        status = "brak"
    quote = normalize(rating.get("fragment", ""))
    if literal_words:
        status = "zachowany"
        if not cytat_jest_w_skrocie(quote, variant):
            quote = " ".join(literal_words)
    elif status == "zachowany":
        if not cytat_jest_w_skrocie(quote, variant):
            status = "brak"
        elif zgubiona_negacja(fact, quote):
            status = "zmieniony"
    return {"fakt": fact, "ocena": status, "fragment": quote}


def _check_additions(raw_additions: list[str], original: str, variant: str) -> list[str]:
    additions = [normalize(item) for item in raw_additions if normalize(item)]
    additions += [item for item in dodane_liczby(original, variant) if item not in additions]
    if original and zgubiona_niepewnosc(original, variant):
        additions.append(language().t["pewnosc"])
    return additions


def assess_variant(
    data: dict, facts: list[str], variant: str, original: str,
    match_literal: Callable[[str, str], list[str]],
) -> tuple[list[dict], list[str]]:
    indexed = _ratings_by_number(data.get("oceny", []))
    ratings = [_check_rating(fact, indexed.get(index, {}), variant, match_literal(fact, variant))
               for index, fact in enumerate(facts, 1)]
    przypisz_dowody(ratings)
    return ratings, _check_additions(data.get("dodane", []), original, variant)
