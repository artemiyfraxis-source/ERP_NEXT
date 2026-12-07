"""Migration 0248: КБ quantity and pieces on kit requests, line CHECKs, the backfill from the kitset run, the abort on
lines that already break a CHECK and the downgrade that refuses to lose portions."""

import json
import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

AFTER = "0248_fulfillment_portion_issue"


def _config(database_path: Path) -> Config:
    config = Config(Path(__file__).parents[2] / "alembic.ini")
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{database_path.as_posix()}")
    return config


BEFORE = ScriptDirectory.from_config(_config(Path("unused.db"))).get_revision(AFTER).down_revision


@pytest.fixture()
def database(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "erp.db"
    command.upgrade(_config(path), BEFORE)
    return path


def _kitset(connection, project: str, key: str, assemblies: list[dict]) -> None:
    connection.execute(
        "INSERT INTO techcard_kitsets (project, project_key, version, customer, calc_source, assemblies, created_at,"
        " updated_at, updated_by) VALUES (?, ?, 1, 'Заказчик', '', ?, '2026-12-01 09:00:00', '2026-12-01 09:00:00', 'т')",
        (project, key, json.dumps(assemblies, ensure_ascii=False)),
    )


def _request(connection, request_id: str, number: str, purpose: str, status: str, kind: str = "main",
             project: str | None = "715К.3", kb: str | None = "КБ1") -> None:
    connection.execute(
        "INSERT INTO fulfillment_requests (id, number, source_idempotency_key, source_fingerprint, version, created_at,"
        " requester, purpose, status, kind, project_key, item_index) VALUES (?, ?, ?, 'f', 1, '2026-12-01 09:00:00',"
        " 'Мастер', ?, ?, ?, ?, ?)",
        (request_id, number, f"key-{request_id}", purpose, status, kind, project, kb),
    )


def _line(connection, line_id: str, request_id: str, requirement="4", reserved="0", issued="0", returned="0") -> None:
    connection.execute(
        "INSERT INTO fulfillment_lines (id, request_id, position, requirement_id, article, name, unit, requirement,"
        " reserved, issued, returned_good, defective_returned, defective_missing, off_book)"
        " VALUES (?, ?, 0, ?, 'КД-1', 'Клемма', 'шт', ?, ?, ?, ?, 0, 0, 0)",
        (line_id, request_id, line_id, requirement, reserved, issued, returned),
    )


def _columns(connection, table: str) -> set[str]:
    return {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}


def test_upgrade_backfills_open_main_kits_from_the_run_and_guards_the_new_rules(database):
    with sqlite3.connect(database) as connection:
        _kitset(connection, "715К.3", "715К.3", [
            {"index": "КБ1", "run": "10"}, {"index": "КБ 2", "run": "2.5"}, {"index": "КБ3", "run": "4"},
            {"index": "КБ4", "run": "3"}, {"index": "КБ-4", "run": "3"}, {"index": "КБ5", "run": "0"},
        ])
        _request(connection, "r1", "REQ.26.0000001", "715К.3 · КБ1 · Жгут", "Недоукомплектован")
        _request(connection, "r2", "REQ.26.0000002", "715К.3 · КБ2 · Жгут", "Готов к выдаче", kb="КБ2")
        _request(connection, "r3", "REQ.26.0000003", "715К.3 · КБ3 · Жгут", "КБ Выдана", kb="КБ3")
        _request(connection, "r4", "REQ.26.0000004", "715К.3 · КБ4 · Жгут", "Новая", kb="КБ4")
        _request(connection, "r5", "REQ.26.0000005", "715К.3 · КБ5 · Жгут", "Новая", kb="КБ5")
        _request(connection, "r6", "REQ.26.0000006", "715К.3 · КБ1 · Довыдача: брак", "Новая", kind="extra")
        _request(connection, "r7", "REQ.26.0000007", "999К.1 · КБ1 · Жгут", "Укомплектован", project="999К.1")
        _request(connection, "r8", "REQ.26.0000008", "715К.3 · КБ6 · Жгут", "Укомплектован", kb="КБ6")
        _line(connection, "l1", "r1", reserved="4")
        _line(connection, "l3", "r3", issued="4", returned="1")

    command.upgrade(_config(database), AFTER)

    with sqlite3.connect(database) as connection:
        kb = dict(connection.execute("SELECT number, kb_quantity FROM fulfillment_requests").fetchall())
        assert kb == {
            "REQ.26.0000001": 10, "REQ.26.0000002": None, "REQ.26.0000003": None, "REQ.26.0000004": None,
            "REQ.26.0000005": None, "REQ.26.0000006": None, "REQ.26.0000007": None, "REQ.26.0000008": None,
        }
        assert connection.execute("SELECT DISTINCT pieces_issued, pieces_waived FROM fulfillment_requests").fetchall() == [(0, 0)]
        connection.execute("UPDATE fulfillment_requests SET status = 'Выдана частично', pieces_issued = 3 WHERE id = 'r1'")
        for statement in (
            "UPDATE fulfillment_requests SET pieces_issued = 0 WHERE id = 'r1'",  # «частично» with nothing out
            "UPDATE fulfillment_requests SET pieces_issued = 10 WHERE id = 'r1'",  # «частично» with everything out
            "UPDATE fulfillment_requests SET pieces_issued = 11, status = 'КБ Выдана' WHERE id = 'r1'",  # above the КБ
            "UPDATE fulfillment_requests SET kb_quantity = 2 WHERE id = 'r6'",  # a «Довыдача» is never portioned
            "UPDATE fulfillment_requests SET pieces_issued = 1 WHERE id = 'r2'",  # pieces without a КБ quantity
            "UPDATE fulfillment_requests SET kb_quantity = 0 WHERE id = 'r2'",
            "UPDATE fulfillment_lines SET issued = 1 WHERE id = 'l1'",  # reserve and issue on one line
            "UPDATE fulfillment_lines SET reserved = 5 WHERE id = 'l1'",  # above the need
            "UPDATE fulfillment_lines SET returned_good = 5 WHERE id = 'l3'",  # settles more than issued
            "UPDATE fulfillment_lines SET requirement = -1, reserved = 0 WHERE id = 'l1'",
        ):
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(statement)
        # the partial UNIQUE of one live main kit per КБ survived the table rebuild
        with pytest.raises(sqlite3.IntegrityError):
            _request(connection, "r9", "REQ.26.0000009", "715К.3 · КБ1 · Жгут", "Новая")


def test_downgrade_refuses_while_portions_exist_then_drops_the_columns(database):
    command.upgrade(_config(database), AFTER)
    with sqlite3.connect(database) as connection:
        _request(connection, "r1", "REQ.26.0000001", "715К.3 · КБ1 · Жгут", "Новая")
        connection.execute(
            "UPDATE fulfillment_requests SET status = 'Выдана частично', kb_quantity = 4, pieces_issued = 1 WHERE id = 'r1'"
        )

    with pytest.raises(RuntimeError, match="REQ.26.0000001"):
        command.downgrade(_config(database), BEFORE)

    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (AFTER,)
        connection.execute("UPDATE fulfillment_requests SET status = 'КБ Выдана', pieces_issued = 4 WHERE id = 'r1'")
    command.downgrade(_config(database), BEFORE)
    with sqlite3.connect(database) as connection:
        assert not {"kb_quantity", "pieces_issued", "pieces_waived"} & _columns(connection, "fulfillment_requests")
        assert connection.execute("SELECT COUNT(*) FROM fulfillment_requests").fetchone() == (1,)
        with pytest.raises(sqlite3.IntegrityError):  # the partial UNIQUE is back after the rebuild
            _request(connection, "r2", "REQ.26.0000002", "715К.3 · КБ1 · Жгут", "Новая")


def test_lines_breaking_a_new_check_stop_the_upgrade_before_anything_changes(database):
    with sqlite3.connect(database) as connection:
        _request(connection, "r1", "REQ.26.0000031", "715К.3 · КБ1 · Жгут", "КБ Выдана")
        _line(connection, "l1", "r1", reserved="2", issued="2")

    with pytest.raises(RuntimeError, match=r"REQ\.26\.0000031 «Клемма»"):
        command.upgrade(_config(database), AFTER)

    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (BEFORE,)
        assert "kb_quantity" not in _columns(connection, "fulfillment_requests")
