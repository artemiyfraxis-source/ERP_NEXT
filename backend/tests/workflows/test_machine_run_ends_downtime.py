"""Прогон станка и простой (обход 08.12, myops F4; решение координатора по ревью #1325): «Передать на станок»
заканчивает только простой исполнителя, отмеченный на операциях этого прогона (резка — операции группы), и никогда —
простой на другом задании. Ручная работа и партия провода с заданиями не связаны: их прогон простой не закрывает."""

from types import SimpleNamespace
from uuid import UUID, uuid4

from sqlalchemy import select

from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production import manual_jobs as manual
from app.shared.http_auth import Principal
from app.shared.identity import Actor
from app.workflows.machine_runs_api import RunPayload, _run_worker
from tests.identity.test_api_tokens import _csrf, tokens_api  # noqa: F401
from tests.production.test_walk_execution_facts import ended, own_downtime
from tests.workflows.test_machine_runs_api import RUN, Machine, _post
from tests.workflows.test_machines_api import machines_api  # noqa: F401


def test_a_manual_run_ends_nobodys_downtime(machines_api):  # noqa: F811
    """Мастер передаёт на станок ручную работу монтажника: простой монтажника отмечен на задании, а не на этой работе, —
    остаётся; свой простой мастера — тоже."""
    sessions, clock, admin, ob019, _ = machines_api
    Machine(admin, clock)
    operator_id = uuid4()
    with sessions.begin() as session:
        admin_id = session.scalar(select(IdentityUserRow.id).where(IdentityUserRow.login == "admin"))
        session.add(IdentityUserRow(id=operator_id, login="volkov", email="volkov@example.test", name="Волков",
                                    department="Производство", role="staff", site="ЦАР", active=True, shop_worker=True))
    masters = own_downtime(sessions, admin_id)
    operators = own_downtime(sessions, operator_id, project="614К.1")
    job = _post(admin, "/api/production/manual-jobs", {"equipment_id": str(ob019), "purpose": "Проба для ОТК",
                                                       "wire": "ПВАМ 0,35", "length_mm": "100", "quantity_planned": 5})
    with sessions.begin() as session:
        row = session.get(manual.ManualJobRow, UUID(job.json()["id"]))
        row.operator_id, row.operator_name = operator_id, "Волков"

    sent = _post(admin, RUN, {"kind": "manual", "job_id": job.json()["id"], "confirm_state": 102})

    assert sent.status_code == 200, sent.text
    assert "warnings" not in sent.json()
    assert ended(sessions, operators)[0] is None and ended(sessions, masters)[0] is None


def _cutting_uow(assigned: dict[UUID, tuple[UUID, ...]]):
    """Группа резки: операция → назначенные на неё (по заданию на операцию)."""
    tasks = {}
    members = []
    for operation_id, people in assigned.items():
        task_id = uuid4()
        tasks[task_id] = SimpleNamespace(id=task_id, operations=(SimpleNamespace(id=operation_id, operator_ids=people),))
        members.append(SimpleNamespace(task_id=task_id, operation_id=operation_id))
    return SimpleNamespace(
        cutting=SimpleNamespace(members=lambda _group: members),
        production=SimpleNamespace(get=tasks.get),
        operators=SimpleNamespace(get=lambda value: SimpleNamespace(name="Волков")),
    ), frozenset(tasks)


def _principal(user_id):
    return Principal(actor=Actor(id=user_id, name="Мастер", department="Производство"), email="m@example.test",
                     roles=frozenset({"foreman"}), permissions={"production": "edit"})


def test_a_cutting_run_ends_only_the_assigned_operators_downtime_on_the_groups_operations():
    master, volkov, smirnova, first, second = (uuid4() for _ in range(5))
    payload = lambda: RunPayload(kind="cutting", group_id=uuid4(), length_mm="325")  # noqa: E731

    uow, tasks = _cutting_uow({first: (volkov,), second: (volkov,)})
    worker, within = _run_worker(uow, payload(), _principal(master))
    # Нажал мастер, назначен один Волков: его простой — и только на операциях этой группы.
    assert (worker.id, worker.name) == (volkov, "Волков")
    assert within == (tasks, frozenset({first, second}))

    uow, _ = _cutting_uow({first: (volkov,), second: (smirnova,)})
    assert _run_worker(uow, payload(), _principal(master)) == (None, None)  # двое, нажал не из них — никто
    assert _run_worker(uow, payload(), _principal(smirnova))[0].id == smirnova  # нажала назначенная — она
    for kind in ("manual", "wire"):
        assert _run_worker(uow, RunPayload(kind=kind), _principal(volkov)) == (None, None)
