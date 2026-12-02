"""0227_instrument_concessions: the composite FK (instrument_id, file_id) keeps a concession on its own СИ's file."""

import sqlite3

from alembic import command

from tests.production.test_box_luhn_migration import _config

PARENT = "0226_production_passport_documents"
REVISION = "0227_instrument_concessions"


def test_upgrade_adds_the_composite_owner_fk_and_downgrade_removes_it(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "concessions.db"
    config = _config(path)
    command.upgrade(config, PARENT)
    command.upgrade(config, REVISION)
    with sqlite3.connect(path) as db:
        fks = db.execute("PRAGMA foreign_key_list(production_instrument_concessions)").fetchall()
        files = [fk for fk in fks if fk[2] == "production_instrument_files"]
        assert sorted((fk[3], fk[4]) for fk in files) == [("file_id", "id"), ("instrument_id", "instrument_id")]
        assert len({fk[0] for fk in files}) == 1                      # one composite key, not two single ones
        indexes = {row[1]: row[2] for row in db.execute("PRAGMA index_list(production_instrument_files)")}
        assert indexes["uq_production_instrument_files_owner"] == 1   # unique: the FK target
    command.downgrade(config, PARENT)
    with sqlite3.connect(path) as db:
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'production_instrument_concessions'").fetchall()
        assert "uq_production_instrument_files_owner" not in {
            row[1] for row in db.execute("PRAGMA index_list(production_instrument_files)")}
