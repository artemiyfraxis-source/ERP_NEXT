"""«В архив»: сопоставление операций ЭТК с архивными карточками (archive_keep.py). Случаи — общий файл с фронтендом
(`frontend/src/archiveKeepCases.json`, там же его читает archivedRefs.test.ts): один вход, один ожидаемый результат."""

import json
from pathlib import Path

import pytest

from app.modules.techcards.archive_keep import code_key, kept_of_card

CASES = json.loads((Path(__file__).resolve().parents[3] / "frontend" / "src" / "archiveKeepCases.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(("code", "expected"), CASES["keys"])
def test_code_key(code, expected):
    assert code_key(code) == expected


@pytest.mark.parametrize("case", CASES["cards"], ids=lambda case: case["name"])
def test_kept_of_card(case):
    assert kept_of_card(case["document"]) == case["expect"]
