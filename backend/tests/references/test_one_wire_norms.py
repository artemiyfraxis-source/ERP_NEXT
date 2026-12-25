"""An article is found whichever decimal sign it is written with (#1622), one wire takes nothing from a cell that is not for one wire
(`technology.cell_gap`), and nothing else of the norm lookup changes (coordinator 23.12.2026): 455 contacts and lugs of the repository's
mirror × 31 sizes of the wires of its БД.ПРОВ, every field of every pair against the answers of main (`one_wire_norms.py`)."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest

from tests.references.one_wire_norms import OF_THE_WIRE, PRINTED, one_wire_norms, other_sign, read, terminals

FIELDS = (*OF_THE_WIRE, *(f"printed {name}" for name in PRINTED))
NOT_FOUND = ("",) * (len(FIELDS) - 1) + ("⚠ НЕТ ДАННЫХ",)


@pytest.fixture(scope="module")
def answers():
    """(main, ours): (article asked, wire) → its norm."""
    return read(Path(__file__).parent / "fixtures" / "one_wire_norms_main.tsv"), one_wire_norms()


# The one contact of the mirror whose cell lists two wires too («сдвоенный провод 0,5+0,5 мм²: …»): main gave one wire its list of single sizes and, thicker
# ones, the last height +10 % with the force of other contacts.
FOR_TWO_WIRES = "284263-1"


def test_a_row_main_finds_gives_every_wire_every_field_it_gives_on_main(answers):
    """14 099 of 14 105 pairs, field by field; the six that lose their number are named, none gains one."""
    main, ours = answers
    stored = {row.article for row in terminals() if row.article}
    assert len(stored) == 455 and ours.keys() == main.keys()
    found = [key for key in main if key[0] in stored]
    assert len(found) == 455 * 31 and sum(bool(main[key][0] or main[key][1]) for key in found) > 5000
    changed = {key for key in found if main[key] != ours[key]}
    assert {key[0] for key in changed} == {FOR_TWO_WIRES}
    lost = {wire: main[article, wire][-3:-1] for article, wire in changed if any(main[article, wire][-3:-1]) and not any(ours[article, wire][-3:-1])}
    assert len(changed) == len(lost) == 6 and lost == {
        "16 AWG 1,31 мм²": ("1,52 ± 0,05", ""), "16 AWG 1,5 мм²": ("1,52 ± 0,05", ""), "14 AWG 2,5 мм²": ("1,67 ± 0,05", "311"), "12 AWG 3,31 мм²": ("1,67 ± 0,05", "334"),
        "10 AWG 5,26 мм²": ("1,67 ± 0,05", ""), "8 AWG — мм²": ("1,67 ± 0,05", "")}
    applicator = FIELDS.index("applicator"), FIELDS.index("printed applicator")
    assert {(number, value) for key in changed for number, value in enumerate(ours[key]) if value and number not in applicator} == set()


def test_an_article_with_the_other_sign_gives_what_its_row_gives(answers):
    main, ours = answers
    turned = {other_sign(row.article): row.article for row in terminals() if other_sign(row.article)}
    changed = Counter()
    for (article, wire), norm in ours.items():
        if article not in turned:
            continue
        assert main[article, wire] == NOT_FOUND, article  # on main the card had no row
        assert norm == main[turned[article], wire], (article, wire)
        changed["изменилась"] += norm != NOT_FOUND
        changed["печатается высота или усилие"] += bool(norm[-3] or norm[-2])
        changed["только аппликатор"] += norm != NOT_FOUND and not (norm[-3] or norm[-2])
    assert (len(turned), changed) == (104, {"изменилась": 2414, "печатается высота или усилие": 1019, "только аппликатор": 1395})
