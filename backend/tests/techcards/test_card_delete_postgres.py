"""Удаление карточки ТК и проекта на настоящем PostgreSQL (блокировка проекта): против одновременной сборки, выдачи и правки
ЭТК выигрывает одна из операций, строки-сироты и воскресшей карточки нет; замена базы сервера (scripts/sqlite_to_postgres.py)
отказывается стирать выданные документы и журнал. Без ERP_TEST_POSTGRES_URL пропускается."""

from __future__ import annotations

import importlib.util
import os
import sqlite3
import sys
import threading
from contextlib import closing
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm.exc import StaleDataError
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

from app.modules.techcards.application import (
    ChangeProjectTechcardCommand, CreateProjectTechcardCommand, IssueProjectTechcardCommand, RebuildProjectTechcardCommand,
    create_project_techcard, delete_project_techcard, issue_project_techcard, rebuild_project_techcard,
)
from app.modules.techcards.infrastructure import (
    ProjectTechcardRow, SqlAlchemyTechcardRepository, SqlAlchemyTechcardsUnitOfWork, TechcardRevisionRow,
)
from app.modules.techcards.kitset_infrastructure import KitsetRow
from app.modules.techcards.kitsets import KitAssembly, Kitset
from app.modules.techcards.td_issues_infrastructure import TdIssueRow
from app.shared.persistence import AuditEventRow, create_schema
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.baseline_infrastructure import ProductionPlanBaselineRow
from app.modules.production.domain import ProductionOperation, ProductionTask
from app.modules.production.infrastructure import ProductionInstrumentRow, SqlAlchemyProductionUnitOfWork
from app.modules.production.vna_check_infrastructure import VnaCheckRow
from app.modules.techcards.project_cards import TechcardValidationError
from app.workflows.project_kitset import KitsetHeld, delete_kitset
from decimal import Decimal
from tests.factories import Actor
from tests.workflows.test_td_auto import _staff

NOW = datetime(2026, 12, 21, 9, 0)
DOCUMENT = {"schema_version": 1, "operations": [{"code": "10", "connector": "A", "name": "Обработка A", "time": 10}]}


def _pg_url():
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (card delete not verified on PostgreSQL)")
    url = make_url(raw)
    if url.drivername not in {"postgresql", "postgresql+psycopg"} or url.host not in {"localhost", "127.0.0.1", "::1"} \
            or url.database != "erp_stock_test" or url.query:
        pytest.fail("Card delete tests require PostgreSQL on loopback, database erp_stock_test, no URL options")
    return url.set(drivername="postgresql+psycopg")


@pytest.fixture
def pg_sessions():
    url = _pg_url()
    schema = f"erp_card_delete_{uuid4().hex}"
    options = {"connect_timeout": 5, "options": "-cstatement_timeout=20000 -clock_timeout=15000"}
    admin = create_engine(url, poolclass=NullPool, connect_args=options)
    engine = create_engine(url, poolclass=NullPool, connect_args={**options, "options": options["options"] + f" -csearch_path={schema}"})
    created = False
    try:
        with admin.begin() as connection:
            connection.execute(CreateSchema(schema))
        created = True
        create_schema(engine)
        yield sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    finally:
        engine.dispose()
        if created:
            with admin.begin() as connection:
                connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def test_a_delete_holding_the_project_lock_beats_a_waiting_build_and_leaves_no_row(pg_sessions, monkeypatch):
    actor = Actor(id=uuid4(), name="Тест", department="")
    card = create_project_techcard(CreateProjectTechcardCommand(
        project="621К.2", item_index="КБ1", product_name="Жгут", source_calculation="", deadline=None, actor=actor, now=NOW,
    ), SqlAlchemyTechcardsUnitOfWork(pg_sessions))
    locked, release = threading.Event(), threading.Event()
    real = SqlAlchemyTechcardRepository.delete_card

    def delete_then_wait(self, current):
        result = real(self, current)  # the project lock and the DELETE are taken; the commit has not happened yet
        locked.set()
        assert release.wait(15)
        return result

    monkeypatch.setattr(SqlAlchemyTechcardRepository, "delete_card", delete_then_wait)
    outcome: dict[str, object] = {}

    def delete():
        try:
            delete_project_techcard(ChangeProjectTechcardCommand(
                card_id=card.id, expected_version=card.version, actor=actor, now=NOW), SqlAlchemyTechcardsUnitOfWork(pg_sessions))
            outcome["delete"] = "ok"
        except Exception as error:  # noqa: BLE001
            outcome["delete"] = error

    def build():
        assert locked.wait(15)
        try:
            rebuild_project_techcard(RebuildProjectTechcardCommand(
                card_id=card.id, expected_version=card.version, actor=actor, now=NOW, document=DOCUMENT),
                SqlAlchemyTechcardsUnitOfWork(pg_sessions))
            outcome["build"] = "ok"
        except Exception as error:  # noqa: BLE001
            outcome["build"] = error

    threads = [threading.Thread(target=delete), threading.Thread(target=build)]
    for thread in threads:
        thread.start()
    assert locked.wait(15)
    threads[1].join(1.0)
    assert threads[1].is_alive(), "the build must wait for the project lock held by the delete"
    release.set()
    for thread in threads:
        thread.join(20)
    assert outcome["delete"] == "ok"
    assert isinstance(outcome["build"], StaleDataError)
    with pg_sessions() as session:
        assert session.scalars(select(ProjectTechcardRow)).first() is None


def _card(pg_sessions, actor):
    return create_project_techcard(CreateProjectTechcardCommand(
        project="621К.2", item_index="КБ1", product_name="Жгут", source_calculation="", deadline=None, actor=actor, now=NOW,
    ), SqlAlchemyTechcardsUnitOfWork(pg_sessions))


def _task(sessions, added, release):
    operation = ProductionOperation.create(position=1, code="OP", stage="Резка", description="", seconds_per_unit=Decimal(1),
                                           setup_seconds=Decimal(0), quantity=1)
    task = ProductionTask.create(
        number="ПЗ-1", source_idempotency_key="k", source_fingerprint="f", project="621К.2", item="КБ1", name="Жгут", quantity=1,
        fulfillment_request_id=None, deadline=None, launched_by="t", operations=(operation,), created_at=NOW)
    with SqlAlchemyProductionUnitOfWork(sessions) as uow:
        uow.production.add(task)
        uow.session.flush()
        added.set()
        assert release.wait(15)
        uow.commit()


@pytest.mark.parametrize("holder", [_task], ids=["production-task"])
def test_a_holder_created_in_parallel_is_never_orphaned_by_the_delete(pg_sessions, holder):
    """The holder's writer holds the project lock before it flushes; the delete waits for it, then sees the holder
    and refuses. Never a deleted card with a holder created «between» the check and the DELETE."""
    actor = Actor(id=uuid4(), name="Тест", department="")
    card = _card(pg_sessions, actor)
    added, release = threading.Event(), threading.Event()
    outcome: dict[str, object] = {}
    writer = threading.Thread(target=holder, args=(pg_sessions, added, release))
    writer.start()
    assert added.wait(15)

    def delete():
        try:
            delete_project_techcard(ChangeProjectTechcardCommand(
                card_id=card.id, expected_version=card.version, actor=actor, now=NOW), SqlAlchemyTechcardsUnitOfWork(pg_sessions))
            outcome["delete"] = "ok"
        except Exception as error:  # noqa: BLE001
            outcome["delete"] = error

    deleter = threading.Thread(target=delete)
    deleter.start()
    deleter.join(1.0)
    assert deleter.is_alive(), "the delete must wait for the project lock held by the holder's writer"
    release.set()
    writer.join(20)
    deleter.join(20)
    assert isinstance(outcome["delete"], TechcardValidationError)
    with pg_sessions() as session:
        assert session.get(ProjectTechcardRow, card.id) is not None


def _project_with_a_draft(pg_sessions, actor):
    """The project card of 621К.2 and its КБ1 with a built, not issued ETK."""
    with SqlAlchemyTechcardsUnitOfWork(pg_sessions) as uow:
        uow.kitsets.save(Kitset(
            project="621К.2", customer="Заказчик", calc_source="", updated_at=NOW, updated_by=actor.name, created_at=NOW,
            assemblies=(KitAssembly(index="КБ1", name="Жгут", run=Decimal(5)),)))
        uow.commit()
    return _edit(pg_sessions, _card(pg_sessions, actor), actor)


def _edit(pg_sessions, card, actor, name="Обработка A"):
    document = {**DOCUMENT, "operations": [{**DOCUMENT["operations"][0], "name": name}]}
    return rebuild_project_techcard(RebuildProjectTechcardCommand(
        card_id=card.id, expected_version=card.version, actor=actor, now=NOW, document=document),
        SqlAlchemyTechcardsUnitOfWork(pg_sessions))


def _issue(pg_sessions, card, actor):
    return issue_project_techcard(IssueProjectTechcardCommand(
        card_id=card.id, expected_version=card.version, actor=actor, now=NOW), SqlAlchemyTechcardsUnitOfWork(pg_sessions))


def _delete_project(pg_sessions, actor):
    return delete_kitset("621К.2", actor, NOW, lambda: SqlAlchemyTechcardsUnitOfWork(pg_sessions), None, None)


def _pause_after(monkeypatch, method):
    """The repository's `method` runs, tells it has, and waits: its unit of work holds the project lock, not committed."""
    reached, release = threading.Event(), threading.Event()
    real = getattr(SqlAlchemyTechcardRepository, method)

    def run_then_wait(self, *args):
        result = real(self, *args)
        reached.set()
        assert release.wait(15)
        return result

    monkeypatch.setattr(SqlAlchemyTechcardRepository, method, run_then_wait)
    return reached, release


def _race(first, second, reached, release):
    """`first` runs until its pause under the project lock, `second` starts and must wait for it. → their outcomes."""
    outcome: dict[str, object] = {}

    def run(name, work):
        try:
            work()
            outcome[name] = "ok"
        except Exception as error:  # noqa: BLE001
            outcome[name] = error

    threads = [threading.Thread(target=run, args=job) for job in (("first", first), ("second", second))]
    threads[0].start()
    assert reached.wait(15), outcome
    threads[1].start()
    threads[1].join(1.0)
    assert threads[1].is_alive(), "the second writer must wait for the project lock held by the first"
    release.set()
    for thread in threads:
        thread.join(20)
    return outcome["first"], outcome["second"]


def _count(pg_sessions, model) -> int:
    with pg_sessions() as session:
        return session.scalar(select(func.count()).select_from(model))


def test_an_etk_being_issued_is_waited_for_and_then_holds_the_project(pg_sessions, monkeypatch):
    actor = Actor(id=uuid4(), name="Тест", department="")
    card = _project_with_a_draft(pg_sessions, actor)
    issue, delete = _race(lambda: _issue(pg_sessions, card, actor), lambda: _delete_project(pg_sessions, actor),
                          *_pause_after(monkeypatch, "add_revision"))
    assert issue == "ok"
    assert isinstance(delete, KitsetHeld) and "1 (КБ1)" in str(delete)
    assert [_count(pg_sessions, model) for model in (KitsetRow, ProjectTechcardRow, TechcardRevisionRow, TdIssueRow)] == [1, 1, 1, 1]


def test_a_project_being_deleted_beats_a_waiting_issue_and_leaves_no_row(pg_sessions, monkeypatch):
    actor = Actor(id=uuid4(), name="Тест", department="")
    card = _project_with_a_draft(pg_sessions, actor)
    delete, issue = _race(lambda: _delete_project(pg_sessions, actor), lambda: _issue(pg_sessions, card, actor),
                          *_pause_after(monkeypatch, "delete_project"))
    assert delete == "ok"
    assert isinstance(issue, StaleDataError)  # the API answers 409 «изменена конкурентно»
    assert [_count(pg_sessions, model) for model in (KitsetRow, ProjectTechcardRow, TechcardRevisionRow, TdIssueRow)] == [0, 0, 0, 0]


def test_two_edits_of_one_issued_etk_make_one_revision_and_one_conflict(pg_sessions, monkeypatch):
    """The loser leaves no trace: not in the card, not in its revisions, not in the ТД kit that follows them."""
    actor = Actor(id=uuid4(), name="Тест", department="")
    _staff(pg_sessions)  # the signers are known, so the kit is approved by itself, as in the shop
    issued = _issue(pg_sessions, _project_with_a_draft(pg_sessions, actor), actor)
    first, second = _race(lambda: _edit(pg_sessions, issued, actor, "Резка"), lambda: _edit(pg_sessions, issued, actor, "Обжим"),
                          *_pause_after(monkeypatch, "add_revision"))
    assert first == "ok" and isinstance(second, StaleDataError)
    with pg_sessions() as session:
        card = session.get(ProjectTechcardRow, issued.id)
        assert (card.revision, card.version, card.document["operations"][0]["name"]) == (2, issued.version + 1, "Резка")
        revisions = session.scalars(select(TechcardRevisionRow).order_by(TechcardRevisionRow.revision)).all()
        assert [(row.revision, row.document["operations"][0]["name"]) for row in revisions] == [(1, "Обработка A"), (2, "Резка")]
        kits = session.scalars(select(TdIssueRow).order_by(TdIssueRow.change_no)).all()
        assert [(kit.change_no, kit.status, kit.etk_revision) for kit in kits] == [(0, "annulled", 1), (1, "active", 2)]
        assert kits[1].snapshot["document"]["operations"][0]["name"] == "Резка"


# ── Замена базы сервера: scripts/sqlite_to_postgres.py --yes ─────────────


def _administrator(name):
    """The same login on the server and in the local base: one of the two rows has to go."""
    return IdentityUserRow(id=uuid4(), login="admin", email="admin@example.test", name=name, department="Офис", role="admin",
                           site=None, active=True)


@pytest.fixture
def replace_server(pg_sessions, tmp_path, monkeypatch):
    """The script over the throwaway schema as the server and, as the local ERP, a SQLite base with one mark, one account and
    one journal row: `replace_server("--yes")` replaces, `replace_server("--check")` only asks."""
    script = Path(__file__).parents[3] / "scripts" / "sqlite_to_postgres.py"
    spec = importlib.util.spec_from_file_location("sqlite_to_postgres", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    source = tmp_path / "real.db"
    engine = create_engine(f"sqlite+pysqlite:///{source}", poolclass=NullPool)
    create_schema(engine)
    with Session(engine) as session:
        session.add_all([_administrator("Из локальной базы"), AuditEventRow(
            id=uuid4(), aggregate_id=uuid4(), event_type="local", actor_id=uuid4(), actor_name="Тест", actor_department="",
            occurred_at=NOW, details={})])
        session.commit()
    engine.dispose()
    with closing(sqlite3.connect(source)) as local:
        local.execute("CREATE TABLE alembic_version (version_num VARCHAR(32))")
        local.execute("INSERT INTO alembic_version VALUES ('same')")
        local.execute("INSERT INTO operations_job_marks (key, value, marked_at) VALUES ('from', 'local', '2026-12-21 09:00:00')")
        local.commit()
    with pg_sessions() as session:
        schema = session.scalar(select(func.current_schema()))
        session.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32))"))
        session.execute(text("INSERT INTO alembic_version VALUES ('same')"))
        session.commit()
    server = _pg_url().update_query_dict({"options": f"-csearch_path={schema} -clock_timeout=5000"})
    monkeypatch.setenv("ERP_DATABASE_URL", server.render_as_string(hide_password=False))
    zone = ["--source-zone", "Europe/Berlin"] if "--source-zone" in script.read_text(encoding="utf-8") else []  # #1567

    def run(mode):
        monkeypatch.setattr(sys, "argv", [script.name, *(["--check"] if mode == "--check" else ["--sqlite", str(source), mode, *zone])])
        return module.main()

    run.script = module
    return run


def _marks(pg_sessions):
    with pg_sessions() as session:
        return session.execute(text("SELECT key, value FROM operations_job_marks")).all()


def _refused(replace_server, mode, answer):
    with pytest.raises(SystemExit) as refused:
        replace_server(mode)
    assert str(refused.value) == f"{answer} — ничего не записано."


def _documents(cards, revisions, issues):
    return (f"На сервере есть документы, которые хранят 5 лет: выданных ЭТК {cards}, ревизий ЭТК {revisions}, выпусков ТД {issues}. "
            "Замена данных стёрла бы их")


def test_the_server_with_issued_documents_is_not_replaced(pg_sessions, replace_server):
    actor = Actor(id=uuid4(), name="Тест", department="")
    _staff(pg_sessions)
    _issue(pg_sessions, _project_with_a_draft(pg_sessions, actor), actor)
    _refused(replace_server, "--yes", _documents(1, 1, 1))
    with pg_sessions() as reader:  # people work while the server is asked: the question waits for no lock of theirs
        reader.scalars(select(ProjectTechcardRow)).all()
        _refused(replace_server, "--check", _documents(1, 1, 1))
    assert _count(pg_sessions, TechcardRevisionRow) == _count(pg_sessions, TdIssueRow) == _count(pg_sessions, ProjectTechcardRow) == 1

    with pg_sessions() as session:  # an issued ETK without its revision and kit rows is an issued ETK all the same
        for model in (TdIssueRow, TechcardRevisionRow):
            for row in session.scalars(select(model)):
                session.delete(row)
        session.commit()
    _refused(replace_server, "--check", _documents(1, 0, 0))
    _refused(replace_server, "--yes", _documents(1, 0, 0))
    assert _marks(pg_sessions) == []


def test_a_server_where_people_have_worked_is_not_replaced(pg_sessions, replace_server):
    """Nothing is issued, but the journal and the evidence tables hold rows, and the base lets nobody empty them (0273)."""
    _project_with_a_draft(pg_sessions, Actor(id=uuid4(), name="Тест", department=""))
    with pg_sessions() as session:
        session.add(ProductionPlanBaselineRow(id=uuid4(), number=1, created_at=NOW, created_by_id=uuid4(), created_by="Тест", skipped=0))
        session.commit()
    journal = _count(pg_sessions, AuditEventRow)
    for mode in ("--check", "--yes"):
        _refused(replace_server, mode, "На сервере уже есть журнал действий и записи под паспортами: "
                                       f"audit_events {journal}, production_plan_baselines 1. Их база не отдаёт: "
                                       "перенос возможен только в новую пустую базу")
    assert _marks(pg_sessions) == [] and _count(pg_sessions, AuditEventRow) == journal > 0
    assert _count(pg_sessions, KitsetRow) == _count(pg_sessions, ProjectTechcardRow) == 1


def test_a_server_whose_vna_was_checked_is_not_replaced(pg_sessions, replace_server):
    """The journal of the checks is evidence too (0274): even alone, without a line in the audit journal, it holds the server.
    The replacement used to empty it with the rest."""
    vna = uuid4()
    with pg_sessions() as session:
        session.add(ProductionInstrumentRow(id=vna, version=1, inventory_number="СИ.002", name="ВАЦ", instrument_type="ВАЦ",
                                            kind="Средство измерений", status="Поверка не подтверждена", serial_number="10000001"))
        session.flush()
        session.add(VnaCheckRow(id=uuid4(), instrument_id=vna, kind="session", passed=True, performed_at=NOW, recorded_at=NOW,
                                source="проверка", payload_hash="0" * 64, operator="", actor="Контролёр", calibration_id="",
                                acm_serial="", profile="", reference="", note=""))
        session.commit()
    for mode in ("--check", "--yes"):
        _refused(replace_server, mode, "На сервере уже есть журнал действий и записи под паспортами: production_vna_checks 1. "
                                       "Их база не отдаёт: перенос возможен только в новую пустую базу")
    assert _count(pg_sessions, VnaCheckRow) == _count(pg_sessions, ProductionInstrumentRow) == 1 and _marks(pg_sessions) == []


def test_nobody_writes_to_the_server_between_the_count_and_the_commit(pg_sessions, replace_server, monkeypatch):
    """A row of the old server written after its journal was counted would stay in the new base."""
    counted = replace_server.script.refuse_to_drop_evidence

    def count_and_let_another_write(conn):
        counted(conn)
        for late in (AuditEventRow(id=uuid4(), aggregate_id=uuid4(), event_type="late", actor_id=uuid4(), actor_name="Тест",
                                   actor_department="", occurred_at=NOW, details={}), _administrator("Опоздавший")):
            with pg_sessions() as session, pytest.raises(DBAPIError) as waited:
                session.execute(text("SET LOCAL lock_timeout = '200ms'"))
                session.add(late)
                session.flush()
            assert waited.value.orig.sqlstate == "55P03"  # lock_not_available: the writer waits for the replacement

    monkeypatch.setattr(replace_server.script, "refuse_to_drop_evidence", count_and_let_another_write)
    assert replace_server("--yes") == 0
    with pg_sessions() as session:
        assert session.scalars(select(AuditEventRow.event_type)).all() == ["local"]


def test_a_new_server_gets_the_local_base_with_its_journal(pg_sessions, replace_server, capsys):
    """An account and a project card, nothing in the journal. The account goes by DELETE: signatures refer to accounts, and a
    TRUNCATE would reach them."""
    with SqlAlchemyTechcardsUnitOfWork(pg_sessions) as uow:
        uow.kitsets.save(Kitset(project="621К.2", customer="", calc_source="", updated_at=NOW, updated_by="Тест", created_at=NOW,
                                assemblies=(KitAssembly(index="КБ1", name="Жгут", run=Decimal(5)),)))
        uow.commit()
    with pg_sessions() as session:
        session.add(_administrator("С нового сервера"))
        session.commit()
    assert replace_server("--check") == 0 and "можно заменить" in capsys.readouterr().out
    assert (_marks(pg_sessions), _count(pg_sessions, KitsetRow)) == ([], 1)  # the question changes nothing

    assert replace_server("--yes") == 0
    assert _marks(pg_sessions) == [("from", "local")] and _count(pg_sessions, KitsetRow) == 0
    with pg_sessions() as session:
        assert session.scalars(select(IdentityUserRow.name)).all() == ["Из локальной базы"]
        assert session.scalars(select(AuditEventRow.event_type)).all() == ["local"]


# ── «Обновить из расчёта» и КБ, которой в расчёте больше нет (workflows/kitset_refresh.py) ──────────────────────────


def _refresh_command(actor, *indexes, run="4"):
    from app.modules.techcards.kitsets import CalcKitset, KitComponent
    from app.workflows.project_kitset import LoadKitsetCommand

    return LoadKitsetCommand(
        data=CalcKitset(project="621К.2", customer="ООО Заказчик", calc_source="c", assemblies=tuple(
            KitAssembly(index=index, name=f"Жгут {index}", run=Decimal(run), components=(
                KitComponent(article="43025-0400", type="Разъём", name="Корпус Molex", per_unit=Decimal("2")),))
            for index in indexes)),
        number="621К.2", deadline=None, ship={}, actor=actor, now=NOW,
    )


def _refresh_factories(pg_sessions):
    from app.modules.shipping.infrastructure import SqlAlchemyShippingUnitOfWork

    return (lambda: SqlAlchemyTechcardsUnitOfWork(pg_sessions), lambda: SqlAlchemyProductionUnitOfWork(pg_sessions),
            lambda: SqlAlchemyShippingUnitOfWork(pg_sessions))


def test_a_refresh_keeps_a_kb_whose_goods_row_a_deferred_foreign_key_holds(pg_sessions):
    """Внешние ключи на бою DEFERRABLE INITIALLY DEFERRED: без проверки в точке сохранения отказ пришёл бы на COMMIT."""
    from app.modules.production.infrastructure import ProductionArchiveItemRow
    from app.modules.shipping.infrastructure import FinishedGoodRow
    from app.workflows.project_kitset import load_kitset

    actor = Actor(id=uuid4(), name="Тест", department="")
    factories = _refresh_factories(pg_sessions)
    load_kitset(_refresh_command(actor, "КБ1", "КБ2", "КБ3"), *factories)
    with pg_sessions() as session:
        [name] = session.scalars(text(
            "SELECT c.conname FROM pg_constraint c WHERE c.contype = 'f' AND c.conrelid = 'production_archive_items'::regclass "
            "AND c.confrelid = 'finished_goods'::regclass")).all()
        session.execute(text(
            f'ALTER TABLE production_archive_items ALTER CONSTRAINT "{name}" DEFERRABLE INITIALLY DEFERRED'))
        good_id = session.scalar(select(FinishedGoodRow.id).where(FinishedGoodRow.item_index == "КБ2"))
        session.add(ProductionArchiveItemRow(
            id=good_id, finished_good_id=good_id, project="621К.2", item_index="КБ2", product_designation="ABC",
            item_serial=1, factory_number="FRX.2612.ABC.1", status="Сдано на ГП",
            reason="Отгружено до заводских номеров", created_at=NOW,
        ))
        session.commit()

    result = load_kitset(_refresh_command(actor, "КБ1", run="9"), *factories)

    assert result.notes[0] == (
        "КБ2 больше нет в расчёте, в заказе оставлена: в готовой продукции уже есть движение.")
    assert result.notes[1].startswith("КБ3 больше нет в расчёте — снята с заказа.")
    with factories[0]() as uow:
        stored = uow.kitsets.get("621К.2")
    assert [(item.index, item.run) for item in stored.live_assemblies] == [("КБ1", Decimal("9")), ("КБ2", Decimal("4"))]
    with pg_sessions() as session:
        assert set(session.scalars(select(FinishedGoodRow.item_index))) == {"КБ1", "КБ2"}


def test_a_send_waiting_for_a_refresh_never_creates_a_request_of_a_kb_the_refresh_took_out(pg_sessions, monkeypatch):
    from datetime import date

    from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
    from app.modules.techcards.kitset_infrastructure import SqlAlchemyKitsetRepository
    from app.workflows.project_kitset import KbExcludedMeanwhile, issue_from_kitset, load_kitset

    actor = Actor(id=uuid4(), name="Тест", department="")
    factories = _refresh_factories(pg_sessions)
    load_kitset(_refresh_command(actor, "КБ1", "КБ2"), *factories)
    with factories[0]() as uow:
        seen = uow.kitsets.get("621К.2")
    locked, release = threading.Event(), threading.Event()
    real = SqlAlchemyKitsetRepository.save

    def save_then_wait(self, kitset, *, expected_version=None):
        real(self, kitset, expected_version=expected_version)
        locked.set()
        assert release.wait(15)

    monkeypatch.setattr(SqlAlchemyKitsetRepository, "save", save_then_wait)
    outcome: dict[str, object] = {}

    def run(name, action):
        try:
            outcome[name] = action()
        except Exception as error:  # noqa: BLE001
            outcome[name] = error

    refresh = threading.Thread(target=run, args=("refresh", lambda: load_kitset(_refresh_command(actor, "КБ1"), *factories)))
    send = threading.Thread(target=run, args=("send", lambda: issue_from_kitset(
        seen, date(2027, 1, 15), actor, NOW, lambda: SqlAlchemyFulfillmentUnitOfWork(pg_sessions), indexes=["КБ2"])))
    refresh.start()
    assert locked.wait(15)
    send.start()
    send.join(1.0)
    assert send.is_alive(), "the send must wait for the project lock held by the refresh"
    release.set()
    refresh.join(20)
    send.join(20)
    assert "снята с заказа" in outcome["refresh"].notes[0]
    assert isinstance(outcome["send"], KbExcludedMeanwhile), outcome["send"]
    with SqlAlchemyFulfillmentUnitOfWork(pg_sessions) as uow:
        assert uow.fulfillment.list(limit=5) == []
