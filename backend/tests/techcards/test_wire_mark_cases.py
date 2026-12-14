"""Shared vectors of the wire-mark rule (14.12.2026): `fixtures/wire-mark-cases.json` is read by this test AND by the
generator's `frontend/src/wireMarks.test.ts` (the TypeScript port `wireMarks.ts`), so the form and the ETK cannot drift
apart. A rule change = `wire_marks.py`, `wireMarks.ts` and the cases together."""

import json
from pathlib import Path

import pytest

from app.modules.references.domain import cable_key, pick_wire_row
from app.modules.references.wire_marks import WireMarks, mark_words, split_colour

CASES = json.loads((Path(__file__).parent / "fixtures" / "wire-mark-cases.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", CASES["words"], ids=lambda case: case["text"])
def test_mark_words(case):
    assert list(mark_words(case["text"])) == case["words"]


@pytest.mark.parametrize("case", CASES["split"], ids=lambda case: case["label"])
def test_split_colour(case):
    assert split_colour(case["label"]) == (case["mark"], case["colour"])


@pytest.mark.parametrize("case", CASES["finds"], ids=lambda case: f"{case['name']} / {len(case['rows'])} rows")
def test_find(case):
    marks = {cable_key(row["mark"]): row["mark"] for row in case["rows"]}
    found = WireMarks.of_rows([{"Марка": row["mark"], "Цвет": row["color"]} for row in case["rows"]]).find(case["name"])
    assert (marks[found.key] if found.key else "") == case["match"]
    assert (found.colour, list(found.similar)) == (case["colour"], case["similar"])
    if found.key:
        rows = [{"Цвет": row["color"]} for row in case["rows"] if cable_key(row["mark"]) == found.key]
        assert (pick_wire_row(rows, found.colour) or {}).get("Цвет", "") == case["rowColor"]


def test_the_cases_cover_the_rules():
    names = {case["name"] for case in CASES["finds"]}
    assert {"Силикон 28 AWG красный", "ПВВС 2x0,35-0,66", "МС 16-13 0,35 серебро", "ParLan Patch U/UTP Cat5e 4x2x0,60"} <= names


def test_the_python_lists_are_the_ones_the_typescript_port_is_checked_against():
    """Parity (review #1453): the palette, coating words, generic nouns and type-synonym spellings of THIS side, dumped into
    the shared file `parity`; `wireMarks.test.ts` asserts the same dump against the TypeScript lists. A change on one side
    only fails one of the two tests."""
    from app.modules.references.core_colors import _PALETTE
    from app.modules.references.wire_marks import FINISHES, GENERIC_LEADING_NOUNS, TYPE_SYNONYMS

    parity = CASES["parity"]
    assert parity["palette"] == [[name, stem, list(aliases)] for name, stem, aliases in _PALETTE]
    assert parity["finishes"] == sorted(FINISHES)
    assert parity["genericNouns"] == sorted(GENERIC_LEADING_NOUNS) == ["кабель", "провод", "шнур"]
    assert parity["synonymSpellings"] == [spelling for _pattern, spelling in TYPE_SYNONYMS]
    assert parity["synonymProbes"] == {text: list(mark_words(text)) for text in parity["synonymProbes"]}
