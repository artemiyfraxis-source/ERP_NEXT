"""«Снять с заказа» / «Вернуть в заказ» для одной КБ (владелец 10.12.2026, 663К.3 КБ4): отказы по-русски, ГП, журнал,
резервы, версия карточки, права."""

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, update
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.fulfillment.application import VersionedFulfillmentCommand, cancel_fulfillment
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
from app.modules.production.domain import FinishBasis, ProductionOperation, ProductionStatus, ProductionTask
from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
from app.modules.shipping.application import DropKbCommand, drop_kb
from app.modules.shipping.infrastructure import FinishedGoodRow, SqlAlchemyShippingUnitOfWork
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.kitset_infrastructure import KitExclusionRow
from app.modules.techcards.kitsets import KitAssembly, KitComponent, Kitset
from app.modules.warehouse.domain import StockLot
from app.shared.clock import SHOP_TZ, shop_now
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import create_schema
from app.workflows import kitset_reserve as reserve_flow
from app.modules.production.infrastructure import ProductionArchiveItemRow
from app.workflows.project_kitset import KbExcludedMeanwhile, issue_from_kitset, queue_kitset_shipping
from tests.factories import Actor

PROJECT = "663К.3"
NOW = datetime(2026, 12, 10, 10, 0)
ACTOR = Actor(id=UUID("40000000-0000-0000-0000-000000000001"), name="Технолог", department="Производство")
STATE = ("production_uow_factory", "techcards_uow_factory", "fulfillment_uow_factory", "shipping_uow_factory")
URL = f"/api/techcards/kitsets/{PROJECT}/kb"


def _principal(permissions):
    return lambda: Principal(
        actor=ACTOR, email="engineer@example.test", roles=frozenset({"engineer"}), permissions=permissions,
    )


def _card(count: int = 3) -> Kitset:
    return Kitset(
        project=PROJECT, customer="ООО Заказчик", calc_source="", updated_at=NOW, updated_by=ACTOR.name, created_at=NOW,
        assemblies=tuple(
            KitAssembly(index=f"КБ{index}", name=f"Жгут {index}", run=Decimal("4"), components=(
                KitComponent(article="43025-0400", type="Разъём", name="Корпус Molex", per_unit=Decimal("2")),
            ))
            for index in range(1, count + 1)
        ),
    )


@pytest.fixture()
def stand():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    app.state.production_uow_factory = lambda: SqlAlchemyProductionUnitOfWork(sessions)
    app.state.techcards_uow_factory = lambda: SqlAlchemyTechcardsUnitOfWork(sessions)
    app.state.fulfillment_uow_factory = lambda: SqlAlchemyFulfillmentUnitOfWork(sessions)
    app.state.shipping_uow_factory = lambda: SqlAlchemyShippingUnitOfWork(sessions)
    app.dependency_overrides[authenticated_principal] = _principal({"projects": "edit"})
    app.dependency_overrides[shop_now] = lambda: NOW
    card = _card()
    with app.state.techcards_uow_factory() as uow:
        uow.kitsets.save(card)
        uow.commit()
    queue_kitset_shipping(card, ACTOR, NOW, app.state.shipping_uow_factory)
    yield TestClient(app), sessions
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(shop_now, None)
    for name in STATE:
        delattr(app.state, name)
    engine.dispose()


def _stored() -> Kitset:
    with app.state.techcards_uow_factory() as uow:
        return uow.kitsets.get(PROJECT)


def _goods() -> dict[str, FinishedGoodRow]:
    with app.state.shipping_uow_factory() as uow:
        return {good.item_index: good for good in uow.goods.for_project(PROJECT)}


def _journal() -> list:
    with app.state.production_uow_factory() as uow:
        return list(uow.plan_events.list(project=PROJECT))


def _exclusions(sessions) -> list[KitExclusionRow]:
    with sessions() as session:
        return list(session.scalars(select(KitExclusionRow).order_by(KitExclusionRow.excluded_at)))


def _exclude(client, index="КБ2", reason="заказчик отказался", version=None):
    version = _stored().version if version is None else version
    return client.post(f"{URL}/{index}/exclude", json={"reason": reason, "version": version})


def _restore(client, index="КБ2", version=None):
    version = _stored().version if version is None else version
    return client.post(f"{URL}/{index}/restore", json={"version": version})


def _task(number: str, kb: str, status: ProductionStatus = ProductionStatus.RUNNING) -> ProductionTask:
    task = ProductionTask.create(
        number=number, source_idempotency_key=f"task-{number}", source_fingerprint="fp", project=PROJECT, item=kb,
        name="Жгут", quantity=4, fulfillment_request_id=None, deadline=None, launched_by="Мастер",
        created_at=NOW, operations=(ProductionOperation.create(
            position=1, code="OP-01", stage="Разделка", description="Кабель", seconds_per_unit=Decimal("60"),
            setup_seconds=Decimal("0"), quantity=4,
        ),),
    )
    if status is ProductionStatus.DONE:
        task = replace(task, status=status, finished_at=NOW, finished_by="Мастер", finish_basis=FinishBasis.STAGES)
    else:
        task = replace(task, status=status)
    with app.state.production_uow_factory() as uow:
        uow.production.add(task)
        uow.commit()
    return task


def test_exclusion_drops_the_goods_row_writes_the_journal_and_keeps_who_when_why(stand):
    client, sessions = stand
    before = _stored().version

    answer = _exclude(client, reason="  заказчик   отказался  ")

    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["version"] == before + 1 and body["index"] == "КБ2" and body["goods"] is True
    assert body["excluded"] == {"who": "Технолог", "at": NOW.replace(tzinfo=SHOP_TZ).isoformat(), "reason": "заказчик отказался"}
    assert body["journal"] == "КБ2 снята с заказа: заказчик отказался" and body["reserve_error"] == ""
    assert sorted(_goods()) == ["КБ1", "КБ3"]  # «Заказано» КБ2 ушло из готовой продукции
    [row] = _exclusions(sessions)
    assert (row.item_index, row.reason, row.excluded_by, row.restored_at) == ("КБ2", "заказчик отказался", "Технолог", None)
    [event] = _journal()
    assert (event.kind, event.item_index, event.text, event.field) == (
        "Комментарий", "КБ2", "КБ2 снята с заказа: заказчик отказался", "kb_excluded")
    assert [item.index for item in _stored().live_assemblies] == ["КБ1", "КБ3"]


def test_restore_requeues_the_goods_row_and_a_second_exclusion_keeps_the_history(stand):
    client, sessions = stand
    assert _exclude(client).status_code == 200

    restored = _restore(client)

    assert restored.status_code == 200, restored.text
    assert restored.json()["excluded"] is None and restored.json()["goods"] is True
    assert restored.json()["journal"] == "КБ2 возвращена в заказ"
    good = _goods()["КБ2"]
    assert (good.ordered, good.article, good.customer) == (Decimal("4"), "663К.3КБ2", "ООО Заказчик")
    assert [event.text for event in _journal()] == ["КБ2 снята с заказа: заказчик отказался", "КБ2 возвращена в заказ"]
    assert [item.index for item in _stored().live_assemblies] == ["КБ1", "КБ2", "КБ3"]

    again = _exclude(client, reason="снова отказ")
    assert again.status_code == 200, again.text
    rows = _exclusions(sessions)
    assert [(row.reason, row.restored_by is not None) for row in rows] == [
        ("заказчик отказался", True), ("снова отказ", False)]
    assert _restore(client, index="КБ1").status_code == 422  # not excluded


def test_a_reserve_held_for_the_excluded_kb_goes_back_to_the_lot_and_returns_with_the_kb(stand):
    client, _sessions = stand
    lot = StockLot.create(
        warehouse="ЦАР", grn="FRX.26.0000001", package="", name="Корпус Molex 43025-0400",
        item_type="Комплектующие", purpose="Склад", unit="шт", quantity=Decimal("20"),
        storage_location="1F4", source_receiving_ids=("receiving-one",), article="43025-0400",
    )
    with app.state.fulfillment_uow_factory() as uow:
        uow.warehouse.add(lot)
        uow.commit()
    reserve_flow.save_rows(PROJECT, [{
        "index": "КБ2", "art": "43025-0400", "per": "2", "scrap": "0",
        "lot": {"lot_id": str(lot.id), "warehouse": "ЦАР", "grn": lot.grn, "package": ""},
    }], ACTOR, NOW, app.state.techcards_uow_factory, app.state.fulfillment_uow_factory)

    def available():
        with app.state.fulfillment_uow_factory() as uow:
            return uow.warehouse.get(lot.id).available

    assert available() == Decimal("12")  # 8 held for КБ2

    assert _exclude(client).json()["reserve_error"] == ""
    assert available() == Decimal("20")
    assert reserve_flow.reserves_by_row(PROJECT, app.state.fulfillment_uow_factory) == {}

    assert _restore(client).json()["reserve_error"] == ""
    assert available() == Decimal("12")


def test_a_live_kit_request_refuses_until_it_is_cancelled(stand):
    client, _sessions = stand
    issue_from_kitset(_stored(), date(2026, 12, 20), ACTOR, NOW, app.state.fulfillment_uow_factory, indexes=["КБ2"])

    refused = _exclude(client)

    assert refused.status_code == 422
    assert refused.json()["detail"] == (
        "Нельзя снять КБ2 с заказа: заявка на комплектацию REQ.26.0000001 (Новая) — сначала отмените её.")
    assert sorted(_goods()) == ["КБ1", "КБ2", "КБ3"] and _journal() == []

    with app.state.fulfillment_uow_factory() as uow:
        request = uow.fulfillment.list(limit=1)[0]
    cancel_fulfillment(VersionedFulfillmentCommand(request.id, request.version, ACTOR, NOW),
                       app.state.fulfillment_uow_factory())
    assert _exclude(client).status_code == 200


def test_shop_tasks_that_are_not_cancelled_are_named(stand):
    client, _sessions = stand
    _task("PT-0001", "КБ2")
    _task("PT-0002", "КБ2", ProductionStatus.DONE)
    _task("PT-0003", "КБ2", ProductionStatus.CANCELLED)
    _task("PT-0004", "КБ1")

    refused = _exclude(client)

    assert refused.status_code == 422
    assert refused.json()["detail"] == (
        "Нельзя снять КБ2 с заказа: задания цеха PT-0001 (Запущено), PT-0002 (Выполнено) — сначала отмените их.")
    assert _exclude(client, index="КБ3").status_code == 200  # a cancelled or another КБ's task blocks nothing


def test_goods_with_movement_refuse_and_every_obstacle_is_named(stand):
    client, sessions = stand
    with sessions() as session:
        session.execute(update(FinishedGoodRow).where(FinishedGoodRow.item_index == "КБ2").values(
            accepted=Decimal("2"), shipped=Decimal("1")))
        session.commit()
    _task("PT-0001", "КБ2")

    refused = _exclude(client)

    assert refused.status_code == 422
    assert refused.json()["detail"] == (
        "Нельзя снять КБ2 с заказа: задание цеха PT-0001 (Запущено) — сначала отмените его; "
        "в готовой продукции уже есть движение: принято 2 шт, упаковано 1 шт.")
    assert _exclusions(sessions) == []


def test_the_last_kb_in_the_order_is_refused(stand):
    client, _sessions = stand
    assert _exclude(client, index="КБ1").status_code == 200
    assert _exclude(client, index="КБ2").status_code == 200

    refused = _exclude(client, index="КБ3")

    assert refused.status_code == 422
    assert refused.json()["detail"] == (
        "Нельзя снять КБ3 с заказа: это последняя КБ проекта «663К.3» в заказе — отмените проект: этап ▾ → «Отменён».")


def test_unknown_kb_repeat_empty_reason_and_unknown_project(stand):
    client, _sessions = stand
    unknown = _exclude(client, index="КБ9")
    assert unknown.status_code == 422 and "КБ9" in unknown.json()["detail"]
    empty = _exclude(client, reason="   ")
    assert empty.status_code == 422 and empty.json()["detail"] == "Укажите причину, по которой КБ снимается с заказа."
    assert _exclude(client).status_code == 200
    repeat = _exclude(client)
    assert repeat.status_code == 422 and repeat.json()["detail"] == "КБ2 уже снята с заказа."
    gone = client.post("/api/techcards/kitsets/999К.1/kb/КБ1/exclude", json={"reason": "x", "version": 1})
    assert gone.status_code == 404


def test_a_stale_version_is_409_and_writes_nothing(stand):
    client, sessions = stand
    version = _stored().version

    stale = _exclude(client, version=version - 1)

    assert stale.status_code == 409
    assert stale.json()["detail"] == "Карточка проекта изменена — обновите и повторите."
    assert _exclusions(sessions) == [] and sorted(_goods()) == ["КБ1", "КБ2", "КБ3"] and _journal() == []
    assert _exclude(client, version=version).status_code == 200
    assert _restore(client, version=version).status_code == 409  # the exclusion moved the card on


def test_only_the_projects_edit_right_excludes_or_restores(stand):
    client, sessions = stand
    app.dependency_overrides[authenticated_principal] = _principal({"projects": "view"})
    assert _exclude(client).status_code == 403
    assert _restore(client).status_code == 403
    assert _exclusions(sessions) == []


def test_drop_kb_keeps_a_row_with_movement_and_drops_an_unmoved_one(stand):
    _client, sessions = stand
    with sessions() as session:
        session.execute(update(FinishedGoodRow).where(FinishedGoodRow.item_index == "КБ1").values(accepted=Decimal("1")))
        session.commit()
    command = DropKbCommand(project=PROJECT, item_index="КБ1", actor=ACTOR, now=NOW)

    kept = drop_kb(command, app.state.shipping_uow_factory())
    dropped = drop_kb(replace(command, item_index="кб3"), app.state.shipping_uow_factory())
    nothing = drop_kb(replace(command, item_index="КБ3"), app.state.shipping_uow_factory())

    assert (kept.deleted, kept.kept.item_index) == (False, "КБ1")
    assert (dropped.deleted, dropped.kept) == (True, None)
    assert (nothing.deleted, nothing.kept) == (False, None)
    assert sorted(_goods()) == ["КБ1", "КБ2"]


def test_an_excluded_kb_is_refused_by_name_when_ticked_for_the_kit(stand):
    client, _sessions = stand
    assert _exclude(client).status_code == 200

    refused = client.post(f"/api/techcards/kitsets/{PROJECT}/issue", json={"deadline": "2026-12-20", "indexes": ["КБ2"]})

    assert refused.status_code == 422
    assert refused.json()["detail"] == "Не отправлено — КБ2 снята с заказа — верните её в заказ, чтобы отправить."
    with app.state.fulfillment_uow_factory() as uow:
        assert uow.fulfillment.list(limit=10) == []


def test_exclusion_and_send_of_one_kb_never_both_commit(stand):
    """Both orders of the race, sequentially: the send read the card before the exclusion committed — its request is
    refused under the lock; the send committed first — the exclusion sees the live request."""
    client, _sessions = stand
    seen_by_the_send = _stored()
    assert _exclude(client).status_code == 200

    with pytest.raises(KbExcludedMeanwhile, match="Заявки не созданы. Не отправлена КБ2: снята с заказа."):
        issue_from_kitset(seen_by_the_send, date(2026, 12, 20), ACTOR, NOW, app.state.fulfillment_uow_factory,
                          indexes=["КБ2"])
    with app.state.fulfillment_uow_factory() as uow:
        assert uow.fulfillment.list(limit=10) == []

    seen_by_the_exclusion = _stored().version
    issue_from_kitset(_stored(), date(2026, 12, 20), ACTOR, NOW, app.state.fulfillment_uow_factory, indexes=["КБ3"])
    refused = _exclude(client, index="КБ3", version=seen_by_the_exclusion)
    assert refused.status_code == 422 and "заявка на комплектацию REQ.26.0000001" in refused.json()["detail"]


def test_the_stage_of_an_excluded_kb_cannot_be_changed(stand):
    client, _sessions = stand
    assert _exclude(client).status_code == 200

    preview = client.get(f"/api/techcards/kitsets/{PROJECT}/status/preview", params={"value": "В работе", "kb": "КБ2"})
    progress = client.get(f"/api/techcards/kitsets/{PROJECT}/progress/КБ2")

    for answer in (preview, progress):
        assert answer.status_code == 422
        assert answer.json()["detail"] == "КБ2 снята с заказа — верните её в заказ, чтобы менять её этап."


def test_a_goods_row_held_by_a_row_the_check_does_not_read_is_movement_not_a_conflict(stand):
    client, sessions = stand
    with sessions() as session:
        good_id = session.scalar(select(FinishedGoodRow.id).where(FinishedGoodRow.item_index == "КБ2"))
        session.add(ProductionArchiveItemRow(
            id=good_id, finished_good_id=good_id, project=PROJECT, item_index="КБ2", product_designation="ABC",
            item_serial=1, factory_number="FRX.2612.ABC.1", status="Сдано на ГП",
            reason="Отгружено до заводских номеров", created_at=NOW,
        ))
        session.commit()
        session.connection().exec_driver_sql("PRAGMA foreign_keys=ON")

    refused = _exclude(client)

    assert refused.status_code == 422
    assert refused.json()["detail"] == "Нельзя снять КБ2 с заказа: в готовой продукции уже есть движение — снять КБ нельзя."
    assert _exclusions(sessions) == [] and "КБ2" in _goods() and _journal() == []


# ── доработки после ревью (11.12.2026) ───────────────────────────────────────

def test_the_exclusion_moment_is_aware_shop_time_in_the_command_and_the_card(stand):
    client, _sessions = stand

    answer = _exclude(client)

    assert answer.json()["excluded"]["at"] == "2026-12-10T10:00:00+01:00"   # время цеха (Берлин, зима)
    card = client.get(f"/api/techcards/kitsets/{PROJECT}").json()
    assert {item["index"]: item["excluded"] and item["excluded"]["at"] for item in card["assemblies"]}["КБ2"] == (
        "2026-12-10T10:00:00+01:00")


def test_the_run_of_an_excluded_kb_cannot_be_changed_nor_previewed(stand):
    client, _sessions = stand
    assert _exclude(client).status_code == 200
    stored = _stored()
    body = {"index": "КБ2", "run": 9, "version": stored.version, "reason": "тест"}
    text = "КБ2 снята с заказа — верните её в заказ, чтобы менять тираж."

    saved = client.put(f"/api/techcards/kitsets/{PROJECT}/run", json=body)
    preview = client.post(f"/api/techcards/kitsets/{PROJECT}/run/preview", json=body)

    assert (saved.status_code, saved.json()["detail"]) == (422, text)
    assert preview.status_code == 200 and preview.json()["refusals"] == [text]
    assert _stored().assembly("КБ2").run == Decimal("4") and _stored().version == stored.version
    assert not [event for event in _journal() if "Тираж" in event.text]
    # a КБ still in the order changes as before
    assert client.put(f"/api/techcards/kitsets/{PROJECT}/run", json={**body, "index": "КБ1"}).status_code == 200


def test_refresh_from_calc_stores_the_run_of_an_excluded_kb_but_nothing_follows_it(stand):
    from app.modules.techcards.kitsets import CalcKitset, write_from_calc
    from app.workflows.run_journal import run_changes

    client, _sessions = stand
    assert _exclude(client).status_code == 200
    current = _stored()
    data = CalcKitset(project=PROJECT, customer="ООО Заказчик", calc_source="", assemblies=tuple(
        replace(item, run=Decimal("9")) for item in current.assemblies))

    refreshed = write_from_calc(data, current, who="Технолог", now=NOW)

    assert refreshed.assembly("КБ2").run == Decimal("9")  # the calc is the source: stored as is
    assert refreshed.exclusion("КБ2") is not None
    assert [change[0] for change in run_changes(current, refreshed)] == ["КБ1", "КБ3"]  # no journal line for КБ2
    assert {item.index for item in refreshed.live_assemblies} == {"КБ1", "КБ3"}  # no «Заказано», no reserve rows


def _card_with_only_dropped_rows() -> Kitset:
    drop = (
        KitComponent(article="CUST-1", type="Разъём", name="Корпус заказчика", per_unit=Decimal("1"), tolling=True),
        KitComponent(article="VL-S641", type="Лента", name="Лента этикеточная Vell", per_unit=Decimal("1")),
    )
    card = _card()
    return replace(card, assemblies=(*card.assemblies[:1], replace(card.assemblies[1], components=drop), *card.assemblies[2:]))


def test_a_kb_whose_rows_all_drop_out_of_the_request_is_not_sendable_and_says_why(stand):
    client, _sessions = stand
    card = _card_with_only_dropped_rows()
    with app.state.techcards_uow_factory() as uow:
        uow.kitsets.save(replace(card, version=_stored().version))
        uow.commit()
    reason = "набирать нечего: все позиции — давальческие или расходник маркиратора"

    state = {row["index"]: row for row in client.get(f"/api/techcards/kitsets/{PROJECT}/issue").json()["assemblies"]}
    refused = client.post(f"/api/techcards/kitsets/{PROJECT}/issue", json={"deadline": "2026-12-20", "indexes": ["КБ1", "КБ2"]})

    assert (state["КБ1"]["nothing_to_pick"], state["КБ2"]["nothing_to_pick"]) == ("", reason)
    assert state["КБ2"]["has_items"] is True
    assert refused.status_code == 422 and refused.json()["detail"] == f"Не отправлено — КБ2: {reason}."
    with app.state.fulfillment_uow_factory() as uow:
        assert uow.fulfillment.list(limit=10) == []


def test_only_the_causes_present_are_named():
    from app.modules.techcards.kitsets import nothing_to_pick

    tolling = KitComponent(article="C", type="Разъём", name="Корпус", per_unit=Decimal("1"), tolling=True)
    live = KitComponent(article="L", type="Разъём", name="Корпус 2", per_unit=Decimal("1"))
    assembly = _card().assemblies[0]

    assert nothing_to_pick(replace(assembly, components=(tolling,))) == "набирать нечего: все позиции — давальческие"
    assert nothing_to_pick(replace(assembly, components=(tolling, live))) == ""
    assert nothing_to_pick(replace(assembly, components=())) == ""  # no composition: «нет состава», another reason
    assert nothing_to_pick(replace(assembly, run=Decimal("0"))) == "набирать нечего: все позиции — с нулевой потребностью"
    # a mix of causes names both; the zero-need row is decided without any reference unit
    zero = KitComponent(article="Z", type="Разъём", name="Корпус 3", per_unit=Decimal("0"))
    assert nothing_to_pick(replace(assembly, components=(tolling, zero))) == (
        "набирать нечего: все позиции — давальческие или с нулевой потребностью")
    assert nothing_to_pick(replace(assembly, components=(zero, live))) == ""


def test_a_send_stopped_by_an_exclusion_names_what_was_created_and_what_was_not(stand):
    client, _sessions = stand
    seen = _stored()
    assert _exclude(client, index="КБ3").status_code == 200

    with pytest.raises(KbExcludedMeanwhile) as stopped:
        issue_from_kitset(seen, date(2026, 12, 20), ACTOR, NOW, app.state.fulfillment_uow_factory,
                          indexes=["КБ1", "КБ2", "КБ3"])

    assert str(stopped.value) == "Созданы: REQ.26.0000001 (КБ1), REQ.26.0000002 (КБ2). Не отправлена КБ3: снята с заказа."
    with app.state.fulfillment_uow_factory() as uow:
        assert len(uow.fulfillment.list(limit=10)) == 2


def _stale_send(monkeypatch, resync):
    from app.modules.techcards import kitset_api

    monkeypatch.setattr(kitset_api.reserve_flow, "resync_project", resync)
    return kitset_api


def test_a_partial_send_keeps_its_refusal_and_appends_a_reserve_problem(stand, monkeypatch):
    client, _sessions = stand
    seen = _stored()
    assert _exclude(client, index="КБ3").status_code == 200
    kitset_api = _stale_send(monkeypatch, lambda *args, **kwargs: "ГРН G-1 занят")
    monkeypatch.setattr(kitset_api, "_kitset", lambda request, project: seen)

    answer = client.post(f"/api/techcards/kitsets/{PROJECT}/issue",
                         json={"deadline": "2026-12-20", "indexes": ["КБ1", "КБ2", "КБ3"]})

    assert answer.status_code == 422
    assert answer.json()["detail"] == (
        "Созданы: REQ.26.0000001 (КБ1), REQ.26.0000002 (КБ2). Не отправлена КБ3: снята с заказа; "
        "резерв не пересчитан: ГРН G-1 занят")


def test_a_failing_resync_after_a_partial_send_never_masks_the_refusal(stand, monkeypatch):
    client, _sessions = stand
    seen = _stored()
    assert _exclude(client, index="КБ3").status_code == 200

    def broken(*args, **kwargs):
        raise RuntimeError("склад недоступен")

    kitset_api = _stale_send(monkeypatch, broken)
    monkeypatch.setattr(kitset_api, "_kitset", lambda request, project: seen)

    answer = client.post(f"/api/techcards/kitsets/{PROJECT}/issue",
                         json={"deadline": "2026-12-20", "indexes": ["КБ1", "КБ2", "КБ3"]})

    assert answer.status_code == 422
    assert answer.json()["detail"].startswith("Созданы: REQ.26.0000001 (КБ1), REQ.26.0000002 (КБ2). Не отправлена КБ3")
    assert answer.json()["detail"].endswith("резерв не пересчитан: склад недоступен")
