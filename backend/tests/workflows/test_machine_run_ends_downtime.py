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


# --- через API: прогон резки кончает простой назначенного на операцию группы, отказ прогона его возвращает ---------------


def _cut_group_with_operator(sessions):
    """Группа резки, первая строка которой — операция настоящего задания, назначенная на Волкова; его простой на этой
    операции открыт. Возвращает (группа, простой Волкова на операции группы, его простой на другом задании)."""
    from datetime import date, datetime
    from decimal import Decimal

    from app.main import app
    from app.modules.production.application import LaunchProductionCommand, launch_production
    from app.modules.production.cutting_infrastructure import CuttingMemberRow
    from app.modules.production.domain import OperationShare, ProductionOperation
    from app.modules.production.downtime_infrastructure import ProductionDowntimeRow
    from tests.workflows.test_machine_writes_api import _job

    volkov = uuid4()
    with sessions.begin() as session:
        session.add(IdentityUserRow(id=volkov, login="volkov", email="volkov@example.test", name="Волков",
                                    department="Производство", role="staff", site="ЦАР", active=True, shop_worker=True))
    operation = ProductionOperation.create(position=1, code="CUT", stage="Резка", description="",
                                           seconds_per_unit=Decimal(1), setup_seconds=Decimal(0), quantity=10)
    task = launch_production(LaunchProductionCommand(
        idempotency_key=f"cut-{uuid4()}", project="708К.", item="КБ1", name="Жгут", quantity=10,
        fulfillment_request_id=None, deadline=date(2026, 12, 20),
        operations=(operation.with_shares((OperationShare(volkov, None),), "Мастер"),),
        actor=Actor(id=uuid4(), name="Мастер", department="Производство"), now=datetime(2026, 9, 22, 9, 0),
    ), app.state.production_uow_factory())
    group_id = _job(sessions)
    with sessions.begin() as session:
        member = session.scalars(select(CuttingMemberRow).where(CuttingMemberRow.group_id == group_id)
                                 .order_by(CuttingMemberRow.position)).first()
        member.task_id, member.operation_id = task.id, task.operations[0].id
    on_group = uuid4()
    with sessions.begin() as session:
        session.add(ProductionDowntimeRow(
            id=on_group, task_id=task.id, operation_id=task.operations[0].id, operator_id=volkov, operator_name="Волков",
            reason="equipment", comment="", started_at=datetime(2026, 9, 22, 8, 0), started_by_id=volkov,
            started_by_name="Волков", project="708К.", task_number=task.number, item="КБ1", stage="Резка"))
    elsewhere = own_downtime(sessions, volkov, project="614К.1")
    return group_id, on_group, elsewhere


def test_a_cutting_run_through_the_api_ends_the_assigned_fitters_downtime_on_the_group_only(machines_api):  # noqa: F811
    sessions, clock, admin, _ob019, _ = machines_api
    Machine(admin, clock)
    group_id, on_group, elsewhere = _cut_group_with_operator(sessions)

    sent = _post(admin, RUN, {"kind": "cutting", "group_id": str(group_id), "length_mm": "325", "confirm_state": 102})

    assert sent.status_code == 200, sent.text
    assert sent.json()["warnings"] == ["Простой «Оборудование» (708К. · КБ1 · Резка) закончен: начата работа."]
    assert ended(sessions, on_group)[0] is not None
    assert ended(sessions, elsewhere)[0] is None


def test_a_refused_cutting_run_leaves_the_fitters_downtime_open(machines_api, monkeypatch):  # noqa: F811
    from app.workflows import machine_runs_api

    sessions, clock, admin, ob019, _ = machines_api
    closed: list[list[str]] = []
    real = machine_runs_api.end_own_downtime
    monkeypatch.setattr(machine_runs_api, "end_own_downtime", lambda *a, **k: closed.append(real(*a, **k)) or closed[-1])
    Machine(admin, clock)
    group_id, on_group, _elsewhere = _cut_group_with_operator(sessions)
    job = _post(admin, "/api/production/manual-jobs", {"equipment_id": str(ob019), "purpose": "Проба для ОТК",
                                                       "wire": "ПВАМ 0,35", "length_mm": "100", "quantity_planned": 5})
    assert job.status_code == 200, job.text

    refused = _post(admin, RUN, {"kind": "cutting", "group_id": str(group_id), "length_mm": "325"})

    # Ручная работа на станке — прогон резки отклонён после того, как простой был закрыт: откат возвращает простой.
    assert refused.status_code == 409 and "Р-000001" in refused.json()["detail"]
    assert closed == [["Простой «Оборудование» (708К. · КБ1 · Резка) закончен: начата работа."]]  # закрыт до отказа
    assert ended(sessions, on_group)[0] is None
