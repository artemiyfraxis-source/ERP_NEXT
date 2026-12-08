"""Выделение коаксиала из СТО ФРАК-001-2026 ред. 4 в СТО ФРАК-003-2026 (03.12.2026, T1a-2): строки перенесены дословно,
в 001 они учтены в `moved_codes`, ни одна строка ред. 4 не потеряна и не задвоена."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.modules.techcards.td_sto import STO_FILE, sto_defects, sto_row_codes

DATA = STO_FILE.parent
R4 = Path(__file__).resolve().parents[1] / "fixtures" / "sto-frak-001-2026-r4.json"


def _load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _rows(document: dict[str, Any]) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}

    def walk(sections: list[dict[str, Any]]) -> None:
        for section in sections:
            for row in section.get("rows") or []:
                assert row["code"] not in found, row["code"]
                found[row["code"]] = row
            walk(section.get("subsections") or [])
    walk(document["sections"])
    return found


r4doc = _load(R4)
r4 = _rows(r4doc)
doc001 = _load(STO_FILE)
d001 = _rows(doc001)
doc003 = _load(DATA / "sto-frak-003-2026.json")
d003 = _rows(doc003)
code_map: dict[str, str] = doc003["code_map"]


def test_code_map_is_a_bijection_onto_exactly_the_58_moved_codes():
    assert len(code_map) == 58 and len(set(code_map.values())) == 58
    assert set(code_map) <= set(r4)
    assert set(code_map.values()) == set(d003)
    assert {row["old_code"]: code for code, row in d003.items()} == code_map


def test_001_lists_every_moved_row_in_moved_codes_and_no_longer_holds_it():
    assert doc001["moved_codes"] == code_map and doc001["moved_doc"] == "СТО ФРАК-003-2026"
    assert set(d001).isdisjoint(code_map)
    assert doc001["retired_codes"] == r4doc["retired_codes"]
    assert set(doc001["moved_codes"]).isdisjoint(doc001["retired_codes"])


def test_no_row_of_revision_4_is_lost_or_duplicated():
    assert set(d001) | set(code_map) | set(doc001["retired_codes"]) >= set(r4)
    assert set(d001) | set(code_map) == set(r4)
    assert {code_map[old] for old in code_map} == set(d003)
    assert len(r4) == len(d001) + len(d003) == 352


def test_003_rows_equal_the_revision_4_rows_except_the_code():
    # В 003 переписаны только ссылки внутри критерия: «см. 4.4.5» → «см. 5.5», библиография [2], [3] → [1], [2];
    # и исправлены индексы S-параметров, сбитые при переносе из PDF (5.8.1, 5.8.2; 08.12.2026).
    retargeted = {"5.6.1": [("criterion", "[2], [3]", "[1], [2]")], "5.6.10": [("criterion", "см. 4.4.5", "см. 5.5")],
                  "5.8.1": [("criterion", "(S , S ) выше КД/11 22 ДИ", "(S11, S22) выше КД/ДИ")],
                  "5.8.2": [("criterion", "(S ) 21 сборки", "(S21) сборки"), ("method", "ВАЦ (S ) 21", "ВАЦ (S21)")]}
    for old, new in code_map.items():
        moved = {key: value for key, value in d003[new].items() if key not in ("code", "old_code")}
        expected = {key: value for key, value in r4[old].items() if key != "code"}
        for field, before, after in retargeted.get(new, []):
            assert before in expected[field], new
            expected[field] = expected[field].replace(before, after)
        assert moved == expected, new
    for code, row in d001.items():
        assert row == r4[code], code


def test_003_has_the_header_sections_and_empty_actions():
    assert (doc003["designation"], doc003["revision"], doc003["date"]) == ("СТО ФРАК-003-2026", "1", doc001["date"])
    assert doc003["title"] == "Кабельные сборки коаксиальные. Типовые дефекты и критерии приёмки"
    assert [section["code"] for section in doc003["sections"]] == [f"5.{n}" for n in range(1, 9)]
    assert doc003["actions"] == []
    assert doc001["revision"] == "4"


def test_readers_see_both_standards_but_never_the_moved_old_codes():
    assert sto_row_codes().isdisjoint(code_map)
    assert sto_row_codes() == set(d001) | set(d003)
    assert all(row["code"] not in code_map for row in sto_defects(["CUT_WIRE", "STRIP_COAX", "PRS_SLEEVE_coax", "INS_housing_COAX"]))
