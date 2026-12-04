"""Second half of test_passport_documents_migration.py (split for the CI shard balance, 04.12.2026); see that file for context."""

import sqlite3

from alembic import command
import pytest

from tests.production.test_passport_documents_migration import (  # noqa: F401 — helpers and fixtures shared with the first half
    PARENT,
    _insert,
    _serial,
    database,
)


def test_downgrade_refuses_while_passports_are_archived(database):
    config, path = database
    with sqlite3.connect(path) as db:
        _insert(db, _serial(db))
    with pytest.raises(RuntimeError, match="выданных паспортов"):
        command.downgrade(config, PARENT)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM production_passport_documents").fetchone() == (1,)


def _measurement(db):
    return db.execute("SELECT id FROM production_vswr_measurements LIMIT 1").fetchone()


def test_existing_measurements_are_backfilled_as_loss_undefined(database):
    _config_, path = database
    with sqlite3.connect(path) as db:
        rows = db.execute("SELECT loss_peak_db, loss_peak_mhz, loss_norm_db, loss_verdict "
                          "FROM production_vswr_measurements").fetchall()
    assert rows and all(row == (None, None, None, "undefined") for row in rows)


@pytest.mark.parametrize(("values", "ok"), [
    ((2.14, 5991.7, 2.3, "pass"), True),
    ((2.4, 5991.7, 2.3, "fail"), True),
    ((2.14, 5991.7, None, "undefined"), True),     # нормы нет — только undefined
    ((2.4, 5991.7, 2.3, "pass"), False),           # пик выше нормы — не «pass»
    ((2.14, 5991.7, 2.3, "fail"), False),          # пик в норме — не «fail»
    ((2.14, 5991.7, 2.3, "undefined"), False),     # норма и пик есть — решение обязательно
    ((2.14, 5991.7, None, "pass"), False),         # без нормы решения нет
    ((None, None, 2.3, "pass"), False),            # без пика решения нет
    ((2.14, None, 2.3, "pass"), False),            # пик без частоты
    ((2.14, 5991.7, 0, "pass"), False),            # норма > 0
    ((2.14, 5991.7, 2.3, "maybe"), False),
])
def test_the_loss_check_keeps_the_verdict_consistent_with_peak_and_norm(database, values, ok):
    """0226: решение по затуханию — из пика и нормы; несогласованную строку база не примет."""
    _config_, path = database
    with sqlite3.connect(path) as db:
        (measurement_id,) = _measurement(db)
        update = ("UPDATE production_vswr_measurements SET loss_peak_db = ?, loss_peak_mhz = ?, loss_norm_db = ?, "
                  "loss_verdict = ? WHERE id = ?")
        if ok:
            db.execute(update, (*values, measurement_id))
        else:
            with pytest.raises(sqlite3.IntegrityError, match="ck_production_vswr_loss"):
                db.execute(update, (*values, measurement_id))
