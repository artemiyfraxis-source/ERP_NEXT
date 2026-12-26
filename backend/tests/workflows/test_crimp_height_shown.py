"""What the outputs of the backend print for a height that is not the maker's own (coordinator 26.12.2026): the setup of the automatic plan, the line of the revision journal, the check of a press
setup and the check of the card — the number with its mark, never alone. The case is the one of the review: two wires of 0,5 mm² in the contact 1062-20-0222 of the repository's base."""

from __future__ import annotations

from dataclasses import replace

import pytest

from app.modules.production.autoplan import setup_key
from app.modules.techcards import etk_derive
from app.modules.techcards.etk_builder import build_etk
from app.modules.techcards.operation_cards import OperationCardStep
from app.shared.crimp_norm import height_text, heights_text
from app.workflows import press_setup_check as press
from app.workflows.techcard_build import enrich_terminal_norms
from tests.references.one_wire_norms import terminals
from tests.workflows.test_techcard_build_crimp_gaps import CARDS, OTHER, TEMPLATES, _checks, _document, _operation

CONTACT = next(record for record in terminals() if record.article == "1062-20-0222")
WIRES = ("НВ4 0,5 красный", "НВ4 0,5 черный")
SUM = "по сумме сечений 1 мм² — подтвердить на пробных образцах"
SHOWN = f"1,22 - 1,30 мм ({SUM})"
CALCULATED = "расчётная: вне диапазона производителя, от 16 AWG +10 % — подтвердить на пробных образцах"


def _card(*wires: str, kind: str = "prsTerm", **end) -> dict:
    operation = _operation(kind, *wires, article="1062-20-0222", code="PRS_TERMINAL_auto" if kind == "prsTerm" else "CUT_WIRE+2crimp")
    operation["ep"] |= end
    return _document([CONTACT, OTHER], operation)


def _key(document: dict):
    return setup_key(code="PRS", stage="Опрессовка терминалов", built=document["operations"][0], config_op=document["build_config"]["ops"][0], config=document["build_config"])


DOUBLE = {"double": True, "perTerm": 2}


def test_the_plan_names_the_height_of_a_setup_with_its_mark():
    for kind in ("prsTerm", "cutWireCrimp"):  # the crimp, and the cut that crimps
        key = _key(_card(*WIRES, kind=kind, **DOUBLE))
        assert f"терминал 1062-20-0222, аппликатор ⚠ НЕТ ДАННЫХ, высота обжима {SHOWN}" in key.label, kind
        assert "1,22 - 1,30" in key.exact and not any("сумме" in part for part in key.exact)  # setups are the same by the height itself
        thick = _key(_card("UL1007 14 AWG", kind=kind))  # one wire thicker than the maker's table: calculated, and said so
        assert f"высота обжима 1,56–1,65 мм ({CALCULATED})" in thick.label
        own = _key(_card("НВ4 0,5 красный", kind=kind))
        assert "высота обжима 0,92 - 1,00 мм" in own.label and "(" not in own.label  # the maker's own: as it was
    # a card built before the entries of a contact, or an operation whose card has no fields: the norm of the recipe
    recipe = {"type": "prsTerm", "ep": {"termArt": "T-1"}, "terminalNorm": {"crimpHeight": "1,30", "bySection": [{"section": "2×20 AWG", "crimpHeight": "1,30", "crimpHeightNote": SUM}]}}
    assert setup_key(code="PRS", stage="Опрессовка", built={}, config_op=recipe, config={}).label.endswith(f"высота обжима 1,30 мм ({SUM})")


def _journal(old: dict, new: dict) -> dict[str, tuple[str, str]]:
    return {change["field"]: (change["old"], change["new"]) for change in etk_derive.document_diff(old, new)}


def test_the_revision_journal_shows_the_height_with_its_mark():
    one, pair, thick = _card(*WIRES), _card(*WIRES, **DOUBLE), _card("UL1007 14 AWG")
    assert _journal(one, pair)["Параметры операции: высота обжима"] == ("0,92 - 1,00 мм", SHOWN)
    assert _journal(pair, one)["Параметры операции: высота обжима"] == (SHOWN, "0,92 - 1,00 мм")
    assert _journal(one, thick)["Параметры операции: высота обжима"][1] == f"1,56–1,65 мм ({CALCULATED})"
    assert _journal(_card("НВ4 1 красный"), one)["Параметры операции: высота обжима"] == ("1,17 - 1,25", "0,92 - 1,00")  # the maker's own on both sides: as it was
    assert _journal(_document([replace(CONTACT, crimp_height="", pull_force_min="")], _operation("prsTerm", *WIRES, article="1062-20-0222")), pair)["Параметры операции: высота обжима"] == ("нет", SHOWN)


def test_the_check_of_a_press_setup_and_of_the_card_have_the_mark():
    document = _card(*WIRES, **DOUBLE)
    assert _checks(document)[0] == SHOWN
    need = press.required(document, 1)
    off = press.check(need, {"crimp_height_mm": "0,96", "applicator": "x"}, "1062-20-0222").needs_as_is
    [height] = [item["required"] for item in off if item["parameter"] == "Высота обжима жилы"]
    assert height == f"1,22 - 1,30 мм (из ЭТК · {SUM})"
    assert press.refusal(off).count("1,22 - 1,30") == press.refusal(off).count(SUM) == 1


def test_the_step_of_a_card_names_the_height_once_and_with_its_mark():
    """A production card says «Высота обжима жилы — по ДИ контакта», «по ДИ» in the tolerance: the datasheet has no height for these wires together, so the step names the one of the card.
    A step without a tolerance gets the height there, and its words stay as they are."""
    def step(tolerance: str) -> tuple[str, str]:
        steps = (OperationCardStep("9", "Контроль", "Высота обжима жилы — по ДИ контакта.", tolerance),)
        cards = tuple(replace(card, steps=steps) if card.source_id == TEMPLATES["PRS_TERMINAL_auto"] else card for card in CARDS)
        operation = _operation("prsTerm", *WIRES, article="1062-20-0222")
        operation["ep"] |= DOUBLE
        [shown] = build_etk(enrich_terminal_norms({"ops": [operation]}, [CONTACT, OTHER], {}), cards)["operations"][0]["card"]["steps"]
        return shown["text"], shown["tolerance"]

    words = "Высота обжима жилы — по документации изготовителя контакта."
    assert step("по ДИ") == (f"{words} 2×0,5 мм² (20 AWG): 1,22 - 1,30 мм — {SUM}.", "по документации изготовителя")
    assert step("-") == (words, SHOWN)


@pytest.mark.parametrize("height, ends, text", [
    ("", [{"section": "2×20 AWG", "crimpHeight": "", "gap": "причина"}], ""), (None, None, ""), ("1,30", None, "1,30 мм"), ("1,30", [{"section": "20 AWG", "crimpHeight": "1,30"}], "1,30 мм"),
    ("1,30", [{"section": "2×20 AWG", "crimpHeight": "1,30", "crimpHeightNote": SUM}], f"1,30 мм ({SUM})"),
    # the same height of a pair and of a lone wire: whose the mark is, is said
    ("1,30", [{"section": "2×20 AWG", "crimpHeight": "1,30", "crimpHeightNote": SUM}, {"section": "17 AWG", "crimpHeight": "1,30"}], f"1,30 мм (2×20 AWG — {SUM})"),
    ("1,30", [{"section": "2×20 AWG", "crimpHeight": "1,30", "crimpHeightNote": SUM}, {"section": "17 AWG", "crimpHeight": "1,30", "crimpHeightNote": CALCULATED}], f"1,30 мм (2×20 AWG — {SUM}; 17 AWG — {CALCULATED})"),
    ("22 AWG: 0,90; 20 AWG: 1,00", [{"ends": ["A"], "section": "22 AWG", "crimpHeight": "0,90"}, {"ends": ["A"], "section": "20 AWG", "crimpHeight": "1,00"}], "22 AWG: 0,90; 20 AWG: 1,00 мм"),
    ("2×20 AWG: 1,30; 20 AWG: 1,00", [{"ends": ["A"], "section": "2×20 AWG", "crimpHeight": "1,30", "crimpHeightNote": SUM}, {"ends": ["A"], "section": "20 AWG", "crimpHeight": "1,00"}],
     f"2×20 AWG: 1,30 мм ({SUM}); 20 AWG: 1,00 мм"),
])
def test_the_text_of_an_operation_with_one_or_several_heights(height, ends, text):
    assert heights_text(height, ends) == text


def test_what_else_the_brackets_say_goes_before_the_mark():
    assert [height_text("1,30"), height_text("1,30", ""), height_text("1,30", SUM), height_text("1,30", SUM, "из ЭТК", ""), height_text("1,30", None, "из ЭТК", "допуск 1,25–1,35")] == [
        "1,30 мм", "1,30 мм", f"1,30 мм ({SUM})", f"1,30 мм (из ЭТК · {SUM})", "1,30 мм (из ЭТК · допуск 1,25–1,35)"]
