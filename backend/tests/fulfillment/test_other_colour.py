"""Партия того же артикула, но другого цвета (28.12.2026): скан и «Набрать найденное» её не берут, «Выбрать…» — берёт и
помечает «замена». Перебор: цвет в КБ × цвет партии × оба без цвета, на каждом пути, который берёт партию сам."""

from datetime import datetime
from decimal import Decimal
from itertools import product
from uuid import UUID

import pytest

from app.modules.fulfillment.application import picked_differs, picked_text
from app.modules.fulfillment.issue_sheet import build_issue_print_sheet
from app.modules.fulfillment.pick_relation import REPLACED, SAME, relation
from tests.fulfillment.test_pick_api import PROJECT, env, kit, lines_of, lot, reserved_on  # noqa: F401
from tests.fulfillment.test_pick_regressions import _cover
from tests.fulfillment.test_take_items import _events, item, take, versions

GRN = "FRX.26.0000001"
WIRE, TUBE, HOUSING = "НВ-4 0,5", "ТУТ 4/2", "XHP-4"
SAID = {"": frozenset(), "красный": {"к"}, "синий": {"с"}, "красный, синий": {"к", "с"}}


def _scan(client, request):
    return client.post(f"/api/issues/projects/{PROJECT}/scan-grn", json={"code": GRN})


def _board(client, request):
    return client.post("/api/issues/scan-grn", json={"code": GRN})


def _found(client, request):
    return client.post(f"/api/issues/projects/{PROJECT}/bind-found", json={"versions": versions(client)})


def _lines(client, request):
    return client.post("/api/issues/take-lines", json={
        "lines": [{"request_id": request["id"], "line_id": request["lines"][0]["id"]}], "versions": versions(client)})


def _items(client, request):
    line = request["lines"][0]
    return take(client, item((line["article"], line["name"])))


@pytest.mark.parametrize("ordered, there", list(product(SAID, SAID)))
@pytest.mark.parametrize("path", [_scan, _board, _found, _lines, _items], ids=lambda path: path.__name__.strip("_"))
def test_the_automatic_paths_never_reserve_another_colour(env, path, ordered, there):
    client, factory, _sessions = env
    request = kit(client, "КБ1", (WIRE, f"Провод {ordered}".strip(), "10"))
    there_lot = lot(factory, GRN, "100", article=WIRE, name=f"Провод {there}".strip())
    answer = path(client, request)
    refused = bool(SAID[ordered] and SAID[there]) and not SAID[ordered] & SAID[there]
    assert reserved_on(factory, there_lot.id) == (Decimal("0") if refused else Decimal("10")), answer.text
    if not refused:
        assert answer.status_code == 200, answer.text


@pytest.mark.parametrize("path, where", [(_scan, "КБ1"), (_board, f"{PROJECT} · КБ1")])
def test_the_scan_names_both_colours_and_the_way_out(env, path, where):
    client, factory, _sessions = env
    request = kit(client, "КБ1", (WIRE, "Провод красный", "10"))
    lot(factory, GRN, "100", article=WIRE, name="Провод синий")
    answer = path(client, request)
    assert (answer.status_code, answer.json()["reason"], answer.json()["rule"]) == (422, "lookalike", "other_colour")
    assert answer.json()["detail"] == (
        f"{GRN} ({WIRE}): партия синяя, в {where} красный — возьмите через «Выбрать…»")


def test_the_scan_of_a_request_without_a_project_names_its_button(env):
    client, factory, _sessions = env
    body = {"purpose": "Доработка стенда", "deadline": "2026-12-20",
            "lines": [{"article": TUBE, "name": "Трубка белая", "unit": "шт", "requirement": "3"}]}
    assert client.post("/api/issues", headers={"Idempotency-Key": "t-manual"}, json=body).status_code == 200
    lot(factory, GRN, "100", article=TUBE, name="Трубка чёрная")
    detail = _board(client, None).json()["detail"]
    assert "партия чёрная, в " in detail and detail.endswith(" белый — возьмите через «Выбрать ГРН»")


def test_the_scan_goes_to_the_kit_of_its_colour_past_another_one(env):
    client, factory, _sessions = env
    red = kit(client, "КБ1", (WIRE, "Провод красный", "10"))
    blue = kit(client, "КБ2", (WIRE, "Провод синий", "10"))
    lot(factory, GRN, "100", article=WIRE, name="Провод синий")
    assert _scan(client, None).json()["kb"] == "КБ2"
    assert [line.reserved for line in lines_of(factory, red["id"])] == [Decimal("0")]
    assert [line.reserved for line in lines_of(factory, blue["id"])] == [Decimal("10")]
    # Своя позиция набрана, красная ждёт: партия по-прежнему «уже набрана», а не чужого цвета.
    assert _scan(client, None).json()["reason"] == "already_picked"


def test_a_second_scan_of_the_box_a_person_took_says_it_is_picked(env):
    """Синяя партия уже стоит в красной позиции (взяли через «Выбрать…»): скан той же коробки — «уже набрана», а не
    вопрос об отдаче другому заказу."""
    client, factory, _sessions = env
    kit(client, "КБ1", (WIRE, "Провод красный", "10"))
    blue = lot(factory, GRN, "15", article=WIRE, name="Провод синий")
    choice = item((WIRE, "Провод красный"), lot_id=str(blue.id), only_lot=True)
    assert take(client, choice).status_code == 200
    again = _scan(client, None).json()
    assert again["reason"] == "already_picked" and again["detail"].endswith("эта позиция уже набрана — ни одна КБ её не ждёт")
    # Вторая КБ ждёт красный, в партии ещё 5: это снова выбор человека.
    kit(client, "КБ2", (WIRE, "Провод красный", "10"))
    assert _scan(client, None).json()["rule"] == "other_colour"
    assert take(client, choice).status_code == 200
    # Взята вся, КБ2 ждёт остаток: «Выбрать…» уже ничего не даст.
    again = _scan(client, None).json()
    assert (again["reason"], again["detail"]) == ("already_picked", f"{GRN} ({WIRE}): вся партия уже взята в этот заказ")


@pytest.mark.parametrize("rest, reason, words", [
    ("5", "already_picked", "часть партии уже в этом заказе, остальное — в резерве у других заявок"),  # пополам с 901К.1
    ("cover", "lookalike", "партия синяя, в КБ2 красный — возьмите через «Выбрать…»"),  # остаток — «Со склада» этого проекта
])
def test_a_second_scan_says_who_holds_the_rest_of_the_box(env, rest, reason, words):
    client, factory, sessions = env
    kit(client, "КБ1", (WIRE, "Провод красный", "10"))
    blue = lot(factory, GRN, "15", article=WIRE, name="Провод синий")
    assert take(client, item((WIRE, "Провод красный"), lot_id=str(blue.id), only_lot=True)).status_code == 200
    if rest == "cover":
        _cover(sessions, factory, blue, "5")
    else:
        kit(client, "КБ1", (WIRE, "Провод синий", rest), project="901К.1")
        assert client.post("/api/issues/projects/901К.1/scan-grn", json={"code": GRN}).status_code == 200
    kit(client, "КБ2", (WIRE, "Провод красный", "10"))
    assert reserved_on(factory, blue.id) == Decimal("15")
    answer = _scan(client, None).json()
    assert (answer["reason"], answer["detail"]) == (reason, f"{GRN} ({WIRE}): {words}")


@pytest.mark.parametrize("article, ordered, own, other, note", [
    (WIRE, "Провод красный", "Провод красн.", "Провод синий", "партия синяя, в КБ красный; красная"),
    (HOUSING, "Корпус XHP-4 белый", "Корпус XHP-4 белый", "Корпус XHP-4 чёрный", "партия чёрная, в КБ белый; белая"),
])
def test_the_row_says_that_the_right_colour_is_there_but_reserved(env, article, ordered, own, other, note):
    client, factory, _sessions = env
    kit(client, "КБ1", (article, ordered, "10"), project="901К.1")
    right = lot(factory, "FRX.26.0000002", "10", article=article, name=own)
    held = client.post("/api/issues/projects/901К.1/scan-grn", json={"code": "FRX.26.0000002"})
    assert held.status_code == 200, held.text
    lot(factory, GRN, "100", article=article, name=other)
    kit(client, "КБ1", (article, ordered, "10"))
    row = client.get(f"/api/issues/projects/{PROJECT}/found").json()["items"][0]
    assert row["note"] == f"другой цвет: {note} FRX.26.0000002 — в резерве у других заявок"
    assert (row["group"], row["nothing_to_take"], row["take"]) == ("similar", False, "0") and row["lots"][0]["grn"] == GRN
    assert reserved_on(factory, right.id) == Decimal("10")


def test_another_unit_is_named_too(env):
    client, factory, _sessions = env
    kit(client, "КБ1", (WIRE, "Провод красный", "10"))
    lot(factory, GRN, "100", article=WIRE, name="Провод синий", unit="м")
    assert _scan(client, None).json()["detail"].endswith(
        "партия синяя, в КБ1 красный, единица партии (м) не совпадает с позицией (шт) — подберите вручную")


@pytest.mark.parametrize("article, ordered, there, colour", [
    (WIRE, "Провод красный", "Провод синий", "синий"), (TUBE, "Трубка белая", "Трубка черная", "чёрный"),
    (HOUSING, "Корпус XHP-4 белый", "Корпус XHP-4 чёрный", "чёрный"),
])
def test_a_person_takes_another_colour_and_it_is_marked_a_substitute(env, article, ordered, there, colour):
    client, factory, sessions = env
    request = kit(client, "КБ1", (article, ordered, "10"))
    other = lot(factory, GRN, "100", article=article, name=there)

    row = client.get(f"/api/issues/projects/{PROJECT}/found").json()["items"][0]
    assert (row["group"], row["take"], row["match"]) == ("similar", "0", "fuzzy-other_colour")
    assert row["note"].startswith("другой цвет: партия ") and [one["grn"] for one in row["lots"]] == [GRN]

    chosen = take(client, item((article, ordered), lot_id=str(other.id), only_lot=True))
    assert chosen.status_code == 200, chosen.text
    assert reserved_on(factory, other.id) == Decimal("10")
    row = client.get(f"/api/issues/projects/{PROJECT}/found").json()["items"][0]
    assert (row["substitute"], row["picked_relation"], row["picked_articles"]) == (True, "replaced", [f"{colour} · {article}"])
    assert [event.details["match_kind"] for event in _events(sessions, "fulfillment.lot_bound")] == ["fuzzy-other_colour"]
    with factory() as uow:
        stored = uow.fulfillment.get(UUID(request["id"]))
        sheet = build_issue_print_sheet(stored, datetime(2026, 12, 28), {other.id: uow.warehouse.get(other.id)})
    assert sheet.rows[0][2] == f"{colour} · {article} (замена)"


def test_the_line_picker_takes_another_colour_too(env):
    """«Выбрать ГРН» строки заявки — тот же ручной выбор."""
    client, factory, _sessions = env
    request = kit(client, "КБ1", (WIRE, "Провод красный", "10"))
    other = lot(factory, GRN, "100", article=WIRE, name="Провод синий")
    line = request["lines"][0]
    answer = client.post(f"/api/issues/{request['id']}/lines/{line['id']}/bind",
                         json={"lot_id": str(other.id), "version": request["version"]})
    assert answer.status_code == 200, answer.text
    assert reserved_on(factory, other.id) == Decimal("10")


def test_a_scanned_box_pinned_to_the_position_is_not_a_choice(env):
    client, factory, _sessions = env
    kit(client, "КБ1", (WIRE, "Провод красный", "10"))
    other = lot(factory, GRN, "100", article=WIRE, name="Провод синий")
    answer = take(client, item((WIRE, "Провод красный"), lot_id=str(other.id)))
    assert answer.status_code == 422 and "партия синяя, в КБ красный — возьмите через «Выбрать…»" in answer.json()["detail"]
    assert reserved_on(factory, other.id) == Decimal("0")


def test_the_right_colour_is_found_next_to_another_one(env):
    client, factory, _sessions = env
    kit(client, "КБ1", (WIRE, "Провод красный", "10"))
    blue = lot(factory, GRN, "100", article=WIRE, name="Провод синий")
    red = lot(factory, "FRX.26.0000002", "4", article=WIRE, name="Провод красн.")
    row = client.get(f"/api/issues/projects/{PROJECT}/found").json()["items"][0]
    assert (row["group"], row["take"], row["note"]) == ("short", "4", "не хватает: КБ1 — 6 шт")
    assert take(client, item((WIRE, "Провод красный"))).status_code == 200
    assert (reserved_on(factory, red.id), reserved_on(factory, blue.id)) == (Decimal("4"), Decimal("0"))


def test_a_part_the_name_found_in_another_colour_still_outranks_the_kd_article(env):
    """Владелец 13.10: наименование нашло партию — один артикул КД сам не берётся, и другой цвет этого не отменяет."""
    client, factory, _sessions = env
    kit(client, "КБ1", ("BL2018P-04", "Колодка SMP-04V-BC красная", "10"))
    lot(factory, GRN, "100", article="SMP-04V-BC", name="Колодка синяя")
    by_article = lot(factory, "FRX.26.0000002", "100", article="BL2018P-04", name="Корпус")
    row = client.get(f"/api/issues/projects/{PROJECT}/found").json()["items"][0]
    assert (row["group"], row["note"]) == ("similar", "тот же артикул КД, наименование другое — проверьте")
    assert _found(client, None).status_code == 422 and reserved_on(factory, by_article.id) == Decimal("0")


def test_the_mark_sees_the_colour_of_the_names_and_nothing_else_changes():
    assert relation(WIRE, WIRE, "Провод красный", "Провод синий") == REPLACED
    assert picked_differs(WIRE, WIRE, "Провод красный", "Провод синий") is True
    assert picked_text(WIRE, WIRE, "Провод красный", "Провод синий") == "синий · НВ-4 0,5 (замена)"
    # Артикул уже говорит цвет; артикула у партии нет — её наименование.
    assert picked_text("ТУТ 4/2 белая", "ТУТ 4/2 чёрная", "Трубка", "Трубка") == "ТУТ 4/2 чёрная (замена)"
    assert picked_text(HOUSING, "", "Корпус белый", "Корпус XHP-4 чёрный") == "Корпус XHP-4 чёрный (замена)"
    for kd_name, lot_name in product(("Провод", "Провод красный"), ("Провод", "Провод красн.", "")):
        assert relation(WIRE, WIRE, kd_name, lot_name) == SAME
        assert picked_text(WIRE, WIRE, kd_name, lot_name) == WIRE
    assert picked_text("", WIRE, "Провод", "Провод синий") == WIRE and relation("", WIRE, "Провод", "Провод синий") == ""
