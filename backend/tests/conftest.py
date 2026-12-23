"""Session-wide pytest setup shared by every backend suite."""

from __future__ import annotations

import gc
import importlib.util
import os
import shutil
import sys
import tempfile
import time
from functools import lru_cache
from pathlib import Path

import pytest
from sqlalchemy import Table, event

_PREFIX = "erp-pytest-"
_STALE_AFTER_SECONDS = 24 * 60 * 60
_OWN_BASETEMP = "_erp_own_basetemp"


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    # Without --basetemp pytest keeps numbered run dirs plus a `pytest-current` link. On Windows that
    # link is a file symlink to a directory, stat() on it fails with WinError 5 in the session-finish
    # cleanup, and a fully green run exits with code 1. A per-process basetemp has no numbered dirs and
    # no link; the pid keeps two concurrent runs from wiping each other's directory.
    if config.option.basetemp is not None:
        return
    root = Path(tempfile.gettempdir())
    _remove_stale_runs(root)
    basetemp = root / f"{_PREFIX}{os.getpid()}"
    config.option.basetemp = str(basetemp)
    setattr(config, _OWN_BASETEMP, basetemp)


def pytest_unconfigure(config: pytest.Config) -> None:
    basetemp = getattr(config, _OWN_BASETEMP, None)
    if basetemp is None:
        return
    gc.collect()  # drop unreferenced SQLite connections so Windows lets the .db files go
    shutil.rmtree(basetemp, ignore_errors=True)


def _remove_stale_runs(root: Path) -> None:
    # A run that still held a file open at exit leaves its directory behind; sweep it once it is old
    # enough that no live run can own it.
    cutoff = time.time() - _STALE_AFTER_SECONDS
    for path in root.glob(f"{_PREFIX}*"):
        try:
            if path.is_dir() and path.stat().st_mtime < cutoff:
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            continue


@lru_cache(maxsize=1)
def _guard_migration():
    """Migration 0273 as a module: the trigger texts exist only there. A later migration that changes them is named here."""
    [path] = (Path(__file__).parents[1] / "migrations" / "versions").glob("*_evidence_rows_immutable.py")
    spec = importlib.util.spec_from_file_location("evidence_guards", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@lru_cache(maxsize=None)   # thousands of tests build ~270 tables each
def _evidence_guards(dialect: str, table: str) -> tuple[str, ...]:
    return tuple(_guard_migration().statements(dialect, table))


@event.listens_for(Table, "after_create")
def _guard_evidence_rows(table: Table, connection, **_options) -> None:
    """Most suites build their schema from the models, which know no triggers. With this it refuses what production
    refuses: code that changes or deletes an evidence row fails here, not in the shop."""
    persistence = sys.modules.get("app.shared.persistence")
    if persistence is None or table.metadata is not persistence.Base.metadata:
        return  # a test's own copy of the table: an older schema, which it dresses itself
    for statement in _evidence_guards(connection.dialect.name, table.name):
        connection.exec_driver_sql(statement)


@pytest.fixture(autouse=True)
def _reset_stage_name_loader():
    """Загрузчик названий карт — глобальное состояние процесса: тест, собравший приложение, не должен оставлять его другому."""
    from app.modules.production.launchable import set_stage_name_loader
    set_stage_name_loader(None)
    yield
    set_stage_name_loader(None)


@pytest.fixture
def stats_from_start(monkeypatch: pytest.MonkeyPatch) -> None:
    """Старые тесты считают за даты до пробного периода: отсечку статистики (STATS_SINCE) убираем."""
    from datetime import datetime

    from app.modules.production import norm_fact
    monkeypatch.setattr(norm_fact, "STATS_SINCE", datetime(2000, 1, 1, tzinfo=norm_fact.SHOP_TZ))


def _override_name(value: object) -> str:
    code = getattr(value, "__code__", None)
    if code is not None:
        return f"{code.co_filename}:{code.co_firstlineno}"
    return repr(value)


@pytest.fixture(autouse=True)
def _dependency_overrides_guard():
    """`app.main:app` is one object for the whole worker process: a test that leaves an entry in
    `app.dependency_overrides` (a principal, a clock) hands it to whichever test runs next on that worker — in CI a real
    login then got a stranger's principal («Только администратор.» at setup, 22.12.2026). The root autouse fixture is
    set up before every function fixture and torn down after them, so what is left at its teardown is a leak: the dict
    is put back to the snapshot (the next test is safe) and the leaking test fails, naming each key and where its
    override was written. Overrides set by module/session fixtures are set up before this one — they are in the snapshot."""
    main = sys.modules.get("app.main")  # never import the app just to guard it
    before = dict(main.app.dependency_overrides) if main is not None else {}
    yield
    main = sys.modules.get("app.main")
    if main is None:
        return
    live = main.app.dependency_overrides
    leaked = [(key, value) for key, value in live.items() if key not in before or before[key] is not value]
    removed = [key for key in before if key not in live]
    if not leaked and not removed:
        return
    live.clear()
    live.update(before)
    lines = [f"  {getattr(key, '__qualname__', key)}: {_override_name(value)}" for key, value in leaked]
    lines += [f"  {getattr(key, '__qualname__', key)}: removed (it was set by a wider-scope fixture)" for key in removed]
    pytest.fail(
        "The test left app.dependency_overrides changed (restored for the next test; pop it in the fixture or "
        "test teardown):\n" + "\n".join(lines),
        pytrace=False,
    )
