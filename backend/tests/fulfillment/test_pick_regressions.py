"""Доска набора после ревью 08.12.2026: «найдено» = то, что набор действительно возьмёт (резерв техкарты другой КБ не
свободен, не выдаваемые партии не считаются), скан требует ту же единицу, отмена скана — одной транзакцией и возвращает
взятое из «Со склада» и резерва техкарты туда же, скан с доски — по текущим версиям, «Набрать найденное» с line_ids
сверяет только их заявки, пакетный /found."""

from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from app.modules.fulfillment.application import HoldKitReserveCommand, hold_kit_reserve
from app.modules.procurement.domain import ProcurementStatus, StockCover
from app.modules.procurement.infrastructure import SqlAlchemyProcurementUnitOfWork
from app.modules.warehouse.domain import StockLot
from tests.fulfillment.test_pick_api import (  # noqa: F401 — `env` is the fixture
    ARTICLE, KEEPER, NOW, PROJECT, _launch, _user, env, found, kit, lines_of, lot, reserved_on,
)
from tests.workflows.test_project_supply import _line, _request


def _hold(factory, lot_id, kb: str, quantity: str, *, project: str = PROJECT) -> None:
    with factory() as uow:
        hold_kit_reserve(HoldKitReserveCommand(
            project=project, item_index=kb, article=ARTICLE, lot_id=lot_id, quantity=Decimal(quantity), unit="шт",
            actor=KEEPER, now=NOW,
        ), uow)
        uow.commit()


def _kit_reserves(factory, project: str = PROJECT):
    with factory() as uow:
        return {reserve.item_index: reserve for reserve in uow.kit_reserves.for_project(project)}


def _cover(sessions, factory, item: StockLot, quantity: str, *, project: str = PROJECT) -> UUID:
    """«Со склада» закупки проекта на партии: строка закупки и резерв в РЕЗЕРВ партии."""
    source = _request("Контакт", quantity, article=ARTICLE, project=project)
    line = replace(_line(source, quantity, ProcurementStatus.DONE), stock_covered=Decimal(quantity))
    cover = StockCover(
        id=uuid4(), line_id=line.id, legacy_id=line.legacy_id, project_reference=project, lot_id=item.id,
        warehouse=item.warehouse, grn=item.grn, package=item.package, storage_location=item.storage_location,
        unit=item.unit, quantity=Decimal(quantity), created_at=NOW, created_by="Закупщик",
    )
    with SqlAlchemyProcurementUnitOfWork(sessions) as uow:
        uow.procurement.add(line)
        uow.stock_covers.add(cover)
        uow.commit()
    with factory() as uow:
        stored = uow.warehouse.get(item.id)
        uow.warehouse.add(replace(stored, reserved=stored.reserved + Decimal(quantity), version=stored.version + 1))
        uow.commit()
    return cover.id


def _cover_state(sessions, cover_id):
    with SqlAlchemyProcurementUnitOfWork(sessions) as uow:
        cover = uow.stock_covers.get(cover_id)
        return cover.quantity, cover.consumed


def _held_lot(factory, grn: str, quantity: str) -> StockLot:
    """Новый приход в карантине (QTN): не выдаётся."""
    item = replace(StockLot.create(
        warehouse="ЦАР", grn=grn, package="", name="Контакт", item_type="Комплектующие", purpose="Склад",
        unit="шт", quantity=Decimal(quantity), storage_location="1A1", source_receiving_ids=(f"r-{grn}",),
        article=ARTICLE,
    ), grn_contract_version=1, grn_id=uuid4(), grn_category="PPM", grn_context={}, quality_state="QTN",
        quality_version=1, expiry_required=False)
    with factory() as uow:
        uow.warehouse.add(item)
        uow.commit()
    return item


def _versions(*requests) -> dict:
    return {request["id"]: request["version"] for request in requests}


# ── 1. «Найдено» = что набор возьмёт ────


def test_other_kb_techcard_reserve_is_not_free_for_this_kb(env):
    client, factory, _sessions = env
    item = lot(factory, "FRX.26.0000501", "10")
    _hold(factory, item.id, "КБ2", "10")
    first, second = kit(client, "КБ1", (ARTICLE, "Контакт", "10")), kit(client, "КБ2", (ARTICLE, "Контакт", "10"))

    # The lot is all КБ2's: КБ1 can take nothing from it — not «найдено» (bind would give it nothing), not offered.
    groups = {position["kb"]: position["group"] for position in found(client)["positions"]}
    assert groups == {"КБ1": "absent", "КБ2": "found"}

    response = client.post(f"/api/issues/projects/{PROJECT}/bind-found", json={"versions": _versions(first, second)})

    assert response.status_code == 200, response.text
    assert (response.json()["reserved_positions"], response.json()["partial_positions"]) == (1, 0)
    assert lines_of(factory, first["id"])[0].reserved == 0
    assert lines_of(factory, second["id"])[0].reserved == Decimal("10")
    assert reserved_on(factory, item.id) == Decimal("10")  # the reserve changed holder, nothing doubled
    assert _kit_reserves(factory)["КБ2"].quantity == 0


def test_own_kb_techcard_reserve_and_free_stock_together_make_found(env):
    client, factory, _sessions = env
    item = lot(factory, "FRX.26.0000502", "10")
    _hold(factory, item.id, "КБ1", "6")
    request = kit(client, "КБ1", (ARTICLE, "Контакт", "10"))

    assert [position["group"] for position in found(client)["positions"]] == ["found"]
    response = client.post(f"/api/issues/projects/{PROJECT}/bind-found", json={"versions": _versions(request)})

    assert response.status_code == 200, response.text
    assert lines_of(factory, request["id"])[0].reserved == Decimal("10")
    assert reserved_on(factory, item.id) == Decimal("10")


def test_quarantined_lot_is_not_found_and_bind_found_takes_the_next_exact_lot(env):
    client, factory, _sessions = env
    held = _held_lot(factory, "FRX.26.0000503", "10")  # earlier ГРН: FIFO would take it first
    good = lot(factory, "FRX.26.0000504", "10")
    request = kit(client, "КБ1", (ARTICLE, "Контакт", "10"))

    position = found(client)["positions"][0]
    assert position["group"] == "found"
    assert [item["lot_id"] for item in position["lots"]] == [str(good.id)]

    response = client.post(f"/api/issues/projects/{PROJECT}/bind-found", json={"versions": _versions(request)})

    assert response.status_code == 200, response.text
    assert (reserved_on(factory, held.id), reserved_on(factory, good.id)) == (Decimal("0"), Decimal("10"))


def test_only_a_quarantined_lot_is_not_found(env):
    client, factory, _sessions = env
    _held_lot(factory, "FRX.26.0000505", "10")
    kit(client, "КБ1", (ARTICLE, "Контакт", "10"))

    assert [position["group"] for position in found(client)["positions"]] == ["absent"]


def test_scan_of_a_quarantined_lot_is_422_and_reserves_nothing(env):
    client, factory, _sessions = env
    held = _held_lot(factory, "FRX.26.0000506", "10")
    kit(client, "КБ1", (ARTICLE, "Контакт", "10"))

    for url in (f"/api/issues/projects/{PROJECT}/scan-grn", "/api/issues/scan-grn"):
        response = client.post(url, json={"code": "FRX.26.0000506"})
        assert response.status_code == 422, response.text
        assert "подберите вручную" in response.json()["detail"]
    assert reserved_on(factory, held.id) == 0


# ── 2. Скан — та же единица ────


def test_scan_in_another_unit_is_refused(env):
    client, factory, _sessions = env
    item = lot(factory, "FRX.26.0000511", "100", unit="м")
    request = kit(client, "КБ1", (ARTICLE, "Контакт", "10"))

    for url in (f"/api/issues/projects/{PROJECT}/scan-grn", "/api/issues/scan-grn"):
        response = client.post(url, json={"code": "FRX.26.0000511"})
        assert response.status_code == 422, response.text
        assert response.json()["detail"] == "Единица партии (м) не совпадает с позицией (шт) — подберите вручную"
    assert reserved_on(factory, item.id) == 0
    assert lines_of(factory, request["id"])[0].reserved == 0


def test_scan_folds_unit_spellings(env):
    client, factory, _sessions = env
    lot(factory, "FRX.26.0000512", "10", unit="Шт.")
    kit(client, "КБ1", (ARTICLE, "Контакт", "10"))

    response = client.post(f"/api/issues/projects/{PROJECT}/scan-grn", json={"code": "FRX.26.0000512"})

    assert response.status_code == 200, response.text


# ── 3. Отмена скана ────


def test_undo_gives_the_techcard_reserve_back(env):
    client, factory, _sessions = env
    item = lot(factory, "FRX.26.0000521", "10")
    _hold(factory, item.id, "КБ1", "10")
    request = kit(client, "КБ1", (ARTICLE, "Контакт", "4"))
    scan = client.post(f"/api/issues/projects/{PROJECT}/scan-grn", json={"code": "FRX.26.0000521"}).json()
    assert scan["bindings"][0]["taken"] == [
        {"source": "kit_reserve", "reserve_id": str(_kit_reserves(factory)["КБ1"].id), "quantity": "4"},
    ]
    assert (reserved_on(factory, item.id), _kit_reserves(factory)["КБ1"].quantity) == (Decimal("10"), Decimal("6"))

    response = client.post(f"/api/issues/projects/{PROJECT}/scan-grn/undo", json={
        "bindings": scan["bindings"], "versions": scan["versions"],
    })

    assert response.status_code == 200, response.text
    reserve = _kit_reserves(factory)["КБ1"]
    assert (reserve.quantity, reserve.consumed, reserve.active) == (Decimal("10"), Decimal("0"), True)
    assert reserved_on(factory, item.id) == Decimal("10")  # the techcard holds it again, not free stock
    assert lines_of(factory, request["id"])[0].reserved == 0


def test_undo_gives_the_procurement_cover_back_and_frees_only_the_rest(env):
    client, factory, sessions = env
    item = lot(factory, "FRX.26.0000522", "20")
    cover_id = _cover(sessions, factory, item, "5")
    request = kit(client, "КБ1", (ARTICLE, "Контакт", "8"))
    scan = client.post(f"/api/issues/projects/{PROJECT}/scan-grn", json={"code": "FRX.26.0000522"}).json()
    assert scan["bindings"][0]["taken"] == [{"source": "cover", "reserve_id": str(cover_id), "quantity": "5"}]
    assert (reserved_on(factory, item.id), _cover_state(sessions, cover_id)) == (Decimal("8"), (Decimal("0"), Decimal("5")))

    response = client.post(f"/api/issues/projects/{PROJECT}/scan-grn/undo", json={
        "bindings": scan["bindings"], "versions": scan["versions"],
    })

    assert response.status_code == 200, response.text
    assert _cover_state(sessions, cover_id) == (Decimal("5"), Decimal("0"))
    assert reserved_on(factory, item.id) == Decimal("5")
    assert lines_of(factory, request["id"])[0].reserved == 0


def test_undo_is_all_or_nothing(env):
    client, factory, _sessions = env
    first, second = kit(client, "КБ1", (ARTICLE, "Контакт", "6")), kit(client, "КБ2", (ARTICLE, "Контакт", "4"))
    item = lot(factory, "FRX.26.0000523", "10")
    scan = client.post(f"/api/issues/projects/{PROJECT}/scan-grn", json={"code": "FRX.26.0000523"}).json()
    # КБ2's reserve is taken off by hand after the scan: its request moves on.
    line = lines_of(factory, second["id"])[0]
    manual = client.request("DELETE", f"/api/issues/{second['id']}/lines/{line.id}/bind", json={
        "version": scan["versions"][second["id"]],
    })
    assert manual.status_code == 200, manual.text

    response = client.post(f"/api/issues/projects/{PROJECT}/scan-grn/undo", json={
        "bindings": scan["bindings"], "versions": scan["versions"],
    })

    assert response.status_code == 409
    assert lines_of(factory, first["id"])[0].reserved == Decimal("6")  # КБ1 was not undone alone
    assert reserved_on(factory, item.id) == Decimal("6")


def test_undo_refuses_bindings_of_another_project(env):
    client, factory, _sessions = env
    kit(client, "КБ1", (ARTICLE, "Контакт", "10"))
    item = lot(factory, "FRX.26.0000524", "10")
    scan = client.post(f"/api/issues/projects/{PROJECT}/scan-grn", json={"code": "FRX.26.0000524"}).json()

    response = client.post("/api/issues/projects/999К.1/scan-grn/undo", json={
        "bindings": scan["bindings"], "versions": scan["versions"],
    })

    assert response.status_code == 422
    assert reserved_on(factory, item.id) == Decimal("10")


def test_undo_refuses_a_takeover_the_request_never_made(env):
    client, factory, _sessions = env
    item = lot(factory, "FRX.26.0000525", "10")
    _hold(factory, item.id, "КБ1", "3")
    kit(client, "КБ1", (ARTICLE, "Контакт", "4"))
    scan = client.post(f"/api/issues/projects/{PROJECT}/scan-grn", json={"code": "FRX.26.0000525"}).json()
    forged = [{**scan["bindings"][0], "taken": [{**scan["bindings"][0]["taken"][0], "quantity": "4"}]}]

    response = client.post(f"/api/issues/projects/{PROJECT}/scan-grn/undo", json={
        "bindings": forged, "versions": scan["versions"],
    })

    assert response.status_code == 409
    assert _kit_reserves(factory)["КБ1"].quantity == 0  # nothing written


# ── 4. Скан с доски — текущие версии ────


def test_board_scan_ignores_versions_it_is_sent(env):
    client, factory, _sessions = env
    item = lot(factory, "FRX.26.0000531", "10")
    request = kit(client, "КБ1", (ARTICLE, "Контакт", "4"))
    stale = {str(uuid4()): 1 for _ in range(501)} | {request["id"]: request["version"] + 7}

    response = client.post("/api/issues/scan-grn", json={"code": "FRX.26.0000531", "versions": stale})

    assert response.status_code == 200, response.text
    assert reserved_on(factory, item.id) == Decimal("4")


def test_window_scan_checks_only_its_project_versions(env):
    client, factory, _sessions = env
    item = lot(factory, "FRX.26.0000532", "10")
    request = kit(client, "КБ1", (ARTICLE, "Контакт", "4"))
    other = kit(client, "КБ1", (ARTICLE, "Контакт", "4"), project="900К.1")
    versions = {request["id"]: request["version"], other["id"]: other["version"] + 3}

    response = client.post(f"/api/issues/projects/{PROJECT}/scan-grn", json={"code": "FRX.26.0000532", "versions": versions})

    assert response.status_code == 200, response.text
    assert reserved_on(factory, item.id) == Decimal("4")


# ── 5. «Набрать найденное»: line_ids и версии ────


def test_bind_found_with_line_ids_checks_only_their_requests(env):
    client, factory, _sessions = env
    first, second = kit(client, "КБ1", (ARTICLE, "Контакт", "5")), kit(client, "КБ2", (ARTICLE, "Контакт", "5"))
    lot(factory, "FRX.26.0000541", "20")
    chosen = [second["lines"][0]["id"]]

    stale_other = {first["id"]: first["version"] + 4, second["id"]: second["version"]}
    response = client.post(f"/api/issues/projects/{PROJECT}/bind-found", json={"line_ids": chosen, "versions": stale_other})
    assert response.status_code == 200, response.text
    assert [request["id"] for request in response.json()["requests"]] == [second["id"]]

    third = kit(client, "КБ3", (ARTICLE, "Контакт", "5"))
    missing = client.post(f"/api/issues/projects/{PROJECT}/bind-found", json={
        "line_ids": [third["lines"][0]["id"]], "versions": {first["id"]: first["version"]},
    })
    assert missing.status_code == 409
    assert lines_of(factory, third["id"])[0].reserved == 0


def test_bind_found_without_line_ids_needs_versions_of_every_touched_request(env):
    client, factory, _sessions = env
    first, second = kit(client, "КБ1", (ARTICLE, "Контакт", "5")), kit(client, "КБ2", (ARTICLE, "Контакт", "5"))
    item = lot(factory, "FRX.26.0000542", "20")

    no_versions = client.post(f"/api/issues/projects/{PROJECT}/bind-found", json={})
    assert no_versions.status_code == 422
    partial = client.post(f"/api/issues/projects/{PROJECT}/bind-found", json={"versions": _versions(first)})
    assert partial.status_code == 409
    assert reserved_on(factory, item.id) == 0

    response = client.post(f"/api/issues/projects/{PROJECT}/bind-found", json={"versions": _versions(first, second)})
    assert response.status_code == 200, response.text
    assert reserved_on(factory, item.id) == Decimal("10")


# ── 8. Скан без проекта: проект и КБ в тексте, кто держит партию — первым ────


def test_board_scan_prefers_the_project_holding_the_lot_and_names_it(env):
    client, factory, sessions = env
    kit(client, "КБ1", (ARTICLE, "Контакт", "4"), project="900К.1")
    holder = kit(client, "КБ5", (ARTICLE, "Контакт", "52"))
    anna = _user(sessions, "Анна Монтажник")
    _launch(sessions, "КБ1", datetime(2026, 12, 9, 8), anna, project="900К.1")  # starts earlier, holds nothing
    item = lot(factory, "FRX.26.0000002", "60")
    _cover(sessions, factory, item, "40")

    response = client.post("/api/issues/scan-grn", json={"code": "FRX.26.0000002"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["project"] == PROJECT and body["bindings"][0]["request_id"] == holder["id"]
    assert body["message"] == "FRX.26.0000002 → 728К.2 КБ5: 52 шт"


# ── 10. Пакетный «найдено» ────


def test_batched_found_reads_many_projects_like_the_window(env):
    client, factory, _sessions = env
    ours = kit(client, "КБ1", (ARTICLE, "Контакт", "5"), ("NONE-1", "Нечто", "1"))
    theirs = kit(client, "КБ1", (ARTICLE, "Контакт", "5"), project="900К.1")
    lot(factory, "FRX.26.0000551", "6")

    response = client.get("/api/issues/found", params={"projects": f"{PROJECT},900К.1,111К.1"})

    assert response.status_code == 200, response.text
    projects = response.json()["projects"]
    # Each project is counted on its own, as its window would show it.
    assert projects[PROJECT]["counts"] == found(client)["counts"] == {
        "found": 1, "similar": 0, "absent": 1, "picked": 0, "total": 2,
    }
    assert projects[PROJECT]["found"] == [{"line_id": ours["lines"][0]["id"], "request_id": ours["id"]}]
    assert projects["900К.1"]["found"] == [{"line_id": theirs["lines"][0]["id"], "request_id": theirs["id"]}]
    assert projects["111К.1"] == {"counts": {"found": 0, "similar": 0, "absent": 0, "picked": 0, "total": 0}, "found": []}
