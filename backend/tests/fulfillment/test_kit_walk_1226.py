"""Обход комплектации 26.12.2026, серверная часть: печать заявки говорит, где что лежит и чего не хватает; позиции КБ на
полке выдачи и выданных КБ остаются в «Весь заказ»; партию, которая вся уже в этом заказе, не выдают за чужую; штуки —
целым числом; счёт позиций в сообщениях; «проект отменён». Количества на складе проверяются рядом с каждым новым словом."""

from dataclasses import replace
from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, select

from app.modules.fulfillment.application import DeleteFulfillmentCommand, delete_fulfillment
from app.modules.fulfillment.infrastructure import FulfillmentRequestRow
from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
from app.modules.production.plan import PLAN_KINDS, PlanEvent, PlanProjectSnapshot
from app.modules.warehouse.domain import StockLot
from app.shared.events import AuditEvent
from app.shared.persistence import AuditEventRow
from tests.factories import Actor
from tests.fulfillment.test_pick_api import NOW, PROJECT, env, reserved_on  # noqa: F401

XHP = ("XHP-4", "Корпус JST XHP-4")
NV4 = ("НВ4 0,5", "Провод НВ4 0,5 мм²")
RECEIVED = {"received_by": {"name": "Мастер Иванов"}}


def kit(client, kb: str, *lines: tuple, project: str = PROJECT, purpose: str | None = None) -> dict:
    """`lines`: (article, name, need, unit)."""
    response = client.post("/api/issues", headers={"Idempotency-Key": f"t-{uuid4()}"}, json={
        "purpose": purpose or f"{project} · {kb} · Жгут", "deadline": "2026-12-20",
        "lines": [{"article": article, "name": name, "unit": unit, "requirement": need}
                  for article, name, need, unit in lines],
    })
    assert response.status_code == 200, response.text
    return response.json()["request"]


def shelf(factory, grn: str, quantity: str, article: str, name: str, *, unit: str = "шт", at: str = "1F4") -> StockLot:
    item = StockLot.create(
        warehouse="ЦАР", grn=grn, package="", name=name, item_type="Комплектующие", purpose="Склад", unit=unit,
        quantity=Decimal(quantity), storage_location=at, source_receiving_ids=(f"r-{grn}",), article=article,
    )
    with factory() as uow:
        uow.warehouse.add(item)
        uow.commit()
    return item


def sheet(client, request: dict) -> dict:
    response = client.get(f"/api/issues/{request['id']}/print")
    assert response.status_code == 200, response.text
    return response.json()["sheet"]


def rows(printed: dict) -> list[dict]:
    return [dict(zip(printed["columns"], row)) for row in printed["rows"]]


def brief(printed: dict) -> list[tuple]:
    """(наименование, ГРН, место, нужно, выдано, набрать)."""
    return [tuple(row[key] for key in ("Наименование", "ГРН", "Место хранения", "Нужно", "Выдано", "Набрать"))
            for row in rows(printed)]


def order(client, project: str = PROJECT) -> dict:
    response = client.get(f"/api/issues/projects/{project}/found")
    assert response.status_code == 200, response.text
    return response.json()


def items(client, project: str = PROJECT) -> dict[str, dict]:
    return {item["name"]: item for item in order(client, project)["items"]}


def take(client, *requests: dict, only: tuple[str, ...] | None = None) -> dict:
    response = client.post("/api/issues/take-lines", json={
        "lines": [{"request_id": request["id"], "line_id": line["id"]} for request in requests
                  for line in request["lines"] if only is None or line["name"] in only],
        "versions": {request["id"]: request["version"] for request in requests},
    })
    assert response.status_code == 200, response.text
    return response.json()


def fresh(client, request: dict) -> dict:
    return next(item for item in client.get("/api/issues").json()["requests"] if item["id"] == request["id"])


def ready(client, request: dict) -> dict:
    response = client.post(f"/api/issues/{request['id']}/ready", json={
        "version": fresh(client, request)["version"], "handout_location": "Полка выдачи"})
    assert response.status_code == 200, response.text
    return response.json()["request"]


def issue(client, *requests: dict) -> dict:
    response = client.post("/api/issues/issue-batch", json={
        "requests": [{"id": request["id"], "version": fresh(client, request)["version"]} for request in requests], **RECEIVED})
    assert response.status_code == 200, response.text
    return response.json()


def with_kb_quantity(factory, request: dict, quantity: int) -> None:
    with factory() as uow:
        uow.session.get(FulfillmentRequestRow, UUID(request["id"])).kb_quantity = quantity
        uow.commit()


# ── Печать заявки (KIT-01, KIT-02, KIT-27) ────


def test_the_sheet_before_picking_names_places_in_walking_order_and_only_real_shortage(env):
    client, factory, _sessions = env
    contact = shelf(factory, "PPM.26.000001", "500", "SXH-001T-P0.6", "Контакт SXH-001T-P0.6", at="2B10")
    housing = shelf(factory, "PPM.26.000002", "25", *XHP, at="2B4")
    request = kit(client, "КБ1", (*XHP, "20", "шт"), ("SXH-001T-P0.6", "Контакт SXH-001T-P0.6", "80", "шт"),
                  ("ТВ-40", "Трубка ТВ-40", "10.5", "м"))

    printed = sheet(client, request)

    assert brief(printed) == [
        (XHP[1], housing.grn, "2B4 · ЦАР", "20", "—", "20"),
        ("Контакт SXH-001T-P0.6", contact.grn, "2B10 · ЦАР", "80", "—", "80"),  # 2B10 — после 2B4, не перед
        ("Трубка ТВ-40", "— ждём поставки —", "", "10,5", "—", "—"),
    ]
    assert [row["№"] for row in rows(printed)] == ["1", "2", "3"]
    assert printed["note"] == (
        "НЕДОБОР (на складе не хватило): Трубка ТВ-40 — 10,5 м. "
        "ЕЩЁ НЕ ВЗЯТО В ERP: 2 позиции — место и ГРН показаны по складу, партии не зарезервированы"
    )
    # Печать ничего не резервирует и заявку не трогает.
    assert reserved_on(factory, housing.id) == 0 and fresh(client, request)["version"] == request["version"]


def test_the_sheet_after_taking_a_part_keeps_taken_lots_and_says_who_holds_the_rest(env):
    client, factory, _sessions = env
    housing = shelf(factory, "PPM.26.000002", "25", *XHP, at="2B4")
    request = kit(client, "КБ1", (*XHP, "40", "шт"))

    before = sheet(client, request)
    assert brief(before) == [
        (XHP[1], housing.grn, "2B4 · ЦАР", "25", "—", "25"),
        (XHP[1], "— ждём поставки —", "", "15", "—", "—"),
    ]
    assert "НЕДОБОР (на складе не хватило): Корпус JST XHP-4 — 15 шт." in before["note"]

    bound = client.post(f"/api/issues/{request['id']}/lines/{request['lines'][0]['id']}/bind",
                        json={"version": request["version"], "lot_id": str(housing.id)})
    assert bound.status_code == 200, bound.text
    after = sheet(client, request)
    assert brief(after) == brief(before)
    assert after["note"] == (
        "НЕДОБОР (на складе не хватило): Корпус JST XHP-4 — 15 шт (PPM.26.000002: вся партия уже взята в этот заказ)"
    )
    assert rows(after)[0]["Набрано"] == "XHP-4"

    with factory() as uow:  # партию переложили после резерва: лист ведёт к новому месту, а не к записанному в заявке
        current = uow.warehouse.get(housing.id)
        uow.warehouse.add(replace(current, storage_location="4C7", version=current.version + 1))
        uow.commit()
    assert rows(sheet(client, request))[0]["Место хранения"] == "4C7 · ЦАР"


def test_the_sheet_of_a_partly_issued_kb_picks_only_the_remainder(env):
    client, factory, _sessions = env
    housing = shelf(factory, "PPM.26.000002", "100", *XHP, at="2B4")
    wire = shelf(factory, "PPM.26.000003", "100", "RG-174", "Кабель RG-174", unit="м", at="1A1")
    request = kit(client, "КБ1", (*XHP, "40", "шт"), ("RG-174", "Кабель RG-174", "29", "м"))
    with_kb_quantity(factory, request, 20)
    assert take(client, request)["taken"] == 2
    assert "выдано" not in sheet(client, request)["subtitle"]

    out = client.post(f"/api/issues/{request['id']}/issue-portion",
                      json={"version": fresh(client, request)["version"], "pieces": 5, **RECEIVED})
    assert out.status_code == 200, out.text
    printed = sheet(client, request)

    assert brief(printed) == [
        ("Кабель RG-174", wire.grn, "1A1 · ЦАР", "29", "7,25", "21,75"),
        (XHP[1], housing.grn, "2B4 · ЦАР", "40", "10", "30"),
    ]
    assert printed["subtitle"].endswith("· выдано 5 из 20 шт") and printed["note"] == ""

    rest = client.post(f"/api/issues/{request['id']}/issue-portion",
                       json={"version": fresh(client, request)["version"], "pieces": 15, **RECEIVED})
    assert rest.status_code == 200, rest.text
    done = sheet(client, request)
    assert [(row[1], row[2], row[4], row[5]) for row in brief(done)] == [
        (housing.grn, "", "40", "—"), (wire.grn, "", "29", "—")]
    assert done["subtitle"].endswith("· выдано 20 из 20 шт")
    assert reserved_on(factory, housing.id) == 0
    returned = client.get(f"/api/issues/{request['id']}/return-sheet").json()["sheet"]
    assert {row[4] for row in returned["rows"]} == {"10", "30", "7,25", "21,75"}


def test_the_sheet_marks_a_lookalike_and_never_calls_it_a_shortage(env):
    client, factory, _sessions = env
    wire = shelf(factory, "PPM.26.000003", "10", "НВ-4 0.5 красный", "НВ-4 0.5 красный", unit="м", at="1A1")
    request = kit(client, "КБ1", ("НВ4 0,5 красный", "НВ4 0,5 красный", "24", "м"))

    printed = sheet(client, request)

    assert brief(printed) == [("НВ4 0,5 красный", f"{wire.grn} — проверьте", "1A1 · ЦАР", "24", "—", "10")]
    assert "НЕДОБОР" not in printed["note"]
    assert printed["note"].startswith(
        "ПРОВЕРЬТЕ ПАРТИЮ: НВ4 0,5 красный — PPM.26.000003 «НВ-4 0.5 красный»: похоже по наименованию; "
        "в партии 10 из 24 м"
    )


def test_the_sheet_says_the_other_unit_and_gives_no_quantity(env):
    client, factory, _sessions = env
    flux = shelf(factory, "PPM.26.000009", "3", "FLUX-FTS", "Флюс-гель ФТС, 10 мл", at="3C1")
    request = kit(client, "КБ1", ("FLUX-FTS", "Флюс-гель ФТС, 10 мл", "0.05", "кг"))
    printed = sheet(client, request)
    assert brief(printed) == [("Флюс-гель ФТС, 10 мл", f"{flux.grn} — проверьте", "3C1 · ЦАР", "0,05", "—", "—")]
    assert "партия в шт, нужно в кг" in printed["note"] and "НЕДОБОР" not in printed["note"]


def test_the_sheet_keeps_absent_and_off_book_marks(env):
    client, factory, _sessions = env
    shelf(factory, "PPM.26.000002", "25", *XHP, at="2B4")
    request = kit(client, "КБ1", (*XHP, "20", "шт"), ("KD-9", "Гильза", "4", "шт"))
    housing_line, sleeve_line = (line["id"] for line in request["lines"])
    absent = client.post(f"/api/issues/{request['id']}/lines/{housing_line}/absent", json={"version": request["version"]})
    version = absent.json()["request"]["version"]
    marked = client.post(f"/api/issues/{request['id']}/lines/{sleeve_line}/off-book", json={"version": version})
    assert marked.status_code == 200, marked.text

    printed = sheet(client, request)

    # Человек сказал «нет на складе» — лист не спорит, даже если партия числится.
    assert brief(printed) == [
        ("Гильза", "есть, не заведено", "", "4", "—", "4"), (XHP[1], "— нет на складе —", "", "20", "—", "—")]
    assert printed["note"] == "НЕДОБОР (на складе не хватило): Корпус JST XHP-4 — 20 шт"


def test_two_lines_of_one_position_never_print_more_than_the_lot_holds(env):
    """Проверка #1715: партия 25, строки 40 и 20 — лист велел набрать 25 + 20 и занижал недобор на 20."""
    client, factory, _sessions = env
    housing = shelf(factory, "PPM.26.000002", "25", *XHP, at="2B4")
    for needs, picks, short in ((("40", "20"), ["25"], "35"), (("20", "40"), ["20", "5"], "35"), (("10", "10"), ["10", "10"], "")):
        request = kit(client, "КБ1", *((*XHP, need, "шт") for need in needs), project=f"9{needs[0]}К.{needs[1]}")
        printed = sheet(client, request)
        assert [row[5] for row in brief(printed) if row[1] == housing.grn] == picks, needs
        assert (f"Корпус JST XHP-4 — {short} шт" in printed["note"]) if short else "НЕДОБОР" not in printed["note"]


def test_every_exact_lot_is_on_the_sheet_and_the_shortage_counts_them_all(env):
    """Экран показывает первые 10 партий, лист — все: иначе недобор завышен на остальные."""
    client, factory, _sessions = env
    for number in range(1, 13):
        shelf(factory, f"PPM.26.{number:06d}", "5", *XHP, at=f"2B{number}")
    request = kit(client, "КБ1", (*XHP, "70", "шт"))
    printed = sheet(client, request)
    assert [row[1] for row in brief(printed)][:12] == [f"PPM.26.{number:06d}" for number in range(1, 13)]
    assert "Корпус JST XHP-4 — 10 шт" in printed["note"]
    [position] = order(client)["positions"]
    assert position["note"] == "не хватает: есть 60 шт" and len(position["lots"]) == 10


# ── «Весь заказ»: КБ на полке выдачи и выданные (KIT-05) ────


def test_positions_of_shelved_and_issued_kbs_stay_in_the_order(env):
    client, factory, _sessions = env
    shelf(factory, "PPM.26.000001", "1000", *XHP)
    own = shelf(factory, "PPM.26.000005", "50", "KD-1", "Только КБ1")
    shelf(factory, "PPM.26.000006", "50", "KD-2", "Только КБ2")
    kb1 = kit(client, "КБ1", (*XHP, "400", "шт"), ("KD-1", "Только КБ1", "4", "шт"))
    kb2 = kit(client, "КБ2", (*XHP, "300", "шт"), ("KD-2", "Только КБ2", "2", "шт"))
    kb10 = kit(client, "КБ10", (*XHP, "100", "шт"))
    assert take(client, kb1, kb2, kb10)["taken"] == 5
    everything = items(client)

    ready(client, kb2)  # на полке, не выдан
    issue(client, kb1)
    after = order(client)
    row = {item["name"]: item for item in after["items"]}

    assert set(row) == set(everything) == {XHP[1], "Только КБ1", "Только КБ2"}
    shared = row[XHP[1]]
    assert (shared["need"], shared["taken"], shared["waiting"], shared["issued"]) == ("800", "800", "0", "400")
    assert [(kb["kb"], kb["need"], kb["taken"], kb["issued"], kb["closed"]) for kb in shared["kbs"]] == [
        ("КБ1", "400", "400", "400", True), ("КБ2", "300", "300", "0", True), ("КБ10", "100", "100", "0", False)]
    assert (row["Только КБ1"]["group"], row["Только КБ1"]["lots"][0]["grn"]) == ("picked", own.grn)
    assert row["Только КБ1"]["picked_ids"] == [line["id"] for line in kb1["lines"] if line["name"] == "Только КБ1"]
    # Прежние поля и счётчики — только то, что ещё набирают.
    assert {position["kb"] for position in after["positions"]} == {"КБ10"} and after["counts"]["total"] == 1

    issue(client, kb2, kb10)
    closed = order(client)
    assert closed["positions"] == [] and {item["name"]: item["need"] for item in closed["items"]} == {
        XHP[1]: "800", "Только КБ1": "4", "Только КБ2": "2"}


def test_a_waiting_kb_next_to_a_closed_one_takes_exactly_what_it_took_before(env):
    """Закрытая КБ входит в «нужно» и «взято», но не ждёт: «Взять» и его количество — те же."""
    client, factory, _sessions = env
    housing = shelf(factory, "PPM.26.000001", "50", *XHP)
    kb1 = kit(client, "КБ1", (*XHP, "20", "шт"))
    take(client, kb1)
    issue(client, kb1)
    kb2 = kit(client, "КБ2", (*XHP, "40", "шт"))
    row = items(client)[XHP[1]]
    assert (row["group"], row["need"], row["taken"], row["waiting"], row["take"]) == ("short", "60", "20", "40", "30")
    assert row["note"] == "не хватает: КБ2 — 10 шт" and row["line_ids"] == [kb2["lines"][0]["id"]]
    taken = client.post(f"/api/issues/projects/{PROJECT}/take-items", json={
        "items": [{"article": XHP[0], "name": XHP[1], "unit": "шт"}], "versions": {kb2["id"]: kb2["version"]}})
    assert taken.status_code == 200, taken.text
    assert reserved_on(factory, housing.id) == Decimal("30")


def _with_an_issued_kb(client, factory, article: str, name: str, unit: str) -> dict:
    """КБ1 выдана своей партией (её больше нет), КБ2 ждёт 24."""
    shelf(factory, "PPM.26.000001", "10", article, name, unit=unit)
    kb1 = kit(client, "КБ1", (article, name, "10", unit))
    assert take(client, kb1)["taken"] == 1
    issue(client, kb1)
    return kit(client, "КБ2", (article, name, "24", unit))


def test_an_issued_kb_does_not_hide_the_doubt_about_the_lot_of_the_waiting_one(env):
    """Проверка #1715: выданная КБ1 меняла «проверьте» на «не хватает: КБ2 — 24 м», а партия — тот же артикул КД с другим
    наименованием, её выбирают глазами."""
    client, factory, _sessions = env
    _with_an_issued_kb(client, factory, "KD-17", "Разъём SMA вилка под RG-316", "м")
    shelf(factory, "PPM.26.000020", "100", "KD-17", "Гильза", unit="м")
    shelf(factory, "PPM.26.000021", "100", "RG-316", "Кабель коаксиальный RG-316", unit="м")
    row = items(client)["Разъём SMA вилка под RG-316"]
    assert (row["group"], row["take"], row["nothing_to_take"]) == ("similar", "0", False)
    assert row["note"] == "тот же артикул КД, наименование другое — проверьте"
    assert (row["need"], row["taken"], row["waiting"]) == ("34", "10", "24")


def test_an_issued_kb_does_not_hide_the_other_unit(env):
    client, factory, _sessions = env
    _with_an_issued_kb(client, factory, *XHP, "м")
    shelf(factory, "PPM.26.000020", "100", *XHP, unit="шт")
    row = items(client)[XHP[1]]
    assert (row["group"], row["take"], row["note"]) == ("similar", "0", "другая единица")


@pytest.mark.parametrize("project", [PROJECT, "Стенд 5", "708К.4.012", "728К"])
def test_the_order_window_reads_its_own_requests_whatever_the_project_is_called(env, project):
    """Число запросов к базе не растёт ни с историей чужих заявок, ни с числом КБ и опустевших партий."""
    client, factory, sessions = env

    def issued_kbs(start: int, count: int) -> None:
        for number in range(start, start + count):
            shelf(factory, f"PPM.26.{number:06d}", "5", *XHP)
            made = kit(client, f"КБ{number}", (*XHP, "5", "шт"), project=project)
            take(client, made)
            issue(client, made)

    def queries() -> int:
        seen: list[str] = []
        engine = sessions.kw["bind"]
        count = lambda *args: seen.append(args[2])  # noqa: E731
        event.listen(engine, "before_cursor_execute", count)
        try:
            row = items(client, project)[XHP[1]]
        finally:
            event.remove(engine, "before_cursor_execute", count)
        assert row["picked_articles"] == ["XHP-4"] and row["group"] == "picked"
        return len(seen)

    issued_kbs(1, 2)
    kit(client, "КБ99", (*XHP, "5", "шт"), project="999К.1")  # открытая чужая: её читает и нынешнее окно
    few = queries()
    issued_kbs(3, 5)
    for number in range(8):
        kit(client, f"КБ{number}", (*XHP, "5", "шт"), project="999К.1")
    assert len(items(client, project)[XHP[1]]["kbs"]) == 7
    assert queries() == few


def test_a_cancelled_kb_is_not_part_of_the_order_and_a_free_text_project_keeps_its_closed_one(env):
    client, factory, _sessions = env
    shelf(factory, "PPM.26.000001", "50", *XHP)
    gone = kit(client, "КБ1", (*XHP, "20", "шт"), project="Стенд 5")
    client.post(f"/api/issues/{gone['id']}/cancel", json={"version": gone["version"]})
    done = kit(client, "КБ1", (*XHP, "10", "шт"), project="Стенд 5")
    take(client, done)
    issue(client, done)
    assert [(item["need"], [kb["request_id"] for kb in item["kbs"]]) for item in order(client, "Стенд 5")["items"]] == [
        ("10", [done["id"]])]


# ── Кто держит партию (KIT-07) ────


def _note(client, kb: str, project: str = PROJECT) -> tuple[bool, str]:
    """(нечего взять, кто держит). Группа и партии по нулю — прежние: старый экран видит то же, что раньше."""
    position = next(item for item in order(client, project)["positions"] if item["kb"] == kb and item["group"] != "picked")
    assert position["group"] == "similar" and {lot_["free"] for lot_ in position["lots"]} == {"0"}
    return position["nothing_to_take"], position["note"]


def test_a_lot_wholly_in_this_request_is_not_somebody_elses(env):
    client, factory, _sessions = env
    housing = shelf(factory, "PPM.26.000002", "25", *XHP)
    request = kit(client, "КБ1", (*XHP, "40", "шт"))
    client.post(f"/api/issues/{request['id']}/lines/{request['lines'][0]['id']}/bind",
                json={"version": request["version"], "lot_id": str(housing.id)})
    assert _note(client, "КБ1") == (True, "PPM.26.000002: вся партия уже взята в этот заказ")
    row = items(client)[XHP[1]]
    assert (row["group"], row["note"], row["take"], row["nothing_to_take"]) == ("similar", "не хватает: КБ1 — 15 шт", "0", True)
    one = client.get(f"/api/issues/{request['id']}/found").json()["positions"]
    assert [position["note"] for position in one if position["nothing_to_take"]] == [
        "PPM.26.000002: вся партия уже взята в этот заказ"]


def test_a_lot_in_another_kb_of_the_project_even_on_the_handout_shelf_is_this_order(env):
    client, factory, _sessions = env
    shelf(factory, "PPM.26.000002", "25", *XHP)
    kb1, kb2 = kit(client, "КБ1", (*XHP, "25", "шт")), kit(client, "КБ2", (*XHP, "5", "шт"))
    # Ещё не взято: остаток посчитан для КБ1.
    assert _note(client, "КБ2") == (True, "PPM.26.000002: свободный остаток партии посчитан для КБ1 этого заказа")
    take(client, kb1)
    assert _note(client, "КБ2") == (True, "PPM.26.000002: вся партия уже взята в этот заказ")
    ready(client, kb1)
    assert _note(client, "КБ2") == (True, "PPM.26.000002: вся партия уже взята в этот заказ")
    refused = take(client, kb2)["lines"][0]
    assert (refused["taken"], refused["refused"]) == ("0", "PPM.26.000002: вся партия уже взята в этот заказ")


def test_a_lot_of_another_order_or_shared_with_it_is_said_so(env):
    client, factory, _sessions = env
    shelf(factory, "PPM.26.000002", "25", *XHP)
    take(client, kit(client, "КБ1", (*XHP, "20", "шт"), project="999К.1"))
    ours = kit(client, "КБ1", (*XHP, "5", "шт"))
    take(client, ours)
    kit(client, "КБ2", (*XHP, "5", "шт"))
    assert _note(client, "КБ2") == (
        True, "PPM.26.000002: часть партии уже в этом заказе, остальное — в резерве у других заявок")
    kit(client, "КБ1", (*XHP, "5", "шт"), project="777К.1")
    assert _note(client, "КБ1", "777К.1") == (
        True, "по наименованию есть PPM.26.000002, но занята: в резерве у других заявок")


# ── Точное совпадение артикула и наименования (KIT-12) ────


def test_the_exact_lot_stays_found_next_to_a_lookalike_wire(env):
    client, factory, _sessions = env
    shelf(factory, "PPM.26.000003", "100", "Провод НВ-4 0.5 мм² красный", "Провод НВ-4 0.5 мм² красный", unit="м")
    exact = shelf(factory, "PPM.26.000010", "100", *NV4, unit="м", at="1F9")
    request = kit(client, "КБ1", (*NV4, "24", "м"))
    row = items(client)[NV4[1]]
    assert (row["group"], row["take"], [lot_["grn"] for lot_ in row["lots"]]) == ("found", "24", [exact.grn])
    assert take(client, request)["taken"] == 1 and reserved_on(factory, exact.id) == Decimal("24")


# ── Штуки целым числом (KIT-18) ────


def test_typed_pieces_are_whole_in_the_unit_fix_the_extra_and_the_off_book_mark(env):
    client, factory, _sessions = env
    shelf(factory, "PPM.26.000001", "50", *XHP)
    done = kit(client, "КБ1", (*XHP, "20", "шт"))
    take(client, done)
    issue(client, done)
    extra = lambda quantity: client.post(  # noqa: E731
        f"/api/issues/{done['id']}/extra", headers={"Idempotency-Key": f"e-{uuid4()}"},
        json={"reason": "брак", "lines": [{"article": XHP[0], "name": XHP[1], "unit": "шт", "quantity": quantity}]})
    refused = extra("1.5")
    assert refused.status_code == 422
    assert refused.json()["detail"] == "«Корпус JST XHP-4»: штуки — целым числом, а указано 1,5"
    assert extra("2").status_code == 200

    flux = kit(client, "КБ2", ("FLUX-FTS", "Флюс-гель", "0.05", "кг"), ("KD-3", "Гильза", "4", "шт"))
    glue, sleeve = (line["id"] for line in flux["lines"])
    fix = lambda quantity: client.post(f"/api/issues/{flux['id']}/lines/{glue}/unit", json={  # noqa: E731
        "version": flux["version"], "unit": "шт", "quantity": quantity, "reason": "флакон"})
    assert fix("0.5").status_code == 422 and "штуки — целым числом, а указано 0,5" in fix("0.5").json()["detail"]
    fixed = fix("1").json()["request"]
    mark = lambda quantity: client.post(f"/api/issues/{flux['id']}/lines/{sleeve}/off-book",  # noqa: E731
                                        json={"version": fixed["version"], "quantity": quantity})
    assert mark("1.5").status_code == 422
    everywhere = client.post(f"/api/issues/projects/{PROJECT}/bind-lots", json={
        "article": "KD-3", "name": "Гильза", "off_book": True, "off_book_quantity": "1.5",
        "versions": {flux["id"]: fixed["version"]}})
    assert everywhere.status_code == 422 and fresh(client, flux)["version"] == fixed["version"]
    assert mark("3").status_code == 200


def test_a_fractional_need_of_a_composition_is_still_marked_whole_and_metres_split(env):
    client, _factory, _sessions = env
    request = kit(client, "КБ1", ("KD-3", "Гильза", "2.5", "шт"), ("RG", "Кабель", "2.5", "м"))
    sleeve, cable = (line["id"] for line in request["lines"])
    whole = client.post(f"/api/issues/{request['id']}/lines/{sleeve}/off-book",
                        json={"version": request["version"], "quantity": "2.5"})
    assert whole.status_code == 200, whole.text
    part = client.post(f"/api/issues/{request['id']}/lines/{cable}/off-book",
                       json={"version": whole.json()["request"]["version"], "quantity": "1.25"})
    assert part.status_code == 200, part.text


# ── «+ Заявка» (KIT-22) ────


def test_a_passed_deadline_is_accepted_with_a_warning(env):
    """Просроченный заказ набирают именно тогда, когда срок уже прошёл: сервер предупреждает, а не отказывает."""
    client, _factory, _sessions = env
    body = {"purpose": "Стенд 5", "lines": [{"name": "Клемма", "unit": "шт", "requirement": "5"}]}
    late = client.post("/api/issues", headers={"Idempotency-Key": "late"}, json={**body, "deadline": "2020-01-01"})
    assert late.status_code == 200, late.text
    assert late.json()["request"]["deadline"] == "2020-01-01"
    assert late.json()["warnings"] == ["Срок уже прошёл — заявка встанет в «Просрочено»"]
    today = client.post("/api/issues", headers={"Idempotency-Key": "today"},
                        json={**body, "deadline": NOW.date().isoformat()})
    assert today.json()["warnings"] == []
    missing = client.post("/api/issues", headers={"Idempotency-Key": "none"}, json=body)
    assert missing.status_code == 422 and missing.json()["detail"] == "Укажите дедлайн."


@pytest.mark.parametrize(("extra", "stock", "status", "events"), [
    ({"picked_by_hand": True}, "10", "Укомплектован", ["fulfillment.completed", "fulfillment.created"]),
    ({"picked_by_hand": True}, "3", "Новая", ["fulfillment.created"]),
    ({}, "10", "Новая", ["fulfillment.created"]),  # «Заявка по расчёту» и прежний экран
])
def test_a_request_with_lots_picked_by_hand_is_complete_when_they_cover_it(env, extra, stock, status, events):
    client, factory, _sessions = env
    lot_ = shelf(factory, "PPM.26.000001", stock, *XHP)
    made = client.post("/api/issues", headers={"Idempotency-Key": "manual"}, json={
        "purpose": "Стенд 5", "deadline": "2026-12-20", **extra,
        "lines": [{"article": XHP[0], "name": XHP[1], "unit": "шт", "requirement": "5", "lot_id": str(lot_.id)}]})
    request = made.json()["request"]
    assert (request["status"], request["version"]) == (status, 1)
    assert reserved_on(factory, lot_.id) == min(Decimal(stock), Decimal("5"))
    with factory() as uow:
        stored = uow.session.scalars(select(AuditEventRow.event_type).where(AuditEventRow.aggregate_id == UUID(request["id"])))
        assert sorted(stored) == events


def test_a_calculation_may_ask_for_a_fraction_of_a_piece(env):
    client, factory, _sessions = env
    lot_ = shelf(factory, "PPM.26.000001", "10", *XHP)
    made = client.post("/api/issues", headers={"Idempotency-Key": "calc"}, json={
        "purpose": "591К.3", "deadline": "2020-01-01", "short_note": ["DB-9M: нет на складе (−4)"],
        "lines": [{"article": XHP[0], "name": XHP[1], "unit": "шт", "requirement": "2.5", "lot_id": str(lot_.id)}]})
    assert made.status_code == 200, made.text
    assert made.json()["request"]["status"] == "Новая" and reserved_on(factory, lot_.id) == Decimal("2.5")
    assert [line["requirement"] for line in made.json()["request"]["lines"]] == ["2.5"]
    assert made.json()["warnings"] == [
        "Срок уже прошёл — заявка встанет в «Просрочено»",
        "«Корпус JST XHP-4»: 2,5 шт — штуки не целым числом, проверьте количество"]


@pytest.mark.parametrize("field", ["returned_good", "defective_returned", "defective_missing"])
def test_pieces_come_back_whole_and_a_fraction_only_where_a_fraction_went_out(env, field):
    client, factory, _sessions = env
    whole, broken = shelf(factory, "PPM.26.000001", "50", *XHP), shelf(factory, "PPM.26.000002", "50", "KD-3", "Гильза")
    wire = shelf(factory, "PPM.26.000003", "50", "RG-174", "Кабель RG-174", unit="м")
    done = kit(client, "КБ1", (*XHP, "20", "шт"), ("KD-3", "Гильза", "2.5", "шт"), ("RG-174", "Кабель RG-174", "20", "м"))
    take(client, done)
    issue(client, done)
    line_of = {line["name"]: line["id"] for line in done["lines"]}

    def back(*names: str, quantity: str):
        return client.post(f"/api/issues/{done['id']}/return-to-stock", json={
            "version": fresh(client, done)["version"],
            "lines": [{"line_id": line_of[name], field: quantity} for name in names]})

    refused = back(XHP[1], "Кабель RG-174", quantity="1.5")
    assert refused.status_code == 422
    assert refused.json()["detail"] == "«Корпус JST XHP-4», возврат: штуки — целым числом, а указано 1,5"
    assert fresh(client, done)["returns"] == []  # не записано ничего, и у метров рядом тоже
    assert back("Гильза", "Кабель RG-174", quantity="1.5").status_code == 200
    assert back(XHP[1], quantity="2").status_code == 200
    with factory() as uow:
        written = [uow.warehouse.get(item.id).written_off for item in (whole, broken, wire)]
    good = field == "returned_good"
    assert written == ([Decimal("18"), Decimal("1"), Decimal("18.5")] if good else [Decimal("20"), Decimal("2.5"), Decimal("20")])


@pytest.mark.parametrize(("issued", "good", "accepted"), [("5", "2.5", False), ("2.5", "1.5", True), ("5", "2", True)])
def test_the_old_two_step_return_follows_the_same_rule(env, issued, good, accepted):
    """«КБ Выдана» прежнего вида: «Принять возврат» → «Завершить возврат» (`complete_return`)."""
    client, factory, _sessions = env
    housing = shelf(factory, "PPM.26.000001", "50", *XHP)
    done = kit(client, "КБ1", (*XHP, issued, "шт"))
    take(client, done)
    issue(client, done)
    with factory() as uow:
        uow.session.get(FulfillmentRequestRow, UUID(done["id"])).status = "КБ Выдана"
        uow.commit()
    back = client.post(f"/api/issues/{done['id']}/returned", json={
        "version": fresh(client, done)["version"], "return_location": "Полка возврата"})
    assert back.status_code == 200, back.text
    response = client.post(f"/api/issues/{done['id']}/complete-return", json={
        "version": fresh(client, done)["version"], "lines": [{"line_id": done["lines"][0]["id"], "returned_good": good}]})
    with factory() as uow:
        written = uow.warehouse.get(housing.id).written_off
    if accepted:
        assert response.status_code == 200 and written == Decimal(issued) - Decimal(good)
    else:
        assert response.status_code == 422 and written == Decimal(issued)
        assert response.json()["detail"] == f"«Корпус JST XHP-4», возврат: штуки — целым числом, а указано {good.replace('.', ',')}"
        assert fresh(client, done)["status"] == "КБ Возвращена"


# ── Возвраты для «Истории» карточки ────


def test_the_list_says_who_returned_what_and_where_it_went(env):
    client, factory, _sessions = env
    housing = shelf(factory, "PPM.26.000001", "50", *XHP)
    done = kit(client, "КБ1", (*XHP, "20", "шт"))
    take(client, done)
    issue(client, done)
    line = done["lines"][0]["id"]
    assert fresh(client, done)["returns"] == []

    def back(**quantities: str) -> None:
        response = client.post(f"/api/issues/{done['id']}/return-to-stock", json={
            "version": fresh(client, done)["version"], "lines": [{"line_id": line, **quantities}]})
        assert response.status_code == 200, response.text

    back(returned_good="3", defective_returned="1")
    back(defective_missing="2")
    row = {"line_id": line, "name": XHP[1], "unit": "шт"}
    # Оба возврата — в один миг часов теста: порядок между ними не важен.
    assert sorted(fresh(client, done)["returns"], key=lambda entry: -len(entry["lines"])) == [
        {"at": NOW.isoformat(), "by": "Кладовщик", "lines": [{**row, "qty": "3", "to": "stock"}, {**row, "qty": "1", "to": "scrap"}]},
        {"at": NOW.isoformat(), "by": "Кладовщик", "lines": [{**row, "qty": "2", "to": "scrap_missing"}]},
    ]
    with factory() as uow:  # старое «Возврат принят» строк не хранило
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=UUID(done["id"]), event_type="fulfillment.return_completed",
            actor=Actor(name="Прежний кладовщик", department="Склад"), occurred_at=NOW, details={"returned_good": "3"}))
        assert uow.warehouse.get(housing.id).written_off == Decimal("17")
        uow.commit()
    assert [entry["lines"] for entry in fresh(client, done)["returns"] if entry["by"] == "Прежний кладовщик"] == [[]]


# ── Счёт позиций и партий (KIT-16) ────


def test_a_position_from_two_lots_counts_once_in_the_messages(env):
    client, factory, _sessions = env
    shelf(factory, "PPM.26.000001", "5", *XHP)
    shelf(factory, "PPM.26.000002", "5", *XHP)
    request = kit(client, "КБ1", (*XHP, "8", "шт"))
    assert take(client, request)["taken"] == 1
    assert issue(client, request)["message"] == f"Выдано: {PROJECT} · КБ1. Списано со склада: 1 позиция, 2 партии."


def test_deleting_counts_positions_and_lots_and_the_journal_keeps_its_numbers(env):
    client, factory, _sessions = env
    housing = shelf(factory, "PPM.26.000001", "5", *XHP)
    request = kit(client, "КБ1", (*XHP, "8", "шт"), (XHP[0], "Корпус JST XHP-4 белый", "1", "шт"))
    bound = client.post(f"/api/issues/{request['id']}/lines/{request['lines'][0]['id']}/bind",
                        json={"version": request["version"], "lot_id": str(housing.id)})
    assert len(bound.json()["request"]["lines"]) == 3  # 5 взято, 3 ждут, белый — ждёт
    deleted = delete_fulfillment(
        DeleteFulfillmentCommand(UUID(request["id"]), Actor(name="Админ", department="ИТ"), NOW), factory())
    assert (deleted.positions, deleted.freed_lots, deleted.lines, deleted.freed) == (2, 1, 3, 1)
    assert reserved_on(factory, housing.id) == 0


# ── «Проект отменён» (PRJ-07) ────


def _status(sessions, project: str, value: str, sequence: int) -> None:
    with SqlAlchemyProductionUnitOfWork(sessions) as uow:
        uow.plan_events.add(PlanEvent(
            id=uuid4(), project=project, occurred_at=NOW, who="Технолог", kind=PLAN_KINDS["status"], sequence=sequence,
            value=value, text="причина",
        ))
        uow.commit()


def test_the_board_answer_says_the_project_is_cancelled_and_changes_nothing(env):
    client, factory, sessions = env
    housing = shelf(factory, "PPM.26.000001", "50", *XHP)
    request, other = kit(client, "КБ1", (*XHP, "8", "шт")), kit(client, "КБ1", (*XHP, "8", "шт"), project="999К.1")
    take(client, request)
    flags = lambda: {item["id"]: item["project_cancelled"]  # noqa: E731
                     for item in client.get("/api/issues", params={"starts": 1}).json()["requests"]}
    assert flags() == {request["id"]: False, other["id"]: False}
    _status(sessions, PROJECT, "Отменён", 1)
    assert flags() == {request["id"]: True, other["id"]: False}
    assert reserved_on(factory, housing.id) == Decimal("8")
    assert fresh(client, request)["status"] == "Укомплектован"
    assert "project_cancelled" not in client.get("/api/issues").json()["requests"][0]
    _status(sessions, PROJECT, "авто", 2)
    assert flags()[request["id"]] is False


def test_a_project_closed_in_the_old_registry_is_cancelled_until_a_person_returns_it(env):
    client, _factory, sessions = env
    request = kit(client, "КБ1", (*XHP, "8", "шт"))
    with SqlAlchemyProductionUnitOfWork(sessions) as uow:
        uow.plan_projects.replace((PlanProjectSnapshot(
            project=PROJECT, customer="", opened_on=None, deadline=date(2026, 12, 20), status="Отказ", terminal=True,
            imported_at=NOW),))
        uow.commit()
    flag = lambda: client.get("/api/issues", params={"starts": 1}).json()["requests"][0]["project_cancelled"]  # noqa: E731
    assert request["status"] == "Новая" and flag() is True
    _status(sessions, PROJECT, "авто", 1)
    assert flag() is False
