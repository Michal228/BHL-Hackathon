import asyncio

from sedno.agents.shrink import _format_problems, skroc


class FakeLLM:
    def __init__(self, pass_on_round: int | None):
        self.pass_on_round = pass_on_round
        self.shrink_calls = 0
        self.grade_calls = 0

    async def ask(self, system, user, schema):
        if "Wypisz osobno wszystkie fakty" in system:
            return {"fakty": ["miejsce: Tamka 12", "2 osoby ranne"]}
        if "Przepisz wezwanie" in system:
            self.shrink_calls += 1
            return {"zwiezly": "Tamka 12, 2 osoby ranne", "krotki": "Tamka 12, 2 rannych", "minimalny": "2 rannych"}
        self.grade_calls += 1
        passed = self.pass_on_round == self.grade_calls
        return {"warianty": [
            {"nazwa": name, "oceny": [
                {"fakt": "miejsce: Tamka 12", "ocena": "zachowany" if passed and name == "krotki" else "brak", "fragment": "Tamka 12" if passed and name == "krotki" else ""},
                {"fakt": "2 osoby ranne", "ocena": "zachowany", "fragment": "2 rannych"},
            ], "dodane": []}
            for name in ("zwiezly", "krotki", "minimalny")
        ]}


def test_selects_verified_variant():
    llm = FakeLLM(pass_on_round=1)
    result = asyncio.run(skroc("Tamka 12, dwie osoby są ranne.", llm))
    assert result.skrot == "Tamka 12, 2 rannych"
    assert result.wariant == "krotki"
    assert result.runda == 1
    assert result.odrzucone["minimalny"] == ["miejsce: Tamka 12"]


def test_second_round_then_original_fallback():
    llm = FakeLLM(pass_on_round=2)
    result = asyncio.run(skroc("Tamka 12, dwie osoby są ranne.", llm))
    assert result.wariant == "krotki" and result.runda == 2
    assert llm.shrink_calls == 2 and llm.grade_calls == 2
    failed = asyncio.run(skroc("Tamka 12, dwie osoby są ranne.", FakeLLM(pass_on_round=None)))
    assert failed.wariant == "oryginal"
    assert failed.skrot == failed.oryginal


def test_all_caps_radio_text_is_rejected_for_readability():
    assert _format_problems("DABON, LEOGANE. NIE MOGEMY SIĘ PRZEMIESZCIC.")
    assert not _format_problems("Dabon, Leogane. Nie możemy się przemieścić.")
