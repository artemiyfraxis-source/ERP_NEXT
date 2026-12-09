"""Реестр id записей «Базы данных» (0251): каждая живая запись зарегистрирована под своей базой, репозиторий держит
реестр в ногу при создании, переносе, удалении и перезагрузке зеркала; журнал «склад → база данных» ссылается на реестр,
так что перенос записи его не рвёт, а удаление обнуляет ссылку. Миграция: заполнение, сверка, отказ на «сироте», откат."""

import sqlite3
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from alembic import command
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.modules.references.domain import (
    ReferenceValidationError, StockArticle, StockLinkEntry, StockLinkEvent, TechOperationRecord, TechOperationTab,
)
from app.modules.references.infrastructure import (
    REGISTRY_TABS, STOCK_LINK_TABS, ConsumableRecordRow, ReferenceRecordRow, ReferenceStockLinkRow,
    SqlAlchemyReferencesUnitOfWork, TechOperationRecordRow, _record_union,
)
from app.modules.warehouse.domain import StockLot
from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseUnitOfWork
from app.shared.persistence import create_schema
from tests.references.test_stock_links_migration import LOT, _insert
from tests.shipping.test_pack_decision_migration import _config

NOW = datetime(2026, 12, 8, 10, 0)
ACTOR = UUID(int=7)
FIELDS = {"mat": {"Наименование": "Флюс", "Группа": "Расходник"}}


@pytest.fixture()
def sessions():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    event.listen(engine, "connect", lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))
    create_schema(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    engine.dispose()


@pytest.fixture()
def lot(sessions):
    stock = StockLot.create(warehouse="ЦАР", grn="FRX.26.0000042", package="1", name="Контакт", article="SXH-001T",
                            item_type="Комплектующие", purpose="FRX.001", unit="шт", quantity=Decimal("5"),
                            storage_location="1F4", source_receiving_ids=("20000000-0000-0000-0000-000000000001",))
    with SqlAlchemyWarehouseUnitOfWork(sessions) as uow:
        uow.warehouse.add(stock)
        uow.commit()
    return stock


def _record(tab: str, text: str = "Запись", **extra) -> TechOperationRecord:
    return TechOperationRecord.create(tab=TechOperationTab(tab), display_text=text, search_text=text.casefold(),
                                      source_sheet="", sort_key=text, fields={**FIELDS.get(tab, {}), **extra},
                                      edited_in_erp=True)


def _save(sessions, *records):
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        for record in records:
            uow.tech_operations.save(record)
        uow.commit()


def _link(sessions, lot, record) -> UUID:
    entry = StockLinkEntry(id=uuid4(), occurred_at=NOW, event=StockLinkEvent.LINKED, article=StockArticle(
        lot_id=lot.id, warehouse="ЦАР", grn="FRX.26.0000042", package="1", article="SXH-001T", name="Контакт"),
        record_id=record.id, record_tab=record.tab, record_text=record.display_text, changes=(), actor_id=ACTOR,
        actor_name="Кладовщик")
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        uow.stock_links.add(entry)
        uow.commit()
    return entry.id


def _registry(sessions) -> dict[UUID, str]:
    with sessions() as session:
        return {row.id: row.tab for row in session.scalars(select(ReferenceRecordRow))}


def _live(sessions) -> dict[UUID, str]:
    """The live records of the registered bases, as the screens read them."""
    with sessions() as session:
        rows = _record_union()
        return {row.id: row.tab for row in session.execute(select(rows.c.id, rows.c.tab).where(rows.c.tab.in_(REGISTRY_TABS)))}


def _journal(sessions, link_id):
    with sessions() as session:
        row = session.get(ReferenceStockLinkRow, link_id)
        return row.record_id, row.record_tab


@pytest.mark.parametrize("tab", REGISTRY_TABS)
def test_every_base_registers_its_records_and_the_journal_follows_them(sessions, lot, tab):
    record = _record(tab, "Первая")
    _save(sessions, record)
    assert _registry(sessions) == {record.id: tab} == _live(sessions)
    link = _link(sessions, lot, record) if tab in STOCK_LINK_TABS else None  # СПР.КАБ is view-only: no stock links

    _save(sessions, replace(record, fields={**record.fields, "Примечание": "правка"}))
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        got = uow.tech_operations.get(record.id)
        assert got.fields["Примечание"] == "правка" and got.tab.value == tab
        assert [item.id for item in uow.tech_operations.list(tab=TechOperationTab(tab), query="", limit=10)] == [record.id]
        assert uow.tech_operations.counts()[TechOperationTab(tab)] == 1
    assert _registry(sessions) == {record.id: tab}
    if link:
        assert _journal(sessions, link) == (record.id, tab)

    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        uow.tech_operations.delete(record.id)
        uow.commit()
    assert _registry(sessions) == {} == _live(sessions)
    if link:
        assert _journal(sessions, link) == (None, tab)  # the journal row stays, its record is gone


@pytest.mark.parametrize("start, target", [("ter", "lug"), ("lug", "ter"), ("prov", "cab_coax"), ("cab_lan", "cab_multi")])
def test_a_move_between_bases_keeps_the_id_and_the_journal(sessions, lot, start, target):
    record = _record(start, "Переезд")
    _save(sessions, record)
    link = _link(sessions, lot, record)

    _save(sessions, replace(record, tab=TechOperationTab(target)))
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        assert uow.tech_operations.get(record.id).tab.value == target
    assert _registry(sessions) == {record.id: target} == _live(sessions)
    assert _journal(sessions, link) == (record.id, start)  # the event names the base it happened in

    _save(sessions, replace(record, tab=TechOperationTab(start)))
    assert _registry(sessions) == {record.id: start} == _live(sessions)


def test_a_material_that_becomes_heat_shrink_leaves_the_registry_with_its_journal(sessions, lot):
    record = _record("mat", "ТУТ 8/4")
    _save(sessions, record)
    link = _link(sessions, lot, record)

    _save(sessions, replace(record, fields={"Наименование": "ТУТ 8/4", "Группа": "ТУТ"}))
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        assert uow.tech_operations.get(record.id).tab == TechOperationTab.HEAT_SHRINK
    assert _registry(sessions) == {}  # its id is the heat shrink table's now; the live row left (0260: deleted)
    with sessions() as session:
        assert session.get(ConsumableRecordRow, record.id) is None
        assert session.get(TechOperationRecordRow, record.id) is None
        row = session.get(ReferenceStockLinkRow, link)
        assert (row.record_id, row.heat_shrink_id, row.record_tab) == (None, record.id, "heat_shrink")


def test_a_mirror_reload_keeps_the_registry_equal_to_the_live_records(sessions, lot):
    records = [replace(_record(tab, f"Зеркало {tab}"), mirror_key=f"m-{tab}", edited_in_erp=False) for tab in REGISTRY_TABS]

    def load(batch):
        with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
            uow.tech_operations.replace(tuple(batch), schema_version=1, source_updated_at=None, imported_at=NOW)
            uow.commit()

    load(records)
    assert _registry(sessions) == {record.id: record.tab.value for record in records} == _live(sessions)
    kept = {record.tab.value: record for record in records}
    link = _link(sessions, lot, kept["op"])

    # The second load: new UUIDs from the mirror; stable bases (БД.ОП, «Материалы») keep the stored ids, one base gone.
    again = [replace(record, id=uuid4()) for record in records if record.tab != TechOperationTab.KAB_AWG]
    load(again)
    registry = _registry(sessions)
    assert registry == _live(sessions)
    assert sorted(registry.values()) == sorted(tab for tab in REGISTRY_TABS if tab != "kab_awg")
    assert kept["op"].id in registry and kept["mat"].id in registry
    assert _journal(sessions, link) == (kept["op"].id, "op")


def test_an_orm_writer_past_the_repository_is_registered_too(sessions):
    identifier = uuid4()
    with sessions() as session:
        # БД.ОП: the one registered base still in the shared table («Материалы» have their own since 0260)
        session.add(TechOperationRecordRow(id=identifier, tab="op", display_text="SMA", normalized_search="sma",
                                           source_sheet="", sort_key="SMA", fields={}))
        session.commit()
    assert _registry(sessions) == {identifier: "op"}
    with sessions() as session:
        session.get(TechOperationRecordRow, identifier).tab = "mat"
        with pytest.raises(ReferenceValidationError, match="consumable_records"):
            session.commit()
    assert _registry(sessions) == {identifier: "op"}
    with sessions() as session:
        session.add(ConsumableRecordRow(id=identifier, tab="mat", display_text="SMA", normalized_search="sma",
                                        source_sheet="", sort_key="SMA", fields={}))
        session.delete(session.get(TechOperationRecordRow, identifier))
        session.commit()
    assert _registry(sessions) == {identifier: "mat"}
    with sessions() as session:
        session.delete(session.get(ConsumableRecordRow, identifier))
        session.commit()
    assert _registry(sessions) == {}
    with sessions() as session:
        session.add(TechOperationRecordRow(id=identifier, tab="op", display_text="SMA", normalized_search="sma",
                                           source_sheet="", sort_key="SMA", fields={}))
        session.commit()
    with sessions() as session:
        session.delete(session.get(TechOperationRecordRow, identifier))
        session.commit()
    assert _registry(sessions) == {}


# --- the migration ---

BEFORE = "0249_fulfillment_handouts"
AFTER = "0251_reference_record_registry"


def _tech(connection, identifier, tab, *, archived=False):
    connection.execute("INSERT INTO tech_operation_records (id, tab, display_text, normalized_search, source_sheet,"
                       " sort_key, fields, material_archived) VALUES (?, ?, 'x', 'x', '', 'x', '{}', ?)",
                       (identifier, tab, int(archived)))


def _seeded(tmp_path, monkeypatch, *, orphan: bool):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "registry.db"
    config = _config(path)
    command.upgrade(config, BEFORE)
    ids = {name: uuid4().hex for name in ("ter", "lug", "mat", "op", "archived")}
    with sqlite3.connect(path) as connection:
        connection.execute(
            "INSERT INTO warehouse_lots (id, version, warehouse, grn, package, article, series, name, item_type, purpose,"
            " unit, storage_location, inbound, written_off, reserved, source_receiving_ids)"
            " VALUES (?, 1, 'ЦАР', 'FRX.26.0000042', '', 'SXH-001T', '', 'Контакт', '', '', 'шт', '', 5, 0, 0, '[]')", (LOT,))
        for name in ("ter", "lug", "mat", "op"):
            _tech(connection, ids[name], name)
        _tech(connection, ids["archived"], "mat", archived=True)
        connection.execute("INSERT INTO heat_shrink_records (id, tab, display_text, normalized_search, source_sheet,"
                           " sort_key, fields, material_group, classification_status)"
                           " VALUES (?, 'heat_shrink', 'x', 'x', '', 'x', '{}', 'tut', 'classified')", (ids["archived"],))
        _insert(connection, "j1", record=ids["ter"], tab="ter")
        _insert(connection, "j2", record=ids["mat"], tab="mat")
        _insert(connection, "j3", record=None, tab="op")
        connection.execute("INSERT INTO reference_stock_links (id, occurred_at, event, lot_id, warehouse, grn, package,"
                           " article, name, heat_shrink_id, record_tab, record_text, changes, actor_id, actor_name)"
                           " SELECT 'j4', occurred_at, event, lot_id, warehouse, grn, package, article, name, ?,"
                           " 'heat_shrink', record_text, changes, actor_id, actor_name FROM reference_stock_links"
                           " WHERE id = 'j1'", (ids["archived"],))
        if orphan:
            _insert(connection, "j5", record=ids["archived"], tab="mat")
    return path, config, ids


def _journal_rows(path):
    with sqlite3.connect(path) as connection:
        return connection.execute("SELECT * FROM reference_stock_links ORDER BY id").fetchall()


def _record_fk(path):
    with sqlite3.connect(path) as connection:
        return {row[3]: (row[2], row[4], row[6]) for row in connection.execute("PRAGMA foreign_key_list(reference_stock_links)")
                if row[3] == "record_id"}


def test_migration_registers_every_live_record_repoints_the_journal_and_rolls_back(tmp_path, monkeypatch, capsys):
    path, config, ids = _seeded(tmp_path, monkeypatch, orphan=False)
    journal = _journal_rows(path)
    assert _record_fk(path) == {"record_id": ("tech_operation_records", "id", "SET NULL")}

    command.upgrade(config, AFTER)
    printed = capsys.readouterr().out
    assert "journal rows with record_id checked 2, outside the registry 0" in printed
    assert "'lug': 1" in printed and "'mat': 1" in printed and "= 4" in printed
    with sqlite3.connect(path) as connection:
        registry = dict(connection.execute("SELECT id, tab FROM reference_records"))
        assert registry == {ids[name]: name for name in ("ter", "lug", "mat", "op")}
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    assert _journal_rows(path) == journal
    assert _record_fk(path) == {"record_id": ("reference_records", "id", "SET NULL")}
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        with pytest.raises(sqlite3.IntegrityError):
            _insert(connection, "j6", record=ids["archived"], tab="mat")  # an archive is not a live record

    command.downgrade(config, BEFORE)
    with sqlite3.connect(path) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "reference_records" not in tables
    assert _record_fk(path) == {"record_id": ("tech_operation_records", "id", "SET NULL")}
    assert _journal_rows(path) == journal
    command.upgrade(config, AFTER)  # and again: the same registry
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT count(*) FROM reference_records").fetchone() == (4,)


def test_migration_stops_on_a_journal_row_outside_the_registry_and_changes_nothing(tmp_path, monkeypatch):
    path, config, ids = _seeded(tmp_path, monkeypatch, orphan=True)
    journal = _journal_rows(path)

    with pytest.raises(RuntimeError, match=rf"0251 остановлена, ничего не изменено: 1 строк.*j5 → {ids['archived']} "
                                           r"\(архив материалов\)"):
        command.upgrade(config, AFTER)
    with sqlite3.connect(path) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (BEFORE,)
    assert "reference_records" not in tables
    assert _journal_rows(path) == journal
    assert _record_fk(path) == {"record_id": ("tech_operation_records", "id", "SET NULL")}


def test_the_migration_registers_the_same_bases_as_the_app():
    """0251 holds a literal copy of the registered bases: a new base must widen the CHECK in a migration too."""
    import importlib.util
    from pathlib import Path

    from app.modules.references.infrastructure import REGISTRY_TABS

    path = Path(__file__).resolve().parents[2] / "migrations" / "versions" / "0251_reference_record_registry.py"
    spec = importlib.util.spec_from_file_location("migration_0251", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert tuple(module.REGISTRY_TABS) == tuple(REGISTRY_TABS)
