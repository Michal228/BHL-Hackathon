"""Text normalization and checks for numbers, negation and uncertainty."""

from sedno.agents.jezyk import aktywny as language

_FOLD = str.maketrans("ąćęłńóśźż", "acelnoszz")


def normalize(text: str) -> str:
    return " ".join(str(text).split())


def slowa(text: str) -> int:
    return len(text.split())


def tokens(text: str) -> list[str]:
    return "".join(char.lower() if char.isalnum() else " " for char in text).split()


def fold(text: str) -> str:
    return text.lower().translate(_FOLD)


def stem(word: str) -> str:
    # A short prefix matches common inflections such as "mieszkańcy" and "mieszkańców".
    return word.translate(_FOLD)[:4]


def numbers(text: str) -> set[int]:
    """Read digits and number words in the active language."""
    values = set()
    number_words = language().liczebniki
    for word in tokens(text):
        digits = "".join(char for char in word if char.isdigit())
        if digits:
            values.add(int(digits))
            continue
        folded = fold(word)
        for prefix, value in number_words.items():
            if folded.startswith(fold(prefix)):
                values.add(value)
                break
    return values


def dodane_liczby(oryginal: str, skrot: str) -> list[str]:
    """Report each number that appears only in the shortened text."""
    if not oryginal:
        return []
    template = language().t["liczba"]
    return [template.format(number) for number in sorted(numbers(skrot) - numbers(oryginal))]


def zgubiona_niepewnosc(oryginal: str, skrot: str) -> bool:
    profile = language()
    original = f" {fold(oryginal)} "
    shortened = f" {fold(skrot)} "
    return (any(fold(marker) in original for marker in profile.niepewnosc_wyrazna)
            and not any(fold(marker) in shortened for marker in profile.niepewnosc_w_skrocie))


def is_negative_word(word: str) -> bool:
    # An explicit list keeps words like "niedaleko" from counting as negated states.
    return word in language().negacje_slowa


def has_negation(text: str) -> bool:
    negations = {fold(word) for word in language().negacje}
    return any(fold(word) in negations or is_negative_word(word) for word in tokens(text))


def has_negative_meaning(text: str) -> bool:
    """Words that carry the negation in their meaning: "uwięzieni" = "nie mogą wyjść"."""
    stems = tuple(fold(stem) for stem in language().przeczenie_w_znaczeniu)
    return bool(stems) and any(fold(word).startswith(stems) for word in tokens(text))


def zgubiona_negacja(fakt: str, fragment: str) -> bool:
    return has_negation(fakt) and not (has_negation(fragment) or has_negative_meaning(fragment))
