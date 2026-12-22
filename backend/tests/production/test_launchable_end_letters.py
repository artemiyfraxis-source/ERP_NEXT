"""Буквы концов в этапах задания: карта с `endLetters == "АБ"` (правила генератора 7) пишет «(ст. А)» / «(ст. Б)»;
остальные карты — как раньше, байт в байт."""

from __future__ import annotations

import pytest

from app.modules.production.launchable import launch_route


def _document(ops: list[dict]) -> dict:
    return {
        "operations": [dict(op) for op in ops],
        "build_config": {"ops": [{"type": "assembly", "stage": "Опрессовка", "opNumber": f"OP-{i}", "tOp": 10}
                                 for i, _ in enumerate(ops, 1)]},
        "kit": {"part_quantity": "10"},
    }


def _descriptions(ops: list[dict]) -> list[str]:
    return [step.description for step in launch_route(_document(ops)).steps]


@pytest.mark.parametrize("side, letter", [("A", "А"), ("B", "Б")])
def test_new_card_writes_cyrillic_side_letter(side: str, letter: str):
    assert _descriptions([{"title": "Опрессовка", "side": side, "endLetters": "АБ"}]) == [f"Опрессовка (ст. {letter})"]


@pytest.mark.parametrize("ending", ["(А)", "(Б)", "(В)", "(A)", "(B)"])
def test_new_card_does_not_double_a_caption_suffix(ending: str):
    title = f"Опрессовка {ending}"
    assert _descriptions([{"title": title, "side": "B", "endLetters": "АБ"}]) == [title]


def test_new_card_without_side_has_no_suffix():
    assert _descriptions([{"title": "Резка", "side": "", "endLetters": "АБ"}]) == ["Резка"]


def test_old_card_keeps_latin_side_and_old_endings():
    assert _descriptions([
        {"title": "Опрессовка", "side": "A"},
        {"title": "Опрессовка", "side": "B"},
        {"title": "Опрессовка (А)", "side": "A"},
        {"title": "Опрессовка (В)", "side": "B"},
        {"title": "Опрессовка (Б)", "side": "B"},  # the old rule never knew «(Б)»: unchanged on purpose
        {"title": "Опрессовка", "side": "A", "endLetters": "AB"},  # any other value is an old card
    ]) == ["Опрессовка (ст. A)", "Опрессовка (ст. B)", "Опрессовка (А)", "Опрессовка (В)",
           "Опрессовка (Б) (ст. B)", "Опрессовка (ст. A)"]


def test_mixed_document_each_operation_follows_its_own_flag():
    assert _descriptions([
        {"title": "Опрессовка", "side": "A", "endLetters": "АБ"},
        {"title": "Опрессовка", "side": "A"},
        {"title": "Монтаж", "side": "B", "endLetters": "АБ"},
        {"title": "Монтаж", "side": "B"},
    ]) == ["Опрессовка (ст. А)", "Опрессовка (ст. A)", "Монтаж (ст. Б)", "Монтаж (ст. B)"]


def test_flag_on_the_config_operation_is_read_too():
    document = _document([{"title": "Опрессовка", "side": "B"}])
    document["build_config"]["ops"][0]["endLetters"] = "АБ"
    assert launch_route(document).steps[0].description == "Опрессовка (ст. Б)"
