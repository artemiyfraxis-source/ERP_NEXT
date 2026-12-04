"""Миграция 0238 (владелец 20.11.2026, права наладчика): «Наладка оборудования» (`eqsetup`) — на правке каждому уровню
ниже полного, чтобы наладку никто не потерял; записанная клетка и личные исключения не трогаются; только недостающие
клетки, повторный запуск ничего не меняет; откат убирает клетки `eqsetup`."""

import importlib.util
import sqlite3
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config

BACKEND = Path(__file__).parents[2]
AFTER = "0238_access_setter_sections"
MIGRATION = BACKEND / "migrations" / "versions" / f"{AFTER}.py"


def _module():
    spec = importlib.util.spec_from_file_location("migration_0238", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


BEFORE = _module().down_revision  # the revision it follows (re-parented on merge)


def _config(path: Path) -> Config:
    config = Config(BACKEND / "alembic.ini")
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{path.as_posix()}")
    return config


def _matrix(path: Path) -> dict[str, dict[str, str]]:
    with sqlite3.connect(path) as connection:
        result: dict[str, dict[str, str]] = {}
        for level, section, mode in connection.execute("SELECT level, section, mode FROM identity_level_access"):
            result.setdefault(level, {})[section] = mode
        return result


def _person(connection, login: str, level: str) -> str:
    user = uuid4().hex
    connection.execute(
        "INSERT INTO identity_users (id, login, email, name, department, role, site, active, job_title, "
        "qualification, access_level, shop_worker, site_master) VALUES (?, ?, ?, ?, '', 'staff', NULL, 1, '', '', ?, "
        "0, 0)", (user, login, f"{login}@example.test", login, level))
    return user


@pytest.fixture()
def database(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "erp.db"
    command.upgrade(_config(path), BEFORE)
    with sqlite3.connect(path) as connection:
        connection.execute("DELETE FROM identity_level_access")
        connection.executemany("INSERT INTO identity_level_access (level, section, mode) VALUES (?, ?, ?)", [
            ("foreman", "production", "edit"), ("foreman", "myops", "edit"),
            ("commercial", "production", "view"),
            ("pm", "production", "view"), ("pm", "eqsetup", "view"),  # a cell already stored stays as stored
            ("operator", "myops", "edit"),
            ("storekeeper", "production", "none"),
        ])
        _person(connection, "operator1", "operator")
        slava = _person(connection, "slava", "operator")
        connection.execute("INSERT INTO identity_user_level_access (user_id, section, mode) VALUES (?, 'eqsetup', "
                           "'view')", (slava,))
        _person(connection, "master", "foreman")
        _person(connection, "ulyana", "pm")  # her level's cell was stored — not counted
        _person(connection, "boss", "admin")  # a full level needs no cell
        gone = _person(connection, "gone", "operator")
        connection.execute("UPDATE identity_users SET active = 0 WHERE id = ?", (gone,))
    return path


def test_upgrade_opens_eqsetup_to_every_level_and_downgrade_removes_it(database, capsys):
    before = _matrix(database)
    command.upgrade(_config(database), AFTER)
    out = capsys.readouterr().out
    assert "добавлено клеток eqsetup edit 5" in out
    assert ("активных сотрудников с «Наладкой» по этой раздаче: commercial 0, tech_lead 0, storekeeper 0, foreman 1, "
            "operator 2") in out

    after = _matrix(database)
    for level in ("commercial", "tech_lead", "storekeeper", "foreman", "operator"):
        assert after[level] == {**before.get(level, {}), "eqsetup": "edit"}, level
    assert after["pm"] == before["pm"], "a stored cell is not touched"
    assert "admin" not in after and "superadmin" not in after
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT section, mode FROM identity_user_level_access").fetchall() == [
            ("eqsetup", "view")], "no personal exception is added or changed"

    command.upgrade(_config(database), AFTER)  # at head already: nothing more
    assert _matrix(database) == after

    command.downgrade(_config(database), BEFORE)
    assert _matrix(database) == {level: {s: m for s, m in row.items() if s != "eqsetup"} for level, row in before.items()}
    command.upgrade(_config(database), AFTER)  # again after a downgrade: pm's own cell is gone, so pm gets edit too
    assert {level: row for level, row in _matrix(database).items() if level != "pm"} == {
        level: row for level, row in after.items() if level != "pm"}
    assert _matrix(database)["pm"]["eqsetup"] == "edit"
    assert _module().DESTRUCTIVE is False


def test_the_seed_matches_the_default_matrix():
    from app.modules.identity.domain import FULL_ACCESS_LEVELS, LEVEL_SEED
    assert set(_module().LEVELS) == set(LEVEL_SEED) - set(FULL_ACCESS_LEVELS)
    assert {level: row["eqsetup"].value for level, row in LEVEL_SEED.items()} == dict.fromkeys(_module().LEVELS, "edit")
