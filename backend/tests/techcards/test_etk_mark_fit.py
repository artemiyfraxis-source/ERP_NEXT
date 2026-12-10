"""«Надеть метки» (генератор 10.12, G09): операция надевания меток-трубок (INS_TUT, `markTube`, opKey onMark…) несёт свои метки —
ЭТК показывает таблицу «метка → куда, расстояние, трубка, длина» (`fields.markPlaces`) и шаг, что к ней отсылает. Печать надписей
и номера по заданию читают только `fields.marks` — метки, уже напечатанные своей операцией, второй раз не считаются."""

from __future__ import annotations

from copy import deepcopy

from app.modules.production.domain import has_numbered_marks
from app.modules.techcards.etk_builder import MARK_FIT_STEP
from tests.techcards.test_etk_crimp_batches import CONFIG, build, op_by_key

KIT = 'Маркировка "5" 4/2мм'
TUBE = "ТУТ(HF) 4/2 белая"
MARK = {"art": KIT, "name": KIT, "qty": 1, "target": "Ветвь 5 (SMR-02V-B)", "text": "5", "place": "20 мм от корпуса разъёма",
        "placeKind": "body", "placeMm": "20", "lengthMm": 15, "kit": True, "material": TUBE}


def fit_config(marks: list[dict] | None = None) -> dict:
    config = deepcopy(CONFIG)
    fit = next(op for op in config["ops"] if op["opKey"] == "onMarkA1")
    fit["marks"] = deepcopy(marks if marks is not None else [MARK])
    return config


def test_the_fitting_operation_gets_the_places_table_and_a_step_pointing_to_it():
    document = build(fit_config())
    fit = op_by_key(document, "onMarkA1")
    assert fit["code"] == "INS_TUT"
    assert fit["fields"]["markPlaces"] == [{
        "target": "Ветвь 5 (SMR-02V-B)", "text": "5", "material": TUBE, "place": "20 мм от корпуса разъёма", "qty": "1", "batch": "500",
        "length": "15"}]
    assert "marks" not in fit["fields"]
    steps = fit["card"]["steps"]
    assert MARK_FIT_STEP in [step["text"] for step in steps]
    # Шаг — до контроля, номера подряд.
    at = [step["text"] for step in steps].index(MARK_FIT_STEP)
    assert all(step["kind"] != "Контроль" for step in steps[:at])
    assert [step["number"] for step in steps] == [str(i) for i in range(1, len(steps) + 1)]
    # Позиция состава уходит на печать/резку, надевание ничего не списывает.
    assert fit["components"] == []


def test_the_generator_sample_puts_each_branch_mark_on_with_its_table():
    document = build(deepcopy(CONFIG))
    assert [op_by_key(document, f"onMarkA{n}")["fields"]["markPlaces"][0]["text"] for n in range(1, 5)] == ["5", "I3", "C", "A6"]
    assert has_numbered_marks(document) is False


def test_without_marks_the_fitting_operation_is_built_as_before():
    old = deepcopy(CONFIG)  # a config saved before 10.12: the put-on carries no marks
    for op in old["ops"]:
        if str(op.get("opKey", "")).startswith("onMark"):
            op.pop("marks", None)
    plain = op_by_key(build(old), "onMarkA1")
    assert "markPlaces" not in plain["fields"] and "marks" not in plain["fields"]
    assert MARK_FIT_STEP not in [step["text"] for step in plain["card"]["steps"]]
    assert MARK_FIT_STEP not in [step["text"] for step in op_by_key(build(fit_config([])), "onMarkA1")["card"]["steps"]]


def test_a_numbered_mark_on_the_fitting_table_does_not_add_a_label_to_print():
    serial = {**MARK, "text": "FRX.713К.4.КБ1.{№:3}"}
    document = build(fit_config([serial]))
    assert op_by_key(document, "onMarkA1")["fields"]["markPlaces"][0]["text"] == "FRX.713К.4.КБ1.{№:3}"
    assert has_numbered_marks(document) is False
