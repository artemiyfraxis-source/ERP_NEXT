"""Rebuilding ISSUED techcards while people sign their ТД sets (app/workflows/techcards_rebuild.py) — on PostgreSQL, where two
transactions really run at once. A set being sent for signature stops the write of a card of its project; one sent during the write
waits for it. Without the lock the command took such a set back to a draft and said «записана». Skipped without
ERP_TEST_POSTGRES_URL."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from decimal import Decimal
import os
from pathlib import Path
from threading import Event
import time
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork
from app.modules.techcards.infrastructure import ProjectTechcardRow, SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.kitset_infrastructure import KitsetRow
from app.modules.techcards.kitsets import KitComponent
from app.modules.techcards.td_issues import TdIssue, TdIssueConflict, TdIssueInput, create_issue, move_issue
from app.modules.techcards.td_issues_infrastructure import TdIssueRow
from app.workflows import techcards_rebuild as tool
from tests.workflows.test_td_auto import _staff
from tests.workflows.test_techcards_rebuild import (
    BLACK, KIT, NOW, ONE, RED, Run, fill, issue, patch, replay, roll_back, stored, two_wires, with_form,
)

WIRES = tuple(KitComponent(wire["art"], type="Провод", name=wire["name"], per_unit=Decimal("0.3")) for wire in (RED, BLACK))


@pytest.fixture(scope="module")
def database():
    """A schema of its own in the test database, made once: the tables take seconds."""
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (the signature lock is not verified on PostgreSQL)")
    url = make_url(raw)
    if url.drivername not in {"postgresql", "postgresql+psycopg"} or url.host not in {"localhost", "127.0.0.1", "::1"} \
            or url.database != "erp_stock_test" or url.query:
        pytest.fail("The test requires PostgreSQL on loopback, database erp_stock_test, no URL options")
    url = url.set(drivername="postgresql+psycopg")
    schema = f"erp_rebuild_{uuid4().hex}"
    options = {"connect_timeout": 5, "application_name": schema, "options": "-cstatement_timeout=20000 -clock_timeout=15000"}
    admin = create_engine(url, poolclass=NullPool, connect_args=options)
    engine = create_engine(url, poolclass=NullPool, connect_args={**options, "options": f"{options['options']} -csearch_path={schema}"})
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    try:
        fill(engine)
        sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
        _staff(sessions)  # the signers are known: a set can really be sent for signature
        yield SimpleNamespace(engine=engine, sessions=sessions, name=schema, techcards=lambda: SqlAlchemyTechcardsUnitOfWork(sessions),
                              references=lambda: SqlAlchemyReferencesUnitOfWork(sessions))
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


@pytest.fixture()
def shop(database):
    """The same shop without a card: with them go their revisions and ТД sets."""
    with database.sessions() as session:
        session.execute(text(f"TRUNCATE {ProjectTechcardRow.__tablename__}, {KitsetRow.__tablename__} CASCADE"))
        session.commit()
    return database


def _recipe() -> dict[str, Any]:
    return with_form(two_wires())


def _issued(shop, item: str = "КБ1") -> None:
    issue(shop, _recipe(), item, components=(*WIRES, *KIT[1:]))


def _change(shop, item: str = "КБ1") -> TdIssue:
    """A change of the ТД set the technologist opened by hand, ready to be sent for signature."""
    card = stored(shop, item)
    with shop.techcards() as uow:
        was = uow.td_issues.active_for_card(card.id)
    value = TdIssueInput(litera=was.litera, method_code=was.method_code, signatories=was.signatories, notice_no=f"ИИ-7-{item}",
                         reason="по замечанию ОТК", workshop=was.workshop, site=was.site)
    return _as_stored(shop, create_issue(shop.techcards(), card.id, value, lambda _card: was.snapshot, "Технолог", NOW))


def _as_stored(shop, change: TdIssue) -> TdIssue:
    with shop.techcards() as uow:
        return uow.td_issues.get(change.id)


# a connection of this test waits for a lock — whoever holds it; then: one that another connection of this test holds
_ONE_WAITS = text("SELECT count(*) FROM pg_stat_activity WHERE application_name = :name AND wait_event_type = 'Lock'")
_ONE_WAITS_FOR_THE_OTHER = text(
    "SELECT count(*) FROM pg_stat_activity AS waiter JOIN pg_stat_activity AS holder ON holder.pid = ANY (pg_blocking_pids(waiter.pid))"
    " WHERE waiter.application_name = :name AND holder.application_name = :name")


def _count(shop, question) -> int:
    with shop.sessions() as session:
        return session.scalar(question, {"name": shop.name[:63]})


def _somebody_waits(shop, question=_ONE_WAITS_FOR_THE_OTHER) -> None:
    """Until one of this test's transactions stands before a lock of the other. A wait for anybody else is not that meeting: vacuum
    cutting the tail off a system catalog keeps a new connection waiting for a moment, and the paused transaction was let go before
    the other one came to its rows."""
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if _count(shop, question):
            return
        time.sleep(0.02)
    pytest.fail("nobody waits: the two transactions did not meet")


class _Pause(SqlAlchemyTechcardsUnitOfWork):
    """Written, not committed yet: nobody else sees it, and who needs its rows waits."""

    def __init__(self, sessions, written: Event, go_on: Event):
        super().__init__(sessions)
        self.written, self.go_on = written, go_on

    def commit(self) -> None:
        self.session.flush()
        self.written.set()
        assert self.go_on.wait(15)
        super().commit()


@pytest.fixture()
def paused(monkeypatch):
    """The first card written stops after the last check, before it is saved: → (it has come there, let it go on)."""
    checked, go_on = Event(), Event()
    keep = tool._keep

    def slow(path: Path, line: str) -> None:
        keep(path, line)
        if not checked.is_set():
            checked.set()
            assert go_on.wait(15)
    monkeypatch.setattr(tool, "_keep", slow)
    return checked, go_on


def _press(shop, old: Path) -> Run:
    return patch(shop, "press", ONE, tool.Writing("правила", old))


def _rebuild(shop, old: Path) -> Run:
    """The form gives the card back with another norm of one operation."""
    recipe = _recipe()
    recipe["ops"][2]["tOp"] = "9"
    return replay(shop, lambda _issued_recipe: recipe, ONE, tool.Writing("правила", old))


def _return(shop, old: Path) -> Run:
    return roll_back(shop, old, ONE, tool.Writing("назад"))


WAYS = {"patch": _press, "replay": _rebuild, "rollback": _return}


def test_a_wait_for_a_lock_of_somebody_else_is_no_meeting(shop):
    """What the hand-over of the tests below must not take for the two transactions meeting."""
    assert _somebody_waits.__defaults__ == (_ONE_WAITS_FOR_THE_OTHER,)  # the question they ask

    def read() -> int:
        with shop.sessions() as session:
            return session.scalar(select(func.count()).select_from(TdIssueRow))

    with ThreadPoolExecutor(1) as pool, shop.sessions() as other:  # the lock goes before the pool waits for its reader
        other.execute(text("SET LOCAL application_name = 'somebody else'"))
        other.execute(text(f"LOCK TABLE {TdIssueRow.__tablename__}"))
        reading = pool.submit(read)
        _somebody_waits(shop, _ONE_WAITS)
        assert _count(shop, _ONE_WAITS_FOR_THE_OTHER) == 0
        other.rollback()
        assert reading.result(20) == 0


@pytest.mark.parametrize("way", list(WAYS))
def test_a_set_being_sent_for_signature_stops_the_write_and_stays_sent(shop, tmp_path, way):
    """The plan of the card still saw a draft; the write waits for the signer and sees the set sent."""
    _issued(shop)
    old = tmp_path / "old.jsonl"
    if way == "rollback":
        assert _press(shop, old)[1] == 0
    card, change = stored(shop), _change(shop)
    sent, go_on = Event(), Event()
    with ThreadPoolExecutor(2) as pool:
        sending = pool.submit(move_issue, _Pause(shop.sessions, sent, go_on), change.id, change.version, "signing", NOW)
        assert sent.wait(15)
        running = pool.submit(WAYS[way], shop, old)
        _somebody_waits(shop)
        go_on.set()
        sending.result(20)
        said, code = running.result(20)
    assert code == 1 and "── 100К. КБ1 · НЕ ЗАПИСАНА: держит: ТД на подписи — КБ1" in said and "Записано: 0 из 1" in said, said
    assert _as_stored(shop, change) == replace(change, status="signing", version=change.version + 1)
    after = stored(shop)
    assert (after.version, after.revision, after.inputs) == (card.version, card.revision, card.inputs)
    assert way == "rollback" or not old.exists()  # nothing was written, nothing to return


@pytest.mark.parametrize("item", ["КБ1", "КБ2"])
def test_a_set_sent_while_the_card_is_written_waits_for_it(shop, tmp_path, paused, item):
    """The card's own set carries the new revision then: the signer is told to look again (the API answers 409). The set of another
    card of the project is simply sent."""
    _issued(shop)
    _issued(shop, "КБ2")
    change = _change(shop, item)
    checked, go_on = paused
    with ThreadPoolExecutor(2) as pool:
        running = pool.submit(_press, shop, tmp_path / "old.jsonl")
        assert checked.wait(15)
        sending = pool.submit(move_issue, shop.techcards(), change.id, change.version, "signing", NOW)
        _somebody_waits(shop)
        go_on.set()
        said, code = running.result(20)
        refused = sending.exception(20)
    assert code == 0 and "записана ревизия 2" in said and stored(shop).revision == 2, said
    after = _as_stored(shop, change)
    if item == "КБ1":
        assert isinstance(refused, TdIssueConflict) and (after.status, after.etk_revision) == ("draft", 2)
        assert refused.detail == "Выпуск изменён другим пользователем или пересборкой — обновите и повторите"
    else:
        assert refused is None and after == replace(change, status="signing", version=change.version + 1)


def test_two_runs_on_one_card_make_one_revision_and_one_line_of_the_rollback(shop, tmp_path, paused):
    """Both planned the card on the same revision; the second waits for the project and finds the card saved."""
    _issued(shop)
    checked, go_on = paused
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(_press, shop, tmp_path / "1.jsonl")
        assert checked.wait(15)
        second = pool.submit(_press, shop, tmp_path / "2.jsonl")
        _somebody_waits(shop)
        go_on.set()
        assert first.result(20)[1] == 0
        said, code = second.result(20)
    assert code == 1 and "── 100К. КБ1 · НЕ ЗАПИСАНА: карту изменили одновременно с этой записью" in said, said
    assert stored(shop).revision == 2 and not (tmp_path / "2.jsonl").exists()
    assert _return(shop, tmp_path / "1.jsonl")[1] == 0


def _opened(shop, item: str, uow=None) -> TdIssue:
    """A change of the card's set, opened as the API opens it: the snapshot is what the card is when the lock is had."""
    card = stored(shop, item)
    with shop.techcards() as reading:
        was = reading.td_issues.active_for_card(card.id)
    value = TdIssueInput(litera=was.litera, method_code=was.method_code, signatories=was.signatories, notice_no=f"ИИ-7-{item}",
                         reason="по замечанию ОТК", workshop=was.workshop, site=was.site)

    def snapshot_of(_card_id):
        return {**was.snapshot, "revision": stored(shop, item).revision}
    return create_issue(uow or shop.techcards(), card.id, value, snapshot_of, "Технолог", NOW)


def test_a_change_opened_and_sent_while_the_card_is_written_waits_and_stays_sent(shop, tmp_path, paused):
    """The card's set is approved — the write has no row of a set to lock. The change waits for the project, is opened over the
    new revision, and sending it is not undone by the write."""
    _issued(shop)
    checked, go_on = paused
    with ThreadPoolExecutor(2) as pool:
        running = pool.submit(_press, shop, tmp_path / "old.jsonl")
        assert checked.wait(15)  # the write holds its locks, `_signing(lock=True)` is behind it
        sending = pool.submit(lambda: move_issue(shop.techcards(), (change := _opened(shop, "КБ1")).id, change.version, "signing", NOW))
        _somebody_waits(shop)
        go_on.set()
        said, code = running.result(20)
        sent = sending.result(20)
    assert code == 0 and "записана ревизия 2" in said, said
    assert (sent.status, sent.etk_revision, _as_stored(shop, sent)) == ("signing", 2, sent)


@pytest.mark.parametrize("items", [("КБ1", "КБ2"), ("КБ1", "КБ1")])
def test_two_sets_of_one_project_opened_at_once_take_turns(shop, items):
    """The second waits for the first and reads what it left: two cards get two numbers, one card — one change in work."""
    _issued(shop)
    _issued(shop, "КБ2")
    written, go_on = Event(), Event()
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(_opened, shop, items[0], _Pause(shop.sessions, written, go_on))
        assert written.wait(15)
        second = pool.submit(_opened, shop, items[1])
        _somebody_waits(shop)
        go_on.set()
        opened, refused = first.result(20), second.exception(20)
    if items[0] == items[1]:
        assert isinstance(refused, TdIssueConflict) and "уже есть выпуск в работе" in refused.detail
        return
    other = second.result()
    assert refused is None and other.sequence_no != opened.sequence_no
    written, go_on = Event(), Event()
    with ThreadPoolExecutor(2) as pool:  # and sent at once
        first = pool.submit(move_issue, _Pause(shop.sessions, written, go_on), opened.id, opened.version, "signing", NOW)
        assert written.wait(15)
        second = pool.submit(move_issue, shop.techcards(), other.id, other.version, "signing", NOW)
        _somebody_waits(shop)
        go_on.set()
        assert (first.result(20).status, second.result(20).status) == ("signing", "signing")
