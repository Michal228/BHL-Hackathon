"""Public API of Skracacz and Weryfikator, used by the node and services."""

from sedno.agents.jezyk import PROMPTS

from .shortening.facts import (
    WYMAGANE,
    brak_informacji,
    brakujace_wymagane,
    fakt_z_wezwania,
    kluczowy_z_urzedu,
    usun_duplikaty_niepewnosci,
    uzupelnij,
    zbedne_tresci,
    zmyslona_niepewnosc,
)
from .shortening.llm_tasks import (
    SCHEMA_FAKTY,
    SCHEMA_POROWNANIE,
    SCHEMA_SKRACACZ,
    TLUMACZ_NA_EN,
    compare_variant,
    fakty,
    skracacz,
)
from .shortening.pipeline import Event, OnEvent, WynikSkrotu, run_shortening
from .shortening.text import dodane_liczby, slowa, zgubiona_negacja, zgubiona_niepewnosc
from .shortening.variants import WARIANTY, braki_do_poprawy, problemy, wybierz
from .shortening.verification import OCENY, cytat_jest_w_skrocie, fakt_doslownie_w_skrocie, przypisz_dowody

__all__ = [
    "Event", "OCENY", "OnEvent", "PROMPTS", "SCHEMA_FAKTY", "SCHEMA_POROWNANIE", "SCHEMA_SKRACACZ",
    "TLUMACZ_NA_EN", "WARIANTY", "WYMAGANE", "WynikSkrotu", "brak_informacji", "braki_do_poprawy",
    "brakujace_wymagane", "cytat_jest_w_skrocie", "dodane_liczby", "fakt_doslownie_w_skrocie",
    "fakt_z_wezwania", "fakty", "kluczowy_z_urzedu", "porownaj", "problemy", "przypisz_dowody",
    "skracacz", "skroc", "slowa", "usun_duplikaty_niepewnosci", "uzupelnij", "wybierz", "zbedne_tresci",
    "zgubiona_negacja", "zgubiona_niepewnosc", "zmyslona_niepewnosc",
]


async def porownaj(lista_faktow: list[str], skrot: str, oryginal: str = "") -> tuple[list[dict], list[str], float]:
    """Return ratings in fact order, additions and the model's response time."""
    return await compare_variant(lista_faktow, skrot, oryginal, match_literal=fakt_doslownie_w_skrocie)


async def skroc(tekst: str, on_event: OnEvent = None) -> WynikSkrotu:
    """Generate and verify variants, using the original if none passes."""
    return await run_shortening(tekst, on_event, shorten=skracacz, extract=fakty, compare=porownaj)
