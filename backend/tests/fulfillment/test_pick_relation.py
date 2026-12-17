"""«Набрано» against the КД article (owner 17.12.2026, production after #1472): the «замена» badge only for a real
replacement. Pairs from the production kit window (drawing article → picked stock article) and their opposites."""

import pytest

from app.modules.fulfillment.application import picked_differs, picked_text
from app.modules.fulfillment.pick_relation import REFINED, REPLACED, SAME, UNSURE, overall, relation


@pytest.mark.parametrize("kd, lot, expected", [
    # The same article written differently: no badge.
    ("Molex 39012060", "0039012060", SAME),
    ("Molex 39000079", "0039000079", SAME),
    ("Трубка ТВ-40 12мм", "ТВ-40 12мм", SAME),
    ("Трубка ТВ-40 16мм белая", "ТВ-40 16 белая", SAME),
    ("Трубка ТВ-40 6мм белая", "ТВ-40 6,0", SAME),
    ("Трубка ТВ-40 30мм белая", "ТВ-40 30", SAME),
    ("ТУТ 2/1мм, черная", "ТУТнг (2:1) 2/1", SAME),
    ("XHP-4", "xhp 4", SAME),
    # A real replacement: the badge stays.
    ("Трубка ТВ-40 15мм белая", "ТВ-40 16 белая", REPLACED),
    # A more specific article of the same thing: «уточнение артикула», no badge.
    ("DS1035-78M", "DS1035-78-MBNS", REFINED),
    ("DS1045-50PA1", "DS1045-50-PA1-02", REFINED),
    ("2РМТ42КПН50Г2В1В", "2РМТ42КПН50Г2В1В1", REFINED),
    ('TS-1 "Banana"', "TS-1-BLACK", REFINED),
    ("МГТФ 0,2", "МГТФ", REFINED),
    ("Компаунд", "ЭЗК-6", REFINED),
    # Opposites: both sides state it and it differs.
    ("ТВ-40 2,5", "ТВ-40 25", REPLACED),
    ("0039012060", "0039012061", REPLACED),
    ("ТУТ 2/1 черная", "ТУТ 2/1 белая", REPLACED),
    ("TS-1 black", "TS-1 white", REPLACED),
    ("XHP-4", "XHP-6", REPLACED),
    ("XHP-4", "XHP-40", REPLACED),
    ("PB-01", "PLUG-4MM-RD", REPLACED),
    # Nothing to compare: neutral, never the badge.
    ("PB-01", "", UNSURE),
    ("", "PLUG-4MM-RD", ""),
])
def test_relation_of_the_picked_article_to_the_drawing(kd, lot, expected):
    assert relation(kd, lot) == expected
    assert picked_differs(kd, lot) is (expected == REPLACED)


def test_the_row_takes_the_worst_picked_lot_and_the_print_marks_only_a_replacement():
    assert overall("Трубка ТВ-40 16мм белая", ["ТВ-40 16 белая", "ТВ-40 16"]) == SAME
    assert overall("DS1035-78M", ["DS1035-78-MBNS", "DS1035-78M"]) == REFINED
    assert overall("Трубка ТВ-40 16мм белая", ["ТВ-40 16 белая", "ТВ-40 15 белая"]) == REPLACED
    assert overall("XHP-4", []) == ""
    assert picked_text("Molex 39012060", "0039012060") == "0039012060"
    assert picked_text("DS1035-78M", "DS1035-78-MBNS") == "DS1035-78-MBNS"
    assert picked_text("Трубка ТВ-40 15мм белая", "ТВ-40 16 белая") == "ТВ-40 16 белая (замена)"
