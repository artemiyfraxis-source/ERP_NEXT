"""ОТК, «Размеры»: измеренный размер — только положительное число; своя строка на каждый размер с допуском; пункты про
печать и этикетки — в «Маркировке»; записанные раньше результаты читаются как были (L12-qc-dim, Q7)."""

from uuid import UUID

import pytest
from sqlalchemy import select

from app.main import app
from app.modules.production.infrastructure import ProductionQcReviewCheckRow, ProductionSerialRow

from app.modules.production.domain import ProductionValidationError
from app.modules.production.qc_checklist import NO_NORM, ChecklistFacts, build_checklist, checklist_points
from app.modules.production.qc_items import (
    DIMENSION_REFUSAL,
    ReviewCheck,
    dimension_value,
    out_of_tolerance,
    tolerance_range,
)
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_qc_board_projects import _statements
from tests.production.test_qc_dims_control import _control
from tests.production.test_qc_items import _as, _card, _hand, _launch, QUALITY
from tests.workflows.test_coax_vswr_api import COAX_CONFIG, NORM
from tests.workflows.test_qc_plan_api import OPERATIONS, _coax_card


def _item(text, tolerance="", operation="1. Операция"):
    return {"operation": operation, "text": text, "tolerance": tolerance}


def _dimensions(*items, tools=("Штангенциркуль",)):
    return {"kind": "dimensions", "title": "Размеры", "method": "", "tools": list(tools), "items": list(items)}


def _rows(*items, **facts):
    return build_checklist(ChecklistFacts(checks=(_dimensions(*items),), **facts))


# --- Число ------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("raw", ["абв", "-5", "0", "0,0", "1,2,3", "1e2", "12 5", "5 мм", "+5", "NaN", "12,", ",5", "∞"])
def test_a_dimension_that_is_not_a_positive_number_is_refused_in_russian(raw):
    with pytest.raises(ProductionValidationError) as caught:
        dimension_value(raw)
    assert str(caught.value) == DIMENSION_REFUSAL == "Размер — положительное число, например 12,5"


@pytest.mark.parametrize("raw,stored", [("12,5", "12,5"), ("12.5", "12,5"), (" 12,50 ", "12,5"), ("10", "10"), ("10,0", "10"),
                                        ("0,05", "0,05"), ("500", "500")])
def test_comma_and_dot_are_accepted_and_one_canonical_form_is_stored(raw, stored):
    assert dimension_value(raw) == stored


def test_an_empty_value_is_not_recorded_and_not_refused():
    assert dimension_value("") == "" and dimension_value(None) == "" and dimension_value("  ") == ""


# --- Допуск -----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("criterion,limits", [
    ("Длина отрезка 500 ± 5 мм", (495, 505)), ("Зазор 10 +0,5/-0,2 мм", (9.8, 10.5)), ("Высота 1,14 - 1,24 мм", (1.14, 1.24)),
    ("Зазор от 1 до 2 мм", (1, 2)), ("Длина ±5 мм", None), ("Длина жгута", None), ("Размер 1 ± 0,1; другой 2 ± 0,1", None)])
def test_the_tolerance_is_read_from_the_row_criterion(criterion, limits):
    found = tolerance_range(criterion)
    assert (found is None) == (limits is None)
    if limits:
        assert found == pytest.approx(limits)


def _check(criterion, value, kind="dimensions"):
    return ReviewCheck(position=1, kind=kind, title="Размер: длина", criterion=criterion, source="", tools="", required=True,
                       value=value)


@pytest.mark.parametrize("value,flag", [("500", False), ("505", False), ("495", False), ("505,1", True), ("494", True),
                                        ("", None)])
def test_a_value_outside_the_tolerance_is_flagged(value, flag):
    assert out_of_tolerance(_check("Длина отрезка 500 ± 5 мм", value)) is flag


def test_no_flag_without_a_readable_tolerance_or_for_other_kinds():
    assert out_of_tolerance(_check("Длина жгута, допуск по КД", "999")) is None
    assert out_of_tolerance(_check("Длина 500 ± 5 мм", "999", kind="visual")) is None
    assert out_of_tolerance(_check("Длина 500 ± 5 мм", "старое значение")) is None   # прежняя запись не число


# --- Чек-лист: строка на размер, маркировка отдельно ---------------------------------------------------------------------


def test_every_toleranced_point_is_its_own_row_with_its_own_title():
    rows = _rows(_item("Длина отрезка", "500 ± 5 мм"), _item("Высота обжима", "1,14 - 1,24 мм"),
                 _item("Зазор до изолятора", "0,5 ± 0,2 мм"))
    dims = [row for row in rows if row.kind == "dimensions"]
    assert [row.title for row in dims] == ["Размер: Длина отрезка", "Размер: Высота обжима", "Размер: Зазор до изолятора"]
    assert [row.criterion for row in dims] == ["Длина отрезка 500 ± 5 мм", "Высота обжима 1,14 - 1,24 мм",
                                               "Зазор до изолятора 0,5 ± 0,2 мм"]
    assert [row.position for row in rows] == list(range(1, len(rows) + 1)) and all(row.required for row in dims)


def test_a_repeated_point_is_one_row_and_equal_titles_get_a_number():
    rows = _rows(_item("Длина", "500 ± 5 мм"), _item("Длина", "500 ± 5 мм", operation="2. Другая"), _item("Длина", "120 ± 2 мм"))
    assert [row.title for row in rows] == ["Размер: Длина", "Размер: Длина (2)"]


def test_a_long_step_text_makes_a_bounded_title():
    [row] = _rows(_item("Длина " + "очень длинного описания " * 12, "5 ± 1 мм"))
    assert len(row.title) <= 100 and row.title.startswith("Размер: Длина очень")


def test_a_point_without_a_measured_tolerance_keeps_the_single_old_row():
    [row] = _rows(_item("Длина жгута"), length_mm=250)
    assert (row.title, row.criterion) == ("Размеры", "длина 250 мм, допуск по КД")
    [bare] = _rows()
    assert (bare.title, bare.criterion) == ("Размеры", NO_NORM)


def test_marking_and_label_points_leave_the_dimensions_for_the_marking_row():
    rows = _rows(_item("Длина отрезка", "500 ± 5 мм"),
                 _item("Проверить на тестовой печати и в партии тексты этикетки", "1 мм"),
                 _item("Этикетка через прозрачную ТУТ", "± 1 мм"), factory_number="FRX.716К.1.КБ1.4")
    assert [(row.kind, row.title) for row in rows] == [("dimensions", "Размер: Длина отрезка"), ("marking", "Маркировка")]
    marking = rows[1].criterion
    assert "Проверить на тестовой печати" in marking and "Этикетка через прозрачную ТУТ" in marking
    assert "заводской номер FRX.716К.1.КБ1.4" in marking


def test_marking_points_alone_make_a_marking_row_and_no_dimension_row():
    rows = _rows(_item("Этикетка читается", "1 мм"))
    assert [row.kind for row in rows] == ["marking"] and rows[0].title == "Маркировка"


def test_points_of_a_kind_with_several_rows_are_not_shared_between_them():
    facts = ChecklistFacts(checks=(_dimensions(_item("Длина", "500 ± 5 мм"), _item("Зазор", "1 ± 0,1 мм")),))
    assert "dimensions" not in checklist_points(facts).by_kind   # у каждой строки пункт — её критерий


def test_a_point_with_a_semicolon_stays_one_point_of_its_row():
    [row] = _rows(_item("Длина; без натяжения", "500 ± 5 мм"))
    assert "; " not in row.criterion


# --- По HTTP -------------------------------------------------------------------------------------------------------------


def _operations(points):
    steps = [{"kind": "Контроль", "text": text, "tolerance": tolerance} for text, tolerance in points]
    return [{**OPERATIONS[0], "card": {**OPERATIONS[0]["card"], "steps": [{"kind": "Операция", "text": "Отрезать", "tolerance": ""},
                                                                           *steps]}}, OPERATIONS[1]]


def _start(client, key, points, quantity=1, minutes=0):
    _as(QUALITY)
    task = _launch(client, _coax_card(operations=_operations(points), norm=NORM, index=f"КБ{key[-1]}"),
                   key=key, quantity=quantity)
    _hand(task, quantity, minutes)
    with app.state.production_uow_factory() as uow:
        serial = uow.session.scalars(select(ProductionSerialRow.id).where(ProductionSerialRow.task_id == UUID(task["id"]))
                                     .order_by(ProductionSerialRow.position)).first()
    return task, str(serial)


def _dim_rows(card):
    return [row for row in card["checks"] if row["kind"] == "dimensions"]


def _record(client, serial, row, version, **body):
    return client.post(f"/api/production/qc/items/{serial}/checks/{row['position']}", json={"version": version, **body})


POINTS = [("Длина отрезка", "500 ± 5 мм"), ("Высота обжима", "1,14 - 1,24 мм"), ("Зазор до изолятора", "0,5 ± 0,2 мм")]


def test_the_card_has_one_row_per_toleranced_point_and_bad_values_are_refused(production_api):  # noqa: F811
    client, _ = production_api
    _task, serial = _start(client, "qc-dim-1", POINTS)
    card = _card(client, serial)
    rows = _dim_rows(card)
    assert [row["title"] for row in rows] == ["Размер: Длина отрезка", "Размер: Высота обжима", "Размер: Зазор до изолятора"]
    ruler = _control(client)["id"]
    version = card["item"]["version"]
    for junk in ("абв", "-5", "0"):
        response = _record(client, serial, rows[0], version, result="ok", value=junk, instrument_id=ruler)
        assert response.status_code == 422 and response.json()["detail"] == DIMENSION_REFUSAL, junk
    assert _card(client, serial)["item"]["version"] == version   # отказ ничего не записал
    assert _record(client, serial, rows[0], version, result="ok", value="505,1", instrument_id=ruler).status_code == 200
    saved = _dim_rows(_card(client, serial))
    assert (saved[0]["value"], saved[0]["out_of_tolerance"], saved[0]["result"]) == ("505,1", True, "ok")
    assert saved[1]["value"] == "" and saved[1]["out_of_tolerance"] is None


def test_dot_and_comma_are_stored_in_one_form_and_an_in_tolerance_value_is_not_flagged(production_api):  # noqa: F811
    client, _ = production_api
    _task, serial = _start(client, "qc-dim-2", POINTS)
    card = _card(client, serial)
    rows, ruler, version = _dim_rows(card), _control(client)["id"], card["item"]["version"]
    assert _record(client, serial, rows[1], version, result="ok", value="1.20", instrument_id=ruler).status_code == 200
    saved = _dim_rows(_card(client, serial))[1]
    assert (saved["value"], saved["out_of_tolerance"]) == ("1,2", False)


def test_a_legacy_single_row_open_attempt_is_still_decidable_and_keeps_its_results(production_api):  # noqa: F811
    client, _ = production_api
    _task, serial = _start(client, "qc-dim-3", POINTS)
    card = _card(client, serial)
    ruler = _control(client)["id"]
    assert _record(client, serial, _dim_rows(card)[0], card["item"]["version"], result="ok", instrument_id=ruler).status_code == 200
    # Открытая попытка, начатая до этой правки: одна строка «Размеры» с критерием через «; » и записанным значением.
    with app.state.production_uow_factory() as uow:
        rows = list(uow.session.scalars(select(ProductionQcReviewCheckRow).where(ProductionQcReviewCheckRow.kind == "dimensions")
                                        .order_by(ProductionQcReviewCheckRow.position)))
        first, *extra = rows
        first.title, first.criterion, first.value = "Размеры", "; ".join(f"{a} {b}" for a, b in POINTS), "абв"
        for row in extra:
            uow.session.delete(row)
        uow.commit()
    legacy = _card(client, serial)
    [only] = _dim_rows(legacy)
    assert (only["title"], only["value"], only["result"], only["out_of_tolerance"]) == ("Размеры", "абв", "ok", None)
    assert only["points"] == [f"{a} {b}" for a, b in POINTS]
    # Старое значение читается как было; новая запись в ту же строку — уже числом.
    assert _record(client, serial, only, legacy["item"]["version"], result="ok", value="абв", instrument_id=ruler).status_code == 422
    assert _record(client, serial, only, legacy["item"]["version"], result="ok", value="12.5", instrument_id=ruler).status_code == 200
    assert _dim_rows(_card(client, serial))[0]["value"] == "12,5"


def test_a_card_with_many_toleranced_points_costs_no_more_statements(production_api):  # noqa: F811
    client, _ = production_api
    _task, serial = _start(client, "qc-dim-4", POINTS[:1])
    few = _statements(client, f"/api/production/qc/items/{serial}")
    board_few = _statements(client, "/api/production/qc/board")
    many_points = [(f"Размер {number}", f"{number + 10} ± 1 мм") for number in range(1, 31)]
    _task2, serial2 = _start(client, "qc-dim-5", many_points, minutes=9)
    assert len(_dim_rows(_card(client, serial2))) == 30
    assert _statements(client, f"/api/production/qc/items/{serial2}") <= few + 2
    assert _statements(client, "/api/production/qc/board") <= board_few * 2
