"""Every GET of the setup module reads through a READING unit of work. The writing one starts with
`reservations.acquire()` → `SqlAlchemyResourceClaims.acquire()`: on PostgreSQL `pg_advisory_xact_lock('production-resources')`,
held to the end of the transaction (prod 23.11: the pool drained for 8 minutes behind it), on SQLite `BEGIN IMMEDIATE`."""

from types import SimpleNamespace

import pytest
from fastapi.routing import APIRoute

from app.database import configure_database
from app.modules.equipment_setup.api import router, setup_read_uow_factory, setup_uow_factory
from app.modules.production.resource_infrastructure import SqlAlchemyResourceClaims
from app.shared.warehouse_location import set_rack_layout_loader
from tests.equipment_setup.test_runtime_wiring import migrated  # noqa: F401


def dependency_calls(dependant):
    for sub in dependant.dependencies:
        yield sub.call
        yield from dependency_calls(sub)


def test_every_get_of_the_setup_module_is_on_the_reading_unit_of_work():
    gets = [route for route in router.routes if isinstance(route, APIRoute) and "GET" in route.methods]
    assert len(gets) >= 10
    for route in gets:
        calls = set(dependency_calls(route.dependant))
        assert setup_read_uow_factory in calls, f"GET {route.path} reads on the writing unit of work (it takes the production-resources lock)"
        assert setup_uow_factory not in calls, f"GET {route.path} depends on the writing unit of work"


def test_a_write_keeps_the_writing_unit_of_work_and_labels_through_the_reading_one():
    writes = [route for route in router.routes if isinstance(route, APIRoute) and route.methods & {"POST", "PUT"}]
    assert writes and all(setup_uow_factory in set(dependency_calls(route.dependant)) for route in writes)


def test_the_reading_unit_takes_no_resource_lock_and_cannot_write(migrated, monkeypatch):  # noqa: F811
    holder = SimpleNamespace(state=SimpleNamespace())
    engine = configure_database(holder, migrated, equipment_enabled=True)
    taken = []
    monkeypatch.setattr(SqlAlchemyResourceClaims, "acquire", lambda self: taken.append("lock"))
    try:
        with holder.state.equipment_setup_read_uow_factory() as uow:
            assert uow.context.session is uow.session and uow.tasks.session is uow.session
            assert uow.tasks.list(limit=5, offset=0) == ()
            with pytest.raises(RuntimeError, match="не фиксирует"):
                uow.commit()
        assert taken == []
        with holder.state.equipment_setup_uow_factory():
            pass
        assert taken == ["lock"]  # the writing unit really takes it: the difference the reading one exists for
    finally:
        set_rack_layout_loader(None)
        engine.dispose()
