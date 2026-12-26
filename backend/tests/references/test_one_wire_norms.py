"""An article is found whichever decimal sign it is written with (#1622), one wire takes nothing from a cell that is not for one wire
(`technology.cell_gap`), of a list it takes its own entry however the sizes are written, and nothing else of the norm lookup changes
(coordinator 23. and 25.12.2026): 455 contacts and lugs of the repository's mirror × 31 sizes of the wires of its БД.ПРОВ, every field of
every pair against the answers of main (`one_wire_norms.py`)."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
import re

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
    """13 200 of 14 105 pairs, field by field; six more lose their number, they are named; the rest are of the lists below."""
    main, ours = answers
    stored = {row.article for row in terminals() if row.article}
    assert len(stored) == 455 and ours.keys() == main.keys()
    found = [key for key in main if key[0] in stored]
    assert len(found) == 455 * 31 and sum(bool(main[key][0] or main[key][1]) for key in found) > 5000
    changed = {key for key in found if main[key] != ours[key] and key[0] not in LISTS}
    assert {key[0] for key in changed} == {FOR_TWO_WIRES} and len(LISTS) == 29
    lost = {wire: main[article, wire][-3:-1] for article, wire in changed if any(main[article, wire][-3:-1]) and not any(ours[article, wire][-3:-1])}
    assert len(changed) == len(lost) == 6 and lost == {
        "16 AWG 1,31 мм²": ("1,52 ± 0,05", ""), "16 AWG 1,5 мм²": ("1,52 ± 0,05", ""), "14 AWG 2,5 мм²": ("1,67 ± 0,05", "311"), "12 AWG 3,31 мм²": ("1,67 ± 0,05", "334"),
        "10 AWG 5,26 мм²": ("1,67 ± 0,05", ""), "8 AWG — мм²": ("1,67 ± 0,05", "")}
    applicator = FIELDS.index("applicator"), FIELDS.index("printed applicator")
    assert {(number, value) for key in changed for number, value in enumerate(ours[key]) if value and number not in applicator} == set()


# The lists main does not read: «0,50 мм2: …», «18 AWG (0,75 мм²): …», «AWG 16 (TXL): …». The production base has none of them (18.12.2026).
LISTS = {row.article: row.crimp_height for row in terminals() if row.article and ":" in row.crimp_height
         and not re.search(r"(?im)^\s*\d+(?:\s*[–—-]\s*\d+)?\s*AWG\s*:", row.crimp_height)}


def test_a_list_main_handed_over_whole_gives_every_wire_its_own_entry(answers):
    """Main printed the whole cell for every wire, beside «нет нормы» as well. Now the wire of an entry has it; the others — nothing, or, of a list by gauge, a calculated height."""
    main, ours = answers
    height, found, taken_from, printed = (FIELDS.index(name) for name in ("crimp_height", "found", "height_from", "printed crimp_height"))
    outcomes = Counter()
    for (article, wire), norm in ours.items():
        if article not in LISTS:
            continue
        before = main[article, wire]
        assert before[printed] == LISTS[article] and norm[printed] == norm[height] != LISTS[article]
        assert not norm[found] or norm[height] in LISTS[article]
        outcomes["строка есть" if before[found] else "строки нет", "своя запись" if norm[found] else "расчётная" if norm[taken_from] else "нет нормы"] += 1
    assert outcomes == {("строка есть", "своя запись"): 114, ("строка есть", "нет нормы"): 41, ("строки нет", "расчётная"): 18, ("строки нет", "нет нормы"): 726}
    of = lambda article, *wires: [ours[article, wire][height] for wire in wires]  # noqa: E731
    assert of("1241388-1", "20 AWG 0,5 мм²", "18 AWG 0,75 мм²", "18 AWG 1 мм²", "16 AWG 1,5 мм²") == ["1,13 - 1,23", "1,22 - 1,32", "1,31 - 1,41", ""]
    assert of("282110-1", "18 AWG 0,75 мм²", "18 AWG 1 мм²", "16 AWG 1,31 мм²", "14 AWG 2,5 мм²", "20 AWG 0,5 мм²") == ["1,14 ± 0,05", "1,22 ± 0,05", "1,40 ± 0,05", "1,54 ± 0,05", ""]
    assert of("3-1447221-3", "18 AWG 0,75 мм²", "18 AWG 0,82 мм²", "18 AWG 1 мм²", "16 AWG 1,31 мм²") == ["1,00 ± 0,05", "1,05 ± 0,05", "", "1,20 ± 0,05"]


def test_two_wires_in_one_contact_are_answered_by_every_row_as_on_main(answers):
    """To the letter, field by field (coordinator 25. and 26.12.2026): the lists above whole, the contact for two wires by its single sizes, no reason and no other decimal sign."""
    main, _ours = answers
    assert one_wire_norms(together=True) == main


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
