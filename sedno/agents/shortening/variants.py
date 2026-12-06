"""Rules for accepting, ranking and revising proposed variants."""

from sedno.agents.jezyk import aktywny as language

from .text import tokens, slowa

WARIANTY = ("zwiezly", "krotki", "minimalny")


def problemy(oceny: list[dict], dodane: list[str], pomocnicze: set[str] | None = None,
             limit: int = 0) -> list[str]:
    """Human-readable reasons a variant fails; empty list = variant passes.

    Up to `limit` MISSING secondary facts are tolerated (config `dopuszczalne_pominiecia`); a changed
    meaning ("zmieniony") always fails, and key facts may never be missing.
    """
    secondary = pomocnicze or set()
    tolerated = [rating for rating in oceny if rating["ocena"] == "brak" and rating["fakt"] in secondary][:limit]
    failures = [f"{rating['ocena']}: {rating['fakt']}"
                for rating in oceny if rating["ocena"] != "zachowany" and rating not in tolerated]
    return failures + [f"dodane: {addition}" for addition in dodane]


def _length(text: str) -> int:
    """Length without punctuation: commas and full stops make a short text clearer, not longer."""
    return len(" ".join(tokens(text)))


def wybierz(warianty: dict[str, str], wyniki: dict[str, list[str]], oryginal: str = "",
            zbedne: dict[str, list[str]] | None = None) -> str | None:
    """Prefer variants without noise, then fewer words and characters, then later variants.

    A variant that is not shorter than the original is never chosen: then the original goes out.
    """
    accepted = [name for name in warianty if name in wyniki and not wyniki[name]]
    if oryginal:
        original_words = slowa(oryginal)
        accepted = [name for name in accepted
                    if _length(warianty[name]) < _length(oryginal) and slowa(warianty[name]) <= original_words]
    if not accepted:
        return None

    order = {name: index for index, name in enumerate(WARIANTY)}
    noise = zbedne or {}

    def rank(name: str) -> tuple[bool, int, int, int]:
        variant = warianty[name]
        return bool(noise.get(name)), slowa(variant), len(variant), -order.get(name, 0)

    return min(accepted, key=rank)


def braki_do_poprawy(wyniki: dict[str, list[str]]) -> list[str]:
    """What round 1 lost, for the round-2 prompt (facts lost by any variant, plus additions)."""
    messages = language().t
    unique: list[str] = []
    for reasons in wyniki.values():
        for reason in reasons:
            kind, _, detail = reason.partition(": ")
            item = messages.get(kind, messages["brak"]).format(detail)
            if item not in unique:
                unique.append(item)
    return unique
