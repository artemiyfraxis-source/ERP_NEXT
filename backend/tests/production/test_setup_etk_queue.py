"""ETK of a job for the setup screens: the REAL `operation_in_queue` (no patch) over a running task whose ETK names the
machine, and the HTTP route `setup-model/{ОБ}/etk` that relies on it."""

from uuid import UUID, uuid4

import pytest

from app.main import app
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.infrastructure import ProductionTaskRow
from app.shared.http_auth import Principal, authenticated_principal
from app.workflows.equipment_setup_model import operation_in_queue
from tests.factories import Actor
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_cutting_groups import batch
from tests.production.test_cutting_queue import _no_stale_references, issue, seed_units  # noqa: F401
from tests.production.test_cutting_groups import document
from tests.production.test_cutting_queue import standalone
from tests.production.test_machine_queue import mixed, queue, tooled

MASTER_ID = UUID("10000000-0000-0000-0000-000000000001")
OTHER_SITE_ID = UUID("10000000-0000-0000-0000-000000000009")


def _etk(client, inventory, task_id, operation_id):
    return client.get(f"/api/production/setup-model/{inventory}/etk", params={"task_id": task_id, "operation_id": operation_id})


def _as(user_id, name, permissions):
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=user_id, name=name, department="Производство"), email="x@example.test",
        roles=frozenset({"foreman"}), permissions=permissions)


@pytest.fixture
def world(production_api):  # noqa: F811
    client, _ = production_api
    ids = seed_units()
    batch(client, [issue("708К.", "КБ1", mixed()),
                   issue("708К.", "КБ2", standalone(tooled(document(), op1="ОБ.101.1", op2="ОБ.101.1", op3="ОБ.101.1", op4="ОБ.101.1")))])
    with app.state.production_uow_factory() as uow:
        uow.session.add(IdentityUserRow(id=OTHER_SITE_ID, login="zhuk", email="zhuk@example.test", name="Мастер ЖУК",
                                        department="Производство", role="master", site="ЖУК", active=True, site_master=True))
        uow.commit()
    step = next(row for row in queue(client, ids["ОБ.100.2"])["rows"] if row["etk_position"] == 4)
    cuts = client.get("/api/production/cutting-queue", params={"equipment_id": str(ids["ОБ.100.2"])}).json()["rows"]
    assert cuts, "the cut operation names ОБ.100.2"
    return client, ids, step, cuts[0]


def _in_queue(ids, unit, task_id, operation_id):
    actor = Actor(id=MASTER_ID, name="Мастер", department="Производство")
    with app.state.production_uow_factory() as uow:
        return operation_in_queue(uow, actor, ids[unit], app.state.techcards_uow_factory, app.state.references_uow_factory,
                                  UUID(task_id), UUID(operation_id))


def test_the_real_queue_check_finds_a_step_and_a_cut_of_this_machine_only(world):
    client, ids, step, cut = world
    assert _in_queue(ids, "ОБ.100.2", step["task_id"], step["operation_id"]) is True   # an ETK step of the machine
    assert _in_queue(ids, "ОБ.100.2", cut["task_id"], cut["operation_id"]) is True     # the cut that names the machine
    # another machine: the task is handed to ЦАР, ОБ.100.3 stands on ЖУК — it is not on that queue (the step stays on ОБ.100.2)
    with app.state.production_uow_factory() as uow:
        for row in uow.session.query(ProductionTaskRow).all():
            row.handed_to = "ЦАР"
        uow.commit()
    assert _in_queue(ids, "ОБ.100.2", step["task_id"], step["operation_id"]) is True
    assert queue(client, ids["ОБ.100.3"])["rows"] == []
    assert _in_queue(ids, "ОБ.100.3", step["task_id"], step["operation_id"]) is False
    assert _in_queue(ids, "ОБ.100.3", cut["task_id"], cut["operation_id"]) is False
    # the check is per production operation: КБ2's operation sits on ОБ.101.1 only, so it is no row of ОБ.100.2
    other = next(row for row in queue(client, ids["ОБ.101.1"])["rows"] if row["item"] == "КБ2")
    assert other["operation_id"] not in {step["operation_id"], cut["operation_id"]}
    assert _in_queue(ids, "ОБ.101.1", other["task_id"], other["operation_id"]) is True
    assert _in_queue(ids, "ОБ.100.2", other["task_id"], other["operation_id"]) is False
    # unknown operation / unknown task; a unit that is not a machine (the pool row) is simply no queue
    assert _in_queue(ids, "ОБ.100.2", step["task_id"], str(uuid4())) is False
    assert _in_queue(ids, "ОБ.100.2", str(uuid4()), step["operation_id"]) is False
    assert _in_queue(ids, "ОБ.100.X", step["task_id"], step["operation_id"]) is False


def test_an_unexpected_error_of_a_queue_helper_surfaces_instead_of_a_silent_403(world, monkeypatch):
    from app.modules.production import machine_queue
    client, ids, step, _cut = world
    monkeypatch.setattr(machine_queue, "collect", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("broken helper")))
    with pytest.raises(RuntimeError, match="broken helper"):
        _in_queue(ids, "ОБ.100.2", step["task_id"], step["operation_id"])


def test_the_site_master_reads_the_etk_of_a_job_in_the_machines_queue_and_a_foreign_site_does_not(world):
    client, ids, step, cut = world
    # The master of the machine's site WITHOUT the «Производство» section: through the queue and the site-master right.
    _as(MASTER_ID, "Мастер", {"myops": "view"})
    for row in (step, cut):
        answer = _etk(client, "ОБ.100.2", row["task_id"], row["operation_id"])
        assert answer.status_code == 200, answer.text
        assert set(answer.json()["card"]) == {"document"}
        assert [op["position"] for op in answer.json()["card"]["document"]["operations"]]
    # a job of another machine / an unknown one: 403, nothing about its existence
    assert _etk(client, "ОБ.101.1", step["task_id"], step["operation_id"]).status_code == 403
    assert _etk(client, "ОБ.100.2", step["task_id"], str(uuid4())).status_code == 403
    # The task is handed to the ЦАР site (the queue shows it to ЦАР only; a handed cut leaves the cutting queue).
    with app.state.production_uow_factory() as uow:
        for row in uow.session.query(ProductionTaskRow).all():
            row.handed_to = "ЦАР"
        uow.commit()
    assert _etk(client, "ОБ.100.2", step["task_id"], step["operation_id"]).status_code == 200
    # A master of ANOTHER site with the «production» section and no binding to the machine's job: 403.
    _as(OTHER_SITE_ID, "Мастер ЖУК", {"production": "edit", "myops": "edit"})
    for row in (step, cut):
        assert _etk(client, "ОБ.100.2", row["task_id"], row["operation_id"]).status_code == 403

