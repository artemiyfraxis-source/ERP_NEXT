"""The version check of a cell edit: `old` is what the person saw — the cell as the base is READ.

БД.ТЕР is read with the crimp heights and pull forces in one canonical text («0,66–0,72») while the row keeps its
spelling («0,66 - 0,72»); the check compared `old` with the row alone, so those cells answered «запись уже поменяли»
for ever. The test walks every tab of the reference mirror: read → PATCH with `old` = what was read → 200."""

from dataclasses import replace
from datetime import datetime
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.references.domain import EDITABLE_TABS, TechOperationRecord, TechOperationTab
from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork
from app.modules.references.load_mirror import ACTOR, default_source, load_mirror
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import create_schema

ROOT = "/api/references/tech-operations"
CHANGED = "запись уже поменяли"


@pytest.fixture(scope="module")
def mirror():
    """The bundled mirror in one database; (client, a unit of work)."""
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)

    def factory():
        return SqlAlchemyReferencesUnitOfWork(sessions)

    load_mirror(default_source(), factory(), dry_run=False, now=datetime(2026, 12, 27, 12, 0))
    old = getattr(app.state, "references_uow_factory", None)
    app.state.references_uow_factory = factory
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=ACTOR, email="admin@example.test", roles=frozenset({"admin"}),
        permissions={"erpref": "edit", "procurement": "edit"})
    yield TestClient(app), factory
    app.dependency_overrides.pop(authenticated_principal, None)
    if old is None:
        del app.state.references_uow_factory
    else:
        app.state.references_uow_factory = old
    engine.dispose()


def stored(factory, record_id: str, name: str) -> str:
    return row(factory, record_id).fields.get(name, "")


def row(factory, record_id: str) -> TechOperationRecord:
    with factory() as uow:
        return uow.tech_operations.get(UUID(record_id))


def restore(factory, record: TechOperationRecord) -> None:
    """The whole row as it was: an edit of one cell moves its twins too (sheet column and the generator's key)."""
    with factory() as uow:
        uow.tech_operations.save(record)
        uow.commit()


def plant(factory, record_id: str, name: str, value: str) -> None:
    """A cell as another writer (or an older load) left it, past the edit's own cleaning."""
    record = row(factory, record_id)
    restore(factory, replace(record, fields={**record.fields, name: value}))


def patch(client, record_id: str, name: str, old: str, value: str):
    return client.patch(f"{ROOT}/{record_id}", json={"edits": [{"field": name, "old": old, "value": value}]})


def cells(client, factory):
    """One cell per (tab, field, read-as-stored or not) that has something in it: (tab, field, record, read, stored)."""
    found = {}
    for tab in sorted(EDITABLE_TABS, key=lambda item: item.value):
        answer = client.get(ROOT, params={"tab": tab.value, "limit": 5000, "include_archived": True})
        assert answer.status_code == 200, answer.text
        with factory() as uow:
            rows = {str(row.id): row.fields for row in uow.tech_operations.list(tab=tab, query="", limit=100_000)}
        for record in answer.json()["records"]:
            for name, read in record["fields"].items():
                raw = rows[record["id"]].get(name, "")
                if read:
                    found.setdefault((tab.value, name, read != raw), (record["id"], read, raw))
    return [(tab, name, *cell) for (tab, name, _differs), cell in sorted(found.items())]


def test_a_cell_read_from_any_tab_can_be_saved_with_what_was_read(mirror):
    client, factory = mirror
    walked = cells(client, factory)
    normalized = [cell for cell in walked if cell[3] != cell[4]]
    # БД.ТЕР is the one base read in another spelling; without such cells the walk would prove nothing
    assert {tab for tab, *_ in normalized} == {"ter", "lug"}
    assert {"terCrimpHeight", "terInsCrimpHeight", "terPullForceMin", "Высота обжима проводника , мм",
            "Высота обжима изоляции, мм", "Усилие обрыва контакта, N"} <= {name for tab, name, *_ in normalized if tab == "ter"}

    refused = []
    for tab, name, record_id, read, _raw in walked:
        before = row(factory, record_id)
        answer = patch(client, record_id, name, read, read)
        if answer.status_code != 200:
            refused.append((tab, name, answer.status_code, answer.json()["detail"]))
        restore(factory, before)
    assert not refused


def test_a_cell_changed_in_between_is_still_refused(mirror):
    client, factory = mirror
    walked = cells(client, factory)
    # every cell read in another spelling, and one of every tab
    chosen = [cell for cell in walked if cell[3] != cell[4]] + list({cell[0]: cell for cell in walked}.values())
    assert {tab for tab, *_ in chosen} >= {"ter", "lug", "coax", "op", "cab_coax", "mat"}
    for tab, name, record_id, read, _raw in chosen:
        before = row(factory, record_id)
        plant(factory, record_id, name, "")  # another writer cleared the cell
        answer = patch(client, record_id, name, read, read)
        restore(factory, before)
        assert answer.status_code == 409 and CHANGED in answer.json()["detail"], (tab, name, answer.text)


def test_the_new_value_is_stored_as_typed_and_the_stored_spelling_passes_too(mirror):
    client, factory = mirror
    record_id, name, read, raw = next(
        (record_id, name, read, raw) for tab, name, record_id, read, raw in cells(client, factory)
        if tab == "ter" and name == "terCrimpHeight" and read != raw)
    before = row(factory, record_id)

    assert patch(client, record_id, name, read, "0,70 - 0,75").status_code == 200
    assert stored(factory, record_id, name) == "0,70 - 0,75"
    assert stored(factory, record_id, "terArticle") == before.fields["terArticle"]
    # the person who still sees the old cell is refused; the row's own spelling is `old` too (the gallery sends it)
    stale = patch(client, record_id, name, read, "0,80")
    assert stale.status_code == 409 and CHANGED in stale.json()["detail"]
    assert patch(client, record_id, name, "0,70 - 0,75", raw).status_code == 200
    assert stored(factory, record_id, name) == raw.strip()
    restore(factory, before)


@pytest.mark.parametrize("tab", [tab.value for tab in (
    TechOperationTab.TERMINAL, TechOperationTab.COAX, TechOperationTab.OPERATION, TechOperationTab.MATERIAL,
    TechOperationTab.CAB_COAX)])
def test_spaces_a_row_was_stored_with_do_not_block_the_edit(mirror, tab):
    client, factory = mirror
    record = client.get(ROOT, params={"tab": tab, "limit": 1}).json()["records"][0]
    name = "Примечание"
    before = row(factory, record["id"])
    plant(factory, record["id"], name, "с прежней загрузки \n")
    read = client.get(ROOT, params={"tab": tab, "limit": 1}).json()["records"][0]["fields"][name]

    answer = patch(client, record["id"], name, read, "поправлено")
    restore(factory, before)

    assert answer.status_code == 200, answer.text
    assert answer.json()["fields"][name] == "поправлено"
