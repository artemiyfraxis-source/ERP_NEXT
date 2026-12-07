"""Миграция 0246: архивные заводские номера КБ, отгруженных до номеров (владелец 07.12.2026) — строка на изделие."""

import sqlite3
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from app.modules.production.traceability import factory_number

AFTER = "0246_archive_factory_numbers"


def _config(database_path: Path) -> Config:
    config = Config(Path(__file__).parents[2] / "alembic.ini")
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{database_path.as_posix()}")
    return config


# The revision right before this migration (it changes when the migration is renumbered at merge).
BEFORE = ScriptDirectory.from_config(_config(Path("unused.db"))).get_revision(AFTER).down_revision


def _good(connection, project, item_index, accepted, sent=0, unit="шт"):
    good_id = uuid4().hex
    connection.execute(
        "INSERT INTO finished_goods (id, version, project, item_index, customer, article, name, ordered, unit, accepted,"
        " shipped, note, sent, before_erp, location, transferred)"
        " VALUES (?, 1, ?, ?, 'Заказчик', 'А-1', 'Жгут', ?, ?, ?, ?, '', ?, 0, '', 0)",
        (good_id, project, item_index, accepted, unit, accepted, sent, sent))
    return good_id


def _task(connection, project, item, status="Запущено", serials=()):
    task_id = uuid4().hex
    number = f"ПЗ-{task_id[:6]}"
    connection.execute(
        "INSERT INTO production_tasks (id, number, source_idempotency_key, source_fingerprint, version, created_at,"
        " project, item, name, quantity, status, launched_by, handed_to, flow_mode)"
        " VALUES (?, ?, ?, 'f', 1, '2026-11-01 09:00:00', ?, ?, 'Жгут', ?, ?, 'Мастер', '', 'mixed')",
        (task_id, number, task_id, project, item, max(len(serials), 1), status))
    for position, (k, designation) in enumerate(serials, start=1):
        number_text = factory_number(project, designation, k) if k else None
        connection.execute(
            "INSERT INTO production_serials (id, serial_number, task_id, position, status, item_serial,"
            " product_designation, factory_number) VALUES (?, ?, ?, ?, 'В работе', ?, ?, ?)",
            (uuid4().hex, f"{number}-{position:04d}", task_id, position, k, designation if k else None, number_text))
    return task_id


@pytest.fixture()
def database(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "erp.db"
    command.upgrade(_config(path), BEFORE)
    return path


def _items(connection, good_id):
    return connection.execute(
        "SELECT item_serial, factory_number, status, product_designation, project, item_index FROM production_archive_items"
        " WHERE finished_good_id = ? ORDER BY item_serial", (good_id,)).fetchall()


def test_upgrade_numbers_every_shipped_piece_once_and_downgrade_drops_the_table(database, capsys):
    with sqlite3.connect(database) as connection:
        live = _good(connection, "591К.3", "КБ1", 5, 3)
        _task(connection, "591К.3", "591K.3.КБ1", serials=[(1, "КБ1"), (2, "КБ1")])
        cancelled = _good(connection, "591К.3", "КБ2", 4, 2)
        _task(connection, "591К.3", "КБ2", status="Отменено", serials=[(1, "КБ2"), (2, "КБ2"), (3, "КБ2")])
        latin = _good(connection, "591K.3", "КБ2", 2, 2)       # the same factory project spelled with a Latin K
        no_task = _good(connection, "700К.1", "КБ-3", "3.7")
        task_without_items = _good(connection, "700К.1", "КБ5", 2, 1)
        _task(connection, "700К.1", "700К.1-КБ5")
        metres = _good(connection, "700К.1", "КБ4", 12, unit="м")
        semi = _good(connection, "700К.1", "ПФ2", 3)
        order35 = _good(connection, "35К.2", "КБ1", 10, 10)
        order36 = _good(connection, "36k.1", "КБ1", 4)
        _good(connection, "700К.1", "КБ6", 0)

    command.upgrade(_config(database), AFTER)
    printed = capsys.readouterr().out

    with sqlite3.connect(database) as connection:
        assert _items(connection, live) == []
        # Sorted by project text: «591K.3» (Latin) takes k 4–5 after the cancelled task's 1–3, «591К.3» then 6–9.
        assert [(k, number, status) for k, number, status, *_ in _items(connection, latin)] == [
            (4, "FRX.591К.3.КБ2.4", "Отгружено"), (5, "FRX.591К.3.КБ2.5", "Отгружено")]
        assert [(k, number, status) for k, number, status, *_ in _items(connection, cancelled)] == [
            (6, "FRX.591К.3.КБ2.6", "Отгружено"), (7, "FRX.591К.3.КБ2.7", "Отгружено"),
            (8, "FRX.591К.3.КБ2.8", "Сдано на ГП"), (9, "FRX.591К.3.КБ2.9", "Сдано на ГП")]
        assert _items(connection, no_task) == [
            (k, f"FRX.700К.1.КБ3.{k}", "Сдано на ГП", "КБ3", "700К.1", "КБ-3") for k in (1, 2, 3)]
        assert [(k, status) for k, _n, status, *_ in _items(connection, task_without_items)] == [
            (1, "Отгружено"), (2, "Сдано на ГП")]
        for skipped in (metres, semi, order35, order36):
            assert _items(connection, skipped) == []
        assert connection.execute("SELECT count(*) FROM production_archive_items").fetchone() == (11,)
        assert connection.execute("SELECT DISTINCT reason FROM production_archive_items").fetchall() == [
            ("Отгружено до заводских номеров",)]
        with pytest.raises(sqlite3.IntegrityError):  # one number — one item
            connection.execute(
                "INSERT INTO production_archive_items (id, finished_good_id, project, item_index, product_designation,"
                " item_serial, factory_number, status, reason, created_at) VALUES (?, ?, '700К.1', 'КБ-3', 'КБ3', 1,"
                " 'FRX.700К.1.КБ3.1', 'Сдано на ГП', 'Отгружено до заводских номеров', '2026-12-07')",
                (uuid4().hex, no_task))
        with pytest.raises(sqlite3.IntegrityError):  # the number must end with «.<изделие>.<k>»
            connection.execute(
                "INSERT INTO production_archive_items (id, finished_good_id, project, item_index, product_designation,"
                " item_serial, factory_number, status, reason, created_at) VALUES (?, ?, '700К.1', 'КБ-3', 'КБ3', 9,"
                " 'FRX.700К.1.КБ3.8', 'Сдано на ГП', 'Отгружено до заводских номеров', '2026-12-07')",
                (uuid4().hex, no_task))
        with pytest.raises(sqlite3.IntegrityError):  # only two statuses
            connection.execute(
                "INSERT INTO production_archive_items (id, finished_good_id, project, item_index, product_designation,"
                " item_serial, factory_number, status, reason, created_at) VALUES (?, ?, '700К.1', 'КБ-3', 'КБ3', 9,"
                " 'FRX.700К.1.КБ3.9', 'Брак', 'Отгружено до заводских номеров', '2026-12-07')",
                (uuid4().hex, no_task))

    assert "КБ с номерами 4, изделий 11 («Отгружено» 5, «Сдано на ГП» 6)" in printed
    assert "заказы 35/36 — отдельно, решение владельца 07.12 — 2" in printed
    assert "пропущена КБ 35К.2 КБ1" in printed and "пропущена КБ 36k.1 КБ1" in printed
    assert "единица «м», не «шт» — 1" in printed and "позиция не КБ — 1" in printed
    assert "есть изделия неотменённых заданий — 1" in printed

    command.downgrade(_config(database), BEFORE)
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT name FROM sqlite_master WHERE name = 'production_archive_items'").fetchall() == []
        assert connection.execute("SELECT count(*) FROM finished_goods").fetchone() == (10,)


def test_k_starts_after_renamed_prefixes_and_positions_printed_before_0222(database, capsys):
    with sqlite3.connect(database) as connection:
        # 830К. renamed: its items keep numbers FRX.831К.КБ1.1–2 (prod 07.12); a 831К. КБ1 shipped without items.
        task = _task(connection, "830К.", "КБ1", serials=[(1, "КБ1"), (2, "КБ1")])
        connection.execute("UPDATE production_serials SET factory_number = 'FRX.831К.КБ1.' || item_serial WHERE task_id = ?",
                           (task,))
        renamed = _good(connection, "831К.", "КБ1", 2, 2)
        # A cancelled task printed labels by position (no k): positions 1–15 may be on physical items.
        _task(connection, "708К.", "КБ3", status="Отменено", serials=[(None, None)] * 15)
        printed = _good(connection, "708К.", "КБ3", 15, 15)

    command.upgrade(_config(database), AFTER)

    with sqlite3.connect(database) as connection:
        assert [number for _k, number, *_ in _items(connection, renamed)] == ["FRX.831К.КБ1.3", "FRX.831К.КБ1.4"]
        assert [k for k, *_ in _items(connection, printed)] == list(range(16, 31))
