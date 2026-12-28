"""An article is found whichever decimal sign it is written with (#1622), of a list one wire takes its own entry however the sizes are written, and
nothing else of the norm lookup changes (coordinator 23., 25. and 26.12.2026) but the «+10 %» norm of a wire too thick for the contact (`limited`, owner 28.12.2026): 455 contacts and lugs of the repository's mirror × 31 sizes of the wires
of its БД.ПРОВ, every field of every pair against the answers of main (`one_wire_norms.py`)."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
import re

import pytest

from tests.references.one_wire_norms import OF_THE_WIRE, PRINTED, one_wire_norms, other_sign, read, terminals

FIELDS = (*OF_THE_WIRE, *(f"printed {name}" for name in PRINTED))
NOT_FOUND = ("",) * (len(FIELDS) - 1) + ("⚠ НЕТ ДАННЫХ",)


def limited(norm, wire: str):
    """What stays of main's answer: of a «+10 %» height more than two steps of the even gauge row past a table that ends at 18 AWG or thicker, more than one past a thinner end —
    nothing but the applicator (owner 28.12.2026: «не более 2 шагов по авг у больших и не больше 1 шага у маленьких»)."""
    taken_from, thinner = norm[FIELDS.index("height_from")], norm[FIELDS.index("height_thinner")]
    if not taken_from or thinner:
        return norm
    end, awg = int(taken_from.split()[0]), int(wire.split()[0])
    return norm if end - awg <= (4 if end <= 18 else 2) else ("",) * (len(FIELDS) - 1) + norm[-1:]


@pytest.fixture(scope="module")
def answers():
    """(main, ours): (article asked, wire) → its norm."""
    return read(Path(__file__).parent / "fixtures" / "one_wire_norms_main.tsv"), one_wire_norms()


def test_a_row_main_finds_gives_every_wire_every_field_it_gives_on_main(answers):
    """13 206 of 14 105 pairs, field by field; the rest are of the lists below. 284263-1 is among them: its cell names two wires too («сдвоенный провод 0,5+0,5 мм²: …»), and one
    wire has its single sizes of it, as on main."""
    main, ours = answers
    stored = {row.article for row in terminals() if row.article}
    assert len(stored) == 455 and ours.keys() == main.keys()
    found = [key for key in main if key[0] in stored]
    assert len(found) == 455 * 31 and sum(bool(main[key][0] or main[key][1]) for key in found) > 5000
    assert {key for key in found if limited(main[key], key[1]) != ours[key] and key[0] not in LISTS} == set() and len(LISTS) == 29
    # of 3 096 «+10 %» norms of the mirror the wire is within the limit in 762 — those are as on main
    thick = [key for key in found if key[0] not in LISTS and main[key][FIELDS.index("height_from")] and not main[key][FIELDS.index("height_thinner")]]
    assert (len(thick), sum(main[key] != ours[key] for key in thick)) == (3096, 2334)
    assert {wire: ours["284263-1", wire][-3:-1] for article, wire in found if article == "284263-1" and any(ours[article, wire][-3:-1])} == {
        "16 AWG 1,31 мм²": ("1,52 ± 0,05", ""), "16 AWG 1,5 мм²": ("1,52 ± 0,05", ""), "14 AWG 2,5 мм²": ("1,67 ± 0,05", "311"), "12 AWG 3,31 мм²": ("1,67 ± 0,05", "334")}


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
    assert outcomes == {("строка есть", "своя запись"): 114, ("строка есть", "нет нормы"): 41, ("строки нет", "расчётная"): 11, ("строки нет", "нет нормы"): 733}
    of = lambda article, *wires: [ours[article, wire][height] for wire in wires]  # noqa: E731
    assert of("1241388-1", "20 AWG 0,5 мм²", "18 AWG 0,75 мм²", "18 AWG 1 мм²", "16 AWG 1,5 мм²") == ["1,13 - 1,23", "1,22 - 1,32", "1,31 - 1,41", ""]
    assert of("282110-1", "18 AWG 0,75 мм²", "18 AWG 1 мм²", "16 AWG 1,31 мм²", "14 AWG 2,5 мм²", "20 AWG 0,5 мм²") == ["1,14 ± 0,05", "1,22 ± 0,05", "1,40 ± 0,05", "1,54 ± 0,05", ""]
    assert of("3-1447221-3", "18 AWG 0,75 мм²", "18 AWG 0,82 мм²", "18 AWG 1 мм²", "16 AWG 1,31 мм²") == ["1,00 ± 0,05", "1,05 ± 0,05", "", "1,20 ± 0,05"]


def test_an_article_with_the_other_sign_gives_what_its_row_gives(answers):
    main, ours = answers
    turned = {other_sign(row.article): row.article for row in terminals() if other_sign(row.article)}
    changed = Counter()
    for (article, wire), norm in ours.items():
        if article not in turned:
            continue
        assert main[article, wire] == NOT_FOUND, article  # on main the card had no row
        assert norm == limited(main[turned[article], wire], wire), (article, wire)
        changed["изменилась"] += norm != NOT_FOUND
        changed["печатается высота или усилие"] += bool(norm[-3] or norm[-2])
        changed["только аппликатор"] += norm != NOT_FOUND and not (norm[-3] or norm[-2])
    assert (len(turned), changed) == (104, {"изменилась": 2166, "печатается высота или усилие": 542, "только аппликатор": 1624})
