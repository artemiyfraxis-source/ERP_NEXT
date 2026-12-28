"""ОТК, «Размеры»: измеренный размер — только положительное число; своя строка на каждый размер с допуском; пункты про
печать и этикетки — в «Маркировке»; записанные раньше результаты читаются как были (L12-qc-dim, Q7)."""

from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace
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
    ReviewState,
    batch_suggestions,
    dimension_defect,
    dimension_value,
    out_of_tolerance,
    tolerance_range,
)
from app.modules.production.vswr import LossVerdict, VswrVerdict
from app.shared.persistence import AuditEventRow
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


@pytest.mark.parametrize("raw", ["абв", "-5", "0", "0,0", "1,2,3", "1e2", "12 5", "١٢", "5 мм", "+5", "NaN", "12,", ",5", "∞"])
def test_a_dimension_that_is_not_a_positive_number_is_refused_in_russian(raw):
    with pytest.raises(ProductionValidationError) as caught:
        dimension_value(raw)
    assert str(caught.value) == DIMENSION_REFUSAL == "Размер — положительное число, например 12,5"


@pytest.mark.parametrize("raw,stored", [("12,5", "12,5"), ("12.5", "12,5"), (" 12,50 ", "12,50"), ("1,20", "1,20"), ("12.50", "12,50"),
                                        ("10", "10"), ("10,0", "10,0"), ("0,05", "0,05"), ("500", "500")])
def test_the_text_is_kept_as_typed_apart_from_the_decimal_comma(raw, stored):
    assert dimension_value(raw) == stored


def test_the_stored_value_is_not_rechecked_when_unchanged():
    assert dimension_value("320 мм", "320 мм") == "320 мм"
    with pytest.raises(ProductionValidationError):
        dimension_value("321 мм", "320 мм")


def test_an_empty_value_is_not_recorded_and_not_refused():
    assert dimension_value("") == "" and dimension_value(None) == "" and dimension_value("  ") == ""


# --- Допуск -----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("criterion,limits", [
    ("Длина отрезка 500 ± 5 мм", (495, 505)), ("320 ±3 мм", (317, 323)), ("1 250 ±5", (1245, 1255)),
    ("Зазор 10 +0,5/-0,2 мм", (9.8, 10.5)), ("1,5 +0,2/-0,1", (1.4, 1.7)), ("Высота 1,14 - 1,24 мм", (1.14, 1.24)),
    ("0,68–0,73 мм", (0.68, 0.73)), ("Зазор от 1 до 2 мм", (1, 2)), ("от 2 до 3", (2, 3)), ("10 ±0,5", (9.5, 10.5)),
    ("1,14 - 1,24 мм", (1.14, 1.24)), ("1,14–1,24 мм", (1.14, 1.24)),
    # Дефис после названия — разделитель, а не минус: диапазон за ним читается.
    ("Высота обжима - 1,14 - 1,24 мм", (1.14, 1.24)), ("Высота обжима – 1,14–1,24 мм", (1.14, 1.24)),
    ("Зазор - от 1 до 2 мм", (1, 2))])
def test_the_tolerance_is_read_only_from_unambiguous_forms(criterion, limits):
    assert tolerance_range(criterion) == pytest.approx(limits)


@pytest.mark.parametrize("criterion", [
    "Длина ±5 мм", "Длина жгута", "Размер 1 ± 0,1; другой 2 ± 0,1", "по СТО ФРАК-002-2026, длина 5000 мм", "10 +0,2 -0,5",
    "Вылет жилы 10 +0,2 -0,5 мм", "10 + 0,2 − 0,5 мм", "10 +0,2-0,5 мм", "10 +0,2 −0,5", "10 -0,5", "10 -0,5 мм",
    "10 - 0,2 - 0,5 мм", "Допуск +0,2 -0,5 мм", "≤ 1,35", "не более 3", "не более 3 мм",
    "5 ±10 %", "не более 5", "≥ 29,4 Н", "зачистка 3,2 мм на длине 320 мм", "СТО ФРАК-002-2026 мм", "10 ±1 или 20 ±1"])
def test_anything_else_has_no_tolerance_and_so_no_verdict(criterion):
    assert tolerance_range(criterion) is None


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


def test_marking_points_without_a_tolerance_leave_the_dimensions_for_the_marking_row():
    rows = _rows(_item("Длина отрезка", "500 ± 5 мм"), _item("Проверить на тестовой печати и в партии тексты этикетки"),
                 _item("Этикетка через прозрачную ТУТ"), factory_number="FRX.716К.1.КБ1.4")
    assert [(row.kind, row.title) for row in rows] == [("dimensions", "Размер: Длина отрезка"), ("marking", "Маркировка")]
    marking = rows[1].criterion
    assert "Проверить на тестовой печати" in marking and "Этикетка через прозрачную ТУТ" in marking
    assert "заводской номер FRX.716К.1.КБ1.4" in marking


@pytest.mark.parametrize("text,tolerance", [("Расстояние до маркировки", "50 ±5 мм"), ("Длина до этикетки", "20 ±2"),
                                            ("Высота надписи", "3 ±0,5 мм")])
def test_a_point_with_a_tolerance_stays_a_dimension_even_when_it_names_marking(text, tolerance):
    rows = _rows(_item(text, tolerance))
    assert [row.kind for row in rows] == ["dimensions"] and rows[0].criterion == f"{text} {tolerance}"


@pytest.mark.parametrize("text", ["Печатная плата без сколов", "Нет отпечатков пальцев", "Контакт читается"])
def test_ordinary_words_do_not_make_a_marking_point(text):
    rows = _rows(_item(text, "1 ±0,1 мм"))
    assert [row.kind for row in rows] == ["dimensions"]


def test_marking_points_alone_make_a_marking_row_and_no_dimension_row():
    rows = _rows(_item("Этикетка читается"))
    assert [row.kind for row in rows] == ["marking"] and rows[0].title == "Маркировка"


def test_the_marking_source_names_an_operation_once():
    rows = _rows(_item("Этикетка читается", operation="1. Маркировка"), marks=({"operation": "1. Маркировка", "text": "FRX"},))
    assert rows[0].source == "ЭТК оп. 1"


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
    beyond = _record(client, serial, rows[0], version, result="ok", value="505,1", instrument_id=ruler)
    assert beyond.status_code == 422 and "505,1 мм вне допуска" in beyond.json()["detail"]
    assert _record(client, serial, rows[0], version, result="fail", value="505,1", instrument_id=ruler).status_code == 200
    saved = _dim_rows(_card(client, serial))
    assert (saved[0]["value"], saved[0]["out_of_tolerance"], saved[0]["result"]) == ("505,1", True, "fail")
    assert saved[1]["value"] == "" and saved[1]["out_of_tolerance"] is None


def test_dot_and_comma_are_stored_in_one_form_and_an_in_tolerance_value_is_not_flagged(production_api):  # noqa: F811
    client, _ = production_api
    _task, serial = _start(client, "qc-dim-2", POINTS)
    card = _card(client, serial)
    rows, ruler, version = _dim_rows(card), _control(client)["id"], card["item"]["version"]
    assert _record(client, serial, rows[1], version, result="ok", value="1.20", instrument_id=ruler).status_code == 200
    saved = _dim_rows(_card(client, serial))[1]
    assert (saved["value"], saved["out_of_tolerance"]) == ("1,20", False)


# Владелец 28.12.2026 о «Размерах»: число или «годно» с прибором? — «и так и так». Ни один способ не навязывает другой.
@pytest.mark.parametrize("body,stored", [
    ({"result": None, "value": "500,4"}, ("ok", "500,4", False)),                      # число в допуске само значит «годно»
    ({"result": "ok", "value": "500.4"}, ("ok", "500,4", False)),
    ({"result": "ok", "value": "", "tool": True}, ("ok", "", True)),                   # «годно» и прибор, числа нет
    ({"result": "ok", "value": "498", "tool": True}, ("ok", "498", True)),
    ({"result": None, "value": "507"}, (None, "507", False)),                          # вне допуска решает контролёр
    ({"result": "fail", "value": "507"}, ("fail", "507", False)),
    ({"result": "fail", "value": "507", "tool": True}, ("fail", "507", True)),
])
def test_a_size_is_recorded_by_a_number_or_by_the_mark_with_the_instrument_as_given(production_api, body, stored):  # noqa: F811
    client, _ = production_api
    _task, serial = _start(client, "qc-both-1", POINTS)
    card = _card(client, serial)
    ruler = _control(client)["id"]
    sent = {key: value for key, value in body.items() if key != "tool"} | ({"instrument_id": ruler} if body.get("tool") else {})
    response = _record(client, serial, _dim_rows(card)[0], card["item"]["version"], **sent)
    assert response.status_code == 200, response.text
    row = _dim_rows(_card(client, serial))[0]
    assert (row["result"], row["value"], row["instrument_id"] == ruler) == stored
    assert bool(row["checked_by"] and row["checked_at"]) is (stored[0] is not None)
    with app.state.production_uow_factory() as uow:
        [details] = [event.details for event in uow.session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == "production.qc_item_checked"))]
    assert (details["result"], details["value"], details["instrument_id"]) == (stored[0], stored[1], ruler if stored[2] else None)


def test_neither_a_number_nor_an_instrument_is_not_a_check_of_the_size(production_api):  # noqa: F811
    client, _ = production_api
    _task, serial = _start(client, "qc-both-2", [("Длина отрезка", "500 ± 5 мм"), ("Прозвонить цепи", "")])
    card = _card(client, serial)
    row, version = _dim_rows(card)[0], card["item"]["version"]
    empty = _record(client, serial, row, version, result="ok", value="")
    assert empty.status_code == 422 and "впишите размер или выберите СИ" in empty.json()["detail"]
    # Число вне допуска «годным» не бывает никогда — и с прибором.
    for tool in ({}, {"instrument_id": _control(client)["id"]}):
        beyond = _record(client, serial, row, version, result="ok", value="507", **tool)
        assert beyond.status_code == 422 and "507 мм вне допуска — отметьте «Не годно» или исправьте размер" in beyond.json()["detail"]
    # Прибор назван — его поверка проверяется, как раньше, есть число или нет.
    created = client.post("/api/production/instruments", json={"inventory_number": "СИ-011", "name": "Штангенциркуль",
                                                               "instrument_type": "Штангенциркуль", "status": "Поверка не подтверждена"})
    for value in ("", "500"):
        unverified = _record(client, serial, row, version, result="ok", value=value, instrument_id=created.json()["instrument"]["id"])
        assert unverified.status_code == 422 and "Поверка" in unverified.json()["detail"]
    assert _card(client, serial)["item"]["version"] == version


def test_a_number_without_a_readable_tolerance_needs_the_inspectors_mark(production_api):  # noqa: F811
    client, _ = production_api
    _task, serial = _start(client, "qc-both-3", [("Длина отрезка", "")])   # одна строка «Размеры» по КД, допуска числом нет
    card = _card(client, serial)
    row = _dim_rows(card)[0]
    assert _record(client, serial, row, card["item"]["version"], result=None, value="500").status_code == 200
    card = _card(client, serial)
    assert (_dim_rows(card)[0]["result"], _dim_rows(card)[0]["value"]) == (None, "500")
    assert _record(client, serial, row, card["item"]["version"], result="ok", value="500").status_code == 200
    assert (_dim_rows(_card(client, serial))[0]["result"], _dim_rows(_card(client, serial))[0]["instrument_id"]) == ("ok", None)


def test_the_passport_prints_the_number_and_never_a_tool_nobody_named():
    from app.workflows.item_passport import review_rows

    def rows(**extra):
        check = ReviewCheck(position=1, kind="dimensions", title="Размер: длина", criterion="500 ± 5 мм", source="КД", tools="Рулетка",
                            required=True, result="ok", **extra)
        return [(row["result"], row["value"], row["tool"]) for row in review_rows(SimpleNamespace(checks=(check,)), {TOOL: SimpleNamespace(
            name="Рулетка Р5", serial_number="17")})]

    TOOL = UUID(int=7)
    assert rows(value="500,4") == [("pass", "500,4", "—")]
    assert rows(instrument_id=TOOL) == [("pass", "", "Рулетка Р5, зав. № 17")]
    assert rows(value="500,4", instrument_id=TOOL) == [("pass", "500,4", "Рулетка Р5, зав. № 17")]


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
    # Окно шлёт записанное значение обратно с «годно»: оно не меняется — не перепроверяется; новое значение — числом.
    assert _record(client, serial, only, legacy["item"]["version"], result="ok", value="абв", instrument_id=ruler).status_code == 200
    legacy = _card(client, serial)
    assert _record(client, serial, only, legacy["item"]["version"], result="ok", value="абвг", instrument_id=ruler).status_code == 422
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

# --- «Принять партию»: дефекты изделия, которое партией не принять (проверка #1716) ------------------------------------

PLAN = {"4.1.1", "4.3.14", "5.8.1", "5.8.2", "4.13.1"}


@pytest.mark.parametrize("title,criterion,codes,expected", [   # те же случаи, что у окна изделия (`dimensionDefect`)
    ("Размеры", "длина 500 мм", PLAN, "4.1.1"), ("Размеры", "длина 500 мм", set(), None),
    ("Размер: высота обжима", "1,14 - 1,24 мм", PLAN, "4.3.14"), ("Размеры", "длина 500 мм; высота обжима 1,2 мм", PLAN, None),
    ("Размеры", "длина зачистки 6 мм", PLAN, None), ("Размеры", "по КД", PLAN, None)])
def test_a_failed_size_gets_a_code_only_when_its_kind_is_named_and_the_plan_has_it(title, criterion, codes, expected):
    check = replace(_check(criterion, "510"), title=title, result="fail")
    assert dimension_defect(check, codes) == (expected, f"{title} — не годно", f"510 мм; требование: {criterion}")


def _measured(vswr="pass", loss="pass", peak="1.2", incomplete=False):
    verdict = VswrVerdict(vswr)
    outcome = VswrVerdict.FAIL if loss == "fail" else verdict
    return SimpleNamespace(outcome=outcome, verdict=verdict, incomplete=incomplete, loss_verdict=LossVerdict(loss), max_vswr=Decimal(peak),
                           max_vswr_mhz=Decimal("1800"), norm_vswr_max=Decimal("1.35"), loss_peak_db=Decimal("1.9"),
                           loss_peak_mhz=Decimal("3000"), loss_norm_db=Decimal("1.5"), verdict_reason="")


def test_every_failed_check_is_suggested_and_an_incomplete_measurement_is_not_a_defect():
    failed = replace(_check("длина 500 мм", "510"), result="fail")
    passed = replace(_check("длина 500 мм", "500"), position=2, result="ok")
    review = SimpleNamespace(state=ReviewState.OPEN, checks=(failed, passed))
    size = ("4.1.1", "Размер: длина — не годно", "510 мм; требование: длина 500 мм")
    vswr = ("5.8.1", "КСВН вне нормы", "1,42 при 1 800 МГц > 1,35")
    loss = ("5.8.2", "Затухание сборки выше нормы", "1,90 дБ при 3 000 МГц > 1,50 дБ")
    assert batch_suggestions(None, _measured("fail", peak="1.42"), PLAN) == [vswr]
    assert batch_suggestions(None, _measured(loss="fail"), PLAN) == [loss]
    assert batch_suggestions(review, _measured("fail", "fail", "1.42"), PLAN) == [vswr, loss, size]
    assert batch_suggestions(review, _measured("fail", incomplete=True), PLAN) == [size]
    assert batch_suggestions(None, _measured("fail", incomplete=True), PLAN) == []
    assert batch_suggestions(review, None, set()) == [(None, *size[1:])]
    assert batch_suggestions(SimpleNamespace(state=ReviewState.REWORK, checks=(failed,)), None, PLAN) == []
