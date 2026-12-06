"""Natural-language rules of the headquarters chats (no model)."""
from sedno.hq.models import Priority, Role
from sedno.hq.rozmowa import rozpoznaj


def test_operator_sentences():
    i = rozpoznaj("3 czerwony straż i pogotowie")
    assert (i.akcja, i.zgloszenie, i.priorytet, i.dodaj) == ("decyzja", 3, Priority.RED, [Role.PSP, Role.PRM])
    assert rozpoznaj("dodaj policję").dodaj == [Role.POL]
    i = rozpoznaj("bez policji")
    assert i.akcja == "decyzja" and i.usun == [Role.POL] and not i.dodaj
    assert rozpoznaj("to zielone").priorytet == Priority.GREEN
    assert rozpoznaj("otwórz 4").akcja == "otworz" and rozpoznaj("otwórz 4").zgloszenie == 4
    assert rozpoznaj("#12").zgloszenie == 12
    assert rozpoznaj("zatwierdź").akcja == "zatwierdz"
    assert rozpoznaj("ok").akcja == "zatwierdz"
    assert rozpoznaj("pokaż kolejkę").akcja == "kolejka"
    assert rozpoznaj("co nowego").akcja == "nowe"
    assert rozpoznaj("kto gdzie jedzie").akcja == "tablica"
    assert rozpoznaj("co z pogotowiem?").akcja == "pytanie"
    assert rozpoznaj("ile zgłoszeń czeka na decyzję?").akcja == "pytanie"
    i = rozpoznaj("wyślij karetkę i radiowóz")
    assert i.dodaj == [Role.PRM, Role.POL] and i.zatwierdz


def test_service_sentences():
    assert rozpoznaj("pokaż kolejkę", Role.PRM).akcja == "kolejka"
    assert rozpoznaj("otwórz 2", Role.PRM).akcja == "otworz"
    i = rozpoznaj("karetka będzie za 12 minut, nie ruszajcie rannego", Role.PRM)
    assert i.akcja == "odpowiedz"


def test_counting_questions_come_from_the_board():
    from sedno.hq.rozmowa import policz
    board = {"waiting_for_decision": 0, "cases": [{}, {}, {}],
             "by_priority": {"czerwony": 3, "żółty": 0, "zielony": 0}, "by_service": {"PSP": 3, "PRM": 3, "POL": 1}}
    assert policz("ile zgłoszeń czeka na decyzję?", board) == "Na decyzję czeka 0 zgłoszeń."
    assert policz("ile ma policja?", board) == "Policja ma przydzielonych zgłoszeń: 1."
    assert policz("ile jest czerwonych?", board) == "Zgłoszeń w kolorze czerwony: 3."
    assert policz("gdzie jest straż?", board) is None


def test_close_intervention_sentence():
    i = rozpoznaj("zakończ 2")
    assert i.akcja == "zakoncz" and i.zgloszenie == 2
    assert rozpoznaj("zamknij interwencję #3").akcja == "zakoncz"
