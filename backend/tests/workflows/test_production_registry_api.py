"""«Производство» → «Реестр изделий»: группы «проект → КБ», отменённые задания скрыты, карточка КБ с планом ОТК из
ЭТК и колонками по типу сборки; статусы склада ГП, архивные номера после изделий заданий, поиск по номеру, страницы
карточки."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import update

from app.main import app
from app.modules.production.infrastructure import ProductionTaskRow
from tests.production.test_api import production_api  # noqa: F401
from tests.workflows.test_coax_passport_pdf import _measured, configured  # noqa: F401
from tests.workflows.test_coax_vswr_api import _as, _card, _launch


def _cancel(task):
    with app.state.production_uow_factory() as uow:
        uow.session.execute(update(ProductionTaskRow).where(ProductionTaskRow.id == UUID(task["id"])).values(status="Отменено"))
        uow.commit()


def _harness(client, index="КБ2", key="registry-harness", quantity=2):
    """Жгут без коаксиальной сборки в ЭТК — плана КСВН нет."""
    _as({"quality": "edit", "production": "edit"})
    return _launch(client, _card(None, index=index), key=key, quantity=quantity)


def test_registry_groups_items_by_project_and_kb_freshest_first(production_api):  # noqa: F811
    client, _ = production_api
    task, passport, _pdf, _instrument = _measured(client)
    harness = _harness(client)
    _as({"quality": "view"})

    listed = client.get("/api/production/registry")
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["total"] == 2 and body["items"] == 5
    assert body["counts"]["Принято ОТК"] == 1 and body["counts"]["В работе"] == 4
    coax = next(group for group in body["groups"] if group["item"] == "КБ1")
    assert coax["project"] == body["groups"][0]["project"] and coax["tasks"][0]["number"] == task["number"]
    assert coax["quantity"] == 3 and coax["items"] == 3 and coax["passed"] == 1 and coax["passports"] == 1
    assert coax["measured"] == 1 and coax["controls"] == ["vswr"]
    assert coax["counts"]["Принято ОТК"] == 1 and coax["counts"]["В работе"] == 2 and coax["date_to"] == "2026-09-22"
    wired = next(group for group in body["groups"] if group["item"] == "КБ2")
    assert wired["tasks"][0]["number"] == harness["number"] and wired["measured"] == 0 and wired["controls"] == []
    # Заказ один: КБ внутри заказа — по номеру (КБ2 раньше КБ10), а не по алфавиту и не по свежести.
    _harness(client, index="КБ10", key="registry-harness-10")
    _as({"quality": "view"})
    assert [group["item"] for group in client.get("/api/production/registry").json()["groups"]] == ["КБ1", "КБ2", "КБ10"]
    assert client.get("/api/production/registry", params={"q": passport["product"]["factory_number"]}).json()["total"] == 1


def test_cancelled_task_items_are_hidden_unless_asked_and_are_not_in_work(production_api):  # noqa: F811
    client, _ = production_api
    _measured(client)
    harness = _harness(client)
    _cancel(harness)
    _as({"production": "view"})

    default = client.get("/api/production/registry").json()
    assert [group["item"] for group in default["groups"]] == ["КБ1"] and default["items"] == 3
    shown = client.get("/api/production/registry", params={"cancelled": "true"}).json()
    cancelled = next(group for group in shown["groups"] if group["item"] == "КБ2")
    assert cancelled["cancelled"] is True and cancelled["quantity"] == 0
    assert cancelled["counts"]["Задание отменено"] == 2 and cancelled["counts"]["В работе"] == 0
    only = client.get("/api/production/registry", params={"cancelled": "true", "status": "Задание отменено"}).json()
    assert only["items"] == 2
    project = shown["groups"][0]["project"]
    assert client.get("/api/production/registry/kb", params={"project": project, "item": "КБ2"}).status_code == 404
    card = client.get("/api/production/registry/kb", params={"project": project, "item": "КБ2", "cancelled": "true"})
    assert card.status_code == 200, card.text
    assert {row["status"] for row in card.json()["rows"]} == {"Задание отменено"}


def test_kb_card_shows_the_etk_plan_and_columns_by_assembly_type(production_api):  # noqa: F811
    client, _ = production_api
    task, passport, _pdf, _instrument = _measured(client)
    _harness(client)
    _as({"quality": "view", "production": "view"})
    project = client.get("/api/production/registry").json()["groups"][0]["project"]

    coax = client.get("/api/production/registry/kb", params={"project": project, "item": "КБ1"})
    assert coax.status_code == 200, coax.text
    body = coax.json()
    assert "vswr" in body["columns"] and body["plan"]["task_number"] == task["number"]
    vswr = next(check for check in body["plan"]["checks"] if check["kind"] == "vswr")
    assert vswr["required"] and vswr["title"] == "КСВН"
    assert body["plan"]["vswr"]["mode"] == "all"
    first = next(row for row in body["rows"] if row["factory_number"] == passport["product"]["factory_number"])
    assert first["vswr"]["verdict"] == "pass" and first["passport"]["version"] == 1
    assert [row["position"] for row in body["rows"]] == [1, 2, 3]
    assert "task_quantity" not in first and "activity" not in first

    wired = client.get("/api/production/registry/kb", params={"project": project, "item": "КБ2"}).json()
    assert "vswr" not in wired["columns"] and wired["plan"]["vswr"] is None
    assert all(check["kind"] != "vswr" for check in wired["plan"]["checks"])


def test_registry_is_closed_without_production_or_quality(production_api):  # noqa: F811
    client, _ = production_api
    _as({"warehouse": "view"})
    assert client.get("/api/production/registry").status_code == 403
    assert client.get("/api/production/registry/kb", params={"project": "1", "item": "КБ1"}).status_code == 403
    assert client.get("/api/production/registry/items").status_code == 403


def test_flat_item_list_over_http_with_exact_number_and_paging(production_api):  # noqa: F811
    client, _ = production_api
    _task, passport, _pdf, _instrument = _measured(client)
    _harness(client)
    _as({"quality": "view"})
    body = client.get("/api/production/registry/items", params={"limit": 2})
    assert body.status_code == 200, body.text
    page = body.json()
    assert page["total"] == 5 and len(page["rows"]) == 2 and page["counts"]["Принято ОТК"] == 1
    number = passport["product"]["factory_number"]
    exact = client.get("/api/production/registry/items", params={"q": number}).json()
    assert exact["exact"] is True and [row["factory_number"] for row in exact["rows"]] == [number]
    assert exact["rows"][0]["passport"]["version"] == 1
    assert client.get("/api/production/registry/items", params={"q": "x" * 201}).status_code == 422


def test_kb_card_survives_a_broken_etk_plan_with_recorded_columns(production_api, monkeypatch):  # noqa: F811
    from app.workflows import qc_plan_api

    client, _ = production_api
    _measured(client)
    _as({"production": "view"})
    project = client.get("/api/production/registry").json()["groups"][0]["project"]

    def broken(*_args, **_kwargs):
        raise ValueError("справочник коаксиальных разъёмов недоступен")

    monkeypatch.setattr(qc_plan_api, "build_plan", broken)
    card = client.get("/api/production/registry/kb", params={"project": project, "item": "КБ1"})
    assert card.status_code == 200, card.text
    body = card.json()
    assert body["plan"] is None and "справочник коаксиальных разъёмов недоступен" in body["plan_error"]
    assert body["columns"] == ["vswr"] and len(body["rows"]) == 3


def test_kb_card_rows_follow_the_list_filters_and_columns_join_etk_revisions(production_api, monkeypatch):  # noqa: F811
    from app.workflows import production_registry_api as registry

    client, _ = production_api
    task, passport, _pdf, _instrument = _measured(client)
    _as({"production": "edit", "quality": "edit"})
    launched = client.post("/api/production/tasks", headers={"Idempotency-Key": "registry-second-revision"},
                           json={"techcard_id": task["techcard_id"], "quantity": 1})
    assert launched.status_code == 200, launched.text
    second = launched.json()["task"]
    _as({"production": "view"})
    project = client.get("/api/production/registry").json()["groups"][0]["project"]

    accepted = client.get("/api/production/registry/kb", params={"project": project, "item": "КБ1", "status": "Принято ОТК"}).json()
    assert accepted["shown"] == 1 and accepted["items"] >= 3
    assert [row["factory_number"] for row in accepted["rows"]] == [passport["product"]["factory_number"]]
    searched = client.get("/api/production/registry/kb", params={"project": project, "item": "КБ1", "q": "нет-такого"}).json()
    assert searched["shown"] == 0 and searched["rows"] == []

    # Задания КБ на разных ревизиях ЭТК: план — раз на ревизию, колонки — объединение видов проверок.
    plans = {}

    def fake(task_id, *_args):
        plans[task_id] = True
        if task_id == second["id"]:
            return {"task_number": second["number"], "etk": {}, "vswr": None, "instruments": [], "missing_instruments": [],
                    "checks": [{"kind": "continuity", "title": "Прозвонка", "criterion": "", "source": "", "tools": "", "required": True}]}
        return {"task_number": "старое", "etk": {}, "instruments": [], "missing_instruments": [],
                "vswr": {"mode": "all"}, "checks": [{"kind": "vswr", "title": "КСВН", "criterion": "", "source": "", "tools": "", "required": True}]}

    monkeypatch.setattr(registry, "_plan", fake)
    with app.state.production_uow_factory() as uow:
        uow.session.execute(update(ProductionTaskRow).where(ProductionTaskRow.id == UUID(second["id"])).values(techcard_revision=99))
        uow.commit()
    union = client.get("/api/production/registry/kb", params={"project": project, "item": "КБ1"}).json()
    assert union["columns"] == ["vswr", "continuity"] and len(plans) == 2


def _goods(project, item, *, ordered=5, accepted=0, packed=0, sent=0, name="Склад ГП", received="2026-10-02", moves=()):
    """Строка склада ГП (штуки КБ) и ходы журнала [(вид, из, в, штук, когда)] — как записывает склад."""
    from datetime import date, datetime, timezone
    from decimal import Decimal
    from uuid import uuid4

    from app.modules.shipping.infrastructure import FinishedGoodMoveRow, FinishedGoodRow
    from app.modules.production.plan import normalize_project_number

    good_id = uuid4()
    with app.state.production_uow_factory() as uow:
        uow.session.add(FinishedGoodRow(
            id=good_id, version=1, project=project, item_index=item, customer="", article="", name=name, unit="шт",
            ordered=Decimal(ordered), accepted=Decimal(accepted), shipped=Decimal(packed), sent=Decimal(sent),
            before_erp=Decimal(0), note="", location="", transferred=Decimal(0), received_at=date.fromisoformat(received),
            project_key=normalize_project_number(project)))
        uow.session.flush()
        for kind, source, target, quantity, when in moves:
            uow.session.add(FinishedGoodMoveRow(
                id=uuid4(), finished_good_id=good_id, project_key=normalize_project_number(project), item_index=item, kind=kind,
                quantity=Decimal(quantity), from_state=source, to_state=target, actor="Склад",
                occurred_at=datetime.fromisoformat(when).replace(tzinfo=timezone.utc), reason=""))
        uow.commit()
    return good_id


def test_shipped_status_is_derived_from_warehouse_goods_accepted_serials_first(production_api):  # noqa: F811
    client, _ = production_api
    task, _passport, _pdf, _instrument = _measured(client)
    _as({"production": "edit", "quality": "edit"})
    assert client.post("/api/production/tasks", headers={"Idempotency-Key": "registry-shipped-more"},
                       json={"techcard_id": task["techcard_id"], "quantity": 2}).status_code == 200
    _as({"production": "view"})
    project = client.get("/api/production/registry").json()["groups"][0]["project"]
    _goods(project, "КБ1", accepted=5, packed=3, sent=3, moves=[
        ("accept", "production", "accepted", 5, "2026-12-01T09:00:00"), ("ship", "packed", "shipped", 3, "2026-12-05T08:00:00")])

    body = client.get("/api/production/registry").json()
    group = next(entry for entry in body["groups"] if entry["item"] == "КБ1")
    assert group["items"] == 5 and group["no_serials"] is False
    assert group["counts"]["Отгружено"] == 3 and group["counts"]["Сдано на ГП"] == 2
    assert group["counts"]["Принято ОТК"] == 0 and group["counts"]["В работе"] == 0
    assert group["passed"] == 1   # ОТК принял одно изделие; «отгружено без ОТК» — не проверенное
    assert group["goods"]["sent"] == 3 and group["goods"]["accepted"] == 5 and group["goods"]["packed"] == 3
    assert group["goods"]["state"] == "Частично отгружено" and group["goods"]["shipped_at"] == "2026-12-05"
    assert group["last"] >= "2026-12-05T08:00:00"
    assert body["counts"]["Отгружено"] == 3 and body["counts"]["Сдано на ГП"] == 2
    tab = client.get("/api/production/registry", params={"status": "Отгружено"}).json()
    assert tab["items"] == 3 and tab["groups"][0]["counts"]["Отгружено"] == 3

    rows = client.get("/api/production/registry/kb", params={"project": project, "item": "КБ1"}).json()["rows"]
    shipped = [row for row in rows if row["status"] == "Отгружено"]
    assert len(shipped) == 3 and all(row["derived"] for row in shipped)
    assert sorted(row["no_qc"] for row in shipped) == [False, True, True]
    accepted_first = next(row for row in shipped if not row["no_qc"])
    assert accepted_first["stored_status"] == "Принято ОТК" and "qc_ok" not in accepted_first
    handed = [row for row in rows if row["status"] == "Сдано на ГП"]
    # Сдано на ГП без решения ОТК — «без ОТК», а не «принято» (владелец 18.12.2026).
    assert len(handed) == 2 and all(row["stored_status"] == "В работе" and row["no_qc"] and row["accepted_by"] is None
                                    for row in handed)
    assert group["handed_without_qc"] == 4 and group["accepted_qc"] == 1


def test_warehouse_pieces_beyond_the_kb_items_count_as_unnumbered_not_lost(production_api):  # noqa: F811
    client, _ = production_api
    task, _passport, _pdf, _instrument = _measured(client)
    _as({"production": "view"})
    project = client.get("/api/production/registry").json()["groups"][0]["project"]
    items = client.get("/api/production/registry").json()["groups"][0]["items"]
    _goods(project, "КБ1", accepted=items + 7, packed=items + 4, sent=items + 4)   # склад принял сверх изделий КБ

    body = client.get("/api/production/registry").json()
    group = next(entry for entry in body["groups"] if entry["item"] == "КБ1")
    assert group["unnumbered"] == 7 and group["items"] == items
    assert group["counts"]["Отгружено"] == items + 4 and group["counts"]["Сдано на ГП"] == 3
    assert body["counts"]["Отгружено"] == items + 4 and body["items"] == items + 7
    tab = client.get("/api/production/registry", params={"status": "Сдано на ГП"}).json()
    assert tab["items"] == 3
    card = client.get("/api/production/registry/kb", params={"project": project, "item": "КБ1"}).json()
    assert card["unnumbered"] == 7 and card["counts"]["Отгружено"] == items + 4
    # Поиск по номеру или его части сужает изделия КБ: штуки склада без номеров в него не идут (ни в группу, ни в
    # счётчики); слово из КБ — вся КБ, вместе со штуками.
    part = client.get("/api/production/registry", params={"q": "КБ1.1"}).json()
    assert part["groups"][0]["unnumbered"] == 0 and part["items"] == part["groups"][0]["items"] == 1
    assert sum(part["counts"].values()) == 1
    whole = client.get("/api/production/registry", params={"q": project}).json()
    assert whole["groups"][0]["unnumbered"] == 7 and whole["items"] == items + 7
    # Номер задания — тоже слово КБ: вся КБ задания, и штуки без номеров при ней (шапка — те же items + 7).
    by_task = client.get("/api/production/registry", params={"q": task["number"]}).json()
    assert by_task["groups"][0]["unnumbered"] == 7 and by_task["items"] == items + 7


def test_goods_state_says_not_accepted_when_the_warehouse_took_nothing(production_api):  # noqa: F811
    client, _ = production_api
    _measured(client)
    _as({"production": "view"})
    project = client.get("/api/production/registry").json()["groups"][0]["project"]
    _goods(project, "КБ1", ordered=3)   # склад ждёт 3 шт, ничего не принял

    card = client.get("/api/production/registry/kb", params={"project": project, "item": "КБ1"}).json()
    assert card["goods"]["accepted"] == 0 and card["goods"]["state"] == "Не принято складом"


def test_plan_points_come_from_the_etk_whole_not_cut_by_semicolons(production_api, monkeypatch):  # noqa: F811
    from app.modules.production import qc_checklist

    client, _ = production_api
    _measured(client)
    _as({"production": "view"})
    project = client.get("/api/production/registry").json()["groups"][0]["project"]
    original = qc_checklist._rows

    def with_semicolon(facts):
        rows, executor = original(facts)
        point = "Глубина контакта по КД; типовую глубину не применять"
        first = rows[0]
        return [dict(first, criterion="; ".join([point, "Второй пункт"]), points=[point, "Второй пункт", point]),
                *rows[1:]], executor

    monkeypatch.setattr(qc_checklist, "_rows", with_semicolon)
    plan = client.get("/api/production/registry/kb", params={"project": project, "item": "КБ1"}).json()["plan"]
    assert plan["checks"][0]["points"] == ["Глубина контакта по КД; типовую глубину не применять", "Второй пункт"]
    assert all(check["points"] for check in plan["checks"])


def test_goods_without_serials_form_a_group_in_pieces_with_filters_and_a_card(production_api):  # noqa: F811
    client, _ = production_api
    _measured(client)
    _as({"production": "view"})
    _goods("700К.1", "КБ7", ordered=2000, accepted=2000, packed=2000, sent=1500, name="Шлейф без номеров", moves=[
        ("accept", "production", "accepted", 2000, "2026-10-02T09:00:00"), ("ship", "packed", "shipped", 1500, "2026-10-09T08:00:00")])
    _goods("700К.1", "КБ8", ordered=4, name="Ещё не принято")   # на складе ничего — в реестр не идёт

    body = client.get("/api/production/registry").json()
    bare = next(group for group in body["groups"] if group["item"] == "КБ7")
    assert bare["no_serials"] is True and bare["items"] == 0 and bare["tasks"] == [] and bare["quantity"] == 2000
    assert bare["counts"]["Отгружено"] == 1500 and bare["counts"]["Сдано на ГП"] == 500 and bare["counts"]["В работе"] == 0
    assert bare["date_from"] == "2026-10-02" and bare["date_to"] == "2026-10-09" and bare["goods"]["shipped_at"] == "2026-10-09"
    assert not any(group["item"] == "КБ8" for group in body["groups"])
    assert body["counts"]["Отгружено"] == 1500 and "700К.1" in body["projects"]

    assert [group["item"] for group in client.get("/api/production/registry", params={"project": "700К.1"}).json()["groups"]] == ["КБ7"]
    assert [group["item"] for group in client.get("/api/production/registry", params={"q": "шлейф"}).json()["groups"]] == ["КБ7"]
    assert client.get("/api/production/registry", params={"q": "нет-такого"}).json()["total"] == 0
    shipped = client.get("/api/production/registry", params={"status": "Отгружено"}).json()
    assert [group["item"] for group in shipped["groups"]] == ["КБ7"] and shipped["items"] == 1500
    assert client.get("/api/production/registry", params={"status": "Брак"}).json()["groups"] == []
    assert client.get("/api/production/registry", params={"date_from": "2026-10-05", "date_to": "2026-10-06"}).json()["groups"][0]["item"] == "КБ7"
    assert all(group["item"] != "КБ7" for group in client.get("/api/production/registry", params={"date_from": "2026-11-01"}).json()["groups"])

    card = client.get("/api/production/registry/kb", params={"project": "700К.1", "item": "КБ7"})
    assert card.status_code == 200, card.text
    detail = card.json()
    assert detail["no_serials"] is True and detail["rows"] == [] and detail["plan"] is None
    assert detail["goods"]["sent"] == 1500 and detail["goods"]["accepted"] == 2000
    assert client.get("/api/production/registry/kb", params={"project": "700К.1", "item": "КБ8"}).status_code == 404


def _archive(project, item, good_id, pieces, *, first=1, shipped=0, shipped_tail=()):
    """Архивные номера КБ, как их выдала миграция 0246 (первые `shipped` по k — «Отгружено»); `shipped_tail` — k, чей
    записанный статус «Отгружено» вне начала (снимок миграции не обязан совпасть со складом)."""
    from sqlalchemy import text

    from tests.production.test_archive_numbers import CREATED, migration

    with app.state.production_uow_factory() as uow:
        connection = uow.session.connection()
        migration.fill_items(connection, good_id=good_id, project=project, item_index=item,
                             designation=migration.kb_designation(item), first=first, pieces=pieces, shipped=shipped,
                             now=CREATED)
        for k in shipped_tail:
            connection.execute(text("UPDATE production_archive_items SET status = 'Отгружено' WHERE finished_good_id = :id"
                                    " AND item_serial = :k"), {"id": good_id.hex, "k": k})
        uow.commit()


def _card_rows(client, project, item, **params):
    card = client.get("/api/production/registry/kb", params={"project": project, "item": item, **params})
    assert card.status_code == 200, card.text
    return card.json()


def test_archive_numbers_form_a_kb_group_with_derived_statuses_unnumbered_and_pages(production_api):  # noqa: F811
    client, _ = production_api
    _measured(client)
    _as({"production": "view"})
    good = _goods("700К.1", "КБ7", ordered=12, accepted=12, packed=8, sent=8, name="Шлейф архивный", moves=[
        ("accept", "production", "accepted", 12, "2026-10-02T09:00:00"), ("ship", "packed", "shipped", 8, "2026-10-09T08:00:00")])
    _archive("700К.1", "КБ7", good, 10, shipped=6)   # склад: 8 отгружено, 4 сдано — архиву хватает на 10

    body = client.get("/api/production/registry").json()
    group = next(entry for entry in body["groups"] if entry["item"] == "КБ7")
    assert group["no_serials"] is False and group["archive"] == 10 and group["numbered"] == 10 and group["items"] == 10
    assert group["tasks"] == [] and group["quantity"] == 12 and group["measured"] == 0 and group["passports"] == 0
    assert group["counts"]["Отгружено"] == 8 and group["counts"]["Сдано на ГП"] == 4 and group["unnumbered"] == 2
    # Архивные изделия — без ОТК по определению (тег «номера в ERP»): «без ОТК» считается только у изделий заданий.
    assert group["no_qc"] == 0 and group["passed"] == 0 and group["name"] == "Шлейф архивный"
    assert group["date_from"] == "2026-10-02" and group["date_to"] == "2026-10-09"
    assert body["counts"]["Отгружено"] == 8 and body["counts"]["Сдано на ГП"] == 4 and "700К.1" in body["projects"]
    shipped_tab = client.get("/api/production/registry", params={"status": "Отгружено"}).json()
    assert [entry["item"] for entry in shipped_tab["groups"]] == ["КБ7"] and shipped_tab["items"] == 8
    assert client.get("/api/production/registry", params={"date_from": "2026-10-08"}).json()["counts"]["Отгружено"] == 8

    card = _card_rows(client, "700К.1", "КБ7", limit=4)
    assert card["shown"] == 10 and card["archive"] == 10 and card["offset"] == 0 and card["limit"] == 4
    assert card["plan"] is None and card["columns"] == [] and card["unnumbered"] == 2
    assert [row["factory_number"] for row in card["rows"]] == [f"FRX.700К.1.КБ7.{k}" for k in (1, 2, 3, 4)]
    first = card["rows"][0]
    assert first["archive"] is True and first["task_id"] == "" and first["status"] == "Отгружено" and first["no_qc"] is False
    assert first["date"] == "2026-10-09" and first["vswr"] is None and first["checks"] == {} and first["position"] == 1
    assert first["goods"]["state"] == "Частично отгружено" and first["etk_revision"] is None
    tail = _card_rows(client, "700К.1", "КБ7", offset=6, limit=4)["rows"]
    assert [(row["position"], row["status"], row["stored_status"], row["derived"]) for row in tail] == [
        (7, "Отгружено", "Сдано на ГП", True), (8, "Отгружено", "Сдано на ГП", True),
        (9, "Сдано на ГП", "Сдано на ГП", True), (10, "Сдано на ГП", "Сдано на ГП", True)]
    handed = _card_rows(client, "700К.1", "КБ7", status="Сдано на ГП")
    assert handed["shown"] == 2 and [row["position"] for row in handed["rows"]] == [9, 10]
    assert handed["rows"][0]["date"] == "2026-10-02" and handed["rows"][0]["no_qc"] is False

    # Поиск по архивному номеру — точное совпадение: в списке только эта КБ, в карточке — только это изделие.
    found = client.get("/api/production/registry", params={"q": "frx.700k.1.кб7.009"}).json()
    assert [entry["item"] for entry in found["groups"]] == ["КБ7"] and found["exact"] is True
    # Счётчики — по найденному изделию, не по всей КБ: одно архивное «Сдано на ГП», штук без номеров нет.
    alone = found["groups"][0]
    assert (alone["items"], alone["archive"], alone["unnumbered"], found["items"]) == (1, 1, 0, 1)
    assert alone["quantity"] == 12   # «Кол-во» — заказ КБ: экран пишет «1 из 12»
    assert {name: count for name, count in found["counts"].items() if count} == {"Сдано на ГП": 1}
    assert {name: count for name, count in alone["counts"].items() if count} == {"Сдано на ГП": 1}
    only = _card_rows(client, "700К.1", "КБ7", q="FRX.700К.1.КБ7.9")
    assert only["shown"] == 1 and [row["position"] for row in only["rows"]] == [9]
    assert client.get("/api/production/registry", params={"q": "FRX.700К.1.КБ7.99"}).json()["total"] == 0


def test_archive_items_follow_the_kb_serials_in_counts_card_order_and_search(production_api):  # noqa: F811
    client, _ = production_api
    _task, passport, _pdf, _instrument = _measured(client)
    _harness(client)
    _as({"production": "view"})
    project = client.get("/api/production/registry").json()["groups"][0]["project"]
    good = _goods(project, "КБ1", accepted=8, packed=6, sent=6)
    # k 101–106: изделия задания забирают 3 отгрузки, архив — 3 отгрузки и 2 сдачи; 106 записан «Отгружено» (хвост).
    _archive(project, "КБ1", good, 6, first=101, shipped_tail=(106,))

    body = client.get("/api/production/registry").json()
    group = next(entry for entry in body["groups"] if entry["item"] == "КБ1")
    assert group["archive"] == 6 and group["items"] == 9 and group["unnumbered"] == 0
    assert group["counts"]["Отгружено"] == 7 and group["counts"]["Сдано на ГП"] == 2 and group["counts"]["В работе"] == 0
    assert group["no_qc"] == 2 and group["passed"] == 1 and group["passports"] == 1   # архив — не «без ОТК»

    card = _card_rows(client, project, "КБ1", limit=4)
    assert card["shown"] == 9 and card["archive"] == 6
    assert [(row["archive"], row["position"]) for row in card["rows"]] == [(False, 1), (False, 2), (False, 3), (True, 101)]
    assert all(row["status"] == "Отгружено" for row in card["rows"])
    assert [row["position"] for row in _card_rows(client, project, "КБ1", offset=4, limit=2)["rows"]] == [102, 103]
    shipped = _card_rows(client, project, "КБ1", status="Отгружено")
    assert shipped["shown"] == 7 and [row["position"] for row in shipped["rows"]] == [1, 2, 3, 101, 102, 103, 106]
    last = shipped["rows"][-1]
    assert last["derived"] is False and last["stored_status"] == "Отгружено"
    handed = _card_rows(client, project, "КБ1", status="Сдано на ГП")
    assert [(row["position"], row["derived"]) for row in handed["rows"]] == [(104, True), (105, True)]

    # Поиск по номеру изделия задания и по архивному — только КБ1 (не КБ2), в карточке — одно изделие.
    number = passport["product"]["factory_number"]
    exact = client.get("/api/production/registry", params={"q": number}).json()["groups"]
    assert [(entry["item"], entry["archive"], entry["items"], entry["unnumbered"]) for entry in exact] == [("КБ1", 0, 1, 0)]
    assert sum(exact[0]["counts"].values()) == 1
    by_serial = _card_rows(client, project, "КБ1", q=number)
    assert by_serial["shown"] == 1 and by_serial["rows"][0]["factory_number"] == number
    assert by_serial["rows"][0]["archive"] is False
    archived = f"FRX.{number.split('.')[1]}.{number.split('.')[2]}.КБ1.105"
    by_number = client.get("/api/production/registry", params={"q": archived}).json()["groups"]
    assert [(entry["item"], entry["items"], entry["archive"], entry["counts"]["Сдано на ГП"]) for entry in by_number] == [
        ("КБ1", 1, 1, 1)]
    by_archive = _card_rows(client, project, "КБ1", q=archived)
    assert by_archive["shown"] == 1 and by_archive["rows"][0]["position"] == 105
    assert by_archive["rows"][0]["status"] == "Сдано на ГП"
    assert _card_rows(client, project, "КБ1", q="нет-такого")["shown"] == 0


def _respell(task, project, created):
    """Второе написание проекта КБ (латинская «K» против кириллической «К» — одна КБ по `kit_stage_key`), запуск позже."""
    with app.state.production_uow_factory() as uow:
        uow.session.execute(update(ProductionTaskRow).where(ProductionTaskRow.id == UUID(task["id"])).values(
            project=project, created_at=created))
        uow.commit()


def test_word_search_by_task_number_keeps_list_and_card_in_step_with_archive_items(production_api):  # noqa: F811
    client, _ = production_api
    task, _passport, _pdf, _instrument = _measured(client)
    _as({"production": "view"})
    project = client.get("/api/production/registry").json()["groups"][0]["project"]
    good = _goods(project, "КБ1", accepted=8, packed=6, sent=6, name="Кабель архивный")
    _archive(project, "КБ1", good, 6, first=101)

    # Номер задания есть только у изделий задания: архивные изделия (без задания) — ни в списке, ни в карточке.
    listed = next(entry for entry in client.get("/api/production/registry", params={"q": task["number"]}).json()["groups"]
                  if entry["item"] == "КБ1")
    card = _card_rows(client, project, "КБ1", q=task["number"])
    assert listed["items"] == 3 and listed["archive"] == 0 and card["shown"] == 3
    assert {row["archive"] for row in card["rows"]} == {False}
    # Слово из наименования строки склада — и архивные изделия, в обоих местах одинаково.
    listed = next(entry for entry in client.get("/api/production/registry", params={"q": "архивный"}).json()["groups"]
                  if entry["item"] == "КБ1")
    card = _card_rows(client, project, "КБ1", q="архивный")
    assert listed["archive"] == 6 and listed["items"] == card["shown"] == 6


def test_archive_and_unnumbered_pieces_go_to_the_same_spelling_in_list_and_card(production_api):  # noqa: F811
    client, _ = production_api
    task, _passport, _pdf, _instrument = _measured(client)
    _as({"production": "edit", "quality": "edit"})
    launched = client.post("/api/production/tasks", headers={"Idempotency-Key": "registry-respelled"},
                           json={"techcard_id": task["techcard_id"], "quantity": 2})
    assert launched.status_code == 200, launched.text
    _respell(launched.json()["task"], "591К.3", datetime(2026, 10, 2, 9))   # кириллица; первое — «591K.3» латиницей
    _as({"production": "view"})
    good = _goods("591К.3", "КБ1", accepted=12, packed=10, sent=10, name="Кабель")
    _archive("591К.3", "КБ1", good, 4, first=101)

    # Без отбора архив и штуки без номеров — у первого написания («591K.3» латиницей), в списке и в карточке.
    body = client.get("/api/production/registry").json()
    latin = next(entry for entry in body["groups"] if entry["project"] == "591K.3")
    cyrillic = next(entry for entry in body["groups"] if entry["project"] == "591К.3")
    assert latin["archive"] == 4 and latin["unnumbered"] == 3 and cyrillic["archive"] == 0 and cyrillic["unnumbered"] == 0
    assert _card_rows(client, "591K.3", "КБ1")["shown"] == 3 + 4 and _card_rows(client, "591К.3", "КБ1")["shown"] == 2
    # Владелец от отбора не зависит: период, в который попали только изделия кириллического написания, оставляет
    # архив у латинского — оно видно группой одного архива (заданий нет, количество — заказ склада).
    found = client.get("/api/production/registry", params={"date_from": "2026-10-01"}).json()
    assert sorted((entry["project"], entry["archive"], entry["items"], entry["unnumbered"]) for entry in found["groups"]) == [
        ("591K.3", 4, 4, 3), ("591К.3", 0, 2, 0)]
    alone = next(entry for entry in found["groups"] if entry["project"] == "591K.3")
    assert alone["tasks"] == [] and alone["quantity"] == 5   # заказ строки склада
    card = _card_rows(client, "591K.3", "КБ1", date_from="2026-10-01")
    assert card["shown"] == 4 and [row["position"] for row in card["rows"]] == [101, 102, 103, 104]
    assert _card_rows(client, "591К.3", "КБ1", date_from="2026-10-01")["shown"] == 2
    # Точный архивный номер: в списке — только это изделие (архив у латинского), в карточке латинского — оно же, у
    # кириллического — нет.
    exact = client.get("/api/production/registry", params={"q": "FRX.591К.3.КБ1.102"}).json()
    assert {(entry["project"], entry["archive"], entry["items"]) for entry in exact["groups"]} == {("591K.3", 1, 1)}
    card = _card_rows(client, "591K.3", "КБ1", q="FRX.591К.3.КБ1.102")
    assert card["shown"] == 1 and [row["position"] for row in card["rows"]] == [102]
    assert _card_rows(client, "591К.3", "КБ1", q="FRX.591К.3.КБ1.102")["shown"] == 0


def test_a_first_spelling_without_items_does_not_own_the_archive(production_api):  # noqa: F811
    from sqlalchemy import text

    client, _ = production_api
    task, _passport, _pdf, _instrument = _measured(client)
    _as({"production": "edit", "quality": "edit"})
    launched = client.post("/api/production/tasks", headers={"Idempotency-Key": "registry-empty-spelling"},
                           json={"techcard_id": task["techcard_id"], "quantity": 1})
    assert launched.status_code == 200, launched.text
    empty = launched.json()["task"]
    with app.state.production_uow_factory() as uow:   # « КБ1» с пробелом — та же КБ, по порядку раньше «КБ1»; изделий нет
        uow.session.execute(text("DELETE FROM production_serials WHERE task_id = :id"), {"id": UUID(empty["id"]).hex})
        uow.session.execute(update(ProductionTaskRow).where(ProductionTaskRow.id == UUID(empty["id"])).values(item=" КБ1"))
        uow.commit()
    _as({"production": "view"})
    project = client.get("/api/production/registry").json()["groups"][0]["project"]
    good = _goods(project, "КБ1", accepted=5, packed=5, sent=5)
    _archive(project, "КБ1", good, 2, first=101)

    body = client.get("/api/production/registry").json()
    assert [(entry["item"], entry["archive"], entry["items"]) for entry in body["groups"]] == [("КБ1", 2, 5)]
    assert _card_rows(client, project, "КБ1")["shown"] == 5
    assert client.get("/api/production/registry/kb", params={"project": project, "item": " КБ1"}).status_code == 404


def test_a_period_that_matches_only_the_archive_shows_the_kb_like_an_archive_only_group(production_api):  # noqa: F811
    client, _ = production_api
    _measured(client)   # изделия задания — 22.09
    _as({"production": "view"})
    project = client.get("/api/production/registry").json()["groups"][0]["project"]
    good = _goods(project, "КБ1", ordered=10, accepted=10, packed=8, sent=8, moves=[
        ("accept", "production", "accepted", 10, "2026-10-02T09:00:00"), ("ship", "packed", "shipped", 8, "2026-10-09T08:00:00")])
    _archive(project, "КБ1", good, 4, first=101)   # 3 отгрузки — изделиям задания, 4 — архиву, 1 + 2 — без номеров

    body = client.get("/api/production/registry", params={"date_from": "2026-10-08"}).json()
    group = next(entry for entry in body["groups"] if entry["item"] == "КБ1")
    assert group["tasks"] == [] and group["quantity"] == 10 and group["archive"] == 4 and group["items"] == 4
    assert group["unnumbered"] == 3 and group["counts"]["Отгружено"] == 4 + 1 and group["counts"]["В работе"] == 0
    card = _card_rows(client, project, "КБ1", date_from="2026-10-08")
    assert card["shown"] == 4 and [row["position"] for row in card["rows"]] == [101, 102, 103, 104]


def test_search_by_part_of_a_factory_number(production_api):  # noqa: F811
    client, _ = production_api
    _task, passport, _pdf, _instrument = _measured(client)
    _as({"production": "view"})
    good = _goods("700К.1", "КБ7", ordered=12, accepted=12, packed=8, sent=8, name="Шлейф")
    _archive("700К.1", "КБ7", good, 12)

    for typed in ("КБ7.1", "кб7.1", "kb7.1"):   # регистр и латинские двойники — как набирают у станка
        found = client.get("/api/production/registry", params={"q": typed}).json()
        assert [(entry["item"], entry["archive"]) for entry in found["groups"]] == [("КБ7", 4)], typed   # 1, 10, 11, 12
        card = _card_rows(client, "700К.1", "КБ7", q=typed)
        assert card["shown"] == 4 and [row["position"] for row in card["rows"]] == [1, 10, 11, 12]
    assert _card_rows(client, "700К.1", "КБ7", q="КБ7.1", status="Сдано на ГП")["shown"] == 3   # 10–12 после 8 отгрузок
    number = passport["product"]["factory_number"]   # FRX.591К.3.КБ1.1
    tail = number.split(".", 3)[-1]   # «КБ1.1»
    serial = client.get("/api/production/registry", params={"q": tail.lower()}).json()
    assert [entry["item"] for entry in serial["groups"]] == ["КБ1"]
    card = _card_rows(client, serial["groups"][0]["project"], "КБ1", q=tail.lower())
    assert card["shown"] == serial["groups"][0]["items"] and number in [row["factory_number"] for row in card["rows"]]
    assert client.get("/api/production/registry", params={"q": "КБ9.9"}).json()["total"] == 0
