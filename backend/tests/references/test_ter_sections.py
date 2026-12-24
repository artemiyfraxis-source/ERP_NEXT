"""Which row of one terminal a wire is crimped by: the server prints the norms and the strip of that row on the sheet of the crimp, the
generator sets the cutting machine to the strip of the same row. The examples are shared — frontend/src/__fixtures__/terSections.json
(the image build of the site sees only frontend/); the frontend half is frontend/src/terSection.test.ts."""

import json
from pathlib import Path

import pytest

from app.modules.references.technology import (
    TerminalRecord,
    WireSection,
    fold_wire_section,
    matching_terminal_records,
    row_wire_section,
    terminal_record_for_section,
    wire_section,
)
from app.workflows.techcard_build import wire_row_finder
from tests.references.ter_row_cases import ANSWERS, answer, cases, hash_of

FIXTURE = json.loads((Path(__file__).resolve().parents[3] / "frontend" / "src" / "__fixtures__" / "terSections.json")
                     .read_text(encoding="utf-8"))
GOST_AWG = FIXTURE["gost_awg"]


def _section(item: dict) -> WireSection:
    """As `techcard_build._enrich_side` reads a wire: by its name, else by its row of the cable bases, folded — doubled."""
    row = item.get("row") or {}
    section = wire_section(item["wire"], GOST_AWG)
    section = section if section.label else row_wire_section({"AWG": row.get("awg"), "Сечение, мм2": row.get("mm2")}, GOST_AWG)
    return fold_wire_section(section, GOST_AWG) if item.get("folded") else section


@pytest.mark.parametrize("item", FIXTURE["articles"], ids=[f"{item['asked']}: {item['why']}" for item in FIXTURE["articles"]])
def test_the_server_takes_the_same_rows_of_a_terminal_as_the_generator(item):
    rows = [TerminalRecord(article=row) if isinstance(row, str) else TerminalRecord(article=row[0], article_bag=row[1]) for row in item["rows"]]
    taken = matching_terminal_records(rows, item["asked"])
    assert [index for index, row in enumerate(rows) if any(row is one for one in taken)] == item["take"]


def test_the_server_finds_the_row_of_a_wire_by_its_mark_as_the_generator_does():
    rows = [{"Марка": row["mark"], "Цвет": row["color"], "Артикул поставщика": row.get("supplier", "")} for row in FIXTURE["cables"]]
    find = wire_row_finder(rows)
    assert [(item["name"], next((at for at, row in enumerate(rows) if row is find(item["name"])), None)) for item in FIXTURE["marks"]] == [
        (item["name"], item["row"]) for item in FIXTURE["marks"]]


@pytest.mark.parametrize("item", FIXTURE["sections"], ids=[f"{item['wire']}: {item['why']}" for item in FIXTURE["sections"]])
def test_the_server_reads_the_section_of_a_wire_as_the_generator_does(item):
    section = _section(item)
    assert (section.awg, float(section.mm2)) == (item["awg"], item["mm2"])


@pytest.mark.parametrize("item", FIXTURE["picks"], ids=[f"{item['wire']}: {item['why']}" for item in FIXTURE["picks"]])
def test_the_server_takes_the_first_of_the_rows_the_generator_finds_for_the_wire(item):
    rows = [TerminalRecord.from_fields({"terArticle": "X", **FIXTURE["rows"][key]}) for key in item["rows"]]
    taken = terminal_record_for_section(rows, _section(item))
    assert [index for index, row in enumerate(rows) if row is taken] == item["pick"][:1]


def test_the_answers_the_generator_is_checked_by_are_the_servers_own():
    """5230 random pairs of a terminal's rows and a wire (`ter_row_cases`): the generator sets the machine by the very row the sheet of the crimp
    prints, or builds no card (frontend/src/terSection.test.ts reads the same answers)."""
    kept = json.loads(ANSWERS.read_text(encoding="utf-8"))
    made = cases(kept["seed"], kept["cases"])
    assert (hash_of(made), "".join(kept["answers"])) == (kept["hash"], "".join(answer(case) for case in made))
