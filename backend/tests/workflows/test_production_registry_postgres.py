"""Opt-in real PostgreSQL run of «Реестр изделий» (SQL-агрегаты: GROUP BY, ROW_NUMBER, VALUES-CTE с ::UUID, CASE); isolated
schema in loopback erp_stock_test only (CI job migrations-pg).

The registry reads were written against SQLite; production is PostgreSQL 16. The same small realistic data as the SQLite
tests of `test_production_registry_api.py` (cancelled task, ОТК review + checks, КСВН, passport, warehouse goods with
shipments, archive numbers of a КБ without serials, warehouse pieces beyond the items) goes through the list and the КБ
card endpoints' functions on a real PostgreSQL, behind the read-only production unit of work the GET screens use."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
import importlib.util
import os
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.infrastructure import (
    ProductionArchiveItemRow, ProductionBoxRow, ProductionInstrumentRow, ProductionQcRejectedPieceRow,
    ProductionQcReviewCheckRow, ProductionQcReviewRow, ProductionSerialRow, ProductionTaskRow, ProductionVswrMeasurementRow,
    SqlAlchemyProductionReadUnitOfWork,
)
from app.modules.production.passport_documents import ProductionPassportDocumentRow
from app.modules.production.plan import normalize_project_number
from app.modules.shipping.infrastructure import FinishedGoodMoveRow, FinishedGoodRow
from app.shared.persistence import Base
from app.workflows import production_registry_api as registry

_MIGRATION = Path(__file__).parents[2] / "migrations" / "versions" / "0246_archive_factory_numbers.py"
_spec = importlib.util.spec_from_file_location("migration_0246_registry_pg", _MIGRATION)
migration = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(migration)

PROJECT = "831К.1"
BARE_PROJECT = "700К.1"
NOW = datetime(2026, 12, 1, 9, tzinfo=UTC)
CREATED = datetime(2026, 12, 7, 9, tzinfo=UTC)


def _closure(tables):
    seen, stack = {}, list(tables)
    while stack:
        current = stack.pop()
        if current.name not in seen:
            seen[current.name] = current
            stack.extend(key.column.table for key in current.foreign_keys)
    return list(seen.values())


def registry_tables():
    """Every table the registry reads, with the closure over their foreign keys."""
    rows = (ProductionSerialRow, ProductionTaskRow, ProductionQcReviewRow, ProductionQcReviewCheckRow,
            ProductionVswrMeasurementRow, ProductionPassportDocumentRow, ProductionBoxRow, FinishedGoodRow,
            FinishedGoodMoveRow, ProductionArchiveItemRow,
            ProductionQcRejectedPieceRow)   # замер до доработки по браку коробки не в счёт (`box_marks`)
    tables = {table.name: table for table in _closure([row.__table__ for row in rows])}
    # selectin children of the measurement row (loaded with the ORM entity).
    for name in ("production_vswr_traces", "production_vswr_files"):
        tables.update({table.name: table for table in _closure([Base.metadata.tables[name]])})
    return list(tables.values())


@pytest.fixture
def engine(tmp_path):
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        # Без PostgreSQL те же сценарии идут на SQLite (набор таблиц — только то, что читает реестр: чтение лишней таблицы
        # здесь тоже падает, как на PostgreSQL); PostgreSQL проверяет CI (job migrations-pg).
        result = create_engine(f"sqlite+pysqlite:///{(tmp_path / 'registry.db').as_posix()}")
        Base.metadata.create_all(result, tables=registry_tables())
        yield result
        result.dispose()
        return
    url = make_url(raw)
    if url.drivername not in {"postgresql", "postgresql+psycopg"} or url.host not in {"localhost", "127.0.0.1", "::1"} \
            or url.database != "erp_stock_test" or url.query:
        pytest.fail("Registry tests require PostgreSQL on loopback, database erp_stock_test, no URL options")
    url = url.set(drivername="postgresql+psycopg")
    schema = f"erp_registry_{uuid4().hex}"
    options = {"connect_timeout": 5, "hostaddr": "::1" if url.host == "::1" else "127.0.0.1",
               "options": "-cstatement_timeout=15000 -clock_timeout=10000 -cidle_in_transaction_session_timeout=30000"}
    admin = create_engine(url, poolclass=NullPool, connect_args=options)
    result = create_engine(url, poolclass=NullPool, isolation_level="READ COMMITTED",
                           connect_args={**options, "options": options["options"] + f" -csearch_path={schema}"})
    created = False
    try:
        with admin.begin() as connection:
            connection.execute(CreateSchema(schema))
        created = True
        Base.metadata.create_all(result, tables=registry_tables())
        yield result
    finally:
        result.dispose()
        if created:
            with admin.begin() as connection:
                connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def _task(session, number, item, status, serial_statuses, *, first_k=1):
    """Задание КБ с изделиями (позиция 1…n, заводской номер k = first_k…); возвращает id изделий по позиции."""
    task_id = uuid4()
    session.add(ProductionTaskRow(
        id=task_id, number=number, source_idempotency_key=f"key-{number}", source_fingerprint="0" * 64, version=1,
        created_at=NOW, project=PROJECT, item=item, name=f"Сборка {item}", quantity=len(serial_statuses), status=status,
        launched_by="Мастер"))
    session.flush()
    ids = []
    for position, serial_status in enumerate(serial_statuses, 1):
        k = first_k + position - 1
        serial_id = uuid4()
        session.add(ProductionSerialRow(
            id=serial_id, serial_number=f"{number}-{position}", task_id=task_id, position=position, status=serial_status,
            item_serial=k, product_designation=item, factory_number=f"FRX.831К.1.{item}.{k}"))
        ids.append(serial_id)
    session.flush()
    return ids


def _goods(session, project, item, *, ordered, accepted, packed, sent, name="Склад ГП", moves=()):
    good_id = uuid4()
    session.add(FinishedGoodRow(
        id=good_id, version=1, project=project, item_index=item, customer="", article="", name=name, unit="шт",
        ordered=Decimal(ordered), accepted=Decimal(accepted), shipped=Decimal(packed), sent=Decimal(sent),
        before_erp=Decimal(0), note="", location="", transferred=Decimal(0), received_at=date(2026, 10, 2),
        project_key=normalize_project_number(project)))
    session.flush()
    for kind, source, target, quantity, when in moves:
        session.add(FinishedGoodMoveRow(
            id=uuid4(), finished_good_id=good_id, project_key=normalize_project_number(project), item_index=item,
            kind=kind, quantity=Decimal(quantity), from_state=source, to_state=target, actor="Склад",
            occurred_at=datetime.fromisoformat(when).replace(tzinfo=UTC), reason=""))
    session.flush()
    return good_id


def seed(engine):
    """КБ1 (задания: 4 изделия + отменённое на 2, склад принял 5, отгрузил 3), КБ2 (2 изделия, склад принял 2), КБ3 (без
    заданий: 10 архивных номеров, склад 12/8), КБ7 другого проекта (только штуки склада)."""
    with Session(engine) as session:
        inspector = uuid4()
        session.add(IdentityUserRow(id=inspector, login="otk", email="otk@example.test", name="Контролёр", department="ОТК",
                                    role="staff", site="ЦАР", active=True))
        instrument = uuid4()
        session.add(ProductionInstrumentRow(
            id=instrument, version=1, inventory_number="VNA-1", name="Анализатор", instrument_type="ВАЦ",
            kind="Средство измерений", category="СИ", status="Действует", verification_number="С-1",
            verified_at=datetime(2026, 1, 1, tzinfo=UTC), verification_due=datetime(2027, 1, 1, tzinfo=UTC)))
        session.flush()
        first, *_rest = _task(session, "ПЗ-0001", "КБ1", "Запущено", ["Принято ОТК", "В работе", "В работе", "Брак"])
        _task(session, "ПЗ-0002", "КБ1", "Отменено", ["В работе", "В работе"], first_k=5)
        _task(session, "ПЗ-0003", "КБ2", "Запущено", ["В работе", "В работе"])

        measurement = uuid4()
        session.add(ProductionVswrMeasurementRow(
            id=measurement, serial_id=first, attempt=1, instrument_id=instrument, band_from_mhz=Decimal(100),
            band_to_mhz=Decimal(1000), max_vswr=Decimal("1.3"), max_vswr_mhz=Decimal(500), norm={}, norm_vswr_max=Decimal("1.5"),
            verdict="pass", verdict_manual=False, verdict_reason="", inspector_id=inspector, inspector_name="Контролёр",
            measured_at=datetime(2026, 12, 1, 12, tzinfo=UTC), file_name="s11.s2p", content=b"x", points=2, file_meta={},
            trace=[], loss_verdict="undefined"))
        session.flush()
        review = uuid4()
        decided = datetime(2026, 12, 2, 10, tzinfo=UTC)
        session.add(ProductionQcReviewRow(
            id=review, serial_id=first, attempt=1, state="accepted", version=1, etk_revision=1, opened_at=NOW,
            inspector_id=inspector, inspector_name="Контролёр", decided_at=decided))
        session.flush()
        session.add_all([
            ProductionQcReviewCheckRow(review_id=review, position=1, kind="visual", title="Осмотр", required=True,
                                       result="ok", checked_by="Контролёр", checked_at=decided),
            ProductionQcReviewCheckRow(review_id=review, position=2, kind="vswr", title="КСВН", required=True, result="ok",
                                       checked_by="Контролёр", checked_at=decided, instrument_id=instrument,
                                       vswr_measurement_id=measurement)])
        session.add(ProductionPassportDocumentRow(
            id=uuid4(), serial_id=first, measurement_id=measurement, basis_key="m:1", version=1,
            factory_number="FRX.831К.1.КБ1.1", file_name="passport.pdf", pdf=b"%PDF", sha256="0" * 64,
            issued_at=decided, issued_by="Контролёр"))

        _goods(session, PROJECT, "КБ1", ordered=5, accepted=5, packed=3, sent=3, moves=[
            ("accept", "production", "accepted", 5, "2026-12-01T09:00:00"), ("ship", "packed", "shipped", 3, "2026-12-05T08:00:00")])
        _goods(session, PROJECT, "КБ2", ordered=2, accepted=2, packed=0, sent=0, moves=[
            ("accept", "production", "accepted", 2, "2026-12-03T09:00:00")])
        archived = _goods(session, PROJECT, "КБ3", ordered=12, accepted=12, packed=8, sent=8, name="Шлейф архивный", moves=[
            ("accept", "production", "accepted", 12, "2026-10-02T09:00:00"), ("ship", "packed", "shipped", 8, "2026-10-09T08:00:00")])
        _goods(session, BARE_PROJECT, "КБ7", ordered=2000, accepted=2000, packed=2000, sent=1500, name="Шлейф без номеров", moves=[
            ("accept", "production", "accepted", 2000, "2026-10-02T09:00:00"), ("ship", "packed", "shipped", 1500, "2026-10-09T08:00:00")])
        # The migration's own set-based INSERT … SELECT (generate_series on PostgreSQL): k 1–10, first 6 shipped.
        migration.fill_items(session.connection(), good_id=archived, project=PROJECT, item_index="КБ3",
                             designation=migration.kb_designation("КБ3"), first=1, pieces=10, shipped=6, now=CREATED)
        session.commit()


@pytest.fixture
def api(engine, monkeypatch):
    seed(engine)
    monkeypatch.setattr(registry, "_plan", lambda *_args: None)   # ЭТК и справочники в этом срезе не сидируются
    factory = lambda: SqlAlchemyProductionReadUnitOfWork(sessionmaker(engine, expire_on_commit=False))  # noqa: E731

    class Api:
        @staticmethod
        def listing(**params):
            return registry.production_registry(None, factory, **params)

        @staticmethod
        def card(item, project=PROJECT, **params):
            return registry.production_registry_kb(None, factory, None, None, datetime(2026, 12, 8, 9, tzinfo=UTC),
                                                   project=project, item=item, **params)

    return Api


def _group(body, item):
    return next(group for group in body["groups"] if group["item"] == item)


def test_list_without_filters_counts_every_group_in_pieces(api):
    body = api.listing()
    assert {group["item"] for group in body["groups"]} == {"КБ1", "КБ2", "КБ3", "КБ7"} and body["total"] == 4
    one = _group(body, "КБ1")
    # Склад принял 5, изделий под выдачу 3 (одно в браке): сверх изделий 2 штуки, одна объяснена браком («склад принял 5, годных 3»).
    assert one["items"] == 4 and one["unnumbered"] == 1 and one["no_serials"] is False
    assert one["warehouse_conflict"] == {"accepted": 5, "good": 3}
    assert one["counts"]["Отгружено"] == 3 and one["counts"]["Сдано на ГП"] == 1 and one["counts"]["Брак"] == 1
    assert one["counts"]["Принято ОТК"] == 0 and one["counts"]["В работе"] == 0
    assert one["passed"] == 1 and one["passports"] == 1 and one["measured"] == 1 and one["controls"] == ["visual", "vswr"]
    assert one["goods"]["sent"] == 3 and one["goods"]["accepted"] == 5 and one["goods"]["shipped_at"] == "2026-12-05"
    two = _group(body, "КБ2")
    assert two["items"] == 2 and two["counts"]["Сдано на ГП"] == 2 and two["counts"]["В работе"] == 0
    archive = _group(body, "КБ3")
    assert archive["archive"] == 10 and archive["numbered"] == 10 and archive["items"] == 10 and archive["tasks"] == []
    assert archive["counts"]["Отгружено"] == 8 and archive["counts"]["Сдано на ГП"] == 4 and archive["unnumbered"] == 2
    assert archive["no_qc"] == 0 and archive["date_from"] == "2026-10-02" and archive["date_to"] == "2026-10-09"
    bare = _group(body, "КБ7")
    assert bare["no_serials"] is True and bare["counts"]["Отгружено"] == 1500 and bare["counts"]["Сдано на ГП"] == 500
    assert body["counts"]["Отгружено"] == 3 + 8 + 1500 and body["projects"] == [BARE_PROJECT, PROJECT]
    # Заказы — свежие первыми, КБ внутри заказа — по номеру.
    fresh = {}
    for group in body["groups"]:
        fresh[group["project"]] = max(fresh.get(group["project"], ""), group["last"])
    order = [(group["project"], group["item"]) for group in body["groups"]]
    newest = sorted(sorted(fresh), key=lambda project: fresh[project], reverse=True)
    assert order == sorted(order, key=lambda pair: (newest.index(pair[0]), int(pair[1][2:])))


def test_cancelled_tasks_are_shown_on_request_only(api):
    default = api.listing()
    assert "Задание отменено" not in {name for name, count in default["counts"].items() if count}
    shown = api.listing(cancelled=True)
    cancelled = _group(shown, "КБ1")
    assert cancelled["counts"]["Задание отменено"] == 2


def test_status_tab_shipped_counts_pieces_of_that_status_only(api):
    tab = api.listing(status="Отгружено")
    assert {group["item"] for group in tab["groups"]} == {"КБ1", "КБ3", "КБ7"}
    assert tab["items"] == 3 + 8 + 1500
    assert all(group["counts"]["Сдано на ГП"] == 0 for group in tab["groups"])
    assert api.listing(status="Брак")["items"] == 1


def test_word_search_and_period_filter(api):
    assert [group["item"] for group in api.listing(q="шлейф")["groups"]] == ["КБ3", "КБ7"] or \
        {group["item"] for group in api.listing(q="шлейф")["groups"]} == {"КБ3", "КБ7"}
    assert {group["item"] for group in api.listing(q="сборка кб2")["groups"]} == {"КБ2"}
    assert api.listing(q="нет-такого")["total"] == 0
    assert api.listing(project=BARE_PROJECT)["total"] == 1
    october = api.listing(date_from=date(2026, 10, 8), date_to=date(2026, 10, 10))
    assert {group["item"] for group in october["groups"]} == {"КБ3", "КБ7"} and october["counts"]["Отгружено"] == 8 + 1500
    assert "КБ1" not in {group["item"] for group in api.listing(date_from=date(2026, 12, 6))["groups"]}


def test_exact_search_by_serial_and_by_archive_number(api):
    serial = api.listing(q="frx.831k.1.кб1.1")
    assert [group["item"] for group in serial["groups"]] == ["КБ1"] and serial["items"] == 1
    assert serial["groups"][0]["unnumbered"] == 0 and sum(serial["counts"].values()) == 1
    archived = api.listing(q="FRX.831К.1.КБ3.009")
    assert [group["item"] for group in archived["groups"]] == ["КБ3"] and archived["items"] == 1
    assert {name: count for name, count in archived["counts"].items() if count} == {"Сдано на ГП": 1}
    assert api.listing(q="FRX.831К.1.КБ3.99")["total"] == 0
    by_serial = api.card("КБ1", q="FRX.831К.1.КБ1.1")
    assert by_serial["shown"] == 1 and by_serial["rows"][0]["factory_number"] == "FRX.831К.1.КБ1.1"
    by_archive = api.card("КБ3", q="FRX.831К.1.КБ3.9")
    assert by_archive["shown"] == 1 and [row["position"] for row in by_archive["rows"]] == [9]


def test_card_pages_of_task_items_then_archive_items(api):
    card = api.card("КБ1")
    assert card["shown"] == 4 and [row["position"] for row in card["rows"]] == [1, 2, 3, 4]
    assert [row["status"] for row in card["rows"]] == ["Отгружено", "Отгружено", "Отгружено", "Брак"]
    first = card["rows"][0]
    assert first["stored_status"] == "Принято ОТК" and first["derived"] and not first["no_qc"]
    assert first["vswr"]["verdict"] == "pass" and first["passport"]["version"] == 1 and set(first["checks"]) == {"visual", "vswr"}
    assert card["unnumbered"] == 1 and card["warehouse_conflict"] == {"accepted": 5, "good": 3}
    assert card["columns"] == ["visual", "vswr"]
    page = api.card("КБ1", offset=2, limit=2)
    assert [row["position"] for row in page["rows"]] == [3, 4] and page["shown"] == 4
    archive = api.card("КБ3", limit=4)
    assert archive["shown"] == 10 and [row["position"] for row in archive["rows"]] == [1, 2, 3, 4]
    tail = api.card("КБ3", offset=6, limit=4)["rows"]
    assert [(row["position"], row["status"], row["stored_status"], row["derived"]) for row in tail] == [
        (7, "Отгружено", "Сдано на ГП", True), (8, "Отгружено", "Сдано на ГП", True),
        (9, "Сдано на ГП", "Сдано на ГП", True), (10, "Сдано на ГП", "Сдано на ГП", True)]


def test_card_status_filter_and_cancelled_card(api):
    handed = api.card("КБ3", status="Сдано на ГП")
    assert handed["shown"] == 2 and [row["position"] for row in handed["rows"]] == [9, 10]
    assert handed["rows"][0]["date"] == "2026-10-02" and handed["rows"][0]["no_qc"] is False
    shipped = api.card("КБ1", status="Отгружено")
    assert shipped["shown"] == 3 and sorted(row["no_qc"] for row in shipped["rows"]) == [False, True, True]
    assert api.card("КБ1", status="Брак")["shown"] == 1
    cancelled = api.card("КБ1", cancelled=True)
    assert {row["status"] for row in cancelled["rows"]} >= {"Задание отменено"}
    bare = api.card("КБ7", project=BARE_PROJECT)
    assert bare["no_serials"] is True and bare["rows"] == [] and bare["goods"]["sent"] == 1500


def test_search_by_part_of_a_factory_number(api):
    """Часть номера (strpos по номерам изделий и архива): «кб3.1» — архивные 1 и 10 КБ3, «КБ1.1» — изделие 1 КБ1."""
    archived = api.listing(q="кб3.1")
    assert [(group["item"], group["archive"]) for group in archived["groups"]] == [("КБ3", 2)]
    card = api.card("КБ3", q="kb3.1")
    assert card["shown"] == 2 and [row["position"] for row in card["rows"]] == [1, 10]
    serial = api.listing(q="КБ1.1")
    assert [(group["item"], group["items"]) for group in serial["groups"]] == [("КБ1", 1)]
    assert [row["factory_number"] for row in api.card("КБ1", q="КБ1.1")["rows"]] == ["FRX.831К.1.КБ1.1"]
    assert api.listing(q="КБ9.9")["total"] == 0
