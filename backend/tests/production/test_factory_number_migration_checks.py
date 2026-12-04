"""Second half of test_factory_number_migration.py (split for the CI shard balance, 04.12.2026); see that file for context."""

import sqlite3

from alembic import command
import pytest

from tests.production.test_factory_number_migration import (  # noqa: F401 — helpers and fixtures shared with the first half
    PARENT,
    REVISION,
    _number,
    _rows,
    _serial,
    database,
)


@pytest.mark.parametrize(("k", "product", "number"), [
    (3, "КБ1", "FRX.831К.КБ1.03"),        # k с нулями
    (3, "КБ1", "FRX.831К.КБ1.4"),         # k не тот
    (3, "КБ2", "FRX.831К.КБ1.3"),         # изделие не то
    (0, "КБ1", "FRX.831К.КБ1.0"),         # k ≥ 1
    (3, "КБ1", "FRX..КБ1.3"),             # пустой проект
    (3, "КБ1", "FRX.КБ1.3"),
    (3, "КБ1", "ABC.831К.КБ1.3"),         # не FRX
    (3, "", "FRX.831К..3"),               # пустое изделие
    (3, "34 226", "FRX.831К.34 226.3"),   # пробел в изделии
    (3, ".КБ1", "FRX.831К..КБ1.3"),       # точка по краю
    (3, "КБ1", None),                     # не все три
    (None, "КБ1", "FRX.831К.КБ1.3"),
    (3, None, "FRX.831К.КБ1.3"),
])
def test_malformed_factory_numbers_are_refused(database, k, product, number):
    _config_, path, _before = database
    with sqlite3.connect(path) as db, pytest.raises(sqlite3.IntegrityError):
        _number(db, _serial(db, 1), k, product, number)


def test_a_factory_number_and_a_task_k_are_unique(database):
    _config_, path, _before = database
    with sqlite3.connect(path) as db:
        first, second = _serial(db, 1), _serial(db, 2)
        _number(db, first, 3, "КБ1", "FRX.831К.КБ1.3")
        with pytest.raises(sqlite3.IntegrityError):     # один номер — одно изделие
            _number(db, second, 3, "КБ1", "FRX.831К.КБ1.3")
        with pytest.raises(sqlite3.IntegrityError):     # то же задание, тот же k
            _number(db, second, 3, "34.226", "FRX.831К.34.226.3")
        _number(db, second, 4, "КБ1", "FRX.831К.КБ1.4")


def test_empty_downgrade_roundtrips_and_issued_numbers_refuse_it(database):
    config, path, before = database
    command.downgrade(config, PARENT)
    with sqlite3.connect(path) as db:
        assert _rows(db) == before
    command.upgrade(config, REVISION)
    with sqlite3.connect(path) as db:
        _number(db, before[0][0], 1, "КБ1", "FRX.831К.КБ1.1")
    with pytest.raises(RuntimeError, match="заводских номеров"):
        command.downgrade(config, PARENT)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT factory_number FROM production_serials WHERE id = ?", (before[0][0],)).fetchone() \
            == ("FRX.831К.КБ1.1",)
