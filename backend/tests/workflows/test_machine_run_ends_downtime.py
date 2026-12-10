"""Прогон станка — начало работы (обход 08.12, myops F4): «Передать на станок» заканчивает открытый простой того, кто
начал прогон; отказ передачи не трогает простой."""

from uuid import UUID, uuid4

from sqlalchemy import select

from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production import manual_jobs as manual
from tests.identity.test_api_tokens import _csrf, tokens_api  # noqa: F401
from tests.production.test_walk_execution_facts import ended, own_downtime
from tests.workflows.test_machine_runs_api import RUN, Machine, _post
from tests.workflows.test_machines_api import machines_api  # noqa: F401


def test_a_machine_run_started_ends_the_operators_own_downtime(machines_api):  # noqa: F811
    sessions, clock, admin, ob019, _ = machines_api
    Machine(admin, clock)
    with sessions() as session:
        admin_id = session.scalar(select(IdentityUserRow.id).where(IdentityUserRow.login == "admin"))
    downtime_id = own_downtime(sessions, admin_id)
    job = _post(admin, "/api/production/manual-jobs", {"equipment_id": str(ob019), "purpose": "Проба для ОТК",
                                                       "wire": "ПВАМ 0,35", "length_mm": "100", "quantity_planned": 5})
    assert job.status_code == 200, job.text

    refused = _post(admin, RUN, {"kind": "manual", "job_id": "00000000-0000-0000-0000-000000000000",
                                 "confirm_state": 102})
    assert refused.status_code == 404 and refused.json()["detail"] == "Работа этого станка не найдена"
    assert ended(sessions, downtime_id)[0] is None  # отказ откатил и окончание простоя

    sent = _post(admin, RUN, {"kind": "manual", "job_id": job.json()["id"], "confirm_state": 102})

    assert sent.status_code == 200, sent.text
    assert sent.json()["warnings"] == ["Простой «Оборудование» (591K.3 · КБ9 · Монтаж) закончен: начата работа."]
    assert ended(sessions, downtime_id)[0] is not None


def test_a_run_started_for_an_operator_ends_his_downtime_not_the_one_who_pressed(machines_api):  # noqa: F811
    """Мастер (здесь — тот, кто нажал) передаёт на станок работу монтажника: кончается простой монтажника, свой простой
    мастера остаётся."""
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
    assert sent.json()["warnings"] == ["Простой «Оборудование» (614К.1 · КБ9 · Монтаж) закончен: начата работа."]
    assert ended(sessions, operators)[0] is not None and ended(sessions, masters)[0] is None
