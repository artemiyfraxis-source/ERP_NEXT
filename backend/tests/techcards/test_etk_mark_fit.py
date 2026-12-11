"""«Надеть метки» (генератор 10.12, G09): операция надевания меток-трубок (INS_TUT, `markTube`, opKey onMark…) несёт свои метки —
ЭТК показывает таблицу «метка → куда, расстояние, трубка, длина» (`fields.markPlaces`) и шаг, что к ней отсылает. Печать надписей
и номера по заданию читают только `fields.marks` — метки, уже напечатанные своей операцией, второй раз не считаются."""

from __future__ import annotations

from copy import deepcopy

from types import SimpleNamespace
from uuid import uuid4

from app.modules.production.cutting import LABELS
from app.modules.production.cutting_batch import pf_lines
from app.modules.production.domain import has_numbered_marks
from app.modules.production.launchable import launch_operations, launch_route
from app.modules.production.marking_outside import numbered_mark_keys
from app.modules.production.marking_sources import labels
from app.workflows.item_passport import _marks as passport_marks
from app.workflows.marking_progress import fixed_keys
from app.workflows.qc_items_api import _marks as checklist_marks
from app.modules.techcards.etk_builder import MARK_FIT_CHECK, MARK_FIT_STEP, MARK_FIT_STEPS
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
    # Шаги — до контроля, номера подряд.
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


def test_the_fitting_operation_replaces_the_template_steps_with_the_marks_set():
    """Review 10.12: «надеть трубки из входа „Полуфабрикат 2“» and «сдвинуть трубки от зоны пайки» contradict «Где» — a moved mark is
    shrunk in the wrong place. The marks set replaces the template's «Операция» steps; the check stays and names the table."""
    fit = op_by_key(build(fit_config()), "onMarkA1")
    steps = fit["card"]["steps"]
    texts = [step["text"] for step in steps]
    assert not any("Полуфабрикат 2" in text or "Сдвинуть" in text for text in texts)
    assert [step["text"] for step in steps if step["kind"] == "Операция"] == list(MARK_FIT_STEPS)
    checks = [step for step in steps if step["kind"] == "Контроль"]
    assert checks and all(step["text"].endswith(MARK_FIT_CHECK) for step in checks)
    assert checks[0]["text"].startswith("ВИЗУАЛЬНЫЙ КОНТРОЛЬ")  # the template's check, not a new one
    assert steps[-1]["kind"] == "Контроль"
    assert "Типовые дефекты" in fit["card"]["defects"]  # typical defects stay


def test_the_put_on_without_marks_keeps_the_template_steps():
    old = deepcopy(CONFIG)
    for op in old["ops"]:
        if str(op.get("opKey", "")).startswith("onMark"):
            op.pop("marks", None)
    texts = [step["text"] for step in op_by_key(build(old), "onMarkA1")["card"]["steps"]]
    # the template's put-on step, its input named by what the operation receives (etk_wording), not «Полуфабрикат 2»
    assert any("из комплекта операции" in text for text in texts) and not any(MARK_FIT_CHECK in text for text in texts)
    assert not any("Полуфабрикат" in text for text in texts)


TEXTS = ["5", "I3", "C", "A6"]
PRINT_MARK_CARD = "print-mark-печать-маркировки-на-трубке-и-ленте"


def portable_config() -> dict:
    """713К.4 КБ1, «Чем печатаем» — портативный TP80E (generator 10.12): the kit marks' cut becomes PRINT_MARK and carries the marks
    and their texts, as `kitMarkCutOp_` writes them."""
    config = deepcopy(CONFIG)
    cut = next(op for op in config["ops"] if op["opKey"] == "cutMark")
    fits = {op["opKey"]: op for op in config["ops"] if str(op.get("opKey", "")).startswith("onMark")}
    marks = [mark for key in sorted(fits) for mark in fits[key]["marks"]]
    cut.update(templateId=PRINT_MARK_CARD, opNum="PRINT_MARK", marks=deepcopy(marks), markTexts=[mark["text"] for mark in marks])
    return config


def printed_labels_pf(document: dict):
    ops = launch_operations(launch_route(document).steps, 4)
    found = [pf_lines(document, ops, pf) for pf in ops]
    return next(item for item in found if item[0] == LABELS)


def all_marks(document: dict) -> list[str]:
    return [mark["text"] for op in document["operations"] for mark in (op.get("fields") or {}).get("marks") or []]


def test_tp80e_print_carries_the_texts_and_every_reader_counts_each_mark_once():
    """Review 10.12: the print of the kit marks had no texts (queue line «нет в ЭТК: надписи», an empty label window). TP80E: the
    print operation gets `fields.marks`; the fitting operations keep `markPlaces` only — each reader of `fields.marks` (label window,
    numbered/fixed keys, ОТК checklist, item passport) sees every mark once."""
    document = build(portable_config())
    cut = op_by_key(document, "cutMark")
    assert cut["code"] == "PRINT_MARK"
    assert [mark["text"] for mark in cut["fields"]["marks"]] == TEXTS
    for n in range(1, 5):
        fit = op_by_key(document, f"onMarkA{n}")["fields"]
        assert "marks" not in fit and fit["markPlaces"][0]["text"] == TEXTS[n - 1]
    assert all_marks(document) == TEXTS  # once, not twice
    task = SimpleNamespace(id=uuid4(), project="713К.4", item="КБ1", quantity=3)
    printed = labels(document, task, (1, 3))
    assert [(label["text"], label["quantity"]) for label in printed] == [(text, 3) for text in TEXTS]  # one per item of 3
    assert len(fixed_keys(document, task)) == 4 and numbered_mark_keys(document, task) == set()
    assert [mark["text"] for mark in checklist_marks(document)] == TEXTS
    assert [row["value"] for row in passport_marks(document, False)] == TEXTS
    assert has_numbered_marks(document) is False
    # The printer queue line carries the text too.
    kind, _machine, lines, refusal = printed_labels_pf(document)
    assert refusal == "" and [line["text"] for line in lines] == TEXTS
    assert not any("надпис" in warning for line in lines for warning in line["warnings"])


def test_zcut_print_carries_texts_for_its_queue_only_no_labels_in_the_label_window():
    document = build(deepcopy(CONFIG))  # the sample: ZCUT-RT660, `markTexts` on cutMark
    assert all_marks(document) == []
    assert labels(document, SimpleNamespace(id=uuid4(), quantity=3), (1, 3)) == []
    kind, machine, lines, refusal = printed_labels_pf(document)
    assert refusal == "" and machine["key"] == "ОБ.102"
    assert [line["text"] for line in lines] == TEXTS
    assert not any("надпис" in warning for line in lines for warning in line["warnings"])
