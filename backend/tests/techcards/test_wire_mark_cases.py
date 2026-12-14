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


def test_the_leading_generic_nouns_are_a_closed_list_and_the_frontend_has_the_same():
    from app.modules.references.wire_marks import GENERIC_LEADING_NOUNS

    assert GENERIC_LEADING_NOUNS == {"кабель", "провод", "шнур"}
    ts = (Path(__file__).parents[3] / "frontend" / "src" / "wireMarks.ts").read_text(encoding="utf-8")
    assert 'new Set(["кабель", "провод", "шнур"])' in ts
