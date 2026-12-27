"""Доска набора после ревью 08.12.2026: «найдено» = то, что набор действительно возьмёт (резерв техкарты другой КБ не
свободен, не выдаваемые партии не считаются), скан требует ту же единицу, отмена скана — одной транзакцией и возвращает
взятое из «Со склада» и резерва техкарты туда же, скан с доски — по текущим версиям, «Набрать найденное» с line_ids
сверяет только их заявки, пакетный /found."""

from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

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
    _bump_reserve(factory, item.id, quantity)
    return cover.id


def _bump_reserve(factory, lot_id, quantity: str) -> None:
    with factory() as uow:
        stored = uow.warehouse.get(lot_id)
        uow.warehouse.add(replace(stored, reserved=stored.reserved + Decimal(quantity), version=stored.version + 1))
        uow.commit()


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
        "scan_id": scan["scan_id"], "versions": scan["versions"],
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
        "scan_id": scan["scan_id"], "versions": scan["versions"],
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
        "scan_id": scan["scan_id"], "versions": scan["versions"],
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
        "scan_id": scan["scan_id"], "versions": scan["versions"],
    })

    assert response.status_code == 422
    assert reserved_on(factory, item.id) == Decimal("10")


def test_undo_ignores_what_the_screen_says_was_taken(env):
    """The scan bound L2 from FREE stock; a forged undo claims L2 took the cover L1 consumed by hand. The server reads
    what was taken only from the scan's record: the cover stays consumed, the lot's РЕЗЕРВ loses exactly L2's part."""
    client, factory, sessions = env
    item = lot(factory, "FRX.26.0000525", "8")
    cover_id = _cover(sessions, factory, item, "5")
    request = kit(client, "КБ1", (ARTICLE, "Контакт", "5"), (ARTICLE, "Контакт", "3"))
    first = request["lines"][0]["id"]
    manual = client.post(f"/api/issues/{request['id']}/lines/{first}/bind", json={
        "version": request["version"], "lot_id": str(item.id),
    })
    assert manual.status_code == 200, manual.text
    scan = client.post(f"/api/issues/projects/{PROJECT}/scan-grn", json={"code": "FRX.26.0000525"}).json()
    assert scan["bindings"][0]["taken"] == []
    forged = [{**scan["bindings"][0], "taken": [{"source": "cover", "reserve_id": str(cover_id), "quantity": "3"}]}]

    response = client.post(f"/api/issues/projects/{PROJECT}/scan-grn/undo", json={
        "scan_id": scan["scan_id"], "versions": scan["versions"], "bindings": forged,
    })

    assert response.status_code == 200, response.text
    assert _cover_state(sessions, cover_id) == (Decimal("0"), Decimal("5"))  # not revived by the forged claim
    assert reserved_on(factory, item.id) == Decimal("5")  # L1 still holds its 5, L2's 3 is free again
    assert [line.reserved for line in lines_of(factory, request["id"])] == [Decimal("5"), Decimal("0")]


def test_undo_needs_the_servers_scan_record(env):
    client, factory, _sessions = env
    kit(client, "КБ1", (ARTICLE, "Контакт", "4"))
    item = lot(factory, "FRX.26.0000526", "10")
    scan = client.post(f"/api/issues/projects/{PROJECT}/scan-grn", json={"code": "FRX.26.0000526"}).json()

    without_id = client.post(f"/api/issues/projects/{PROJECT}/scan-grn/undo", json={
        "bindings": scan["bindings"], "versions": scan["versions"],
    })
    unknown = client.post(f"/api/issues/projects/{PROJECT}/scan-grn/undo", json={
        "scan_id": str(uuid4()), "versions": scan["versions"],
    })

    assert (without_id.status_code, unknown.status_code) == (422, 422)
    assert reserved_on(factory, item.id) == Decimal("4")


def test_second_undo_of_one_scan_is_409_even_with_fresh_versions(env):
    client, factory, sessions = env
    item = lot(factory, "FRX.26.0000527", "20")
    cover_id = _cover(sessions, factory, item, "5")
    request = kit(client, "КБ1", (ARTICLE, "Контакт", "8"))
    scan = client.post(f"/api/issues/projects/{PROJECT}/scan-grn", json={"code": "FRX.26.0000527"}).json()
    first = client.post(f"/api/issues/projects/{PROJECT}/scan-grn/undo", json={
        "scan_id": scan["scan_id"], "versions": scan["versions"],
    })
    assert first.status_code == 200, first.text
    # The line is bound again by hand; the same scan's undo must not take that binding off.
    fresh = first.json()["requests"][0]
    again_bound = client.post(f"/api/issues/{request['id']}/lines/{fresh['lines'][0]['id']}/bind", json={
        "version": fresh["version"], "lot_id": str(item.id),
    })
    assert again_bound.status_code == 200, again_bound.text
    held = reserved_on(factory, item.id)

    second = client.post(f"/api/issues/projects/{PROJECT}/scan-grn/undo", json={
        "scan_id": scan["scan_id"], "versions": {request["id"]: again_bound.json()["request"]["version"]},
    })

    assert second.status_code == 409
    assert second.json()["detail"] == "Скан уже отменён — обновите экран"
    assert reserved_on(factory, item.id) == held


def test_undo_frees_the_cover_part_of_a_procurement_line_cancelled_after_the_scan(env):
    from app.modules.procurement.application import (
        OfflineAction, ProcurementOfflineCommand, set_procurement_offline_status,
    )

    client, factory, sessions = env
    item = lot(factory, "FRX.26.0000528", "20")
    source = _request("Контакт", "10", article=ARTICLE, project=PROJECT)
    line = replace(_line(source, "10", ProcurementStatus.IN_WORK), stock_covered=Decimal("5"), buyer=None)
    cover = StockCover(
        id=uuid4(), line_id=line.id, legacy_id=line.legacy_id, project_reference=PROJECT, lot_id=item.id,
        warehouse=item.warehouse, grn=item.grn, package=item.package, storage_location=item.storage_location,
        unit=item.unit, quantity=Decimal("5"), created_at=NOW, created_by="Закупщик",
    )
    with SqlAlchemyProcurementUnitOfWork(sessions) as uow:
        uow.procurement.add(line)
        uow.stock_covers.add(cover)
        uow.commit()
    _bump_reserve(factory, item.id, "5")
    kit(client, "КБ1", (ARTICLE, "Контакт", "5"))
    scan = client.post(f"/api/issues/projects/{PROJECT}/scan-grn", json={"code": "FRX.26.0000528"}).json()
    assert scan["bindings"][0]["taken"] == [{"source": "cover", "reserve_id": str(cover.id), "quantity": "5"}]
    with SqlAlchemyProcurementUnitOfWork(sessions) as uow:
        current = uow.procurement.get(line.id)
    set_procurement_offline_status(ProcurementOfflineCommand(
        line_id=line.id, expected_version=current.version, action=OfflineAction.CANCEL, actor=KEEPER, now=NOW,
    ), SqlAlchemyProcurementUnitOfWork(sessions))

    response = client.post(f"/api/issues/projects/{PROJECT}/scan-grn/undo", json={
        "scan_id": scan["scan_id"], "versions": scan["versions"],
    })

    assert response.status_code == 200, response.text
    assert _cover_state(sessions, cover.id) == (Decimal("0"), Decimal("5"))  # the cancelled line holds nothing
    assert reserved_on(factory, item.id) == Decimal("0")  # the part went to free stock


class _Techcards:
    def __init__(self, kitset):
        self.kitsets = type("Kitsets", (), {"get": staticmethod(lambda project: kitset)})()

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def _spec(item, *, picked: bool):
    from app.modules.techcards.kitsets import KitAssembly, KitComponent, KitLot, Kitset

    chosen = KitLot(lot_id=item.id, warehouse=item.warehouse, grn=item.grn) if picked else None
    return Kitset(
        project=PROJECT, customer="АО «Заказчик»", calc_source="calc:1",
        assemblies=(KitAssembly("КБ1", "Жгут", Decimal("1"), (
            KitComponent(ARTICLE, "Контакт", per_unit=Decimal("4"), lot=chosen),
        )),),
        updated_at=NOW, updated_by="Технолог", created_at=NOW,
    )


@pytest.mark.parametrize("picked", [True, False])
def test_undo_gives_the_techcard_reserve_back_only_while_the_spec_row_asks_for_the_lot(env, monkeypatch, picked):
    from app.main import app

    client, factory, _sessions = env
    item = lot(factory, "FRX.26.0000529", "10")
    _hold(factory, item.id, "КБ1", "4")
    kit(client, "КБ1", (ARTICLE, "Контакт", "4"))
    scan = client.post(f"/api/issues/projects/{PROJECT}/scan-grn", json={"code": "FRX.26.0000529"}).json()
    assert _kit_reserves(factory)["КБ1"].quantity == 0
    # After the scan the technologist cleared the row's ГРН (picked=False) — or left it (picked=True).
    monkeypatch.setattr(app.state, "techcards_uow_factory", lambda: _Techcards(_spec(item, picked=picked)), raising=False)

    response = client.post(f"/api/issues/projects/{PROJECT}/scan-grn/undo", json={
        "scan_id": scan["scan_id"], "versions": scan["versions"],
    })

    assert response.status_code == 200, response.text
    reserve = _kit_reserves(factory)["КБ1"]
    if picked:
        assert (reserve.quantity, reserve.consumed) == (Decimal("4"), Decimal("0"))
        assert reserved_on(factory, item.id) == Decimal("4")  # the techcard holds it again
    else:
        assert (reserve.quantity, reserve.consumed) == (Decimal("0"), Decimal("4"))  # not revived
        assert reserved_on(factory, item.id) == Decimal("0")


def test_undo_frees_a_techcard_reserve_released_after_the_scan(env):
    client, factory, _sessions = env
    item = lot(factory, "FRX.26.0000530", "10")
    _hold(factory, item.id, "КБ1", "6")
    kit(client, "КБ1", (ARTICLE, "Контакт", "4"))
    scan = client.post(f"/api/issues/projects/{PROJECT}/scan-grn", json={"code": "FRX.26.0000530"}).json()
    _hold(factory, None, "КБ1", "0")  # the row's ГРН cleared: its active reserve (2 left) is released
    assert _kit_reserves(factory)["КБ1"].released_at is not None

    response = client.post(f"/api/issues/projects/{PROJECT}/scan-grn/undo", json={
        "scan_id": scan["scan_id"], "versions": scan["versions"],
    })

    assert response.status_code == 200, response.text
    assert _kit_reserves(factory)["КБ1"].quantity == 0
    assert reserved_on(factory, item.id) == Decimal("0")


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


def test_board_scan_refuses_a_lot_held_whole_by_another_kb_of_the_waiting_project(env):
    client, factory, _sessions = env
    item = lot(factory, "FRX.26.0000911", "10")
    _hold(factory, item.id, "КБ2", "10")  # КБ2's techcard holds the whole lot; ДОСТУПНО 0
    ours = kit(client, "КБ1", (ARTICLE, "Контакт", "4"))
    other = kit(client, "КБ1", (ARTICLE, "Контакт", "4"), project="900К.1")

    board = client.post("/api/issues/scan-grn", json={"code": "FRX.26.0000911"})
    window = client.post(f"/api/issues/projects/{PROJECT}/scan-grn", json={"code": "FRX.26.0000911"})

    detail = f"FRX.26.0000911 ({ARTICLE}): партию держит резерв КБ2 проекта {PROJECT} — подберите вручную"
    assert (board.status_code, board.json()["detail"]) == (422, detail)
    assert (window.status_code, window.json()["detail"]) == (422, detail)
    assert lines_of(factory, ours["id"])[0].reserved == lines_of(factory, other["id"])[0].reserved == 0
    assert _kit_reserves(factory)["КБ2"].quantity == Decimal("10")


def test_another_kbs_reserve_does_not_make_the_project_hold_the_lot(env):
    client, factory, sessions = env
    item = lot(factory, "FRX.26.0000912", "10")
    _hold(factory, item.id, "КБ2", "6")  # КБ2 of 728К.2 holds part; its КБ1 waits but holds nothing
    kit(client, "КБ1", (ARTICLE, "Контакт", "4"))
    early = kit(client, "КБ1", (ARTICLE, "Контакт", "4"), project="900К.1")
    anna = _user(sessions, "Анна Монтажник")
    _launch(sessions, "КБ1", datetime(2026, 12, 14, 8), anna)
    _launch(sessions, "КБ1", datetime(2026, 12, 9, 8), anna, project="900К.1")

    response = client.post("/api/issues/scan-grn", json={"code": "FRX.26.0000912"})

    assert response.status_code == 200, response.text
    assert (response.json()["project"], response.json()["bindings"][0]["request_id"]) == ("900К.1", early["id"])
    assert _kit_reserves(factory)["КБ2"].quantity == Decimal("6")


# ── 10. Пакетный «найдено» ────


def test_batched_found_reads_many_projects_like_the_window(env):
    client, factory, _sessions = env
    ours = kit(client, "КБ1", (ARTICLE, "Контакт", "5"), ("NONE-1", "Нечто", "1"))
    theirs = kit(client, "КБ1", (ARTICLE, "Контакт", "5"), project="900К.1")
    lot(factory, "FRX.26.0000551", "6")

    response = client.get("/api/issues/found", params=[
        ("project", PROJECT), ("project", "900К.1"), ("project", "111К.1"), ("project", "12К,1"),
    ])

    assert response.status_code == 200, response.text
    projects = response.json()["projects"]
    # Each project is counted on its own, as its window would show it.
    assert projects[PROJECT]["counts"] == found(client)["counts"] == {
        "found": 1, "similar": 0, "absent": 1, "picked": 0, "total": 2,
    }
    assert projects[PROJECT]["found"] == [{"line_id": ours["lines"][0]["id"], "request_id": ours["id"]}]
    assert projects["900К.1"]["found"] == [{"line_id": theirs["lines"][0]["id"], "request_id": theirs["id"]}]
    assert projects["111К.1"] == {"counts": {"found": 0, "similar": 0, "absent": 0, "picked": 0, "total": 0}, "found": []}
    assert projects["12К,1"]["found"] == []  # a comma in the name is just a character
