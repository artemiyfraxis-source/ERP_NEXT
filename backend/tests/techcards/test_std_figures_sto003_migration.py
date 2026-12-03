"""Миграция 0237: рисунки стандартов идут за строками СТО — коаксиал в СТО-003 (5.x.y), слияния СТО-001 ред. 4."""

from __future__ import annotations

import importlib.util
import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from app.modules.techcards.std_figures import MAX_FIGURES_PER_CODE

BACKEND = Path(__file__).resolve().parents[2]
BEFORE, AFTER = "0236_batch_passport_documents", "0237_std_figures_sto003_codes"


def _config(path: Path) -> Config:
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{path.as_posix()}")
    return config


def _migration():
    spec = importlib.util.spec_from_file_location("m0237", BACKEND / "migrations" / "versions" / f"{AFTER}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def db_path(tmp_path, monkeypatch) -> Path:
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "erp.db"
    command.upgrade(_config(path), BEFORE)
    return path


def _insert(path: Path, *rows: tuple[str, int, str]) -> None:
    """Строки (код СТО, позиция, подпись) — подпись метит рисунок, чтобы проследить его после переноса."""
    with sqlite3.connect(path) as db:
        start = db.execute("SELECT count(*) FROM techcard_std_figures").fetchone()[0]
        for n, (code, position, caption) in enumerate(rows, start=start + 1):
            db.execute(
                "INSERT INTO techcard_std_figures (id, sto_code, position, role, source_kind, caption, content_type, "
                "sha256, width, height, size, content, created_at, created_by) "
                "VALUES (?, ?, ?, 'norm', 'gost', ?, 'image/png', ?, 1, 1, 1, ?, '2026-12-03 00:00:00', 'test')",
                (f"{n:032x}", code, position, caption, "0" * 64, b"x"),
            )


def _rows(path: Path) -> list[tuple[str, int, str]]:
    with sqlite3.connect(path) as db:
        return db.execute("SELECT sto_code, position, caption FROM techcard_std_figures ORDER BY sto_code, position").fetchall()


def test_map_is_58_pairs_and_limit_matches_app():
    module = _migration()
    assert len(module.MOVES) == 58
    assert module.MOVES["4.1.5"] == "5.1.1" and module.MOVES["4.3.53"] == "5.4.7"
    assert module.MOVES["4.4.5.15"] == "5.5.15" and module.MOVES["4.8.17"] == "5.8.2"
    assert module.MAX_FIGURES_PER_CODE == MAX_FIGURES_PER_CODE


def test_moved_codes_renamed_positions_kept_and_469_untouched(db_path):
    _insert(db_path, ("4.2.28", 1, "a"), ("4.2.28", 2, "b"), ("4.8.16", 3, "c"), ("4.6.9", 1, "d"), ("4.1.1", 1, "e"))
    command.upgrade(_config(db_path), AFTER)
    assert _rows(db_path) == [("4.1.1", 1, "e"), ("4.6.9", 1, "d"), ("5.2.1", 1, "a"), ("5.2.1", 2, "b"), ("5.8.1", 3, "c")]


def test_merge_appends_positions_in_order(db_path):
    _insert(db_path, ("4.4.2.8", 1, "t1"), ("4.4.2.8", 3, "t3"), ("4.4.2.9", 2, "s2"), ("4.4.2.9", 1, "s1"),
            ("4.5.13", 4, "m4"))
    command.upgrade(_config(db_path), AFTER)
    assert _rows(db_path) == [
        ("4.4.2.8", 1, "t1"), ("4.4.2.8", 3, "t3"), ("4.4.2.8", 4, "s1"), ("4.4.2.8", 5, "s2"), ("4.5.2", 1, "m4"),
    ]


def test_merge_over_limit_fails_with_counts(db_path):
    _insert(db_path, *[("4.5.2", p, f"t{p}") for p in range(1, 5)], ("4.5.13", 1, "s1"), ("4.5.13", 2, "s2"),
            ("4.5.13", 3, "s3"))
    with pytest.raises(Exception, match=r"4\.5\.13 → 4\.5\.2 дало бы 7 рисунков"):
        command.upgrade(_config(db_path), AFTER)
    assert ("4.5.13", 1, "s1") in _rows(db_path)


def test_existing_sto003_code_fails_instead_of_merging(db_path):
    _insert(db_path, ("4.1.5", 1, "old"), ("5.1.1", 1, "new"))
    with pytest.raises(Exception, match="уже есть рисунки с кодами СТО-003 \\(5\\.1\\.1\\)"):
        command.upgrade(_config(db_path), AFTER)
    assert _rows(db_path) == [("4.1.5", 1, "old"), ("5.1.1", 1, "new")]


def test_downgrade_restores_moved_codes_and_keeps_merges(db_path):
    original = [("4.3.47", 1, "a"), ("4.4.5.1", 2, "b"), ("4.5.14", 1, "c"), ("4.8.1", 1, "d")]
    _insert(db_path, *original, ("4.4.2.9", 1, "m"))
    command.upgrade(_config(db_path), AFTER)
    assert [r[0] for r in _rows(db_path)] == ["4.4.2.8", "5.4.1", "5.5.1", "5.6.1", "5.7.1"]
    command.downgrade(_config(db_path), BEFORE)
    assert _rows(db_path) == [("4.3.47", 1, "a"), ("4.4.2.8", 1, "m"), ("4.4.5.1", 2, "b"), ("4.5.14", 1, "c"),
                              ("4.8.1", 1, "d")]


def test_empty_table_upgrades_and_downgrades(db_path):
    command.upgrade(_config(db_path), AFTER)
    assert _rows(db_path) == []
    command.downgrade(_config(db_path), BEFORE)
    assert _rows(db_path) == []
