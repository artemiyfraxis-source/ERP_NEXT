"""The guards of migration 0273 in the schemas tests build from the models: most suites never run a migration, and without this
they would pass where production refuses. `tests/conftest.py` puts them on every such schema; a test that needs a row from an
older version, or a damaged one, says so with `evidence_unlocked`. A PostgreSQL test that empties its own schema with
TRUNCATE … CASCADE between cases runs `SET LOCAL session_replication_role = replica` first: no trigger fires in that transaction."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
import importlib.util
from pathlib import Path
import sys

from sqlalchemy import Table
from sqlalchemy.orm import Session


@lru_cache(maxsize=1)
def evidence_migration():
    """Migration 0273 as a module: the trigger texts exist only there. A later migration that changes them is named here."""
    [path] = (Path(__file__).parents[1] / "migrations" / "versions").glob("*_evidence_rows_immutable.py")
    spec = importlib.util.spec_from_file_location("evidence_rows_immutable", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@lru_cache(maxsize=None)   # thousands of tests build ~270 tables each
def _texts(dialect: str, table: str) -> tuple[str, ...]:
    return tuple(evidence_migration().statements(dialect, table))


def guard_created_table(table: Table, connection, **_options) -> None:
    """`after_create` of every table: code that changes or deletes an evidence row fails in a test, not in the shop."""
    persistence = sys.modules.get("app.shared.persistence")
    if persistence is None or table.metadata is not persistence.Base.metadata:
        return  # a test's own copy of the table: an older schema, which it dresses itself
    for statement in _texts(connection.dialect.name, table.name):
        connection.exec_driver_sql(statement)


@contextmanager
def evidence_unlocked(session: Session, table: str) -> Iterator[None]:
    """Inside the block rows of `table` can be rewritten or deleted, to look old or damaged; at its end they are flushed
    and guarded again. Only for making test data: the code under test runs outside."""
    connection = session.connection()
    dialect = connection.dialect.name
    for statement in evidence_migration().removals(dialect, table):
        connection.exec_driver_sql(statement)
    yield
    session.flush()
    for statement in _texts(dialect, table):
        connection.exec_driver_sql(statement)
