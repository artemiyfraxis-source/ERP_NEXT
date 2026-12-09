"""«Перевести ошибочный приход в ГП» (08.12.2026): партии склада одного артикула списываются и принимаются в КБ одним
актом ГП. Инварианты — сохранение штук, отказ при резерве / удержании ОТК, атомарность и повтор, единственность
обратной ссылки, версии, аудит по партии, отмена — и ограничения базы, которые их держат."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db_integrity import take_snapshot
from app.main import app
from app.modules.shipping.application import (
    AcceptGoodCommand, ConcurrentShippingUpdate, RollbackAcceptanceCommand, ShippingConflict, accept_good,
    rollback_acceptance,
)
from app.modules.shipping.domain import FinishedGood
from app.modules.shipping.infrastructure import (
    FinishedGoodsActRow, FinishedGoodsMisreceiptLotRow, FinishedGoodsMisreceiptRow, SqlAlchemyShippingUnitOfWork,
)
from app.modules.warehouse.application import (
    MISRECEIPT_RETURN_MESSAGE, ConcurrentWarehouseUpdate, ReturnWriteOffCommand, UndoLastCommand, WriteOffCommand,
    return_writeoff, undo_last_movement, write_off,
)
from app.modules.warehouse.domain import StockLot, WarehouseValidationError
from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseUnitOfWork, WriteOffEntryRow
from app.shared.clock import moscow_now
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow, create_schema
from app.workflows.finished_goods_label import act_label_data
from app.workflows.misreceipt_to_finished import (
    EVENT, LOT_EVENT, RETRY_LATER, ConvertCommand, MisreceiptConflict, MisreceiptRefused, SourceLot, UndoCommand, _answer,
    _run,
    convert, lot_hold, source_batches, undo, window,
)

NOW = datetime(2026, 12, 8, 10, 0)
STOREKEEPER = Actor(id=UUID("20000000-0000-0000-0000-000000000001"), name="Кладовщик", department="Склад")
PROJECT = "35К.М.35"
ARTICLE = "U.FL-R-SMT-1(10)"


@pytest.fixture()
def shop():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)

    @event.listens_for(engine, "connect")
    def _keys(connection, _record):  # PostgreSQL enforces keys; SQLite only with the pragma
        connection.execute("PRAGMA foreign_keys=ON")

    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    yield engine, sessions
    engine.dispose()


def _good(sessions, ordered=350, unit="шт") -> FinishedGood:
    good = FinishedGood.create(project=PROJECT, item_index="КБ1", customer="Заказчик", article="", name="Кабельная сборка U.FL",
                               ordered=Decimal(ordered), unit=unit)
    with SqlAlchemyShippingUnitOfWork(sessions) as uow:
        uow.goods.add(good)
        uow.commit()
    return good


def _lot(sessions, grn: str, quantity, series: str, article=ARTICLE, unit="шт") -> StockLot:
    lot = StockLot.create(warehouse="ЦАР", grn=grn, package="", name="Разъём U.FL", item_type="Разъём", purpose="Склад",
                          unit=unit, quantity=Decimal(quantity), storage_location="", source_receiving_ids=("receipt",),
                          location_as_is=True, article=article, series=series, manufacturer="KAWEEI")
    with SqlAlchemyWarehouseUnitOfWork(sessions) as uow:
        uow.warehouse.add(lot)
        uow.commit()
    return lot


def _get_lot(sessions, lot_id) -> StockLot:
    with SqlAlchemyWarehouseUnitOfWork(sessions) as uow:
        return uow.warehouse.get(lot_id)


def _get_good(sessions, good_id) -> FinishedGood:
    with SqlAlchemyShippingUnitOfWork(sessions) as uow:
        return uow.goods.get(good_id)


def _command(good, lots, key="key-1", note="", quantities=None) -> ConvertCommand:
    quantities = quantities or [lot.balance for lot in lots]
    return ConvertCommand(idempotency_key=key, good_id=good.id, good_version=good.version,
                          lots=tuple(SourceLot(lot.id, lot.version, Decimal(q)) for lot, q in zip(lots, quantities)),
                          note=note, actor=STOREKEEPER, now=NOW)


def _counts(sessions) -> dict:
    with sessions() as session:
        return {table.__tablename__: session.scalar(select(func.count()).select_from(table)) for table in (
            WriteOffEntryRow, FinishedGoodsActRow, FinishedGoodsMisreceiptRow, FinishedGoodsMisreceiptLotRow, AuditEventRow)}


def _integrity(engine) -> dict:
    counts = take_snapshot(engine)["counts"]
    return {key: value for key, value in counts.items()
            if key.startswith("misreceipt") or key in ("finished_goods_acts_mismatch", "lots_reserved_over_balance")
            or key.startswith("fk_orphans:finished_goods_misreceipt")}


def test_lots_are_written_off_and_accepted_as_one_act_with_supplier_batches(shop):
    engine, sessions = shop
    good = _good(sessions)
    first, second = _lot(sessions, "PPM.26.000148", 300, "0921039"), _lot(sessions, "PPM.26.000149", 550, "1105045-0820-01")

    result = convert(_command(good, [first, second], quantities=[300, 50], note="приняли материалом"), sessions)

    assert (result.grn, result.quantity, result.project, result.item_index) == ("FRX.26.000001", Decimal(350), PROJECT, "КБ1")
    assert _get_good(sessions, good.id).accepted == Decimal(350)
    assert _get_lot(sessions, first.id).balance == 0 and _get_lot(sessions, second.id).balance == Decimal(500)
    with sessions() as session:
        act = session.get(FinishedGoodsActRow, result.act_id)
        assert act.quantity == Decimal(350) and act.quality_state == "RELEASED"
        assert "PPM.26.000148" in act.quality_basis and "0921039" in act.quality_basis
        entries = session.scalars(select(WriteOffEntryRow).order_by(WriteOffEntryRow.grn)).all()
        assert [(e.grn, e.kind, e.quantity, e.purpose) for e in entries] == [
            ("PPM.26.000148", "writeoff", Decimal(300), PROJECT), ("PPM.26.000149", "writeoff", Decimal(50), PROJECT)]
        assert all(e.reason == f"Ошибочный приход → ГП {PROJECT} КБ1, акт FRX.26.000001: приняли материалом" for e in entries)
        assert {e.source_key for e in entries} == {f"misreceipt:{result.id}:{first.id}", f"misreceipt:{result.id}:{second.id}"}
        lines = session.scalars(select(FinishedGoodsMisreceiptLotRow).order_by(FinishedGoodsMisreceiptLotRow.position)).all()
        assert [(line.grn, line.series, line.quantity) for line in lines] == [
            ("PPM.26.000148", "0921039", Decimal(300)), ("PPM.26.000149", "1105045-0820-01", Decimal(50))]
        events = session.scalars(select(AuditEventRow).where(AuditEventRow.event_type.in_((EVENT, LOT_EVENT)))).all()
        assert sorted(row.event_type for row in events) == sorted([EVENT, LOT_EVENT, LOT_EVENT])
        assert {row.aggregate_id for row in events if row.event_type == LOT_EVENT} == {first.id, second.id}
        assert all(row.details["act_grn"] == "FRX.26.000001" for row in events)
    label = act_label_data(sessions, "FRX.26.000001")
    assert label.data.manufacturer_batch == "0921039, 1105045-0820-01" and label.data.quantity == "350"
    shown = window(first.id, PROJECT, sessions)
    assert shown["conversions"][0]["act_grn"] == "FRX.26.000001" and shown["conversions"][0]["lots"] == 2
    assert all(value == 0 for value in _integrity(engine).values()), _integrity(engine)


def test_same_request_twice_writes_once_and_other_body_with_the_key_is_refused(shop):
    _, sessions = shop
    good = _good(sessions)
    lot = _lot(sessions, "PPM.26.000148", 100, "0921039")
    command = _command(good, [lot])
    first = convert(command, sessions)
    before = _counts(sessions)
    again = convert(command, sessions)
    assert again.replayed and (again.id, again.grn, again.quantity) == (first.id, first.grn, first.quantity)
    assert _counts(sessions) == before
    with pytest.raises(MisreceiptConflict):
        convert(_command(good, [lot], quantities=[50]), sessions)
    assert _counts(sessions) == before


@pytest.mark.parametrize("case,error,text", [
    ("reserved", MisreceiptRefused, "в резерве"),
    ("article", MisreceiptRefused, "Партии разных артикулов"),
    ("unit", MisreceiptRefused, "количество не переносится"),
    ("over_lot", MisreceiptRefused, "остаток 100"),
    ("over_kb", MisreceiptRefused, "ждёт ещё 150"),
    ("lot_version", ConcurrentWarehouseUpdate, "изменилась"),
    ("good_version", ConcurrentShippingUpdate, "изменилась"),
    ("twice", MisreceiptRefused, "дважды"),
])
def test_refusals_write_nothing(shop, case, error, text):
    engine, sessions = shop
    good = _good(sessions, ordered=150)
    lot = _lot(sessions, "PPM.26.000148", 100, "0921039")
    other = _lot(sessions, "PPM.26.000150", 40, "0921040",
                 article="U.FL-LP-040" if case == "article" else ARTICLE, unit="м" if case == "unit" else "шт")
    lots, quantities = [lot, other], [100, 40]
    if case == "reserved":
        with SqlAlchemyWarehouseUnitOfWork(sessions) as uow:
            uow.warehouse.add(_get_lot(sessions, lot.id).reserve(Decimal(5)))
            uow.commit()
        lots[0] = _get_lot(sessions, lot.id)
        quantities = [90, 40]
    if case == "over_lot":
        quantities = [101, 40]
    if case == "over_kb":
        extra = _lot(sessions, "PPM.26.000151", 20, "0921041")
        lots, quantities = [lot, other, extra], [100, 40, 20]
    if case == "lot_version":
        lots[0] = replace(lot, version=lot.version + 1)
    command = _command(good, lots, quantities=quantities)
    if case == "good_version":
        command = replace(command, good_version=good.version + 1)
    if case == "twice":
        command = replace(command, lots=command.lots + command.lots[:1])
    before = _counts(sessions)
    with pytest.raises(error, match=text):
        convert(command, sessions)
    assert _counts(sessions) == before
    assert _get_good(sessions, good.id).accepted == 0 and _get_lot(sessions, other.id).written_off == 0


@pytest.mark.parametrize("state,text", [("IQH", "входного контроля"), ("QTN", "карантине"), ("REJECTED", "забракована")])
def test_quality_hold_and_customer_material_are_refused_in_words(state, text):
    lot = StockLot.create(warehouse="ЦАР", grn="PPM.26.000200", package="", name="Разъём", item_type="Разъём", purpose="Склад",
                          unit="шт", quantity=Decimal(10), storage_location="", source_receiving_ids=("r",), location_as_is=True)
    held = replace(lot, grn_contract_version=1, grn_category="PPM", quality_state=state)
    assert text in lot_hold(held) and "сначала решение ОТК" in lot_hold(held)
    assert "давальческий" in lot_hold(replace(held, grn_category="CSM", quality_state="RELEASED"))
    assert lot_hold(replace(held, quality_state="RELEASED")) == ""
    assert lot_hold(lot) == ""  # historical stock keeps its policy


def test_undo_returns_exactly_the_lots_and_puts_the_act_back_once(shop):
    engine, sessions = shop
    good = _good(sessions)
    first, second = _lot(sessions, "PPM.26.000148", 300, "0921039"), _lot(sessions, "PPM.26.000149", 80, "1105045")
    done = convert(_command(good, [first, second], quantities=[300, 50]), sessions)

    command = UndoCommand(done.id, done.version, "не та КБ", STOREKEEPER, NOW + timedelta(minutes=5))
    result = undo(command, sessions)
    assert result.version == 2
    assert _get_lot(sessions, first.id).balance == Decimal(300) and _get_lot(sessions, second.id).balance == Decimal(80)
    assert _get_good(sessions, good.id).accepted == 0
    with sessions() as session:
        head = session.get(FinishedGoodsMisreceiptRow, done.id)
        assert head.undone_by == STOREKEEPER.name and head.undo_reason == "не та КБ"
        lines = session.scalars(select(FinishedGoodsMisreceiptLotRow)).all()
        returns = {row.id: row for row in session.scalars(select(WriteOffEntryRow).where(WriteOffEntryRow.kind == "return"))}
        assert all(returns[line.return_id].quantity == line.quantity and returns[line.return_id].lot_id == line.lot_id
                   for line in lines)
        assert all(row.reason.startswith("Возврат: отмена перевода в ГП") for row in returns.values())
    assert all(value == 0 for value in _integrity(engine).values()), _integrity(engine)
    before = _counts(sessions)
    assert undo(command, sessions).replayed and _counts(sessions) == before
    with pytest.raises(MisreceiptConflict, match="уже отменён"):
        undo(replace(command, reason="другая причина"), sessions)
    # The lots are free again: a new conversion (another key) takes them.
    again = convert(_command(_get_good(sessions, good.id), [_get_lot(sessions, first.id)], key="key-2"), sessions)
    assert again.grn == "FRX.26.000002"


def test_undo_is_refused_after_a_later_acceptance_of_the_kb(shop):
    _, sessions = shop
    good = _good(sessions, ordered=500)
    lot = _lot(sessions, "PPM.26.000148", 100, "0921039")
    done = convert(_command(good, [lot]), sessions)
    current = _get_good(sessions, good.id)
    accept_good(AcceptGoodCommand(good_id=good.id, expected_version=current.version, quantity=Decimal(10),
                                  received_at=NOW.date(), actor=STOREKEEPER, now=NOW), SqlAlchemyShippingUnitOfWork(sessions))
    before = _counts(sessions)
    with pytest.raises(ShippingConflict, match="сначала откатите её"):
        undo(UndoCommand(done.id, done.version, "ошибка", STOREKEEPER, NOW), sessions)
    assert _counts(sessions) == before and _get_lot(sessions, lot.id).balance == 0


def test_converted_pieces_cannot_leave_through_other_doors(shop):
    _, sessions = shop
    good = _good(sessions)
    lot = _lot(sessions, "PPM.26.000148", 120, "0921039")
    done = convert(_command(good, [lot], quantities=[100]), sessions)
    current = _get_lot(sessions, lot.id)
    with pytest.raises(WarehouseValidationError, match="переведены в готовую продукцию"):
        return_writeoff(ReturnWriteOffCommand(lot_id=lot.id, expected_version=current.version, quantity=Decimal(1),
                                              source=PROJECT, reason="Возврат", actor=STOREKEEPER, now=NOW),
                        SqlAlchemyWarehouseUnitOfWork(sessions))
    assert MISRECEIPT_RETURN_MESSAGE.startswith("Эти штуки")
    with pytest.raises(WarehouseValidationError, match="«Отменить перевод» в окне «В готовую продукцию…»"):
        undo_last_movement(UndoLastCommand(lot_id=lot.id, expected_version=current.version, actor=STOREKEEPER,
                                           now=NOW + timedelta(minutes=1)), SqlAlchemyWarehouseUnitOfWork(sessions))
    with pytest.raises(ShippingConflict, match="«Отменить перевод» в окне «В готовую продукцию…»"):
        rollback_acceptance(RollbackAcceptanceCommand(grn=done.grn, reason="ошибка", allowed=True, idempotency_key="k",
                                                      actor=STOREKEEPER, now=NOW), SqlAlchemyShippingUnitOfWork(sessions))
    assert _get_lot(sessions, lot.id).balance == Decimal(20) and _get_good(sessions, good.id).accepted == Decimal(100)


def test_database_keeps_link_quantities_equal_to_journal_and_act(shop):
    _, sessions = shop
    good = _good(sessions)
    lot = _lot(sessions, "PPM.26.000148", 100, "0921039")
    done = convert(_command(good, [lot]), sessions)
    with sessions() as session:
        line = session.scalar(select(FinishedGoodsMisreceiptLotRow))
        head = session.get(FinishedGoodsMisreceiptRow, done.id)
        writeoff_id, lot_id, act_id = line.writeoff_id, line.lot_id, head.act_id

    def refused(row):
        with sessions() as session:
            session.add(row)
            with pytest.raises(IntegrityError):
                session.flush()

    base = dict(misreceipt_id=done.id, lot_id=lot_id, position=2, grn="PPM.26.000148", series="", writeoff_id=writeoff_id)
    refused(FinishedGoodsMisreceiptLotRow(id=uuid4(), **{**base, "quantity": Decimal(99)}))  # ≠ journal quantity
    refused(FinishedGoodsMisreceiptLotRow(id=uuid4(), **{**base, "quantity": Decimal(100)}))  # writeoff linked twice
    head_base = dict(version=1, finished_good_id=good.id, article=ARTICLE, reason="r", fingerprint="f",
                     actor="a", actor_id=uuid4(), created_at=NOW)
    refused(FinishedGoodsMisreceiptRow(id=uuid4(), act_id=act_id, quantity=Decimal(99), **head_base))  # ≠ act quantity
    refused(FinishedGoodsMisreceiptRow(id=uuid4(), act_id=act_id, quantity=Decimal(100), **head_base))  # act linked twice
    with sessions() as session:
        row = session.get(FinishedGoodsMisreceiptRow, done.id)
        row.undone_at, row.version = NOW, 2  # an undo without who and why
        with pytest.raises(IntegrityError):
            session.flush()


def _attempt(sessions, row) -> bool:
    """True — the row was accepted by the database (then rolled back), False — refused."""
    with sessions() as session:
        session.add(row)
        try:
            session.flush()
            accepted = True
        except IntegrityError:
            accepted = False
        session.rollback()
    return accepted


def test_composite_keys_alone_hold_link_quantities_to_journal_and_act(shop):
    """Each refused row breaks ONLY one composite foreign key — no UNIQUE, CHECK or plain key; the same row with the
    matching quantity is accepted, so it is the composite key that refuses it."""
    _, sessions = shop
    good = _good(sessions, ordered=500)
    first = _lot(sessions, "PPM.26.000148", 120, "0921039")
    second = _lot(sessions, "PPM.26.000149", 50, "1105045")
    convert(_command(good, [first], quantities=[100], key="a"), sessions)
    other_head = convert(_command(_get_good(sessions, good.id), [second], key="b"), sessions)
    # Another write-off and a return of the first lot, outside any conversion: other ids, other quantities.
    write_off(WriteOffCommand(lot_id=first.id, expected_version=_get_lot(sessions, first.id).version, quantity=Decimal(5),
                              purpose=PROJECT, reason="", actor=STOREKEEPER, now=NOW), SqlAlchemyWarehouseUnitOfWork(sessions))
    return_writeoff(ReturnWriteOffCommand(lot_id=first.id, expected_version=_get_lot(sessions, first.id).version,
                                          quantity=Decimal(3), source=PROJECT, reason="Возврат", actor=STOREKEEPER, now=NOW),
                    SqlAlchemyWarehouseUnitOfWork(sessions))
    # An ordinary acceptance act of the КБ, linked to no conversion.
    current = _get_good(sessions, good.id)
    accept_good(AcceptGoodCommand(good_id=good.id, expected_version=current.version, quantity=Decimal(7),
                                  received_at=NOW.date(), actor=STOREKEEPER, now=NOW), SqlAlchemyShippingUnitOfWork(sessions))
    with sessions() as session:
        other_writeoff = session.scalar(select(WriteOffEntryRow.id).where(
            WriteOffEntryRow.lot_id == first.id, WriteOffEntryRow.kind == "writeoff", WriteOffEntryRow.quantity == Decimal(5)))
        other_return = session.scalar(select(WriteOffEntryRow.id).where(
            WriteOffEntryRow.lot_id == first.id, WriteOffEntryRow.kind == "return", WriteOffEntryRow.quantity == Decimal(3)))
        free_act = session.scalar(select(FinishedGoodsActRow.id).where(FinishedGoodsActRow.quantity == Decimal(7)))
    assert other_writeoff and other_return and free_act

    def line(quantity, return_id=None):
        return FinishedGoodsMisreceiptLotRow(id=uuid4(), misreceipt_id=other_head.id, lot_id=first.id, position=9,
                                             grn="PPM.26.000148", series="", quantity=Decimal(quantity),
                                             writeoff_id=other_writeoff, return_id=return_id)

    assert not _attempt(sessions, line(99))  # fk_finished_goods_misreceipt_lots_writeoff only
    assert _attempt(sessions, line(5))
    assert not _attempt(sessions, line(5, return_id=other_return))  # fk_finished_goods_misreceipt_lots_return only

    def head(quantity):
        return FinishedGoodsMisreceiptRow(id=uuid4(), version=1, finished_good_id=good.id, act_id=free_act, article=ARTICLE,
                                          quantity=Decimal(quantity), reason="r", fingerprint="f", actor="a",
                                          actor_id=uuid4(), created_at=NOW)

    assert not _attempt(sessions, head(99))  # fk_finished_goods_misreceipts_act only
    assert _attempt(sessions, head(7))


def test_lots_are_written_off_in_id_order_and_keep_the_operators_order_and_quantities(shop):
    """Lock order is the lots' id order whatever the request order (no deadlock between two conversions sharing lots);
    each lot keeps exactly the quantity and the place the storekeeper gave it."""
    _, sessions = shop
    good = _good(sessions)
    lots = [_lot(sessions, f"PPM.26.0001{n}", 10 + n, f"S{n}") for n in range(50, 54)]
    request = list(reversed(lots))
    quantities = [Decimal(n) for n in (1, 2, 3, 4)]
    done = convert(_command(good, request, quantities=quantities), sessions)
    with sessions() as session:
        written = [str(UUID(row)) if isinstance(row, str) else str(row) for row in session.scalars(text(
            "SELECT lot_id FROM warehouse_writeoffs ORDER BY rowid"))]  # SQLite: insertion order
        lines = session.scalars(select(FinishedGoodsMisreceiptLotRow).where(
            FinishedGoodsMisreceiptLotRow.misreceipt_id == done.id).order_by(FinishedGoodsMisreceiptLotRow.position)).all()
    assert written == sorted(str(lot.id) for lot in lots)
    assert [(str(line.lot_id), line.quantity) for line in lines] == [(str(lot.id), q) for lot, q in zip(request, quantities)]
    assert [line.position for line in lines] == [1, 2, 3, 4]


def test_replay_after_undo_answers_with_the_undone_state(shop):
    _, sessions = shop
    good = _good(sessions)
    lot = _lot(sessions, "PPM.26.000148", 100, "0921039")
    command = _command(good, [lot])
    done = convert(command, sessions)
    undo(UndoCommand(done.id, done.version, "не та КБ", STOREKEEPER, NOW), sessions)
    again = convert(command, sessions)
    assert again.replayed and again.undone and again.version == 2


def test_integrity_sees_an_undone_mark_without_the_act_rolled_back(shop):
    engine, sessions = shop
    good = _good(sessions)
    lot = _lot(sessions, "PPM.26.000148", 100, "0921039")
    done = convert(_command(good, [lot]), sessions)
    assert _integrity(engine)["misreceipt_undone_net_mismatch"] == 0
    with sessions.begin() as session:  # a hand edit: «отменён» without the rollback of the act
        row = session.get(FinishedGoodsMisreceiptRow, done.id)
        row.undone_at, row.undone_by, row.undone_by_id, row.undo_reason, row.version = NOW, "x", uuid4(), "x", 2
    assert _integrity(engine)["misreceipt_undone_net_mismatch"] == 1


def test_deadlock_and_serialization_failures_answer_409_retry():
    import json
    from sqlalchemy.exc import OperationalError

    for state in ("40P01", "40001"):
        class Retry(Exception):
            sqlstate = state

        def fail():
            raise OperationalError("UPDATE warehouse_lots", {}, Retry())

        answer = _answer(lambda: _run(fail))
        assert answer.status_code == 409
        assert json.loads(answer.body) == {"detail": RETRY_LATER, "code": "stale"}


def test_source_batches_on_the_label_stay_short():
    rows = [{"series": f"S{n}"} for n in range(22)] + [{"series": "S1"}, {"series": ""}]
    assert source_batches(rows) == "S0, S1 и ещё 20"
    assert source_batches(rows[:3]) == "S0, S1, S2" and source_batches([]) == ""


# ── HTTP ────────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.fixture()
def api(shop):
    _, sessions = shop
    app.state.shipping_uow_factory = lambda: SqlAlchemyShippingUnitOfWork(sessions)
    app.dependency_overrides[moscow_now] = lambda: NOW
    yield TestClient(app), sessions
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(moscow_now, None)
    del app.state.shipping_uow_factory


def _as(permissions, roles=frozenset({"staff"})):
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=STOREKEEPER, email="store@example.test", roles=roles, permissions=permissions)


def test_http_needs_both_sections_and_answers_in_words(api):
    client, sessions = api
    good = _good(sessions)
    lot = _lot(sessions, "PPM.26.000148", 100, "0921039")
    body = {"good_id": str(good.id), "good_version": good.version,
            "lots": [{"lot_id": str(lot.id), "version": lot.version, "quantity": "100"}]}
    _as({"warehouse": "edit"})
    denied = client.post("/api/stock/to-finished", json=body, headers={"Idempotency-Key": "k1"})
    assert denied.status_code == 403 and "Отгрузка — склад" in denied.json()["detail"]
    hidden = client.get(f"/api/stock/to-finished/lots/{lot.id}", params={"project": PROJECT})
    assert hidden.status_code == 403 and "Отгрузка — склад" in hidden.json()["detail"]
    _as({"warehouse": "edit", "shipping_goods": "edit"})
    shown = client.get(f"/api/stock/to-finished/lots/{lot.id}", params={"project": " 35к.м.35 "})
    assert shown.status_code == 200 and shown.json()["goods"][0]["waiting"] == "350" and PROJECT in shown.json()["projects"]
    assert shown.json()["project"] == PROJECT and shown.json()["project_found"] is True
    assert shown.json()["can_convert"] is True and shown.json()["can_undo"] is False
    missing = client.get(f"/api/stock/to-finished/lots/{lot.id}", params={"project": "999К.1"}).json()
    assert missing["project_found"] is False and missing["goods"] == []
    over = client.post("/api/stock/to-finished", json={**body, "lots": [{**body["lots"][0], "quantity": "101"}]},
                       headers={"Idempotency-Key": "k0"})
    assert over.status_code == 422 and "остаток 100" in over.json()["detail"]
    done = client.post("/api/stock/to-finished", json=body, headers={"Idempotency-Key": "k1"})
    assert done.status_code == 200, done.text
    assert done.json()["grn"] == "FRX.26.000001" and done.json()["quantity"] == "100"
    again = client.post("/api/stock/to-finished", json=body, headers={"Idempotency-Key": "k1"})
    assert again.status_code == 200 and again.json()["replayed"] is True
    stale = client.post("/api/stock/to-finished", json=body, headers={"Idempotency-Key": "k2"})
    assert stale.status_code == 409 and stale.json()["code"] == "stale"  # versions of the window are old: reload helps
    url = f"/api/stock/to-finished/{done.json()['id']}/undo"
    refused = client.post(url, json={"version": 1, "reason": "ошибка"})
    assert refused.status_code == 403 and "руководитель" in refused.json()["detail"]
    _as({"warehouse": "edit", "shipping_goods": "edit"}, roles=frozenset({"admin"}))
    assert client.get(f"/api/stock/to-finished/lots/{lot.id}").json()["can_undo"] is True
    undone = client.post(url, json={"version": 1, "reason": "ошибка"})
    assert undone.status_code == 200 and undone.json()["version"] == 2 and undone.json()["undone"] is True
    replay = client.post("/api/stock/to-finished", json=body, headers={"Idempotency-Key": "k1"})
    assert replay.status_code == 200 and replay.json()["replayed"] is True and replay.json()["undone"] is True


@pytest.mark.parametrize("quantity", ["0", "-5", "0.0000001"])
def test_http_refuses_zero_negative_and_too_fine_quantities(api, quantity):
    client, sessions = api
    good = _good(sessions)
    lot = _lot(sessions, "PPM.26.000148", 100, "0921039")
    _as({"warehouse": "edit", "shipping_goods": "edit"})
    before = _counts(sessions)
    answer = client.post("/api/stock/to-finished", headers={"Idempotency-Key": f"q{quantity}"}, json={
        "good_id": str(good.id), "good_version": good.version,
        "lots": [{"lot_id": str(lot.id), "version": lot.version, "quantity": quantity}]})
    assert answer.status_code == 422 and _counts(sessions) == before


def test_http_undo_after_a_later_acceptance_is_409_in_words(api):
    client, sessions = api
    good = _good(sessions, ordered=500)
    lot = _lot(sessions, "PPM.26.000148", 100, "0921039")
    _as({"warehouse": "edit", "shipping_goods": "edit"}, roles=frozenset({"admin"}))
    done = client.post("/api/stock/to-finished", headers={"Idempotency-Key": "k"}, json={
        "good_id": str(good.id), "good_version": good.version,
        "lots": [{"lot_id": str(lot.id), "version": lot.version, "quantity": "100"}]}).json()
    current = _get_good(sessions, good.id)
    accept_good(AcceptGoodCommand(good_id=good.id, expected_version=current.version, quantity=Decimal(10),
                                  received_at=NOW.date(), actor=STOREKEEPER, now=NOW), SqlAlchemyShippingUnitOfWork(sessions))
    before = _counts(sessions)
    answer = client.post(f"/api/stock/to-finished/{done['id']}/undo", json={"version": done["version"], "reason": "ошибка"})
    assert answer.status_code == 409 and "сначала откатите её" in answer.json()["detail"]
    assert "code" not in answer.json()  # a refusal on the merits: reloading the window does not help
    assert _counts(sessions) == before
