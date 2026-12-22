"""«Исправить позицию: не то изделие» (владелец 22.12.2026: «мы случайно отгрузили КБ7 вместо КБ5»): 58 шт КБ5, принятые,
упакованные и отгруженные как КБ7, в закрытой отправке из 16 строк и 16 коробов. Команда, проверка без записи, отмена,
отказы и всё, что показывает эти числа. Случай собран командами приложения (`item_correction_case.py`)."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, delete, event, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.main  # noqa: F401 — вся схема
from app.db_integrity import _rolled_back, goods_lines, goods_report
from app.modules.production.domain import ProductionStatus
from app.modules.production.infrastructure import (
    ProductionArchiveItemRow, ProductionFinishedGoodsReceiptRow, ProductionSerialRow,
)
from app.modules.shipping.application import (
    GOODS_SHIPPED_OUT_TOPIC, RollbackAcceptanceCommand, RollbackShippedCommand, ShipmentCommand, ShippingConflict, cancel_shipment,
    rollback_acceptance, rollback_shipped,
)
from app.modules.shipping.domain import AcceptanceAct, MoveKind, ShipmentStatus, roll_back_acts
from app.modules.shipping.infrastructure import (
    FinishedGoodMoveRow, FinishedGoodRow, FinishedGoodsItemCorrectionRow, FinishedGoodsItemCorrectionShipmentRow,
    PackPermissionRow, ShipmentLineRow,
)
from app.modules.warehouse.grn_registry import GrnCounterRow
from app.shared.persistence import AuditEventRow, Base, OutboxMessageRow, create_schema
from app.workflows.finished_goods import project_status
from app.workflows.finished_goods_label import act_label_data
from app.workflows.goods_item_correction import (
    CorrectionConflict, CorrectionRefused, CorrectionStale, Share, window,
)
from app.workflows.shipped_tasks import backfill
from tests.workflows.item_correction_case import HEAD, PROJECT, REASON, STOREKEEPER, Shop, real_case


@pytest.fixture()
def database():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)

    @event.listens_for(engine, "connect")
    def _keys(connection, _record):  # PostgreSQL держит ключи сам, SQLite — только с этим
        connection.execute("PRAGMA foreign_keys=ON")

    create_schema(engine)
    yield engine, sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    engine.dispose()


@pytest.fixture()
def case(database):
    return real_case(*database)


@pytest.fixture()
def shop(database) -> Shop:
    """Две КБ без приёмок: простые случаи собираются в самом тесте."""
    shop = Shop(*database)
    shop.register("КБ5", 60), shop.register("КБ7", 60)
    shop.card()
    return shop


def _everything(sessions) -> dict[str, list]:
    """Все строки всех таблиц: «ничего не записано» — буквально."""
    with sessions() as session:
        return {name: sorted(map(repr, session.execute(select(table)).all())) for name, table in Base.metadata.tables.items()}


def _events(sessions, *kinds: str) -> list[tuple[str, object, dict]]:
    with sessions() as session:
        return [(row.event_type, row.aggregate_id, row.details) for row in session.scalars(
            select(AuditEventRow).where(AuditEventRow.event_type.in_(kinds)).order_by(AuditEventRow.occurred_at, AuditEventRow.event_type))]


def _roll_back(shop, grn: str) -> int:
    return int(rollback_acceptance(RollbackAcceptanceCommand(
        grn=grn, reason="лишнее", allowed=True, idempotency_key=f"back-{grn}", actor=HEAD, now=shop.tick()), shop.factory()).quantity)


def _shipped_out_messages(shop, item: str) -> list[dict]:
    with shop.sessions() as session:
        return [row.payload for row in session.scalars(select(OutboxMessageRow).where(
            OutboxMessageRow.topic == GOODS_SHIPPED_OUT_TOPIC).order_by(OutboxMessageRow.created_at)) if row.payload["item_index"] == item]


def _archive(shop, item: str, count: int) -> None:
    """Архивные заводские номера на изделия КБ (отгружены раньше, чем в ERP появились номера)."""
    good = shop.get(item)
    with shop.sessions.begin() as session:
        session.add_all([ProductionArchiveItemRow(
            id=uuid4(), finished_good_id=good.id, project=PROJECT, item_index=item, product_designation=item, item_serial=serial,
            factory_number=f"FRX.{PROJECT}.{item}.{serial}", status="Отгружено", reason="Отгружено до заводских номеров",
            created_at=shop.clock) for serial in range(1, count + 1)])


# ── Тот самый случай ────────────────────────────────────────────────────────────────────────────────────────────


def test_the_case_starts_as_it_happened(case):
    shop, shipment = case.shop, case.shipment
    assert (shipment.status, len(shipment.lines), len(shipment.boxes)) == (ShipmentStatus.CLOSED, 16, 16)
    assert (shop.counters("КБ5"), shop.counters("КБ7")) == ((2, 2, 2), (60, 60, 60))
    assert [int(act.quantity) for act in shop.acts("КБ7")] == [2, 58] and shop.acts("КБ7")[1].grn == case.wrong
    assert [(place, items["КБ7"]) for place, items in shop.boxes(shipment.id).items() if "КБ7" in items] == [
        (1, 2), (5, 15), (6, 15), (7, 14), (8, 14)]
    assert shop.broken() == {}


def test_the_wrong_receipt_moves_to_the_right_kb_through_the_closed_shipment(case):
    shop, shipment = case.shop, case.shipment
    done = shop.correct(case.wrong, "КБ5", 58)

    assert (shop.counters("КБ5"), shop.counters("КБ7")) == ((60, 60, 60), (2, 2, 2))
    first_kb5, first_kb7 = shop.acts("КБ5")[0].grn, shop.acts("КБ7")[0].grn
    assert shop.lines(shipment.id, "КБ5", "КБ7") == {
        "КБ5": (60, 60, [(first_kb5, 2), (done.target_grn, 58)]), "КБ7": (2, 2, [(first_kb7, 2)])}
    boxes = shop.boxes(shipment.id)
    assert {place: boxes[place] for place in (1, 5, 6, 7, 8)} == {
        1: {"КБ5": 2, "КБ7": 2}, 5: {"КБ9": 5, "КБ5": 15}, 6: {"КБ5": 15, "КБ9": 5}, 7: {"КБ10": 4, "КБ5": 14},
        8: {"КБ5": 14, "КБ10": 6}}
    # Закрытая остаётся закрытой: статус, документы, дата, адрес и остальные КБ — прежние.
    now = shop.shipment(shipment.id)
    assert now.version == shipment.version + 1
    assert replace(now, lines=(), boxes=(), version=0) == replace(shipment, lines=(), boxes=(), version=0)
    others = [line for line in shipment.lines if line.item_index not in ("КБ5", "КБ7")]
    assert [line for line in now.lines if line.item_index not in ("КБ5", "КБ7")] == others
    # Новый акт — на верной КБ, с датой прежней приёмки; прежний остался у КБ7 пустым.
    old, new = shop.acts("КБ7")[1], shop.acts("КБ5")[1]
    assert (int(old.quantity), int(old.net), int(new.net), new.grn, new.received_at) == (58, 0, 58, done.target_grn, old.received_at)
    assert old.grn in new.quality_basis and new.released
    assert shop.get("КБ7").received_at == shop.acts("КБ7")[0].received_at  # последняя оставшаяся приёмка
    # Разрешения упаковки переехали со штуками: свободного остатка нет ни там ни там, как и было.
    limits = shop.limits()
    assert (limits["КБ5"], limits["КБ7"]) == (60, 2)
    assert done.warnings == (
        "КБ7: принято останется 2 из 60 — КБ снова ждёт приёмки", "КБ5 уехала целиком; запущенных заданий цеха по ней нет",
        "PL900К.2-1: напечатанные PL и DN — с прежним составом; новая печать — уже с исправленным",
        "УПД — вложенный файл, не меняется: проверьте его")
    assert shop.broken() == {} and goods_lines(goods_report(shop.engine)) == []


def test_the_journal_says_who_what_when_and_why_and_history_is_not_rewritten(case):
    shop, shipment = case.shop, case.shipment
    with shop.sessions() as session:
        before = {row.id: (row.kind, row.finished_good_id, Decimal(row.quantity), row.reason)
                  for row in session.scalars(select(FinishedGoodMoveRow))}
    done = shop.correct(case.wrong, "КБ5", 58)
    with shop.sessions() as session:
        rows = session.scalars(select(FinishedGoodMoveRow)).all()
        added = [row for row in rows if row.id not in before]
        assert {row.id: (row.kind, row.finished_good_id, Decimal(row.quantity), row.reason) for row in rows if row.id in before} == before
        assert sorted((row.item_index, row.from_state, row.to_state, int(row.quantity), row.shipment_id == shipment.id) for row in added) == [
            ("КБ5", "accepted", "packed", 58, True), ("КБ5", "packed", "shipped", 58, True), ("КБ5", "production", "accepted", 58, False),
            ("КБ7", "accepted", "production", 58, False), ("КБ7", "packed", "accepted", 58, True), ("КБ7", "shipped", "packed", 58, True)]
        assert all(row.kind == "reassign" and row.actor == HEAD.name and row.actor_id == HEAD.id
                   and row.reason == f"КБ7 → КБ5, 58 шт: {REASON}" for row in added)
        head = session.scalar(select(FinishedGoodsItemCorrectionRow))
        assert (head.reason, head.actor, int(head.quantity), head.undone_at) == (REASON, HEAD.name, 58, None)
        part = session.scalar(select(FinishedGoodsItemCorrectionShipmentRow))
        assert (part.shipment_id, int(part.quantity)) == (shipment.id, 58)
    [(_, aggregate, details)] = _events(shop.sessions, "shipping.shipment_item_corrected")
    assert aggregate == shipment.id and details["status"] == "Закрыта"
    assert (details["from"], details["to"], details["quantity"], details["reason"]) == ("КБ7", "КБ5", "58", REASON)
    assert (details["from_grn"], details["to_grn"]) == (case.wrong, done.target_grn)
    assert details["boxes"] == [[5, "15"], [6, "15"], [7, "14"], [8, "14"]]
    assert details["lines_before"] == [["КБ5", "2", "2"], ["КБ7", "60", "60"]]
    assert details["lines_after"] == [["КБ5", "60", "60"], ["КБ7", "2", "2"]]
    assert "removed_line" not in details
    [(_, aggregate, details)] = _events(shop.sessions, "shipping.item_corrected")
    assert aggregate == done.id and details["shipments"] == [["PL900К.2-1", "58"]]


def test_undo_returns_every_row_exactly_and_only_once(case):
    shop = case.shop
    before = shop.rows()
    acts = {item: [(act.grn, act.net) for act in shop.acts(item)] for item in ("КБ5", "КБ7")}
    done = shop.correct(case.wrong, "КБ5", 58)
    assert shop.rows() != before
    back = shop.undo(done)

    assert shop.rows() == before  # все колонки всех изменённых таблиц, кроме версии
    assert [(act.grn, act.net) for act in shop.acts("КБ7")] == acts["КБ7"]
    assert [(act.grn, act.net) for act in shop.acts("КБ5")] == [*acts["КБ5"], (done.target_grn, 0)]
    assert (back.version, back.undone, shop.broken()) == (2, True, {})
    with shop.sessions() as session:
        head = session.scalar(select(FinishedGoodsItemCorrectionRow))
        assert (head.undone_by, head.undo_reason) == (HEAD.name, "исправили не то") and head.undone_at is not None
        undone = [row for row in session.scalars(select(FinishedGoodMoveRow)) if row.kind == "reassign"]
        assert len(undone) == 12
        assert sum(row.reason == "Отмена исправления КБ7 → КБ5: исправили не то" for row in undone) == 6
    [(_, aggregate, details)] = _events(shop.sessions, "shipping.shipment_item_correction_undone")
    assert aggregate == case.shipment.id and details["lines_after"] == [["КБ5", "2", "2"], ["КБ7", "60", "60"]]
    # Повтор той же отмены ничего не пишет, другая — отказ.
    everything = _everything(shop.sessions)
    assert shop.undo(done).replayed
    with pytest.raises(CorrectionConflict, match="уже отменено"):
        shop.undo(done, reason="другая причина")
    assert _everything(shop.sessions) == everything


def test_undo_returns_both_packing_permissions_field_by_field(case):
    """Разрешения упаковки обеих КБ после отмены — те же: сколько, кто и когда разрешил. Отличается одна версия: +1 за
    исправление и +1 за отмену."""
    shop = case.shop
    before = shop.limit_rows("КБ5", "КБ7")
    assert {item: int(row["quantity"]) for item, row in before.items()} == {"КБ5": 2, "КБ7": 60}
    done = shop.correct(case.wrong, "КБ5", 58)
    corrected = shop.limit_rows("КБ5", "КБ7")
    assert {item: (int(row["quantity"]), row["updated_by"]) for item, row in corrected.items()} == {
        "КБ5": (60, HEAD.name), "КБ7": (2, HEAD.name)}
    shop.undo(done)
    after = shop.limit_rows("КБ5", "КБ7")
    for item in ("КБ5", "КБ7"):
        assert after[item] == {**before[item], "version": before[item]["version"] + 2}, item


def test_a_repeated_undo_answers_with_the_undo_itself(case):
    """Повтор той же отмены ничего не пишет и показывает отмену — с исправленного на прежнее, а не само исправление."""
    shop = case.shop
    done = shop.correct(case.wrong, "КБ5", 58)
    first = shop.undo(done)
    everything = _everything(shop.sessions)
    again = shop.undo(done)
    assert (again.replayed, again.undo, again.undone, again.reason) == (True, True, True, first.reason)
    for kb in ("source", "target"):
        shown, wanted = getattr(again, kb), getattr(first, kb)
        assert [(int(good.accepted), int(good.shipped), int(good.sent)) for good in (shown.before, shown.after)] == [
            (int(good.accepted), int(good.shipped), int(good.sent)) for good in (wanted.before, wanted.after)]
    assert int(again.source.before.accepted) == 2 and int(again.source.after.accepted) == 60
    assert _everything(shop.sessions) == everything


def test_apply_undo_apply_ends_in_the_wanted_state(case):
    """Порядок репетиции на копии базы: проверка → запись → отмена → запись."""
    shop = case.shop
    before = shop.rows()
    shop.undo(shop.correct(case.wrong, "КБ5", 58, key="first"))
    again = shop.correct(case.wrong, "КБ5", 58, key="second")
    assert (shop.counters("КБ5"), shop.counters("КБ7")) == ((60, 60, 60), (2, 2, 2))
    assert [(act.grn == again.target_grn, int(act.net)) for act in shop.acts("КБ5")] == [(False, 2), (False, 0), (True, 58)]
    assert shop.broken() == {}
    shop.undo(again)
    assert shop.rows() == before and shop.broken() == {}


def test_dry_run_shows_the_same_and_writes_nothing_at_all(case):
    shop = case.shop
    everything = _everything(shop.sessions)
    shown = shop.correct(case.wrong, "КБ5", 58, apply=False)
    assert _everything(shop.sessions) == everything  # ни ходов, ни ГРН, ни событий, ни очереди
    done = shop.correct(case.wrong, "КБ5", 58, token=shown.token)
    assert (shown.applied, done.applied) == (False, True)
    for name in ("allocation", "source", "target", "limits", "warnings", "source_act", "token"):
        left, right = getattr(shown, name), getattr(done, name)
        assert left == right, name
    undone = shop.undo(done, apply=False)
    assert not undone.applied and shop.counters("КБ5") == (60, 60, 60)
    assert int(undone.source.after.sent) == 60 and int(undone.target.after.sent) == 2


# ── Всё, что показывает эти числа ───────────────────────────────────────────────────────────────────────────────


def test_every_read_model_shows_the_corrected_numbers(case):
    shop, shipment = case.shop, case.shipment
    done = shop.correct(case.wrong, "КБ5", 58)
    status = project_status(PROJECT, shop.flow)
    by_kb = {kb.item_index: kb for kb in status.kbs}
    assert all(kb.journal_ok for kb in status.kbs)
    assert [(int(by_kb[item].register.accepted_total), int(by_kb[item].register.packed_total), int(by_kb[item].register.shipped_total),
             int(by_kb[item].shipments[0].picked)) for item in ("КБ5", "КБ7")] == [(60, 60, 60, 60), (2, 2, 2, 2)]
    assert {move.kind for move in status.moves if move.reason.startswith("КБ7 → КБ5")} == {MoveKind.REASSIGN}
    # Этикетка: у нового ГРН — верная КБ и 58 шт; у прежнего штук не осталось.
    new, old = act_label_data(shop.sessions, done.target_grn), act_label_data(shop.sessions, case.wrong)
    assert (new.data.sku, new.data.quantity, new.data.received_on) == (f"{PROJECT} КБ5", "58", shop.acts("КБ7")[1].received_at)
    assert (old.data.sku, old.data.quantity) == (f"{PROJECT} КБ7", "0")
    seen = window(case.wrong, shop.sessions)
    assert "штук не осталось" in seen.blocked
    assert [(note.from_item, note.to_item, note.to_grn) for note in seen.notes] == [("КБ7", "КБ5", done.target_grn)]
    with shop.factory() as uow:
        [note] = uow.corrections.notes_of_shipments([shipment.id])[shipment.id]
    assert (note.text, note.reason, note.actor, note.undone_at) == ("КБ7 → КБ5, 58 шт", REASON, HEAD.name, None)


def test_the_date_a_kb_left_the_plant_stays_the_shipments_date(case):
    from app.workflows.production_registry_api import _goods_by_kb

    shop = case.shop
    with shop.sessions() as session:
        shipped = _goods_by_kb(session)
    shop.clock += timedelta(days=5)
    shop.correct(case.wrong, "КБ5", 58)
    with shop.sessions() as session:
        after = _goods_by_kb(session)
    for key, entry in shipped.items():
        assert after[key]["shipped"] == entry["shipped"], key


def test_a_kb_that_never_shipped_itself_takes_the_date_and_the_moment_of_the_shipment(case):
    """Верная КБ в этой отправке не уезжала ни разу: дата отгрузки в реестре и закрытие её заданий — по отправке, не по
    дню исправления, и тогда, когда сообщение очереди потерялось (`shipped_tasks --apply`)."""
    from app.workflows.production_registry_api import _goods_by_kb

    shop = case.shop
    shop.register("КБ20", 58)
    job = shop.launch("КБ20", "ПЗ-0120", 58)
    shop.clock += timedelta(days=5)
    shop.correct(case.wrong, "КБ20", 58)
    with shop.sessions() as session:
        left = {entry["row"].item_index: entry["shipped"] for entry in _goods_by_kb(session).values()}
    assert left["КБ20"] == left["КБ1"] and left["КБ20"].date() == case.shipment.shipped_at
    with shop.sessions.begin() as session:
        session.execute(delete(OutboxMessageRow).where(OutboxMessageRow.topic == GOODS_SHIPPED_OUT_TOPIC))
    [row] = [row for row in backfill(shop.production, shop.tick(), apply=True) if row.number == "ПЗ-0120"]
    assert (row.closes, row.at, row.shipment, row.by) == (True, left["КБ20"], case.shipment.number, HEAD.name)
    assert shop.task(job).status is ProductionStatus.DONE


# ── Сколько и где ───────────────────────────────────────────────────────────────────────────────────────────────


def test_part_of_a_receipt_comes_out_of_the_last_boxes(case):
    shop, shipment = case.shop, case.shipment
    before = shop.rows()
    done = shop.correct(case.wrong, "КБ5", 20)
    assert (shop.counters("КБ5"), shop.counters("КБ7")) == ((22, 22, 22), (40, 40, 40))
    assert [(share.place, int(share.quantity)) for share in done.allocation.shares()] == [(7, 6), (8, 14)]
    boxes = shop.boxes(shipment.id)
    assert boxes[7] == {"КБ10": 4, "КБ7": 8, "КБ5": 6} and boxes[8] == {"КБ5": 14, "КБ10": 6} and boxes[5]["КБ7"] == 15
    assert [int(act.net) for act in shop.acts("КБ7")] == [2, 38] and shop.get("КБ7").received_at == date(2026, 12, 15)
    # Оставшуюся часть того же акта исправляют вторым разом.
    rest = shop.correct(case.wrong, "КБ5", 38, key="rest")
    assert shop.counters("КБ5") == (60, 60, 60) and shop.broken() == {}
    with pytest.raises(CorrectionConflict, match="строки или короба"):
        shop.undo(done)  # поверх него уже лежит второе: отменяют с последнего
    shop.undo(rest), shop.undo(done)
    assert shop.rows() == before and shop.broken() == {}


def test_boxes_named_by_a_person_must_hold_exactly_the_moved_quantity(case):
    shop, shipment = case.shop, case.shipment
    everything = _everything(shop.sessions)

    def places(**boxes):
        return tuple(Share(Decimal(quantity), shipment.id, int(place[1:])) for place, quantity in boxes.items())

    for chosen, words in (
        (places(b5=15, b6=15, b7=14), "По местам выбрано 44 шт, а исправляется 58"),
        (places(b5=16, b6=15, b7=14, b8=13), "короб 5: КБ7 — 15 шт, исправить 16 нельзя"),
        (places(b1=2, b5=15, b6=15, b7=14, b8=14), "по этому акту в отправке 58 шт, а выбрано 60"),
        (places(b2=58), "короб 2: КБ7 — 0 шт"),
        ((Share(Decimal(58), shipment.id, None),), "укажите, в каких коробах"),
        ((Share(Decimal(58), uuid4(), 5),), "нет штук этого акта"),
        ((Share(Decimal(58)),), "На складе по этому акту 0 шт"),
        ((*places(b5=15), *places(b5=15)), "дважды"),
    ):
        with pytest.raises(CorrectionRefused, match=words):
            shop.correct(case.wrong, "КБ5", 58, places=chosen)
    assert _everything(shop.sessions) == everything
    # Названы другие короба, чем по умолчанию: 2 шт короба 1 — вместо двух из короба 5.
    shop.correct(case.wrong, "КБ5", 58, places=places(b1=2, b5=13, b6=15, b7=14, b8=14))
    boxes = shop.boxes(shipment.id)
    assert boxes[1] == {"КБ5": 4} and boxes[5] == {"КБ9": 5, "КБ7": 2, "КБ5": 13} and shop.broken() == {}


def test_pieces_still_on_the_shelf_move_without_any_shipment(shop):
    shop.accept(("КБ7", 58))
    [act] = shop.acts("КБ7")
    before = shop.rows()
    done = shop.correct(act.grn, "КБ5", 58)
    assert (shop.counters("КБ5"), shop.counters("КБ7")) == ((58, 0, 0), (0, 0, 0))
    assert done.shipments == () and int(done.allocation.shelf) == 58
    good = shop.get("КБ5")
    assert (good.grn, good.received_at, good.grn_id is not None) == (done.target_grn, act.received_at, True)  # первый акт КБ5
    # Дальше они живут как обычные принятые: пакуются под новым ГРН.
    shipment = shop.pack(("КБ5", 58))
    assert shop.lines(shipment.id) == {"КБ5": (58, 58, [(done.target_grn, 58)])} and shop.broken() == {}
    with pytest.raises(CorrectionConflict, match="ушли дальше"):
        shop.undo(done)
    cancel_shipment(ShipmentCommand(shipment.id, shipment.version, STOREKEEPER, shop.tick()), shop.factory())
    shop.undo(done)
    after = shop.rows()
    assert after["finished_goods"] == before["finished_goods"] and shop.broken() == {}


def test_a_line_left_with_nothing_goes_and_comes_back_the_same(shop):
    """В отправке только ошибочные КБ7, строки КБ5 нет: строка КБ7 уходит, КБ5 появляется на её месте."""
    shop.register("КБ1", 10)
    shop.accept(("КБ7", 6), ("КБ1", 3))
    shipment = shop.pack(("КБ7", 6), ("КБ1", 3))  # раскладки по коробам нет
    before = shop.rows()
    done = shop.correct(shop.acts("КБ7")[0].grn, "КБ5", 6)
    now = shop.shipment(shipment.id)
    assert [line.item_index for line in now.lines] == ["КБ5", "КБ1"] and now.boxes == ()
    assert shop.lines(shipment.id, "КБ5") == {"КБ5": (6, 6, [(done.target_grn, 6)])}
    assert (now.status, now.pl_number) == (ShipmentStatus.PACKED, shipment.pl_number)
    [(_, _, details)] = _events(shop.sessions, "shipping.shipment_item_corrected")
    assert details["removed_line"] == ["КБ7"]
    shop.undo(done)
    assert shop.rows() == before  # строка КБ7 вернулась той же записью, партия — тоже
    assert shop.broken() == {}


def test_pieces_first_close_what_the_right_line_was_short_of(shop):
    """КБ5 просили 60 и набрали 2: исправленные 58 закрывают недобор, «Заказано» не растёт до 118."""
    shop.accept(("КБ5", 2), ("КБ7", 58))
    shipment = shop.pack(("КБ5", 2), ("КБ7", 58))
    with shop.sessions.begin() as session:
        session.scalar(select(ShipmentLineRow).where(ShipmentLineRow.item_index == "КБ5")).requested = Decimal(60)
    before = shop.rows()
    done = shop.correct(shop.acts("КБ7")[0].grn, "КБ5", 58)
    assert {item: values[:2] for item, values in shop.lines(shipment.id).items()} == {"КБ5": (60, 60)}
    shop.undo(done)
    assert shop.rows() == before


def test_an_open_shipment_can_be_shipped_or_cancelled_after_the_correction(shop):
    shop.accept(("КБ5", 2), ("КБ7", 60))
    shipment = shop.pack(("КБ5", 2), ("КБ7", 60))
    assert shop.limits() == {"КБ5": 2, "КБ7": 60}
    [act] = shop.acts("КБ7")
    shop.correct(act.grn, "КБ5", 58)
    assert (shop.counters("КБ5"), shop.counters("КБ7"), shop.limits()) == ((60, 60, 0), (2, 2, 0), {"КБ5": 60, "КБ7": 2})
    # Отмена отправки отдаёт поднятые ею лимиты — уже по верным КБ.
    shop.cancel(shipment)
    assert (shop.counters("КБ5"), shop.counters("КБ7"), shop.limits()) == ((60, 0, 0), (2, 0, 0), {"КБ5": 0, "КБ7": 0})
    again = shop.pack(("КБ5", 60), ("КБ7", 2))
    assert shop.ship(again).status is ShipmentStatus.CLOSED
    assert (shop.counters("КБ5"), shop.counters("КБ7")) == ((60, 60, 60), (2, 2, 2)) and shop.broken() == {}


def test_cancelling_after_an_undo_returns_each_limit_to_its_own_kb(shop):
    """Поднятое отправкой при отмене исправления переходит обратно: отмена отправки отдаёт его той КБ, чьё оно было."""
    shop.accept(("КБ5", 2), ("КБ7", 58))
    shipment = shop.pack(("КБ5", 2), ("КБ7", 58))
    shop.undo(shop.correct(shop.acts("КБ7")[0].grn, "КБ5", 58))
    assert shop.limits() == {"КБ5": 2, "КБ7": 58}
    shop.cancel(shipment)
    assert (shop.counters("КБ5"), shop.counters("КБ7"), shop.limits()) == ((2, 0, 0), (58, 0, 0), {"КБ5": 0, "КБ7": 0})
    assert shop.broken() == {}


def test_a_permission_given_by_a_person_outlives_the_cancelled_shipment(shop):
    """Упаковать 60 КБ7 разрешил человек, отправка лимита не поднимала. Штуки оказались КБ5 — разрешение перешло с ними, и
    отмена отправки его не отбирает: их можно упаковать снова."""
    shop.accept(("КБ5", 2), ("КБ7", 60))
    shop.allow({"КБ5": 2, "КБ7": 60})
    shipment = shop.pack(("КБ5", 2), ("КБ7", 60))
    shop.correct(shop.acts("КБ7")[0].grn, "КБ5", 58)
    assert shop.limits() == {"КБ5": 60, "КБ7": 2}
    shop.cancel(shipment)
    assert (shop.counters("КБ5"), shop.counters("КБ7"), shop.limits()) == ((60, 0, 0), (2, 0, 0), {"КБ5": 60, "КБ7": 2})


@pytest.mark.parametrize(("allowed", "after_cancel"), [
    ({"КБ7": 60}, {"КБ5": 0, "КБ7": 60}),  # 60 КБ7 разрешил человек, 2 КБ5 подняла отправка
    ({"КБ5": 2}, {"КБ5": 2, "КБ7": 0}),  # наоборот: 2 КБ5 разрешил человек, 60 КБ7 подняла отправка
])
def test_corrected_there_and_back_every_limit_is_with_its_own_kb(shop, allowed, after_cancel):
    """58 шт исправили на КБ5 и обратно новым исправлением, отправку отменили: поднятое отправкой уходит с той КБ, под чьи
    штуки его подняли, а разрешение человека остаётся."""
    shop.accept(("КБ5", 2), ("КБ7", 60))
    shop.allow(allowed)
    shipment = shop.pack(("КБ5", 2), ("КБ7", 60))
    there = shop.correct(shop.acts("КБ7")[0].grn, "КБ5", 58)
    assert shop.limits() == {"КБ5": 60, "КБ7": 2}
    shop.correct(there.target_grn, "КБ7", 58, key="back", reason="всё-таки КБ7")
    assert shop.limits() == {"КБ5": 2, "КБ7": 60}
    shop.cancel(shipment)
    assert (shop.counters("КБ5"), shop.counters("КБ7"), shop.limits()) == ((2, 0, 0), (60, 0, 0), after_cancel)
    assert shop.broken() == {}


@pytest.mark.parametrize(("allowed", "after_cancel"), [({"КБ7": 60}, {"КБ7": 60}), ({}, {"КБ7": 0})])
def test_there_and_back_through_a_kb_that_was_never_packed(shop, allowed, after_cancel):
    """У КБ5 строки лимита ещё нет. 60 КБ7 разрешил человек (или подняла отправка); 58 исправили на КБ5 и обратно, отправку
    отменили: разрешение человека цело, поднятое отправкой — отдано."""
    shop.accept(("КБ7", 60))
    if allowed:
        shop.allow(allowed)
    shipment = shop.pack(("КБ7", 60))
    there = shop.correct(shop.acts("КБ7")[0].grn, "КБ5", 58)
    assert shop.limits() == {"КБ7": 2}
    shop.correct(there.target_grn, "КБ7", 58, key="back", reason="всё-таки КБ7")
    assert shop.limits() == {"КБ7": 60}
    shop.cancel(shipment)
    assert (shop.counters("КБ7"), shop.limits(), shop.broken()) == ((60, 0, 0), after_cancel, {})


@pytest.mark.parametrize(("allowed", "after_cancel"), [
    ({"КБ7": 60}, {"КБ5": 0, "КБ7": 60}), ({"КБ5": 2}, {"КБ5": 2, "КБ7": 0}),
])
def test_merged_shipments_between_there_and_back_keep_the_limits(shop, allowed, after_cancel):
    """Исправили в одной отправке, её объединили с другой, ту — с третьей, и только потом исправили обратно: чьё было
    поднятое, помнит история объединённых."""
    shop.register("КБ1", 40)
    shop.accept(("КБ5", 2), ("КБ7", 60), ("КБ1", 10))
    shop.allow(allowed)
    first = shop.pack(("КБ5", 2), ("КБ7", 60))
    there = shop.correct(shop.acts("КБ7")[0].grn, "КБ5", 58)
    second, third = shop.pack(("КБ1", 5)), shop.pack(("КБ1", 5))
    merged = shop.merge(shop.merge(first, second), third)
    shop.correct(there.target_grn, "КБ7", 58, key="back", reason="всё-таки КБ7")
    assert {item: shop.limits()[item] for item in ("КБ5", "КБ7")} == {"КБ5": 2, "КБ7": 60}
    shop.cancel(merged)
    assert (shop.limits(), shop.broken()) == ({**after_cancel, "КБ1": 0}, {})


def test_from_a_shipment_its_own_pieces_are_offered_first(shop):
    """Открыли из отправки — предлагаются её штуки, а не склад; просят больше, чем в ней есть, — остальное как обычно."""
    from app.workflows.goods_item_correction import correct

    shop.accept(("КБ7", 60))
    shipment = shop.pack(("КБ7", 40))
    act = shop.acts("КБ7")[0].grn

    def offered(quantity, first):
        found = correct(replace(shop.command(act, "КБ5", quantity), first=first), shop.sessions, apply=False).allocation
        return int(found.shelf), [int(share.quantity) for share in found.shipments]

    assert offered(30, None) == (20, [10]) and offered(30, shipment.id) == (0, [30])
    assert offered(50, shipment.id) == (10, [40]) and offered(30, uuid4()) == (20, [10])
    place = window(act, shop.sessions).places[0]
    assert (place.title, int(place.quantity), int(place.of_act)) == ("На складе", 20, 20)


def test_part_of_what_came_with_a_correction_goes_on_with_its_pieces(shop):
    """КБ7 → КБ5 → КБ6: дальше уходит часть пришедших штук, и с ней — её часть поднятого отправкой. По одной штуке КБ5 и
    КБ6 разрешил человек — это остаётся."""
    shop.register("КБ6", 60)
    shop.accept(("КБ7", 60))
    shop.allow({"КБ5": 1, "КБ6": 1})
    shipment = shop.pack(("КБ7", 60))
    first = shop.correct(shop.acts("КБ7")[0].grn, "КБ5", 58)
    shop.correct(first.target_grn, "КБ6", 20, key="onward")
    assert shop.limits() == {"КБ5": 39, "КБ6": 21, "КБ7": 2}
    shop.cancel(shipment)
    assert shop.limits() == {"КБ5": 1, "КБ6": 1, "КБ7": 0} and shop.broken() == {}


def test_a_limit_the_correction_itself_raised_goes_with_the_shipment(shop):
    """У прежней КБ строки лимита нет (упаковано до лимитов): верной его подняло исправление под эту отправку — отмена
    отправки его и отдаёт."""
    shop.accept(("КБ5", 2), ("КБ7", 60))
    shipment = shop.pack(("КБ5", 2), ("КБ7", 60))
    with shop.sessions.begin() as session:
        session.execute(delete(PackPermissionRow).where(PackPermissionRow.item_index == "КБ7"))
    shop.correct(shop.acts("КБ7")[0].grn, "КБ5", 58)
    assert shop.limits() == {"КБ5": 60}
    shop.cancel(shipment)
    assert (shop.counters("КБ5"), shop.limits()) == ((60, 0, 0), {"КБ5": 0})


def test_pieces_in_two_shipments_and_on_the_shelf_move_together(shop):
    shop.accept(("КБ7", 30))
    first = shop.ship(shop.pack(("КБ7", 10)))
    second = shop.pack(("КБ7", 8))
    [act] = shop.acts("КБ7")
    before = shop.rows()
    # Ровно столько, сколько в одном месте, — оно и предлагается; иначе склад, неотгруженная, отгруженная.
    assert [share.shipment_id for share in shop.correct(act.grn, "КБ5", 10, apply=False).allocation.shares()] == [first.id]
    assert [(share.shipment_id, int(share.quantity)) for share in shop.correct(act.grn, "КБ5", 25, apply=False).allocation.shares()] == [
        (None, 12), (second.id, 8), (first.id, 5)]
    done = shop.correct(act.grn, "КБ5", 30)
    assert (shop.counters("КБ5"), shop.counters("КБ7")) == ((30, 18, 10), (0, 0, 0)) and shop.broken() == {}
    assert int(done.allocation.shelf) == 12 and len(done.shipments) == 2
    shop.undo(done)
    assert shop.rows() == before and shop.broken() == {}


def test_an_older_receipt_is_corrected_while_newer_ones_stay(shop):
    """Откат приёмки снимает с самого нового акта; исправление — ровно с того, который назвали."""
    shop.accept(("КБ7", 20)), shop.tick(days=1), shop.accept(("КБ7", 30))
    first, second = shop.acts("КБ7")
    done = shop.correct(first.grn, "КБ5", 20)
    assert [(act.grn, int(act.net)) for act in shop.acts("КБ7")] == [(first.grn, 0), (second.grn, 30)]
    assert shop.get("КБ7").received_at == second.received_at
    assert _roll_back(shop, second.grn) == 30 and [int(act.net) for act in shop.acts("КБ7")] == [0, 0] and shop.broken() == {}
    shop.undo(done)
    assert [int(act.net) for act in shop.acts("КБ7")] == [20, 0] and shop.broken() == {}


def test_a_rollback_after_the_newest_receipt_was_corrected_takes_the_older_one(shop):
    """Исправлен самый новый акт: в нём штук уже нет, и откат приёмки снимает с предыдущего — не уводит новый в минус."""
    shop.accept(("КБ7", 20)), shop.tick(days=1), shop.accept(("КБ7", 30))
    first, second = shop.acts("КБ7")
    shop.correct(second.grn, "КБ5", 30)
    assert _roll_back(shop, first.grn) == 20
    assert [(int(act.net), int(act.rolled_back), int(act.reassigned)) for act in shop.acts("КБ7")] == [(0, 20, 0), (0, 0, 30)]
    assert [int(act.net) for act in shop.acts("КБ5")] == [30] and shop.broken() == {}


def test_both_copies_of_the_rollback_rule_agree(shop):
    """Правило «откат снимает с самого нового акта» живёт дважды: в домене и в `db_integrity` (он не тянет код приложения)."""
    day = datetime(2026, 12, 1, 9)
    good, older, newer = uuid4(), uuid4(), uuid4()
    stored = [(older, day, Decimal(20)), (newer, day + timedelta(days=1), Decimal(30))]
    acts = tuple(AcceptanceAct(id=act, finished_good_id=good, move_id=uuid4(), grn=str(quantity), quantity=quantity, received_at=when.date(),
                               location="", actor="Кладовщик", created_at=when) for act, when, quantity in stored)
    for rollbacks, corrected, wanted in (
        ([(day + timedelta(days=3), Decimal(20))], [(day + timedelta(days=2), newer, Decimal(30))], [20, 30]),
        ([(day + timedelta(days=3), Decimal(20))], [], [0, 20]),
        ([(day + timedelta(days=3), Decimal(20))], [(day + timedelta(days=4), newer, Decimal(10))], [0, 30]),
        ([(day + timedelta(days=5), Decimal(35))],
         [(day + timedelta(days=2), newer, Decimal(30)), (day + timedelta(days=4), newer, Decimal(-30))], [5, 30]),
    ):
        copy = _rolled_back(stored, rollbacks, corrected)
        rule = roll_back_acts(acts, tuple(rollbacks), tuple(corrected))
        assert [int(copy[older]), int(copy[newer])] == [int(act.rolled_back + act.reassigned) for act in rule] == wanted


# ── Задания цеха и очередь ──────────────────────────────────────────────────────────────────────────────────────


def test_a_kb_that_left_whole_closes_its_running_tasks_and_the_preview_says_so(case):
    shop = case.shop
    task = shop.launch("КБ5", "ПЗ-0101")
    shown = shop.correct(case.wrong, "КБ5", 58, apply=False)
    assert "КБ5 уехала целиком — закроет задания цеха по КБ5: 1 (ПЗ-0101); отмена исправления их не откроет" in shown.warnings
    done = shop.correct(case.wrong, "КБ5", 58)
    [message], [gone] = _shipped_out_messages(shop, "КБ5"), _shipped_out_messages(shop, "КБ7")
    assert message["shipment_id"] == str(case.shipment.id)
    assert message["shipped_at"] == gone["shipped_at"]  # момент отгрузки этой отправки, не исправления
    shop.work_queue()
    assert shop.task(task).status is ProductionStatus.DONE
    back = shop.undo(done)
    assert "Задания цеха по КБ5, закрытые отгрузкой, остаются «Выполнено»: ПЗ-0101 — проверьте, верните в работу" in back.warnings
    shop.work_queue()
    assert shop.task(task).status is ProductionStatus.DONE


def test_jobs_the_wrong_shipment_closed_are_named_and_an_undo_closes_them_again(database):
    """КБ7 от ошибочной отгрузки «уехала целиком», и её задание закрылось. Исправление его не открывает — называет номер:
    иначе «Из производства» снова предложит принять эти 58 шт. Задание вернули в работу, а исправление отменили — КБ7 снова
    уехала целиком, и очередь закрывает его, как при отгрузке; запущенное после отгрузки — нет."""
    case = real_case(*database, ship=False)
    shop = case.shop
    old = shop.launch("КБ7", "ПЗ-0107")
    shipment = shop.ship(case.shipment)
    shop.work_queue()
    assert shop.task(old).status is ProductionStatus.DONE
    words = "Задания цеха по КБ7, закрытые отгрузкой, остаются «Выполнено»: ПЗ-0107 — проверьте, верните в работу"
    assert words in shop.correct(case.wrong, "КБ5", 58, apply=False).warnings
    done = shop.correct(case.wrong, "КБ5", 58)
    assert words in done.warnings
    shop.work_queue()
    assert shop.task(old).status is ProductionStatus.DONE
    # Задание никто не возвращал — закрывать отмене нечего.
    assert not [line for line in shop.undo(done, apply=False).warnings if "снова уехала" in line]
    shop.reopen(old)
    fresh = shop.launch("КБ7", "ПЗ-0108", 58, days_ago=0)
    assert "КБ7 снова уехала целиком — закроет задания цеха по КБ7: 1 (ПЗ-0107)" in shop.undo(done, apply=False).warnings
    assert len(_shipped_out_messages(shop, "КБ7")) == 1  # проверка сообщений не оставляет
    shop.undo(done)
    first, second = _shipped_out_messages(shop, "КБ7")
    # Момент — отгрузки, а не отмены: «Выполнено» встаёт той же датой и тем же временем, что в первый раз.
    assert second["shipment_id"] == first["shipment_id"] == str(shipment.id) and second["shipped_at"] == first["shipped_at"]
    shop.work_queue()
    assert (shop.task(old).status, shop.task(fresh).status) == (ProductionStatus.DONE, ProductionStatus.RUNNING)
    assert shop.task(old).finished_at.date() == shipment.shipped_at and shop.broken() == {}


# ── Отказы ──────────────────────────────────────────────────────────────────────────────────────────────────────


def test_refusals_are_in_words_and_write_nothing(shop):
    shop.register("КБ9", 60, unit="м"), shop.register("КБ5", 5, project="901К.1")
    shop.accept(("КБ7", 10))
    grn = shop.acts("КБ7")[0].grn
    everything = _everything(shop.sessions)
    command = shop.command(grn, "КБ5", 10)
    foreign = shop.get("КБ5", "901К.1").id
    for to, quantity, words in (
        (shop.get("КБ7").id, 10, "выберите другую КБ"), (foreign, 10, "внутри одного проекта"),
        (shop.get("КБ9").id, 10, "количество не переносится"), (command.to_good_id, 11, "По акту .* — 10 шт, а исправить просят 11"),
        (command.to_good_id, 0, "больше нуля"), (command.to_good_id, "2.5", "целым числом"),
    ):
        with pytest.raises(Exception, match=words):
            shop.correct(grn, "КБ5", quantity) if to == command.to_good_id else _raw(shop, command, to, quantity)
    with pytest.raises(CorrectionRefused, match="Укажите причину"):
        shop.correct(grn, "КБ5", 10, reason="  ")
    with pytest.raises(KeyError, match="не найден"):
        shop.correct("FRX.26.999999", "КБ5", 10)
    assert _everything(shop.sessions) == everything


def _raw(shop, command, to, quantity):
    from app.workflows.goods_item_correction import correct
    return correct(replace(command, to_good_id=to, quantity=Decimal(quantity), idempotency_key="raw"), shop.sessions, apply=True)


@pytest.mark.parametrize(("bound", "words"), [
    ("box", "сдача коробки цеха"), ("serial", "с заводскими номерами КБ7 — 1"),
    ("archive", "на 1 шт выданы архивные заводские номера, они остаются у своей КБ — исправить нельзя"),
])
def test_pieces_bound_to_their_kb_in_production_are_refused(shop, bound, words):
    """Сдача коробки, номер изделия и архивный номер привязывают штуки к КБ: одной готовой продукцией их не исправить."""
    shop.accept(("КБ7", 1))
    [act] = shop.acts("КБ7")
    good = shop.get("КБ7")
    rows = {
        "box": ProductionFinishedGoodsReceiptRow(id=uuid4(), source_box_id=uuid4(), finished_good_id=good.id, grn=act.grn,
                                                 quantity=Decimal(1), received_at=shop.clock),
        "serial": ProductionSerialRow(id=uuid4(), serial_number="S-1", task_id=uuid4(), position=1, status="Сдано на ГП",
                                      finished_goods_grn=act.grn),
        "archive": ProductionArchiveItemRow(
            id=uuid4(), finished_good_id=good.id, project=PROJECT, item_index="КБ7", product_designation="КБ7", item_serial=1,
            factory_number=f"FRX.{PROJECT}.КБ7.1", status="Отгружено", reason="Отгружено до заводских номеров", created_at=shop.clock),
    }
    with shop.engine.connect() as connection:  # строка производства без её задания: проверяется только отказ
        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        with Session(bind=connection) as session:
            session.add(rows[bound])
            session.commit()
        connection.commit()
        connection.exec_driver_sql("PRAGMA foreign_keys=ON")
    everything = _everything(shop.sessions)
    with pytest.raises(CorrectionRefused, match=words):
        shop.correct(act.grn, "КБ5", 1)
    assert words in window(act.grn, shop.sessions).blocked and _everything(shop.sessions) == everything


def test_archive_numbers_limit_the_quantity_and_do_not_close_the_receipt(shop):
    """Номера остаются у своей КБ, и столько же изделий должно остаться на ней принятыми; остальные штуки акта — исправить
    можно: окно говорит, сколько и почему не все."""
    shop.accept(("КБ7", 60))
    [act] = shop.acts("КБ7")
    _archive(shop, "КБ7", 2)
    words = "КБ7: на 2 шт выданы архивные заводские номера, они остаются у своей КБ — исправить можно не больше 58 шт"
    seen = window(act.grn, shop.sessions)
    assert (seen.blocked, int(seen.act.net), int(seen.available), seen.available_note) == ("", 60, 58, words)
    with pytest.raises(CorrectionRefused, match=words):
        shop.correct(act.grn, "КБ5", 59)
    shop.correct(act.grn, "КБ5", 58)
    assert (shop.counters("КБ5"), shop.counters("КБ7")) == ((58, 0, 0), (2, 0, 0)) and shop.broken() == {}
    rest = window(act.grn, shop.sessions)  # осталось ровно под номера
    assert (int(rest.available), rest.available_note) == (0, "") and rest.blocked.endswith("исправить нельзя")


def test_an_act_of_a_warehouse_conversion_is_refused(shop):
    """Акт перевода ошибочного прихода (0259) отменяют своей командой: его партии списаны со склада на эту КБ."""
    from app.modules.shipping.infrastructure import FinishedGoodsMisreceiptRow

    shop.accept(("КБ7", 4))
    [act] = shop.acts("КБ7")
    with shop.sessions.begin() as session:
        session.add(FinishedGoodsMisreceiptRow(
            id=uuid4(), version=1, finished_good_id=act.finished_good_id, act_id=act.id, article="A", quantity=Decimal(4), reason="r",
            fingerprint="f", actor="a", actor_id=HEAD.id, created_at=shop.clock))
    with pytest.raises(CorrectionRefused, match="акт перевода ошибочного прихода"):
        shop.correct(act.grn, "КБ5", 4)


def test_the_same_kb_number_of_another_project_in_the_boxes_is_refused(shop):
    """Короба хранят «КБ5 — 3», без проекта: чьи это штуки, по ним не узнать."""
    shop.register("КБ5", 5, project="901К.1"), shop.accept(("КБ5", 3), project="901К.1")
    shop.accept(("КБ7", 6))
    shipment = shop.pack(("КБ7", 6))
    foreign = shop.get("КБ5", "901К.1")
    with shop.sessions.begin() as session:  # общая отправка двух проектов
        line = session.scalar(select(ShipmentLineRow))
        session.add(ShipmentLineRow(
            id=uuid4(), shipment_id=line.shipment_id, finished_good_id=foreign.id, position=1, project="901К.1", item_index="КБ5",
            article="", name="Жгут", requested=Decimal(3), picked=Decimal(0), unit="шт", grn=None))
    shop.correct(shop.acts("КБ7")[0].grn, "КБ5", 6, apply=False)  # раскладки нет — различать нечего
    shop.lay_out(shop.shipment(shipment.id), [{"КБ7": 6}])
    with pytest.raises(CorrectionRefused, match="есть КБ5 проекта 901К.1"):
        shop.correct(shop.acts("КБ7")[0].grn, "КБ5", 6)


def test_more_than_ordered_warns_and_does_not_block(database):
    """Владелец 03.12.2026: пока цех проверяет систему, количества предупреждают, а не запрещают."""
    case = real_case(*database, ordered=60)
    with case.shop.sessions.begin() as session:
        session.scalar(select(FinishedGoodRow).where(FinishedGoodRow.item_index == "КБ5")).ordered = Decimal(40)
    done = case.shop.correct(case.wrong, "КБ5", 58)
    assert done.warnings[0] == "КБ5: принято станет 60 при заказе 40 шт — больше заказа"
    assert case.shop.counters("КБ5") == (60, 60, 60)


# ── Повтор, устаревшее окно, отмена после других действий ───────────────────────────────────────────────────────


def test_the_same_key_writes_once_and_another_body_with_it_is_refused(case):
    shop = case.shop
    done = shop.correct(case.wrong, "КБ5", 58)
    everything = _everything(shop.sessions)
    again = shop.correct(case.wrong, "КБ5", 58)
    assert (again.replayed, again.id, again.target_grn, int(again.target.after.sent)) == (True, done.id, done.target_grn, 60)
    with pytest.raises(CorrectionConflict, match="ключ повтора"):
        shop.correct(case.wrong, "КБ5", 58, reason="другая причина")
    with pytest.raises(CorrectionRefused, match="ключ повтора"):
        shop.correct(case.wrong, "КБ5", 58, key="")
    assert _everything(shop.sessions) == everything


def test_a_preview_older_than_the_data_is_stale(shop):
    shop.accept(("КБ7", 10))
    shipment = shop.pack(("КБ7", 6))
    grn = shop.acts("КБ7")[0].grn
    shown = shop.correct(grn, "КБ5", 10, apply=False)
    changed = shop.lay_out(shipment, [{"КБ7": 4}, {"КБ7": 2}])
    with pytest.raises(CorrectionStale, match="изменились после проверки"):
        shop.correct(grn, "КБ5", 10, token=shown.token)
    assert shop.counters("КБ5") == (0, 0, 0) and shop.shipment(shipment.id) == changed
    shop.correct(grn, "КБ5", 10, token=shop.correct(grn, "КБ5", 10, apply=False).token)
    assert shop.counters("КБ5") == (10, 6, 0)


@pytest.mark.parametrize(("change", "words"), [
    ({"unit": "м"}, "количество не переносится"), ({"project": "901К.1", "project_key": "901К.1"}, "внутри одного проекта"),
])
def test_the_pair_is_checked_again_once_it_is_locked(shop, monkeypatch, change, words):
    """КБ сменили единицу или проект, пока команда ждала замок: проверка пары повторяется по перечитанному."""
    from app.workflows.goods_item_correction import _UnitOfWork

    shop.accept(("КБ7", 10))
    [act] = shop.acts("КБ7")
    real = _UnitOfWork.lock

    def after_somebody(self, projects, good_ids, shipment_ids):
        self.session.execute(update(FinishedGoodRow).where(FinishedGoodRow.item_index == "КБ5").values(**change))
        self.session.expire_all()
        return real(self, projects, good_ids, shipment_ids)

    monkeypatch.setattr(_UnitOfWork, "lock", after_somebody)
    with pytest.raises(CorrectionRefused, match=words):
        shop.correct(act.grn, "КБ5", 10)
    monkeypatch.undo()
    assert shop.counters("КБ7") == (10, 0, 0) and shop.get("КБ5").unit == "шт"


def test_undo_refuses_once_the_pieces_went_on_and_a_correction_back_works(shop):
    shop.accept(("КБ7", 10))
    shipment = shop.pack(("КБ7", 10))
    before = shop.counters("КБ7")
    done = shop.correct(shop.acts("КБ7")[0].grn, "КБ5", 10)
    # Правка, которая строк и коробов не касается, отмене не мешает; отгрузка — мешает.
    shipped = shop.ship(shop.shipment(shipment.id), close=False)
    everything = _everything(shop.sessions)
    with pytest.raises(CorrectionConflict, match="с тех пор стала «Отгружена»"):
        shop.undo(done)
    assert _everything(shop.sessions) == everything
    back = shop.correct(done.target_grn, "КБ7", 10, key="back", reason="всё-таки КБ7")
    assert shop.counters("КБ7") == (10, 10, 10) and shop.counters("КБ5") == (0, 0, 0) and shop.broken() == {}
    assert back.target_grn not in {done.source_grn, done.target_grn} and before == (10, 10, 0)
    # Откатили отгрузку — обратное исправление отменяется, затем и первое.
    current = shop.shipment(shipped.id)
    rollback_shipped(RollbackShippedCommand(current.id, current.version, HEAD, shop.tick(), "не уехала", True), shop.factory())
    with pytest.raises(CorrectionConflict, match="с тех пор стала «Упакована»"):
        shop.undo(back)


def test_undo_survives_an_edit_that_did_not_touch_the_pieces(shop):
    from app.modules.shipping.application import EditHeadCommand, edit_shipment_head

    shop.accept(("КБ7", 10))
    shipment = shop.pack(("КБ7", 10))
    before = shop.rows()
    done = shop.correct(shop.acts("КБ7")[0].grn, "КБ5", 10)
    current = shop.shipment(shipment.id)
    edit_shipment_head(EditHeadCommand(current.id, current.version, STOREKEEPER, shop.tick(), {"note": "звонить заранее"}), shop.factory())
    shop.undo(done)
    after = shop.rows()
    assert after["shipment_lines"] == before["shipment_lines"] and after["finished_goods"] == before["finished_goods"]
    assert shop.shipment(shipment.id).note == "звонить заранее" and shop.broken() == {}


@pytest.mark.parametrize("days", [0, 2])
def test_undo_leaves_the_right_kb_under_its_own_later_receipt(shop, days):
    """До исправления КБ5 не принимали: её ГРН и дата — от исправления. Потом её приняли обычной приёмкой. Отмена снимает
    только исправленное: КБ5 живёт под своей приёмкой, а не без ГРН."""
    shop.accept(("КБ7", 10))
    done = shop.correct(shop.acts("КБ7")[0].grn, "КБ5", 10)
    assert shop.get("КБ5").grn == done.target_grn
    shop.tick(days=days, minutes=1)
    shop.accept(("КБ5", 3))
    own = shop.acts("КБ5")[-1]
    shop.undo(done)
    good = shop.get("КБ5")
    assert (int(good.accepted), good.grn, good.grn_id, good.received_at) == (3, own.grn, own.grn_id, own.received_at)
    assert (good.quality_state, good.quality_basis) == (own.quality_state, own.quality_basis)
    assert [int(act.net) for act in shop.acts("КБ5")] == [0, 3] and shop.broken() == {}


def test_undo_keeps_a_limit_somebody_changed_later(shop):
    shop.accept(("КБ5", 2), ("КБ7", 58))
    shop.pack(("КБ5", 2), ("КБ7", 58))
    done = shop.correct(shop.acts("КБ7")[0].grn, "КБ5", 58)
    with shop.sessions.begin() as session:  # менеджер разрешил КБ5 ещё 5
        row = session.scalar(select(PackPermissionRow).where(PackPermissionRow.item_index == "КБ5"))
        row.quantity, row.version, row.updated_by = Decimal(65), row.version + 1, "Менеджер"
    shop.undo(done)
    assert shop.limits() == {"КБ5": 7, "КБ7": 58}


def test_the_new_act_can_be_rolled_back_like_any_other_and_then_undo_refuses(shop):
    shop.accept(("КБ7", 10))
    done = shop.correct(shop.acts("КБ7")[0].grn, "КБ5", 10)
    with pytest.raises(ShippingConflict, match="уже откачена"):
        rollback_acceptance(RollbackAcceptanceCommand(grn=done.source_grn, reason="r", allowed=True, idempotency_key="k",
                                                      actor=HEAD, now=shop.tick()), shop.factory())
    rollback_acceptance(RollbackAcceptanceCommand(grn=done.target_grn, reason="r", allowed=True, idempotency_key="k",
                                                  actor=HEAD, now=shop.tick()), shop.factory())
    assert shop.counters("КБ5") == (0, 0, 0) and shop.broken() == {}
    with pytest.raises(CorrectionConflict, match="уже не 10, а 0"):
        shop.undo(done)


# ── База держит сама ────────────────────────────────────────────────────────────────────────────────────────────


def test_the_database_refuses_a_correction_that_does_not_add_up(case):
    shop = case.shop
    done = shop.correct(case.wrong, "КБ5", 58)
    with shop.sessions() as session:
        row = session.get(FinishedGoodsItemCorrectionRow, done.id)
        good = {column.name: getattr(row, column.name) for column in row.__table__.columns}
    third = shop.correct(shop.acts("КБ1")[0].grn, "КБ2", 1, key="other")
    with shop.sessions() as session:
        other = session.get(FinishedGoodsItemCorrectionRow, third.id)
        spare = {"to_act_id": other.to_act_id, "to_good_id": other.to_good_id, "quantity": other.quantity,
                 "from_act_id": other.from_act_id, "from_good_id": other.from_good_id}
    for change in (
        {"to_good_id": good["from_good_id"]},  # та же КБ
        {"quantity": Decimal(57)},  # не столько, сколько принял новый акт
        {"quantity": Decimal(0)}, {"reason": "  "}, {"actor": ""}, {"version": 0},
        {"from_act_id": good["to_act_id"]},  # акт чужой КБ
        {"undone_at": shop.clock},  # отмена без кто и почему
        {"id": uuid4()},  # новый акт — у одного исправления
        {**spare, "id": uuid4()},
    ):
        with shop.sessions() as session, pytest.raises(IntegrityError):
            values = {**good, **change}
            if values["id"] == good["id"]:
                session.execute(FinishedGoodsItemCorrectionRow.__table__.update().where(
                    FinishedGoodsItemCorrectionRow.id == good["id"]).values(**change))
            else:
                session.execute(FinishedGoodsItemCorrectionRow.__table__.insert().values(**values))
            session.flush()
    move = {"id": uuid4(), "finished_good_id": good["to_good_id"], "project_key": PROJECT, "item_index": "КБ5", "kind": "reassign",
            "quantity": 1, "from_state": "production", "to_state": "accepted", "actor": "x", "occurred_at": shop.clock, "reason": "r"}
    for change in ({"reason": ""}, {"to_state": "shipped"}, {"from_state": "shipped", "to_state": "production"}):
        with shop.sessions() as session, pytest.raises(IntegrityError):
            session.execute(FinishedGoodMoveRow.__table__.insert().values(**{**move, **change}))


def test_a_discrepancy_that_was_there_is_reported_and_stays_the_same(shop):
    """Чужое расхождение команда не чинит и не увеличивает: показывает и делает своё."""
    shop.accept(("КБ5", 5), ("КБ7", 10))
    shop.pack(("КБ7", 10))
    with shop.sessions.begin() as session:  # «упаковано» КБ5 без отправки — как после ручной правки
        session.scalar(select(FinishedGoodRow).where(FinishedGoodRow.item_index == "КБ5")).shipped = Decimal(1)
    assert shop.broken() == {"goods_packed_mismatch": 1}
    assert goods_lines(goods_report(shop.engine)) == [
        "900К.2 КБ5: «упаковано» 1 (из них до ERP 0), а в отправках набрано 0."]
    done = shop.correct(shop.acts("КБ7")[0].grn, "КБ5", 10)
    assert done.standing == (
        "900К.2 КБ5: «упаковано» и журнал ГП: расходится на 1", "900К.2 КБ5: «упаковано» и набранное в отправках: расходится на 1")
    assert shop.counters("КБ5") == (15, 11, 0) and shop.broken() == {"goods_packed_mismatch": 1}


def test_a_write_that_would_break_the_count_is_rolled_back_whole(case, monkeypatch):
    """Сверка после записи — не украшение: испорти одну строку, и не запишется ничего."""
    from app.modules.shipping.infrastructure import SqlAlchemyItemCorrectionRepository

    shop = case.shop
    everything = _everything(shop.sessions)
    real = SqlAlchemyItemCorrectionRepository.write_shipment

    def spoiled(self, before, after, good_ids, seed):
        real(self, before, after, good_ids, seed)
        line = self.session.scalar(select(ShipmentLineRow).where(ShipmentLineRow.item_index == "КБ1"))
        line.picked = line.picked - 1

    monkeypatch.setattr(SqlAlchemyItemCorrectionRepository, "write_shipment", spoiled)
    with pytest.raises(CorrectionConflict, match="Исправление нарушило бы учёт.*КБ1"):
        shop.correct(case.wrong, "КБ5", 58)
    assert _everything(shop.sessions) == everything


def test_nothing_changes_for_goods_without_corrections(case):
    """Без исправлений акты, лимиты отмены и список отправок — как до 0272."""
    shop = case.shop
    for item in ("КБ5", "КБ7", "КБ1"):
        assert all(act.reassigned == 0 and act.net == act.quantity for act in shop.acts(item))
    with shop.factory() as uow:
        assert uow.corrections.notes_of_shipments([case.shipment.id]) == {}
    with shop.sessions() as session:
        assert session.scalar(select(func.count()).select_from(FinishedGoodsItemCorrectionRow)) == 0
        assert session.scalar(select(GrnCounterRow.last_serial)) == 17
