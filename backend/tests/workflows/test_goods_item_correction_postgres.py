"""«Исправить позицию» на PostgreSQL: тот же случай 22.12.2026 с ключами, которые проверяются при COMMIT (как на сервере),
и две сессии сразу — два исправления одного акта, исправление и его отмена против отката отгрузки (кто первый — в обе
стороны), исправление против правки коробов; миграция
0272 вверх и вниз. Своя схема в loopback-базе erp_stock_test (CI, migrations-pg); без ERP_TEST_POSTGRES_URL пропускается."""

from __future__ import annotations

import importlib
import os
import threading
from datetime import UTC, date, datetime
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm.exc import StaleDataError
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

import app.main  # noqa: F401 — вся схема
from app.db_integrity import goods_lines, goods_report
from app.modules.shipping.application import (
    ConcurrentShippingUpdate, LayOutCommand, RollbackShippedCommand, ShippingConflict, lay_out_shipment, rollback_shipped,
)
from app.modules.shipping.domain import ShipmentStatus, ShippingValidationError
from app.modules.shipping.infrastructure import (
    FinishedGoodMoveRow, FinishedGoodRow, FinishedGoodsActRow, FinishedGoodsItemCorrectionRow, SqlAlchemyShippingUnitOfWork,
)
from app.shared.clock import SHOP_TZ
from app.shared.persistence import create_schema
from app.workflows import goods_item_correction
from app.workflows.goods_item_correction import CorrectionConflict, UndoCommand, correct, undo, window
from app.workflows.production_registry_api import _goods_by_kb
from tests.migrations.check_seeded_downgrade import evidence
from tests.workflows import item_correction_case
from tests.workflows.item_correction_case import HEAD, STOREKEEPER, real_case

# Как `migrations/env.py` после каждого обновления сервера: внешние ключи проверяются при COMMIT.
_DEFER = """
    SELECT format('ALTER TABLE %I.%I ALTER CONSTRAINT %I DEFERRABLE INITIALLY DEFERRED', n.nspname, t.relname, c.conname)
    FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace
    WHERE c.contype = 'f' AND n.nspname = current_schema()
"""


@pytest.fixture()
def database():
    """Своя пустая схема в loopback-базе erp_stock_test; после теста удаляется."""
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (item corrections not verified on PostgreSQL)")
    url = make_url(raw)
    if url.host not in {"localhost", "127.0.0.1", "::1"} or url.database != "erp_stock_test" or url.query:
        pytest.fail("PostgreSQL tests require loopback database erp_stock_test without URL options")
    url = url.set(drivername="postgresql+psycopg")
    schema = f"erp_item_correction_{uuid4().hex}"
    options = "-cstatement_timeout=30000 -clock_timeout=20000"
    admin = create_engine(url, poolclass=NullPool)
    engine = create_engine(url, poolclass=NullPool, connect_args={"options": f"{options} -csearch_path={schema}"})
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    try:
        create_schema(engine)
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


@pytest.fixture()
def case(database, monkeypatch):
    with database.begin() as connection:
        for statement in connection.execute(text(_DEFER)).scalars().all():
            connection.execute(text(statement))
    # Время сервера — время цеха, с поясом (`shop_now`); сам PostgreSQL отдаёт его в своём поясе.
    monkeypatch.setattr(item_correction_case, "DAY", item_correction_case.DAY.replace(tzinfo=SHOP_TZ))
    return real_case(database, sessionmaker(bind=database, expire_on_commit=False, class_=Session))


def _together(*actions) -> list[object]:
    """Все действия разом, каждое в своём потоке и своей сессии: результат или исключение — по порядку."""
    barrier, results = threading.Barrier(len(actions)), [None] * len(actions)

    def go(index, action):
        barrier.wait(10)
        try:
            results[index] = action()
        except Exception as error:  # noqa: BLE001 — исход проверяет тест
            results[index] = error

    threads = [threading.Thread(target=go, args=(index, action)) for index, action in enumerate(actions)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert not any(thread.is_alive() for thread in threads)
    return results


def _consistent(shop) -> None:
    assert shop.broken() == {} and goods_lines(goods_report(shop.engine)) == []


def test_check_apply_undo_apply_on_postgresql(case):
    """Порядок репетиции на копии: проверка, запись, отмена, запись — и строки после отмены те же, что до."""
    shop = case.shop
    before, counts, limits = shop.rows(), shop.counts(), shop.limit_rows("КБ5", "КБ7")
    shown = shop.correct(case.wrong, "КБ5", 58, apply=False)
    assert shop.rows() == before and shop.counts() == counts
    done = shop.correct(case.wrong, "КБ5", 58, token=shown.token)
    assert (shop.counters("КБ5"), shop.counters("КБ7")) == ((60, 60, 60), (2, 2, 2))
    boxes = shop.boxes(case.shipment.id)
    assert [boxes[place].get("КБ5") for place in (5, 6, 7, 8)] == [15, 15, 14, 14] and "КБ7" not in boxes[5]
    _consistent(shop)
    # Чтения экранов на этой же базе: запись в окне отправки, у актов и дата отгрузки в реестре изделий.
    with shop.factory() as uow:
        [note] = uow.corrections.notes_of_shipments([case.shipment.id])[case.shipment.id]
    assert (note.text, note.to_grn) == ("КБ7 → КБ5, 58 шт", done.target_grn)
    assert [item.id for item in window(done.target_grn, shop.sessions).notes] == [note.id]
    with shop.sessions() as session:
        shipped = {entry["row"].item_index: entry["shipped"] for entry in _goods_by_kb(session).values()}
    assert shipped["КБ5"] == shipped["КБ1"]
    shop.undo(done)
    assert shop.rows() == before
    # Разрешения упаковки — по полям: сколько, кто и когда — прежние, версия +1 за исправление и +1 за отмену.
    assert shop.limit_rows("КБ5", "КБ7") == {item: {**row, "version": row["version"] + 2} for item, row in limits.items()}
    _consistent(shop)
    again = shop.correct(case.wrong, "КБ5", 58, key="again")
    assert (shop.counters("КБ5"), shop.counters("КБ7")) == ((60, 60, 60), (2, 2, 2)) and again.target_grn != done.target_grn
    assert shop.shipment(case.shipment.id).status is ShipmentStatus.CLOSED
    _consistent(shop)


def test_two_people_correct_one_receipt_at_once_and_it_happens_once(case):
    shop = case.shop
    one, two = shop.command(case.wrong, "КБ5", 58, key="one"), shop.command(case.wrong, "КБ5", 58, key="two")
    results = _together(lambda: correct(one, shop.sessions, apply=True), lambda: correct(two, shop.sessions, apply=True))
    done = [item for item in results if not isinstance(item, Exception)]
    [refused] = [item for item in results if isinstance(item, Exception)]
    assert len(done) == 1 and isinstance(refused, (ShippingValidationError, ConcurrentShippingUpdate, ShippingConflict)), refused
    assert (shop.counters("КБ5"), shop.counters("КБ7")) == ((60, 60, 60), (2, 2, 2))
    with shop.sessions() as session:
        assert len(session.scalars(select(FinishedGoodsItemCorrectionRow)).all()) == 1
    _consistent(shop)


def test_one_click_sent_twice_is_one_correction(case):
    """Тот же ключ повтора двумя запросами сразу: второй ждёт первого и отдаёт его же исправление."""
    shop = case.shop
    command = shop.command(case.wrong, "КБ5", 58, key="click")
    results = _together(lambda: correct(command, shop.sessions, apply=True), lambda: correct(command, shop.sessions, apply=True))
    assert [type(item).__name__ for item in results] == ["CorrectionResult"] * 2, results
    assert sorted(item.replayed for item in results) == [False, True] and len({item.id for item in results}) == 1
    assert shop.counters("КБ5") == (60, 60, 60)
    _consistent(shop)


def _after_another(first, second, reached: threading.Event, release: threading.Event) -> list[object]:
    """Первое действие держит свою транзакцию (`reached`), второе начинается и ждёт его замок, затем первое записывает:
    результат или исключение каждого — кто первый, решает тест, а не случай."""
    results: list[object] = [None, None]

    def go(index, action):
        try:
            results[index] = action()
        except Exception as error:  # noqa: BLE001 — исход проверяет тест
            results[index] = error

    one, two = (threading.Thread(target=go, args=(index, action)) for index, action in enumerate((first, second)))
    one.start()
    assert reached.wait(20)
    two.start()
    two.join(1.5)
    assert two.is_alive(), results  # ждёт, а не пишет поверх
    release.set()
    one.join(60), two.join(60)
    assert not one.is_alive() and not two.is_alive()
    return results


def _corrected(shop, shipment_id, status: ShipmentStatus) -> None:
    """Исправление записано один раз; уехало ли — по статусу отправки."""
    gone = status is ShipmentStatus.CLOSED
    assert shop.shipment(shipment_id).status is status
    assert (shop.counters("КБ5"), shop.counters("КБ7")) == ((60, 60, 60 if gone else 0), (2, 2, 2 if gone else 0))
    assert {item: line[:2] for item, line in shop.lines(shipment_id, "КБ5", "КБ7").items()} == {"КБ5": (60, 60), "КБ7": (2, 2)}
    assert [shop.boxes(shipment_id)[place].get("КБ5") for place in (5, 6, 7, 8)] == [15, 15, 14, 14]
    with shop.sessions() as session:
        assert len(session.scalars(select(FinishedGoodsItemCorrectionRow)).all()) == 1
    _consistent(shop)


def _hold_under_locks(monkeypatch) -> tuple[threading.Event, threading.Event]:
    """Команда исправления или отмены останавливается, когда уже держит КБ и отправку, но ещё ничего не записала."""
    reached, release = threading.Event(), threading.Event()
    real = goods_item_correction.discrepancies

    def held(*args):
        if not reached.is_set():
            reached.set()
            release.wait(20)
        return real(*args)

    monkeypatch.setattr(goods_item_correction, "discrepancies", held)
    return reached, release


def _holding_commit(sessions, reached: threading.Event, release: threading.Event) -> SqlAlchemyShippingUnitOfWork:
    """Единица работы отгрузки: всё записала, но транзакцию ещё держит."""
    class Held(SqlAlchemyShippingUnitOfWork):
        def commit(self):
            self.session.flush()
            reached.set()
            release.wait(20)
            super().commit()

    return Held(sessions)


def test_a_correction_first_refuses_the_shipping_rollback_that_waited(case, monkeypatch):
    """Исправление уже держит КБ и отправку, откат «Отгружено» начат по прежней версии: ждёт и получает отказ. Записано
    только исправление, отправка осталась закрытой."""
    shop, shipment = case.shop, case.shipment
    reached, release = _hold_under_locks(monkeypatch)
    fix = shop.command(case.wrong, "КБ5", 58, key="fix")
    back = RollbackShippedCommand(shipment.id, shipment.version, HEAD, shop.tick(), "не уехала", True)
    done, refused = _after_another(lambda: correct(fix, shop.sessions, apply=True), lambda: rollback_shipped(back, shop.factory()),
                                   reached, release)
    assert type(done).__name__ == "CorrectionResult" and isinstance(refused, (ConcurrentShippingUpdate, StaleDataError)), (done, refused)
    _corrected(shop, shipment.id, ShipmentStatus.CLOSED)


def test_a_shipping_rollback_first_is_what_the_correction_then_sees(case):
    """Откат «Отгружено» первый: исправление ждёт его строки КБ, перечитывает отправку — она уже «Упакована» — и исправляет
    её такой. Записано и то и другое."""
    shop, shipment = case.shop, case.shipment
    reached, release = threading.Event(), threading.Event()
    fix = shop.command(case.wrong, "КБ5", 58, key="fix")
    back = RollbackShippedCommand(shipment.id, shipment.version, HEAD, shop.tick(), "не уехала", True)
    rolled, done = _after_another(lambda: rollback_shipped(back, _holding_commit(shop.sessions, reached, release)),
                                  lambda: correct(fix, shop.sessions, apply=True), reached, release)
    assert rolled.status is ShipmentStatus.PACKED and type(done).__name__ == "CorrectionResult", (rolled, done)
    assert [change.before.status for change in done.shipments] == [ShipmentStatus.PACKED]
    _corrected(shop, shipment.id, ShipmentStatus.PACKED)


def test_a_correction_and_a_shipping_rollback_at_once_never_mix(case):
    """Оба сразу, порядок — как выйдет: исходов ровно столько, сколько здесь перечислено, и каждый — целый. Взаимную
    блокировку PostgreSQL снимает сам (40P01): одна сторона получает её как «повторите», вторая записана."""
    shop, shipment = case.shop, case.shipment
    fix = shop.command(case.wrong, "КБ5", 58, key="fix")
    back = RollbackShippedCommand(shipment.id, shipment.version, HEAD, shop.tick(), "не уехала", True)
    fixed, rolled = _together(lambda: correct(fix, shop.sessions, apply=True), lambda: rollback_shipped(back, shop.factory()))
    deadlock = [item for item in (fixed, rolled) if isinstance(item, OperationalError)]
    assert all(item.orig.sqlstate == "40P01" for item in deadlock) and len(deadlock) <= 1, (fixed, rolled)
    if not isinstance(fixed, Exception):
        assert not isinstance(rolled, Exception) or isinstance(rolled, (ConcurrentShippingUpdate, StaleDataError, OperationalError)), rolled
        _corrected(shop, shipment.id, ShipmentStatus.CLOSED if isinstance(rolled, Exception) else ShipmentStatus.PACKED)
        return
    # Исправление отступает только перед взаимной блокировкой: откат записан один, исправления нет совсем.
    assert deadlock == [fixed] and rolled.status is ShipmentStatus.PACKED, (fixed, rolled)
    assert (shop.counters("КБ5"), shop.counters("КБ7")) == ((2, 2, 0), (60, 60, 0))
    with shop.sessions() as session:
        assert session.scalars(select(FinishedGoodsItemCorrectionRow)).all() == []
    _consistent(shop)


def test_an_undo_first_refuses_the_shipping_rollback_that_waited(case, monkeypatch):
    """Отмена исправления держит КБ и отправку, откат «Отгружено» ждёт и получает отказ: всё снова как до исправления,
    отправка закрыта."""
    shop, shipment = case.shop, case.shipment
    before = shop.rows()
    done = shop.correct(case.wrong, "КБ5", 58)
    reached, release = _hold_under_locks(monkeypatch)
    command = UndoCommand(done.id, done.version, "выбрали не ту КБ", HEAD, shop.tick(hours=1))
    back = RollbackShippedCommand(shipment.id, shop.shipment(shipment.id).version, HEAD, shop.tick(), "не уехала", True)
    undone, refused = _after_another(lambda: undo(command, shop.sessions, apply=True), lambda: rollback_shipped(back, shop.factory()),
                                     reached, release)
    assert getattr(undone, "undone", False) is True and isinstance(refused, (ConcurrentShippingUpdate, StaleDataError)), (undone, refused)
    assert shop.shipment(shipment.id).status is ShipmentStatus.CLOSED and shop.rows() == before
    assert (shop.counters("КБ5"), shop.counters("КБ7")) == ((2, 2, 2), (60, 60, 60))
    _consistent(shop)


def test_a_shipping_rollback_first_refuses_the_undo_that_waited(case):
    """Откат «Отгружено» первый: дождавшаяся отмена видит, что отправка уже не уехала, и отказывает словами — точного
    прежнего состояния больше нет. Исправление остаётся, отправка «Упакована»."""
    shop, shipment = case.shop, case.shipment
    done = shop.correct(case.wrong, "КБ5", 58)
    reached, release = threading.Event(), threading.Event()
    command = UndoCommand(done.id, done.version, "выбрали не ту КБ", HEAD, shop.tick(hours=1))
    back = RollbackShippedCommand(shipment.id, shop.shipment(shipment.id).version, HEAD, shop.tick(), "не уехала", True)
    rolled, refused = _after_another(lambda: rollback_shipped(back, _holding_commit(shop.sessions, reached, release)),
                                     lambda: undo(command, shop.sessions, apply=True), reached, release)
    assert rolled.status is ShipmentStatus.PACKED and isinstance(refused, CorrectionConflict), (rolled, refused)
    assert "отправка с тех пор стала «Упакована» — отменить нельзя, исправьте обратно новым исправлением" in str(refused)
    _corrected(shop, shipment.id, ShipmentStatus.PACKED)
    with shop.sessions() as session:
        assert session.scalar(select(FinishedGoodsItemCorrectionRow.undone_at)) is None


def test_boxes_changed_while_the_correction_holds_the_shipment_are_refused(case, monkeypatch):
    """Другая сессия правит короба, пока исправление уже прочитало отправку: правка ждёт и получает отказ — её короба
    составлены по прежним КБ."""
    shop, shipment = case.shop, case.shipment
    current = rollback_shipped(RollbackShippedCommand(shipment.id, shipment.version, HEAD, shop.tick(), "правим короба", True), shop.factory())
    reached, release = _hold_under_locks(monkeypatch)
    command = shop.command(case.wrong, "КБ5", 58, key="held")
    outcome: dict[str, object] = {}

    def fix():
        outcome["fix"] = correct(command, shop.sessions, apply=True)

    def edit():
        try:
            outcome["edit"] = lay_out_shipment(LayOutCommand(
                shipment_id=current.id, expected_version=current.version, actor=STOREKEEPER, now=shop.clock, tk_note="",
                boxes=tuple({"kind": box.kind, "items": [{"item_index": item.item_index, "quantity": str(item.quantity)}
                                                         for item in box.items]} for box in current.boxes)), shop.factory())
        except (ConcurrentShippingUpdate, StaleDataError, ShippingValidationError) as error:
            outcome["edit"] = error

    first, second = threading.Thread(target=fix), threading.Thread(target=edit)
    first.start()
    assert reached.wait(20)
    second.start()
    second.join(1.5)
    assert second.is_alive()  # ждёт замок проекта, а не пишет поверх
    release.set()
    first.join(60), second.join(60)
    assert isinstance(outcome["edit"], (ConcurrentShippingUpdate, StaleDataError)), outcome
    assert (shop.counters("КБ5"), shop.counters("КБ7")) == ((60, 60, 0), (2, 2, 0))
    _consistent(shop)

def test_migration_0272_goes_up_and_down_over_real_rows(database):
    """Поверх КБ с приёмкой, упаковкой, отгрузкой и откатом: ограничения журнала снимаются и возвращаются, все CHECK проверены
    на всех строках (не NOT VALID), строки целы, откат с исправлением отказывает. (Всю цепочку миграций проходит CI.)"""
    revision = importlib.import_module("migrations.versions.0272_item_corrections")
    tables = ("finished_goods_item_corrections", "finished_goods_item_correction_shipments")

    def step(action):
        with database.begin() as connection, Operations.context(MigrationContext.configure(connection)):
            action()

    def checks() -> dict[str, bool]:
        with database.connect() as connection:
            return dict(connection.execute(text(
                "SELECT conname, convalidated FROM pg_constraint WHERE contype = 'c' AND conrelid = "
                "to_regclass('finished_goods_moves')")).all())

    step(revision.downgrade)  # модели — это 0272; прежняя схема — её откат
    assert "ck_finished_goods_moves_reassign_reason" not in checks()
    with Session(database) as session:
        for number, item in enumerate(("КБ5", "КБ7"), 1):
            good, accept = uuid4(), uuid4()
            session.add(FinishedGoodRow(
                id=good, version=1, project="900К.2", item_index=item, customer="", article="", name="Жгут", ordered=60, unit="шт",
                accepted=2, shipped=2, sent=2, received_at=date(2026, 12, 14), grn=f"ГП.26.{number:07d}", note=""))
            session.flush()
            for key, kind, source, target, quantity in (
                (accept, "accept", "production", "accepted", 3), (uuid4(), "pack", "accepted", "packed", 2),
                (uuid4(), "ship", "packed", "shipped", 2), (uuid4(), "correction", "accepted", "production", 1)):
                session.add(FinishedGoodMoveRow(
                    id=key, finished_good_id=good, project_key="900К.2", item_index=item, kind=kind, quantity=quantity,
                    from_state=source, to_state=target, actor="Кладовщик", occurred_at=datetime(2026, 12, 14, 9, tzinfo=UTC), reason="r"))
            session.flush()
            session.add(FinishedGoodsActRow(
                id=uuid4(), finished_good_id=good, move_id=accept, grn=f"ГП.26.{number:07d}", quantity=3, received_at=date(2026, 12, 14),
                location="", actor="Кладовщик", created_at=datetime(2026, 12, 14, 9, tzinfo=UTC)))
        session.commit()
    before = evidence(database)
    step(revision.upgrade)
    names = checks()
    assert all(names.values()) and {"ck_finished_goods_moves_kind", "ck_finished_goods_moves_route",
                                    "ck_finished_goods_moves_reassign_reason"} <= set(names)
    after = evidence(database)
    assert {table: after[table][2] for table in tables} == {table: [] for table in tables}
    assert {table: facts[2] for table, facts in after.items() if table not in tables} == {
        table: facts[2] for table, facts in before.items()}
    step(revision.downgrade)
    assert evidence(database) == before
    step(revision.upgrade)
    with database.begin() as connection:
        connection.execute(text(
            "INSERT INTO finished_goods_moves (id, finished_good_id, project_key, item_index, kind, quantity, from_state, to_state,"
            " actor, occurred_at, reason) SELECT :id, id, 'p', 'КБ1', 'reassign', 1, 'production', 'accepted', 'К', now(),"
            " 'не та КБ' FROM finished_goods LIMIT 1"), {"id": uuid4()})
    with pytest.raises(RuntimeError, match="Откат 0272 невозможен"):
        step(revision.downgrade)
    assert set(tables) <= set(inspect(database).get_table_names())
