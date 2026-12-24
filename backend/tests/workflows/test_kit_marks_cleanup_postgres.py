"""Снятие маркировки из комплектов и кладовщик одновременно, на PostgreSQL: кто записал первым, тот и прав, второй
отказан целиком. Своя схема в loopback-базе erp_stock_test (CI, migrations-pg); без ERP_TEST_POSTGRES_URL пропускается."""

from __future__ import annotations

import os
import threading
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm.exc import StaleDataError
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

import app.main  # noqa: F401 — вся схема
from dataclasses import replace

from app.modules.fulfillment.domain import FulfillmentStatus
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
from app.shared.persistence import create_schema
from tests.workflows.test_kit_marks_cleanup import MARK, events, line, picked, put, run, stored


@pytest.fixture()
def factory():
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (kit marks cleanup not verified on PostgreSQL)")
    url = make_url(raw)
    if url.host not in {"localhost", "127.0.0.1", "::1"} or url.database != "erp_stock_test" or url.query:
        pytest.fail("PostgreSQL tests require loopback database erp_stock_test without URL options")
    url = url.set(drivername="postgresql+psycopg")
    schema = f"erp_kit_marks_{uuid4().hex}"
    admin = create_engine(url, poolclass=NullPool)
    engine = create_engine(url, poolclass=NullPool, connect_args={
        "options": f"-cstatement_timeout=30000 -clock_timeout=20000 -csearch_path={schema}",
    })
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    try:
        create_schema(engine)
        sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
        yield lambda: SqlAlchemyFulfillmentUnitOfWork(sessions)
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def mark_found(request):
    """The storekeeper: «есть, не заведено» on the mark."""
    return replace(request, version=request.version + 1, lines=tuple(
        item.mark_off_book() if item.name == MARK else item for item in request.lines
    ))


def test_a_mark_covered_between_the_read_and_the_write_stops_the_whole_run(factory):
    first = put(factory, 1, line("DB-9M"), line(MARK))
    second = put(factory, 2, line("DB-9M"), line(MARK))

    def racing():
        uow = factory()
        enter = uow.__enter__

        class Raced:
            def __enter__(self):
                enter()
                add, done = uow.fulfillment.add, []

                def add_after_the_storekeeper(request):
                    if request.id == second.id and not done:
                        done.append(True)
                        with factory() as other:
                            other.fulfillment.add(mark_found(second))
                            other.commit()
                    return add(request)

                uow.fulfillment.add = add_after_the_storekeeper
                return uow

            def __exit__(self, *error):
                return uow.__exit__(*error)

        return Raced()

    result = run(racing, apply=True)

    assert not result.applied and "ничего не записано" in result.error
    assert stored(factory, first) == first and events(factory) == []
    assert [item.off_book for item in stored(factory, second).lines] == [False, True]
    again = run(factory, apply=True)  # the covered mark stays, the other kit is cleaned
    assert [plan.kb for plan in again.plans] == ["КБ1"]


def test_the_storekeeper_who_comes_second_is_refused_and_nothing_is_lost(factory):
    kit = put(factory, 1, picked("DB-9M"), line(MARK), status=FulfillmentStatus.UNDERFILLED)
    refused: list[BaseException] = []

    def storekeeper():
        try:
            with factory() as uow:
                uow.fulfillment.get(kit.id)
                read.set()
                cleaned.wait(20)
                uow.fulfillment.add(mark_found(kit))
                uow.commit()
        except BaseException as error:  # noqa: BLE001 — checked below
            refused.append(error)

    read, cleaned = threading.Event(), threading.Event()
    thread = threading.Thread(target=storekeeper)
    thread.start()
    assert read.wait(20)
    applied = run(factory, apply=True)
    cleaned.set()
    thread.join(30)

    assert applied.applied and [type(error) for error in refused] == [StaleDataError]
    assert [item.name for item in stored(factory, kit).lines] == ["DB-9M"]
    assert run(factory, apply=True, undo=applied.run_id).applied
    assert [item.name for item in stored(factory, kit).lines] == ["DB-9M", MARK]


# ── «Наименование» в составе и сборщик одновременно (24.12.2026) ─────────────────────────────────────────────────────
# Правка состава берёт строку заявки под блокировку в своей транзакции: кто записал первым, того партия или имя и остаётся.


@pytest.fixture()
def renaming(factory):
    from sqlalchemy.orm import sessionmaker as maker

    from tests.workflows import test_kit_request_rename as case

    with factory() as uow:
        sessions = maker(bind=uow.session.get_bind(), expire_on_commit=False, class_=Session)
    case.card(sessions, case.part(case.WIRE, case.OLD))
    kit, stock = case.request(case.line(case.WIRE, case.OLD, "20")), case.lot("20")
    case.put(sessions, stock, kit)
    return case, sessions, kit, stock


def bind(case, sessions, kit, stock, uow=None):
    from app.modules.fulfillment.application import BindLotCommand, bind_lot

    return bind_lot(BindLotCommand(
        request_id=kit.id, expected_version=1, line_id=kit.lines[0].id, lot_id=stock.id, actor=case.BY, now=case.NOW,
    ), uow or case.fulfillment(sessions)())


def reserved(case, sessions, kit, stock):
    with case.fulfillment(sessions)() as uow:
        (line_,) = uow.fulfillment.get(kit.id).lines
        return line_.name, line_.reserved, line_.lot is not None, uow.warehouse.get(stock.id).reserved


def test_a_rename_waits_for_the_picker_who_is_writing_and_keeps_his_lot(renaming):
    case, sessions, kit, stock = renaming
    written, release, done, failed = threading.Event(), threading.Event(), threading.Event(), []
    uow = case.fulfillment(sessions)()
    commit = uow.commit

    def slow_commit():
        uow.session.flush()  # резерв записан, но ещё не подтверждён: строка заявки под блокировкой сборщика
        written.set()
        assert release.wait(20)
        commit()

    uow.commit = slow_commit

    def guarded(action):
        try:
            action()
        except BaseException as error:  # noqa: BLE001 — checked below
            failed.append(error)

    def composition():
        case.rename(sessions, 0, case.NEW)
        done.set()

    picker = threading.Thread(target=guarded, args=(lambda: bind(case, sessions, kit, stock, uow),))
    picker.start()
    assert written.wait(20)
    editor = threading.Thread(target=guarded, args=(composition,))
    editor.start()
    assert not done.wait(1.5)  # ждёт сборщика, а не пишет поверх
    release.set()
    picker.join(30)
    editor.join(30)

    assert failed == [] and done.is_set()
    assert reserved(case, sessions, kit, stock) == (case.NEW, 20, True, 20)


def test_a_picker_who_read_the_old_name_is_refused_whole_and_repeats_his_pick(renaming):
    case, sessions, kit, stock = renaming
    uow = case.fulfillment(sessions)()

    class Raced:
        def __enter__(self):
            uow.__enter__()
            read = uow.fulfillment.get

            def read_then_rename(request_id):
                found = read(request_id)
                case.rename(sessions, 0, case.NEW)  # другая транзакция — между чтением и записью сборщика
                return found

            uow.fulfillment.get = read_then_rename
            return self

        def __exit__(self, *error):
            return uow.__exit__(*error)

        def __getattr__(self, name):
            return getattr(uow, name)

    with pytest.raises(StaleDataError):
        bind(case, sessions, kit, stock, Raced())
    assert reserved(case, sessions, kit, stock) == (case.NEW, 0, False, 0)  # ни половины: партия свободна

    from app.modules.fulfillment.application import BindLotCommand, bind_lot

    bind_lot(BindLotCommand(request_id=kit.id, expected_version=2, line_id=kit.lines[0].id, lot_id=stock.id,
                            actor=case.BY, now=case.NOW), case.fulfillment(sessions)())
    assert reserved(case, sessions, kit, stock) == (case.NEW, 20, True, 20)


def test_a_rename_between_the_read_and_the_write_of_the_sends_bind_is_waited_out(factory):
    """«Отправить на комплектацию»: заявка КБ1 создана, привязка ГРН прочитала её — и в этот момент правят имя строки."""
    from datetime import date

    from sqlalchemy.orm import sessionmaker as maker

    from tests.workflows import test_kit_request_rename as case

    with factory() as uow:
        sessions = maker(bind=uow.session.get_bind(), expire_on_commit=False, class_=Session)
    kitset, stock = case.sent_card(sessions)
    read, renamed, results = threading.Event(), threading.Event(), []

    def paused():
        uow = case.fulfillment(sessions)()
        enter = uow.__enter__

        class Paused:
            def __enter__(self):
                enter()
                get = uow.fulfillment.get

                def get_then_wait(request_id):
                    found = get(request_id)
                    if not read.is_set():
                        read.set()
                        assert renamed.wait(20)
                    return found

                uow.fulfillment.get = get_then_wait
                return self

            def __exit__(self, *error):
                return uow.__exit__(*error)

            def __getattr__(self, name):
                return getattr(uow, name)

        return Paused()

    def send():
        try:
            results.append(case.flow.issue_from_kitset(kitset, date(2026, 12, 30), case.BY, case.NOW, paused))
        except BaseException as error:  # noqa: BLE001 — checked below
            results.append(error)

    thread = threading.Thread(target=send)
    thread.start()
    assert read.wait(20)
    case.rename(sessions, 0, case.NEW)
    renamed.set()
    thread.join(60)

    (result,) = results
    assert [(item["index"], item["shortfall"]) for item in result.created] == [("КБ1", []), ("КБ2", [])]
    with case.fulfillment(sessions)() as uow:
        assert [[(item.name, item.reserved) for item in kit.lines] for kit in uow.fulfillment.list()] == [
            [(case.NEW, 20)], [(case.OLD, 20)]]
        assert uow.warehouse.get(stock.id).reserved == 40
