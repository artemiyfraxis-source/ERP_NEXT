"""The guards of migrations 0273 and 0274 in the schemas tests build from the models: most suites never run a migration, and
without this they would pass where production refuses. `tests/conftest.py` puts them on every such schema; a test that needs a row from an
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


# The migrations that hold evidence rows, oldest first. A later one that adds guards or changes them is named here.
GUARDS = ("evidence_rows_immutable", "vna_control_standard")


@lru_cache(maxsize=None)
def evidence_migration(name: str = GUARDS[0]):
    """Migration 0273, or another of `GUARDS`, as a module: the texts of its triggers exist only there."""
    [path] = (Path(__file__).parents[1] / "migrations" / "versions").glob(f"[0-9]*_{name}.py")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@lru_cache(maxsize=None)   # thousands of tests build ~270 tables each
def _texts(dialect: str, table: str) -> tuple[str, ...]:
    """PostgreSQL needs the function of 0273 before the first of its triggers, whichever migration that one is of."""
    texts = [text for name in GUARDS for text in evidence_migration(name).statements(dialect, table)]
    function = evidence_migration().FUNCTION
    return (function, *(text for text in texts if text != function)) if texts and dialect == "postgresql" else tuple(texts)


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
    for name in GUARDS:
        for statement in evidence_migration(name).removals(dialect, table):
            connection.exec_driver_sql(statement)
    yield
    session.flush()
    for statement in _texts(dialect, table):
        connection.exec_driver_sql(statement)
