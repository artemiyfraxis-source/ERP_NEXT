"""Категория реестра СИ (0240): СИ / ИО / ВО, согласование с видом, номера новых записей по категории, заполнение."""

import sqlite3
from dataclasses import replace
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from alembic import command

from app.modules.production.domain import ProductionValidationError
from app.modules.production.instrument_public import CHAIN_COMMENT
from app.modules.production.quality import _validated_instrument, next_instrument_number, next_instrument_numbers
from app.modules.production.traceability import (
    InstrumentCategory, InstrumentKind, InstrumentStatus, MeasurementInstrument, category_fits,
)
from tests.production.test_box_luhn_migration import _config
from tests.production.test_instruments_api import EVIDENCE, PENDING, _as, production_api  # noqa: F401

PARENT = "0239_production_task_finish"
REVISION = "0240_instrument_category"
NOW = datetime(2026, 12, 3, tzinfo=timezone.utc)


def _item(number="СИ.001", **values):
    return MeasurementInstrument(**{
        "id": uuid4(), "version": 1, "inventory_number": number, "name": "Прибор", "instrument_type": "Прибор",
        "verification_number": None, "verified_at": None, "verification_due": None,
        "status": InstrumentStatus.UNVERIFIED, **values})


class Repository:
    def __init__(self, *items):
        self.items = list(items)

    def list(self):
        return self.items

    def by_inventory_number(self, number):
        return next((item for item in self.items if item.inventory_number == number), None)

    def get(self, item_id):
        return next((item for item in self.items if item.id == item_id), None)

    def retired_numbers(self):
        return ()


def test_category_defaults_by_kind_and_must_fit_it():
    assert _item().category is InstrumentCategory.MEASURING
    assert _item(kind=InstrumentKind.ACCESSORY, status=InstrumentStatus.ACTIVE).category is InstrumentCategory.AUXILIARY
    assert _item(kind=InstrumentKind.CONTROL, status=InstrumentStatus.ACTIVE).category is InstrumentCategory.AUXILIARY
    fits = {(kind, category) for kind in InstrumentKind for category in InstrumentCategory if category_fits(kind, category)}
    assert fits == {(InstrumentKind.MEASURING, InstrumentCategory.MEASURING), (InstrumentKind.MEASURING, InstrumentCategory.TEST),
                    (InstrumentKind.ACCESSORY, InstrumentCategory.AUXILIARY), (InstrumentKind.CONTROL, InstrumentCategory.AUXILIARY)}
    for item in (_item(category=InstrumentCategory.AUXILIARY),
                 _item(kind=InstrumentKind.ACCESSORY, status=InstrumentStatus.ACTIVE, category=InstrumentCategory.TEST)):
        with pytest.raises(ProductionValidationError, match="Категория ВО"):
            _validated_instrument(item, Repository())


def test_test_equipment_uses_attestation_words_and_the_same_evidence_rules():
    machine = _item("ИО.001", category=InstrumentCategory.TEST, status=InstrumentStatus.ACTIVE)
    with pytest.raises(ProductionValidationError, match="Для действующего ИО обязательны номер и обе даты аттестации"):
        _validated_instrument(machine, Repository())
    with pytest.raises(ProductionValidationError, match="Аттестация ИО ИО.001 не подтверждена"):
        replace(machine, status=InstrumentStatus.UNVERIFIED).validate_for(NOW)
    attested = replace(machine, verification_number="АТ-1", verified_at=datetime(2025, 1, 1, tzinfo=timezone.utc),
                       verification_due=datetime(2026, 1, 1, tzinfo=timezone.utc))
    with pytest.raises(ProductionValidationError, match="Аттестация ИО ИО.001 истекла"):
        attested.validate_for(NOW)
    with pytest.raises(ProductionValidationError, match="Поверка СИ СИ.001 не подтверждена"):
        _item().validate_for(NOW)


def test_each_category_numbers_its_new_records_and_old_numbers_stay_in_the_si_sequence():
    adapter = _item("СИ.118", kind=InstrumentKind.ACCESSORY, status=InstrumentStatus.ACTIVE)
    repository = Repository(_item("СИ.002"), adapter, _item("ИО.007", category=InstrumentCategory.TEST), _item("ВО-3"))
    assert next_instrument_number(repository) == "СИ.119"
    assert next_instrument_number(repository, InstrumentCategory.AUXILIARY) == "ВО.001"
    assert next_instrument_numbers(repository) == {"СИ": "СИ.119", "ИО": "ИО.008", "ВО": "ВО.001"}


def test_api_registers_returns_and_edits_the_category(production_api):
    client, _ = production_api
    _as({"quality": "edit", "production": "view"})
    url = "/api/production/instruments"
    numbers = client.get(url + "/next-number").json()
    assert numbers == {"inventory_number": "СИ.001", "by_category": {"СИ": "СИ.001", "ИО": "ИО.001", "ВО": "ВО.001"}}
    body = {"name": "Машина разрывная", "instrument_type": "Машина разрывная", "status": PENDING}
    machine = client.post(url, json={**body, "inventory_number": "ИО.001", "category": "ИО"}).json()["instrument"]
    assert machine["category"] == "ИО" and machine["kind"] == "Средство измерений"
    plain = client.post(url, json={**body, "inventory_number": "СИ.001"}).json()["instrument"]
    assert plain["category"] == "СИ"
    adapter = client.post(url, json={"inventory_number": "ВО.001", "name": "Переход", "kind": "Принадлежность"})
    assert adapter.status_code == 200 and adapter.json()["instrument"]["category"] == "ВО"
    wrong = client.post(url, json={**body, "inventory_number": "ВО.002", "category": "ВО"})
    assert wrong.status_code == 422 and "Категория ВО" in wrong.json()["detail"]
    assert client.get(url + "/next-number").json()["by_category"] == {"СИ": "СИ.002", "ИО": "ИО.002", "ВО": "ВО.002"}

    attested = client.patch(f"{url}/{plain['id']}", json={"version": 1, "category": "ИО", **EVIDENCE})
    assert attested.status_code == 200, attested.text
    assert attested.json()["instrument"]["category"] == "ИО" and attested.json()["instrument"]["status"] == "Действует"
    # A kind change without a category takes the kind's category; the explicit misfit is refused.
    control = client.patch(f"{url}/{machine['id']}", json={"version": 1, "kind": "Средство контроля", "status": "Действует"})
    assert control.status_code == 200, control.text
    assert control.json()["instrument"]["category"] == "ВО"
    back = client.patch(f"{url}/{machine['id']}", json={"version": 2, "kind": "Средство измерений", "status": PENDING})
    assert back.json()["instrument"]["category"] == "СИ"
    misfit = client.patch(f"{url}/{machine['id']}", json={"version": 3, "category": "ВО"})
    assert misfit.status_code == 422


def test_passport_chain_reads_new_category_numbers():
    pattern = CHAIN_COMMENT
    for chain in ("напрямую", "слева СИ.035", "слева ВО.001, справа СИ.008", "справа ВО.012"):
        assert pattern.fullmatch(f"Chain: {chain}; stored port 1 faces VNA port 1")[1] == chain


ROWS = (
    ("СИ.002", "Средство измерений", "Векторный анализатор цепей", "Planar S50180", "СИ"),
    ("СИ.003", "Средство измерений", "Комплект мер калибровочных", "6650F27", "СИ"),
    ("СИ.010", "Средство контроля", "Рулетка измерительная", "Рулетка", "ВО"),
    ("СИ.035", "Принадлежность", "Переход коаксиальный", "Переходник SMA female–SMA female S-322", "ВО"),
    ("СИ.098", "Принадлежность", "Кабель измерительный", "C50NMIIIM.2", "ВО"),
    ("СИ.112", "Средство измерений", "Машина разрывная", "Машина разрывная для испытания опрессовки", "ИО"),
    ("СИ.117", "Средство измерений", "Камера тепловизионная", "Камера тепловизионная", "СИ"),
    ("СИ.120", "Средство измерений", "Установка", "Испытательная установка пробоя", "ИО"),
)


@pytest.fixture()
def migrated(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "category.db"
    config = _config(path)
    command.upgrade(config, PARENT)
    with sqlite3.connect(path) as db:
        for number, kind, instrument_type, name, _ in ROWS:
            status = "Поверка не подтверждена" if kind == "Средство измерений" else "Действует"
            db.execute("INSERT INTO production_instruments (id, version, inventory_number, name, instrument_type, kind, "
                       "status) VALUES (?, 1, ?, ?, ?, ?, ?)", (uuid4().hex, number, name, instrument_type, kind, status))
    command.upgrade(config, REVISION)
    return config, path


def test_upgrade_backfills_every_row_by_kind_and_type_and_keeps_numbers(migrated):
    _, path = migrated
    with sqlite3.connect(path) as db:
        rows = dict(db.execute("SELECT inventory_number, category FROM production_instruments"))
    assert rows == {number: category for number, *_, category in ROWS}


@pytest.mark.parametrize("kind, category", [
    ("Средство измерений", "ВО"), ("Принадлежность", "СИ"), ("Средство контроля", "ИО"), ("Средство измерений", "XX"),
])
def test_database_refuses_a_category_that_does_not_fit_the_kind(migrated, kind, category):
    _, path = migrated
    with sqlite3.connect(path) as db, pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"):
        db.execute("INSERT INTO production_instruments (id, version, inventory_number, name, instrument_type, kind, status, "
                   "category) VALUES (?, 1, 'ВО.001', 'x', 'x', ?, 'Действует', ?)", (uuid4().hex, kind, category))


def test_database_refuses_a_row_without_category(migrated):
    _, path = migrated
    with sqlite3.connect(path) as db, pytest.raises(sqlite3.IntegrityError, match="NOT NULL"):
        db.execute("INSERT INTO production_instruments (id, version, inventory_number, name, instrument_type, kind, status) "
                   "VALUES (?, 1, 'ВО.001', 'x', 'x', 'Принадлежность', 'Действует')", (uuid4().hex,))


def test_downgrade_drops_the_column_and_refuses_after_a_manual_category_choice(migrated):
    config, path = migrated
    with sqlite3.connect(path) as db:
        db.execute("UPDATE production_instruments SET category = 'ИО' WHERE inventory_number = 'СИ.003'")
    with pytest.raises(RuntimeError, match="категория изменена вручную у 1 записей"):
        command.downgrade(config, PARENT)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE production_instruments SET category = 'СИ' WHERE inventory_number = 'СИ.003'")
    command.downgrade(config, PARENT)
    with sqlite3.connect(path) as db:
        columns = {row[1] for row in db.execute("PRAGMA table_info(production_instruments)")}
        assert "category" not in columns and db.execute("SELECT count(*) FROM production_instruments").fetchone()[0] == len(ROWS)
    command.upgrade(config, REVISION)
    with sqlite3.connect(path) as db:
        assert dict(db.execute("SELECT inventory_number, category FROM production_instruments")) == {
            number: category for number, *_, category in ROWS}
