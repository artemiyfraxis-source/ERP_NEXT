"""Migration 0261: «Закрыть остаток» keeps its trace — the four columns, the CHECK, the backfill from the journal of the
remainders closed before it, and the downgrade."""

import json
import sqlite3
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

AFTER = "0261_fulfillment_remainder_closed"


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


def _request(connection, number: str, kb: int, issued: int, item: str) -> str:
    request_id = uuid4().hex
    connection.execute(
        "INSERT INTO fulfillment_requests (id, number, source_idempotency_key, source_fingerprint, version, created_at,"
        " requester, purpose, status, kind, kb_quantity, pieces_issued, pieces_waived, project_key, item_index)"
        " VALUES (?, ?, ?, 'f', 3, '2026-12-01 09:00:00', 'Мастер', ?, 'Готово', 'main', ?, ?, 0, '713К.4', ?)",
        (request_id, number, f"key-{number}", f"713К.4 · {item} · Жгут", kb, issued, item),
    )
    return request_id


def _closed_event(connection, request_id: str, kb_text: str, at: str = "2026-12-08 12:30:00") -> None:
    connection.execute(
        "INSERT INTO audit_events (id, aggregate_id, event_type, actor_id, actor_name, actor_department, occurred_at,"
        " details) VALUES (?, ?, 'fulfillment.remainder_closed', ?, 'Смирнова Е.', 'Склад', ?, ?)",
        (uuid4().hex, request_id, uuid4().hex, at, json.dumps({"kb_quantity": kb_text}, ensure_ascii=False)),
    )


def test_upgrade_backfills_closed_remainders_from_the_journal_and_the_check_holds(database):
    with sqlite3.connect(database) as connection:
        closed = _request(connection, "REQ.26.0000005", 5, 5, "КБ1")
        _closed_event(connection, closed, "20 → 5")
        odd = _request(connection, "REQ.26.0000006", 4, 4, "КБ2")
        _closed_event(connection, odd, "что-то не то")
        plain = _request(connection, "REQ.26.0000007", 10, 10, "КБ3")

    command.upgrade(_config(database), AFTER)

    with sqlite3.connect(database) as connection:
        rows = dict((row[0], row[1:]) for row in connection.execute(
            "SELECT number, remainder_closed_kb, remainder_closed_by, remainder_closed_reason, remainder_closed_at"
            " FROM fulfillment_requests"))
        assert rows["REQ.26.0000005"][:3] == (20, "Смирнова Е.", "причина не записана (закрыто до 09.12.2026)")
        assert rows["REQ.26.0000005"][3].startswith("2026-12-08 12:30")
        assert rows["REQ.26.0000006"] == (None, None, None, None)
        assert rows["REQ.26.0000007"] == (None, None, None, None)
        assert connection.execute("SELECT count(*) FROM fulfillment_requests").fetchone() == (3,)
        for change in ("remainder_closed_reason = ''", "remainder_closed_kb = 5", "remainder_closed_by = NULL"):
            with pytest.raises(sqlite3.IntegrityError, match="ck_fulfillment_requests_remainder_closed"):
                connection.execute(f"UPDATE fulfillment_requests SET {change} WHERE id = ?", (closed,))
        with pytest.raises(sqlite3.IntegrityError, match="ck_fulfillment_requests_remainder_closed"):
            connection.execute("UPDATE fulfillment_requests SET remainder_closed_kb = 12 WHERE id = ?", (plain,))
        # the live-kit UNIQUE survived the batch rebuild
        with pytest.raises(sqlite3.IntegrityError):
            _request(connection, "REQ.26.0000008", 3, 0, "КБ3")

    command.downgrade(_config(database), BEFORE)
    with sqlite3.connect(database) as connection:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(fulfillment_requests)")}
        assert not {name for name in columns if name.startswith("remainder_closed")}
        assert connection.execute("SELECT count(*) FROM fulfillment_requests").fetchone() == (3,)
