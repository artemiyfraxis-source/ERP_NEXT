"""An article is found whichever decimal sign it is written with, and nothing else of the norm lookup changes (#1622, coordinator
23.12.2026): 455 contacts and lugs of the repository's mirror × 31 sizes of the wires of its БД.ПРОВ, every field of every pair against
the answers of main (`one_wire_norms.py`)."""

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


def test_a_row_main_finds_gives_every_wire_every_field_it_gives_on_main(answers):
    main, ours = answers
    stored = {row.article for row in terminals() if row.article}
    assert len(stored) == 455 and ours.keys() == main.keys()
    found = [key for key in main if key[0] in stored]
    assert len(found) == 455 * 31 and sum(bool(main[key][0] or main[key][1]) for key in found) > 5000
    assert {(key, field): (was, now) for key in found for field, was, now in zip(FIELDS, main[key], ours[key]) if was != now} == {}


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
