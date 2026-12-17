"""План не ставит работу в прошлое (обход 17.12.2026, PB-PAST).

Инвариант: при любом пересчёте в момент T новое или сдвинутое окно не начинается раньше T по смене (dispatch.plan_floor:
«сейчас», а вне смены — ближайший рабочий момент), сданные этапы и доли заново не планируются, планируется остаток
(нужное минус сданное). Проверяется на снятии с бригады (PROD-02), назначении этапа (PROD-05), авторасчёте (PROD-09) и
«Уже сделано» (PROD-17) — на границах смены, в перерыв, в пятницу вечером, в праздник и в отсутствие человека."""

from dataclasses import fields
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import UUID

import pytest

from app.main import app
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.application import (
    AssignProductionCommand,
    AutoScheduleCommand,
    assign_production,
    preview_auto_schedule,
)
from app.modules.production.dispatch import DispatchCalendar, Progress, plan_floor, reflow
from app.modules.production.domain import DEFAULT_SHIFT, OperationShare, ProductionOperation, ProductionTask, link_inputs
from app.modules.production.execution import ManualOutputCommand, record_manual_output
from app.modules.production.scheduling import schedule_task
from app.shared.clock import MOSCOW, moscow_now
from tests.factories import Actor
from tests.production.test_api import launch_from_card, production_api  # noqa: F401 — фикстура

SECOND = UUID("10000000-0000-0000-0000-000000000003")
THIRD = UUID("10000000-0000-0000-0000-000000000004")
MASTER = Actor(id=UUID("10000000-0000-0000-0000-000000000001"), name="Мастер", department="Производство")
# 315 с × 10 шт = 52,5 мин чистых = 1 ч на часах (смена 9:00–17:30, обед 13:00–13:30, чистых 7 из 8 ч).
STAGES = [("OP-1", "Резка", 315, 0), ("OP-2", "Монтаж", 315, 0), ("OP-3", "Прозвонка", 315, 0)]


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 9, day, hour, minute, tzinfo=MOSCOW)  # 21.09.2026 — понедельник


def wall(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M")


def clock(value: datetime) -> None:
    app.dependency_overrides[moscow_now] = lambda: value


def people(*rows: tuple[UUID, str]) -> None:
    with app.state.production_uow_factory() as uow:
        for operator_id, login in rows:
            uow.session.add(IdentityUserRow(
                id=operator_id, login=login, email=f"{login}@example.test", name=login.capitalize(),
                department="Монтаж", role="staff", site="ЦАР", active=True, shop_worker=True,
            ))
        uow.commit()


def fresh(client, task_id: str) -> dict:
    return next(item for item in client.get("/api/production/tasks").json()["tasks"] if item["id"] == task_id)


def operation(task: dict, position: int) -> dict:
    return next(item for item in task["operations"] if item["position"] == position)


def assign(client, task: dict, position: int, operator_ids, start: str | None) -> dict:
    response = client.post(
        f"/api/production/tasks/{task['id']}/operations/{operation(task, position)['id']}/assign",
        json={"version": task["version"], "operator_ids": [str(value) for value in operator_ids], "requested_start": start},
    )
    assert response.status_code == 200, response.text
    return response.json()


def share(client, task: dict, position: int, operator_id: UUID, start: str | None, quantity: int) -> dict:
    response = client.post(
        f"/api/production/tasks/{task['id']}/operations/{operation(task, position)['id']}/share",
        json={"version": task["version"], "operator_id": str(operator_id), "quantity": quantity, "requested_start": start},
    )
    assert response.status_code == 200, response.text
    return response.json()


def remove(client, task: dict, position: int, operator_id: UUID) -> dict:
    response = client.post(
        f"/api/production/tasks/{task['id']}/operations/{operation(task, position)['id']}/share",
        json={"version": task["version"], "operator_id": str(operator_id), "remove": True},
    )
    assert response.status_code == 200, response.text
    return response.json()


def manual(client, task: dict, position: int, good: int, operator_id: UUID | None = None) -> dict:
    response = client.post(
        f"/api/production/tasks/{task['id']}/operations/{operation(task, position)['id']}/manual-output",
        json={"good_quantity": good, **({"operator_id": str(operator_id)} if operator_id else {})},
    )
    assert response.status_code == 200, response.text
    return response.json()


def windows(task: dict) -> dict[tuple[int, str], tuple[str, str]]:
    return {
        (item["position"], value["operator_id"]): (value["planned_start"][:16], value["planned_finish"][:16])
        for item in task["operations"] for value in item["shares"] if value["planned_start"]
    }


def crew_task(client, operator_id: UUID) -> dict:
    """21.09 09:00: этап 1 — бригада (оператор + второй) 09:00–09:30, этапы 2 и 3 — второй до 11:30."""
    clock(at(21, 9))
    people((SECOND, "second"))
    task = launch_from_card(client, "past-crew-v1", "614К.1", "КБ1", 10, STAGES).json()["task"]
    task = assign(client, task, 1, (operator_id, SECOND), "2026-09-21T09:00:00+03:00")["task"]
    task = assign(client, task, 2, (SECOND,), None)["task"]
    task = assign(client, task, 3, (SECOND,), None)["task"]
    assert windows(task)[(1, str(SECOND))] == ("2026-09-21T09:00", "2026-09-21T09:30")
    assert windows(task)[(3, str(SECOND))] == ("2026-09-21T10:30", "2026-09-21T11:30")
    return task


def put_calendar(client, *, holidays=(), absences=()) -> None:
    response = client.put("/api/production/calendar", json={
        "holidays": list(holidays),
        "absences": [{"operator_id": str(who), "from_date": since, "to_date": until, "kind": "Отпуск"} for who, since, until in absences],
    })
    assert response.status_code == 204, response.text


# ── PROD-02: снятие с бригады ────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize(("now", "expected", "holidays", "absences"), [
    pytest.param(at(24, 11, 20), "2026-09-24T11:20", (), (), id="inside-the-shift"),
    pytest.param(at(24, 7, 30), "2026-09-24T09:00", (), (), id="before-the-shift"),
    pytest.param(at(24, 13, 10), "2026-09-24T13:30", (), (), id="inside-the-break"),
    pytest.param(at(24, 18, 0), "2026-09-25T09:00", (), (), id="after-the-shift"),
    pytest.param(at(25, 18, 0), "2026-09-28T09:00", (), (), id="friday-evening"),
    pytest.param(at(25, 18, 0), "2026-09-29T09:00", ("2026-09-28",), (), id="holiday-on-monday"),
    pytest.param(at(24, 10, 0), "2026-09-25T09:00", (), ((SECOND, "2026-09-24", "2026-09-24"),), id="person-absent"),
])
def test_removal_rebuilds_the_rest_of_the_crew_from_now(production_api, now, expected, holidays, absences):
    client, operator_id = production_api
    task = crew_task(client, operator_id)
    if holidays or absences:
        put_calendar(client, holidays=holidays, absences=absences)
    clock(now)

    removed = remove(client, task, 1, operator_id)

    after = windows(fresh(client, task["id"]))
    # Один монтажник вместо двух: час работы, с первого рабочего момента от «сейчас», а не с 21.09.
    assert after[(1, str(SECOND))][0] == expected
    assert (1, str(operator_id)) not in after
    # Его этапы 2 и 3 сдвинулись за ним; ни одно окно не осталось в прошлом.
    assert after[(1, str(SECOND))][1] <= after[(2, str(SECOND))][0] < after[(3, str(SECOND))][0]
    assert all(start >= expected for start, _ in after.values()), after
    assert any(line.startswith("Сдвинуто: ") for line in removed["warnings"])


def test_removal_waits_for_an_input_that_is_ready_later_than_now(production_api):
    client, operator_id = production_api
    clock(at(21, 9))
    people((SECOND, "second"), (THIRD, "third"))
    task = launch_from_card(client, "past-input-v1", "614К.1", "КБ2", 10, STAGES[:2]).json()["task"]
    # Этап 1 мастер поставил на четверг 14:00, этап 2 бригадой — нарочно внахлёст на понедельник.
    task = assign(client, task, 1, (operator_id,), "2026-09-24T14:00:00+03:00")["task"]
    task = assign(client, task, 2, (SECOND, THIRD), "2026-09-21T09:00:00+03:00")["task"]
    clock(at(24, 10))

    remove(client, task, 2, THIRD)

    after = windows(fresh(client, task["id"]))
    assert after[(1, str(operator_id))] == ("2026-09-24T14:00", "2026-09-24T15:00")
    # Не 10:00 («сейчас»): полуфабрикат этапа 1 будет готов в 15:00.
    assert after[(2, str(SECOND))] == ("2026-09-24T15:00", "2026-09-24T16:00")


def test_removal_plans_only_what_the_crew_has_not_handed_in(production_api):
    client, operator_id = production_api
    task = crew_task(client, operator_id)
    clock(at(22, 9))
    manual(client, task, 1, 6, SECOND)
    clock(at(24, 11))

    remove(client, fresh(client, task["id"]), 1, operator_id)

    after = windows(fresh(client, task["id"]))
    # Сдано 6 из 10: второй доделывает 4 шт — 4 × 315 с = 21 мин чистых = 24 мин на часах.
    assert after[(1, str(SECOND))] == ("2026-09-24T11:00", "2026-09-24T11:24")


# ── PROD-05: назначение этапа ───────────────────────────────────────────────────────────────────────────────────

def _assign(task_id, version, operation_id, operator_ids, start, now, **extra):
    return assign_production(AssignProductionCommand(
        task_id=task_id, expected_version=version, operation_id=operation_id, operator_ids=operator_ids,
        requested_start=start, actor=MASTER, now=now, **extra,
    ), app.state.production_uow_factory())


def test_empty_start_is_the_first_free_time_from_now(production_api):
    client, operator_id = production_api
    task = crew_task(client, operator_id)
    task = fresh(client, task["id"])
    clock(at(24, 13, 10))

    planned = assign(client, task, 2, (operator_id,), None)

    # В обед — с конца перерыва; этап 1 давно сделан по плану (21.09), «первое свободное» не уходит в 21.09.
    assert planned["plan"]["start"][:16] == "2026-09-24T13:30"
    assert not [text for text in planned["warnings"] if "прошлом" in text]


def test_past_and_overlapping_start_is_warned_and_saved_only_when_confirmed(production_api):
    client, operator_id = production_api
    task = crew_task(client, operator_id)
    task = fresh(client, task["id"])
    stage = operation(task, 3)
    now = at(24, 11)

    # Новый клиент: confirm=False — ничего не записано, предупреждения разобраны по видам.
    asked, plan = _assign(UUID(task["id"]), task["version"], UUID(stage["id"]), (SECOND, operator_id), at(21, 9, 30), now, confirm=False)
    assert plan.saved is False
    assert {item.kind for item in plan.notices} == {"past", "overlap", "before_previous"}
    assert fresh(client, task["id"])["version"] == task["version"]
    assert any("занят(а)" in item.text and "этап 2" in item.text for item in plan.notices)

    # Подтвердил — записано, как просили.
    saved, plan = _assign(UUID(task["id"]), task["version"], UUID(stage["id"]), (SECOND, operator_id), at(21, 9, 30), now, confirm=True)
    assert plan.saved is True and saved.version == task["version"] + 1
    assert windows(fresh(client, task["id"]))[(3, str(SECOND))][0] == "2026-09-21T09:30"


def test_old_client_without_confirm_saves_as_before_and_sees_the_past_warning(production_api):
    client, operator_id = production_api
    task = crew_task(client, operator_id)
    task = fresh(client, task["id"])
    clock(at(24, 11))

    saved = assign(client, task, 3, (SECOND,), "2026-09-21T10:30:00+03:00")

    assert saved["task"]["version"] == task["version"] + 1
    assert any(text.startswith("Старт 21.09.2026 10:30 — в прошлом") for text in saved["warnings"])


def test_good_explicit_start_has_no_notices(production_api):
    client, operator_id = production_api
    task = launch_from_card(client, "future-v1", "614К.1", "КБ3", 10, STAGES[:1]).json()["task"]

    _, plan = _assign(UUID(task["id"]), task["version"], UUID(task["operations"][0]["id"]), (operator_id,), at(23, 9), at(22, 9), confirm=False)

    assert plan.notices == () and plan.saved is True


# ── PROD-17: «Уже сделано» ──────────────────────────────────────────────────────────────────────────────────────

def test_manual_output_on_an_old_share_plans_the_remainder_from_now(production_api):
    client, operator_id = production_api
    clock(at(21, 9))
    people((SECOND, "second"))
    task = launch_from_card(client, "past-made-v1", "708К.2", "КБ1", 10, STAGES[:2]).json()["task"]
    # Двое на одной операции по штукам: оператор 6 шт, второй 4 шт; этап 2 — у оператора после своей доли.
    task = share(client, task, 1, operator_id, "2026-09-21T09:00:00+03:00", 6)["task"]
    task = share(client, task, 1, SECOND, "2026-09-21T09:00:00+03:00", 4)["task"]
    task = assign(client, task, 2, (operator_id,), None)["task"]
    clock(at(24, 11))

    moved: list[str] = []
    record_manual_output(ManualOutputCommand(
        task_id=UUID(task["id"]), operation_id=UUID(operation(task, 1)["id"]), good_quantity=Decimal(3),
        actor=MASTER, now=at(24, 11), performer=Actor(id=operator_id, name="Оператор", department="Производство"),
    ), app.state.production_uow_factory(), moved)

    after = windows(fresh(client, task["id"]))
    # Осталось 3 шт: 3 × 315 с = 15,75 мин чистых = 18 мин на часах — с «сейчас», не полосой от 21.09.
    assert after[(1, str(operator_id))] == ("2026-09-24T11:00", "2026-09-24T11:18")
    # Чужая доля не тронута; этап 2 оператора — после остатка, и мастер узнаёт, что он сдвинулся.
    assert after[(1, str(SECOND))] == ("2026-09-21T09:00", "2026-09-21T09:24")
    assert after[(2, str(operator_id))][0] >= "2026-09-24T11:18"
    assert any("этап 2" in line for line in moved), moved


def test_manual_output_after_the_shift_starts_the_remainder_next_morning(production_api):
    client, operator_id = production_api
    clock(at(21, 9))
    task = launch_from_card(client, "past-made-v2", "708К.2", "КБ2", 10, STAGES[:1]).json()["task"]
    task = share(client, task, 1, operator_id, "2026-09-21T09:00:00+03:00", 10)["task"]
    clock(at(25, 18))

    manual(client, task, 1, 5, operator_id)

    # Пятница вечер: остаток 5 шт (30 мин) — с понедельника 9:00.
    assert windows(fresh(client, task["id"]))[(1, str(operator_id))] == ("2026-09-28T09:00", "2026-09-28T09:30")


# ── PROD-09: авторасчёт ─────────────────────────────────────────────────────────────────────────────────────────

def _skills(client, operator_id) -> None:
    response = client.put(f"/api/production/skills/{operator_id}", json={"skills": [
        {"operation_code": code, "allowed": True, "stars": 5, "coefficient": "1"} for code, *_ in STAGES
    ]})
    assert response.status_code == 204, response.text


def test_autocalc_skips_finished_stages_and_plans_the_remainder_from_now(production_api):
    client, operator_id = production_api
    clock(at(21, 9))
    _skills(client, operator_id)
    task = launch_from_card(client, "past-auto-v1", "614К.1", "КБ4", 10, STAGES).json()["task"]
    manual(client, task, 1, 10)
    manual(client, task, 2, 6)
    task = fresh(client, task["id"])
    clock(at(24, 11))

    preview = client.post(f"/api/production/tasks/{task['id']}/schedule", json={"version": task["version"], "replan": True})

    assert preview.status_code == 200, preview.text
    variant = preview.json()["variants"][0]
    # Этап 1 сдан — его нет; этап 2 — только 4 шт (24 мин), этап 3 — весь тираж; всё не раньше «сейчас».
    assert [item["position"] for item in variant["operations"]] == [2, 3]
    stage = variant["operations"][0]
    assert (stage["start"][:16], stage["finish"][:16]) == ("2026-09-24T11:00", "2026-09-24T11:24")
    assert all(item["start"][:16] >= "2026-09-24T11:00" for item in variant["operations"])

    applied = client.post(f"/api/production/tasks/{task['id']}/schedule/apply", json={
        "version": task["version"], "replan": True, "transfer_batch": variant["transfer_batch"],
    })
    assert applied.status_code == 200, applied.text
    stages = {item["position"]: item for item in applied.json()["task"]["operations"]}
    assert stages[1]["planned_start"] is None and stages[1]["operator_ids"] == []
    assert stages[2]["planned_start"][:16] == "2026-09-24T11:00"


def test_autocalc_flags_a_stale_kept_plan_as_outdated(production_api):
    client, operator_id = production_api
    clock(at(21, 9))
    _skills(client, operator_id)
    task = launch_from_card(client, "past-auto-v2", "614К.1", "КБ5", 10, STAGES).json()["task"]
    task = assign(client, task, 1, (operator_id,), "2026-09-21T09:00:00+03:00")["task"]
    command = dict(task_id=UUID(task["id"]), expected_version=task["version"], max_crew=1, actor=MASTER, now=at(24, 11))

    kept = preview_auto_schedule(AutoScheduleCommand(replan=False, **command), app.state.production_uow_factory())[0]
    replanned = preview_auto_schedule(AutoScheduleCommand(replan=True, **command), app.state.production_uow_factory())[0]

    assert kept.outdated is True and kept.stale_since.strftime("%d.%m %H:%M") == "21.09 10:00"
    assert any(text.startswith("План устарел: этап 1") for text in kept.warnings)
    # Этапы после устаревшего — всё равно не раньше «сейчас».
    assert all(item.start >= at(24, 11) for item in kept.operations if item.automatic)
    assert replanned.outdated is False and replanned.start >= at(24, 11)

    # «План задания» (GET, читающая единица работы) говорит то же.
    clock(at(24, 11))
    flow = client.get(f"/api/production/tasks/{task['id']}/flow")
    assert flow.status_code == 200, flow.text
    assert any(text.startswith("План устарел: этап 1") for text in flow.json()["plan"]["warnings"])


def _chain_task(quantity: int = 10) -> ProductionTask:
    operations = link_inputs(tuple(
        ProductionOperation.create(
            position=position, code=f"OP-{position}", stage=f"Этап {position}", description="",
            seconds_per_unit=Decimal(315), setup_seconds=Decimal(600), quantity=quantity,
        ) for position in (1, 2, 3)
    ), {2: ((1, Decimal(1)),), 3: ((2, Decimal(1)),)})
    return ProductionTask.create(
        number="ПЗ-0009", source_idempotency_key="chain", source_fingerprint="fingerprint", project="614К.1",
        item="КБ1", name="Жгут", quantity=quantity, fulfillment_request_id=None, deadline=None,
        launched_by="Мастер", operations=operations, created_at=at(21, 9),
    )


def test_schedule_task_defaults_are_unchanged():
    """Новые done/remaining необязательны: без них (и с пустыми) вариант тот же, что раньше."""
    task = _chain_task()
    fixed = task.with_operations((task.operations[0].with_shares(
        (OperationShare(SECOND, None, at(21, 9), at(21, 10)),), "Мастер",
    ),))
    for current in (task, fixed):
        for replan in (False, True):
            base = dict(
                task=current, transfer_batch=3, team=(SECOND, THIRD), skills={}, busy={}, now=at(21, 9),
                holidays=frozenset(), max_crew=2, replan=replan,
            )
            plain = schedule_task(**base)
            empty = schedule_task(**base, done=frozenset(), remaining={}, pinned=frozenset())
            assert [getattr(plain, item.name) for item in fields(plain)] == [getattr(empty, item.name) for item in fields(empty)]
            assert [item.position for item in plain.operations] == [1, 2, 3]


# ── Ядро: reflow не сдвигает работу в прошлое ───────────────────────────────────────────────────────────────────

def test_reflow_never_moves_a_window_before_now():
    task = _chain_task()
    first, second, third = task.operations
    planned = task.with_operations((
        first.with_shares((OperationShare(SECOND, None, at(21, 9), at(21, 10)),), "Мастер"),
        second.with_shares((OperationShare(SECOND, None, at(21, 10), at(21, 11)),), "Мастер"),
        third.with_shares((OperationShare(SECOND, None, at(21, 11), at(21, 12)),), "Мастер"),
    ))
    late = planned.with_operations((planned.operations[0].with_shares(
        (OperationShare(SECOND, None, at(21, 9), at(21, 10, 30)),), "Мастер",
    ),))
    calendar = DispatchCalendar(frozenset(), DEFAULT_SHIFT, {})
    now = at(24, 13, 10)

    moves = reflow(
        tasks=[late], sources={(first.id, None): (at(21, 9), at(21, 10))}, pull=False, now=now,
        calendar=calendar, skills={}, progress=Progress.empty(),
    )

    floor = plan_floor(now, calendar)
    assert floor == at(24, 13, 30)
    assert moves and all(move.start >= floor for move in moves.values())
    # Длина окна — по норме, от рабочего момента после «сейчас».
    assert {move.operation.position for move in moves.values()} == {2, 3}


def test_reflow_keeps_finished_stages_where_they_are():
    task = _chain_task()
    first, second, _ = task.operations
    planned = task.with_operations((
        first.with_shares((OperationShare(SECOND, None, at(21, 9), at(21, 12)),), "Мастер"),
        second.with_shares((OperationShare(SECOND, None, at(21, 10), at(21, 11)),), "Мастер"),
    ))
    progress = Progress({second.id: Decimal(10)}, {(second.id, SECOND): Decimal(10)})

    moves = reflow(
        tasks=[planned], sources={(first.id, None): (at(21, 9), at(21, 10))}, pull=False, now=at(24, 11),
        calendar=DispatchCalendar(frozenset(), DEFAULT_SHIFT, {}), skills={}, progress=progress,
    )

    assert moves == {}


def test_floor_is_the_next_working_moment():
    calendar = DispatchCalendar(frozenset({at(28, 9).date()}), DEFAULT_SHIFT, {})
    assert plan_floor(at(24, 11, 20), calendar) == at(24, 11, 20)
    assert plan_floor(at(24, 7, 30), calendar) == at(24, 9)
    assert plan_floor(at(24, 13, 10), calendar) == at(24, 13, 30)
    assert plan_floor(at(25, 18), calendar) == at(29, 9)
    assert plan_floor(at(26, 12), calendar) - at(26, 12) == timedelta(days=3, hours=-3)



# ── Замечания ревью #1470 ────────────────────────────────────────────────────────────────────────────────────────

def _two_stages(first_unit: int, second_unit: int) -> ProductionTask:
    operations = link_inputs(tuple(
        ProductionOperation.create(
            position=position, code=f"OP-{position}", stage=f"Этап {position}", description="",
            seconds_per_unit=Decimal(unit), setup_seconds=Decimal(0), quantity=10,
        ) for position, unit in ((1, first_unit), (2, second_unit))
    ), {2: ((1, Decimal(1)),)})
    return ProductionTask.create(
        number="ПЗ-0010", source_idempotency_key="rev", source_fingerprint="fingerprint", project="614К.1",
        item="КБ1", name="Жгут", quantity=10, fulfillment_request_id=None, deadline=None,
        launched_by="Мастер", operations=operations, created_at=at(21, 9),
    )


@pytest.mark.parametrize("batch", [1, 3, 10])
def test_autocalc_batches_count_the_remainder_of_input_and_consumer(batch):
    """Ревью п. 1: этап 1 — 1000 с/шт, осталось 3; этап 2 — 300 с/шт, осталось 5. Партии считаются по остаткам:
    потребитель не кончается раньше входа и при «последовательно» начинается после него."""
    task = _two_stages(1000, 300)
    first, second = task.operations
    variant = schedule_task(
        task=task, transfer_batch=batch, team=(SECOND, THIRD), skills={}, busy={}, now=at(21, 11), holidays=frozenset(),
        remaining={first.id: Decimal(3), second.id: Decimal(5)}, max_crew=1,
    )
    windows = {item.position: (item.start, item.finish) for item in variant.operations}
    assert windows[1][0] == at(21, 11)
    assert windows[2][1] >= windows[1][1]
    if batch >= 3:
        # Партия не меньше остатка входа (3 шт): вход отдаёт всё сразу — потребитель после его конца.
        assert windows[2][0] == windows[1][1]
    else:
        assert windows[2][0] < windows[1][1]


def test_removal_does_not_leave_a_hole_before_not_started_work(production_api):
    """Ревью п. 2: не начатая работа человека в «сейчас» не отодвигает окно бригады — её сдвигает reflow."""
    client, operator_id = production_api
    task = crew_task(client, operator_id)
    other = launch_from_card(client, "past-hole-v1", "614К.1", "КБ7", 10, STAGES[:1]).json()["task"]
    assign(client, other, 1, (SECOND,), "2026-09-24T11:00:00+03:00")
    clock(at(24, 11, 20))

    removed = remove(client, fresh(client, task["id"]), 1, operator_id)

    after = windows(fresh(client, task["id"]))
    assert after[(1, str(SECOND))] == ("2026-09-24T11:20", "2026-09-24T12:20")
    assert windows(fresh(client, other["id"]))[(1, str(SECOND))][0] >= "2026-09-24T12:20"
    assert sum("ПЗ-0002" in line for line in removed["warnings"]) == 1


def test_reflow_to_now_walks_around_running_work_of_the_same_person():
    """Ревью п. 3: окно, перенесённое в «сейчас», не встаёт поверх взятой и затянувшейся работы того же человека."""
    task = _chain_task()
    first, second, _ = task.operations
    planned = task.with_operations((
        first.with_shares((OperationShare(SECOND, None, at(21, 9), at(21, 10)),), "Мастер"),
        second.with_shares((OperationShare(SECOND, None, at(21, 10), at(21, 11)),), "Мастер"),
    ))
    running = _two_stages(315, 315)
    taken = running.operations[0]
    running = running.with_operations((taken.with_shares(
        (OperationShare(SECOND, None, at(21, 14), at(21, 15), at(21, 14)),), "Мастер"),))
    late = planned.with_operations((planned.operations[0].with_shares(
        (OperationShare(SECOND, None, at(21, 9), at(21, 10, 30)),), "Мастер"),))
    calendar = DispatchCalendar(frozenset(), DEFAULT_SHIFT, {})

    moves = reflow(
        tasks=[late, running], sources={(first.id, None): (at(21, 9), at(21, 10))}, pull=False, now=at(24, 11),
        calendar=calendar, skills={}, progress=Progress.empty(),
    )

    # Взятая работа затянулась: занимает Второго от 11:00 на час (не меньше часа), этап 2 — после неё.
    move = next(item for item in moves.values() if item.operation.id == second.id)
    assert move.start >= at(24, 12) and not move.overlap


# ── Инварианты на сгенерированных планах ─────────────────────────────────────────────────────────────────────────
# Небольшие планы со случайным, но фиксированным зерном: цепочки, сборка с двумя входами, двое на одной операции,
# частично сданные этапы, взятая работа, перерыв, выходной, праздник, отсутствие. После КАЖДОЙ команды (снять, назначить,
# доля, перенос на доске, авторасчёт с партией 1 / n / весь тираж, «Уже сделано») проверяется: (1) не начатое новое или
# сдвинутое окно — не раньше «сейчас» по смене; (2) потребитель не начинается раньше первой партии входа и не кончается
# раньше входа (новых нарушений нет); (3) у человека нет нового нахлёста окон, о котором мастеру не сказали; (4) взятая и
# сданная работа не двигается; (5) штуки задания и сданное не меняются (кроме самих «Уже сделано»). Время — с секундами.

import random  # noqa: E402

from app.modules.production.application import (  # noqa: E402
    LaunchProductionCommand,
    _dispatch_calendar,
    _progress,
    _skills as _skill_rows,
    launch_production,
)
from app.modules.production.dispatch import LoadClock, localize, nodes_of  # noqa: E402
from app.modules.production.domain import ProductionStatus, advance_clock, clock_between, clock_seconds  # noqa: E402

GENERATED = 120
TOLERANCE = timedelta(seconds=60)
CODES = ("OP-1", "OP-2", "OP-3")
MOMENTS = (
    at(24, 10, 17) + timedelta(seconds=23),   # в смену, с секундами
    at(24, 7, 41) + timedelta(seconds=5),     # до смены
    at(24, 13, 12) + timedelta(seconds=5),    # в обед
    at(24, 18, 3),                            # после смены
    at(25, 17, 45) + timedelta(seconds=59),   # пятница вечер (после конца в 17:30)
    at(26, 11, 0),                            # суббота
)


def _shape(rng: random.Random, number: int, quantity: int) -> tuple[ProductionOperation, ...]:
    def op(position: int) -> ProductionOperation:
        return ProductionOperation.create(
            position=position, code=CODES[position - 1], stage=f"Этап {position}", description="",
            seconds_per_unit=Decimal(rng.choice((120, 300, 450))), setup_seconds=Decimal(rng.choice((0, 0, 300))),
            quantity=quantity,
        )
    kind = rng.choice(("chain2", "chain3", "branch"))
    if kind == "chain2":
        return link_inputs((op(1), op(2)), {2: ((1, Decimal(1)),)})
    if kind == "chain3":
        return link_inputs((op(1), op(2), op(3)), {2: ((1, Decimal(1)),), 3: ((2, Decimal(1)),)})
    return link_inputs((op(1), op(2), op(3)), {3: ((1, Decimal(1)), (2, Decimal(rng.choice((1, 2)))))})


def _state(now: datetime):
    with app.state.production_uow_factory() as uow:
        tasks = {item.id: localize(item, now) for item in uow.production.list(limit=10_000)}
        progress = _progress(uow, tasks.keys())
        calendar = _dispatch_calendar(uow, now)
        skills = _skill_rows(uow)
    return tasks, progress, calendar, skills


def _shares(tasks) -> dict:
    return {
        (task.id, operation.id, share.operator_id): share
        for task in tasks.values() for operation in task.operations for share in operation.shares
    }


def _first_batch(task: ProductionTask, shares, calendar) -> tuple[datetime, datetime]:
    """Первая партия (одно изделие) входа — раньше всех его долей, и конец входа: по окнам на часах смены."""
    first, last = None, None
    for share in shares:
        pieces = share.quantity or task.quantity
        span = clock_between(share.planned_start, share.planned_finish, calendar.holidays, calendar.shift)
        ready = advance_clock(share.planned_start, -(-span // pieces), calendar.holidays, calendar.shift)
        first = ready if first is None else min(first, ready)
        last = share.planned_finish if last is None else max(last, share.planned_finish)
    return first, last


def _precedence_faults(tasks, progress, calendar, keys) -> set:
    """Доли keys, что стоят раньше первой партии входа или кончаются раньше входа (вход и доля не сданы и не взяты)."""
    faults = set()
    for key in keys:
        task = tasks.get(key[0])
        if task is None or task.status is not ProductionStatus.RUNNING:
            continue
        operation = task.operation(key[1])
        share = operation.share_of(key[2])
        if share is None or share.planned_start is None or _taken(operation, share) or share.finished_at:
            continue
        if task.stage_done(operation.id, progress.by_operation.get(operation.id, Decimal(0))):
            continue
        for edge in operation.inputs:
            source = task.operation(edge.input_operation_id)
            if task.stage_done(source.id, progress.by_operation.get(source.id, Decimal(0))):
                continue
            planned = [item for item in source.shares if item.planned_start is not None]
            if not planned:
                continue
            first, last = _first_batch(task, planned, calendar)
            # Подготовку потребитель делает, пока ждёт вход (chain_start): у начатого этапа её нет.
            setup = 0 if progress.by_operation.get(operation.id, Decimal(0)) > 0 else clock_seconds(operation.setup_seconds, calendar.shift)
            ready = advance_clock(share.planned_start, setup, calendar.holidays, calendar.shift)
            if ready + TOLERANCE < first or share.planned_finish + TOLERANCE < last:
                faults.add((key, source.position))
    return faults


def _overlaps(tasks, progress, calendar, skills, now) -> set:
    """Пары узлов плана одного человека, чьи окна (затянувшиеся — от «сейчас») пересекаются; сданное не считается."""
    nodes = [
        node for node in nodes_of(tasks.values(), progress, LoadClock(now, calendar, skills, progress)).values()
        if not node.task.stage_done(node.operation.id, progress.by_operation.get(node.operation.id, Decimal(0)))
        and not all(share.finished_at for share in node.operation.shares if share.operator_id in node.operator_ids)
    ]
    found = set()
    for index, one in enumerate(nodes):
        for other in nodes[index + 1:]:
            common = set(one.operator_ids) & set(other.operator_ids)
            if common and one.start + TOLERANCE < other.finish and other.start + TOLERANCE < one.finish:
                # Пара — по человеку и операциям: бригада, ставшая долями, — та же работа.
                pair = sorted((str(one.operation.id), str(other.operation.id)))
                found.update((str(person), *pair) for person in common)
    return found


def _taken(operation, share) -> bool:
    """Доля взята: свой «взял» или, у бригады с общим окном, «взял» кого-то из бригады."""
    if share.started_at is not None:
        return True
    return share.quantity is None and any(item.started_at is not None for item in operation.shares if item.quantity is None)


def _dump(tasks, progress) -> str:
    return "\n".join(
        f"{task.number} этап {operation.position} ({str(operation.id)[:4]}) сдано {progress.by_operation.get(operation.id, 0)}: "
        + "; ".join(f"{str(share.operator_id)[-1]} {share.quantity} {share.planned_start:%d.%m %H:%M:%S}–{share.planned_finish:%d.%m %H:%M:%S}"
                    f"{' взял' if share.started_at else ''}" for share in operation.shares if share.planned_start)
        for task in tasks.values() for operation in task.operations
    )


def _check(name, target, before, after, now, response, manual_good=None):
    tasks0, progress0, calendar, skills = before
    tasks1, progress1, _, _ = after
    floor = plan_floor(now, calendar)
    shares0, shares1 = _shares(tasks0), _shares(tasks1)
    window = lambda share: (share.planned_start, share.planned_finish)  # noqa: E731
    changed = {
        key for key, share in shares1.items()
        if share.planned_start is not None and (key not in shares0 or window(shares0[key]) != window(share))
    }
    context = f"{name}: {target}"
    # (1) не раньше «сейчас»: новые и сдвинутые окна не начатой и не сданной работы.
    for key in changed:
        share, task = shares1[key], tasks1[key[0]]
        if _taken(task.operation(key[1]), share) or share.finished_at:
            continue
        if task.stage_done(key[1], progress1.by_operation.get(key[1], Decimal(0))):
            continue
        assert share.planned_start >= floor, f"{context}: {key} встало {share.planned_start} раньше {floor}"
    # (2) порядок по входам: новых нарушений нет. Ручная доля и перенос на доске ставят свою долю без входов чужих
    # людей (place, полоса PB-SCHEME) — их собственная доля не проверяется, сдвинутые ими — проверяются.
    checked = {key for key in changed if not (name in ("доля", "перенос") and key[1] == target)}
    new = _precedence_faults(tasks1, progress1, calendar, checked) - _precedence_faults(tasks0, progress0, calendar, checked)
    assert not new, f"{context}: этап раньше входа {new}\n{_dump(tasks0, progress0)}\n---\n{_dump(tasks1, progress1)}"
    # (3) нахлёст окон у человека — только если о нём сказали.
    fresh = _overlaps(tasks1, progress1, calendar, skills, now) - _overlaps(tasks0, progress0, calendar, skills, now)
    told = any("внахлёст" in text or "занят" in text for text in (response or {}).get("warnings", []))
    assert not fresh or told, f"{context}: новый нахлёст без предупреждения {fresh}\n{_dump(tasks0, progress0)}\n---\n{_dump(tasks1, progress1)}"
    # (4) взятая и сданная работа не двигается (кроме операции самой команды).
    for key, share in shares0.items():
        if key[1] == target or share.planned_start is None:
            continue
        pinned = share.started_at is not None or share.finished_at is not None
        if name != "авторасчёт":
            pinned = pinned or progress0.by_operator.get((key[1], key[2]), Decimal(0)) > 0 or tasks0[key[0]].stage_done(
                key[1], progress0.by_operation.get(key[1], Decimal(0)))
        if pinned:
            assert key in shares1 and window(shares1[key]) == window(share), f"{context}: сдвинута взятая/сданная {key}"
    # (5) штуки: тираж не меняется; сданное — только у «Уже сделано», на своём этапе ровно на записанное.
    assert {key: task.quantity for key, task in tasks0.items()} == {key: task.quantity for key, task in tasks1.items()}
    if manual_good is None:
        assert progress1.by_operation == progress0.by_operation, context
    else:
        grown = progress1.by_operation.get(target, Decimal(0)) - progress0.by_operation.get(target, Decimal(0))
        assert grown == manual_good, context
        assert all(progress1.by_operation.get(key, Decimal(0)) >= value for key, value in progress0.by_operation.items())


def _command(rng, client, now, people):
    """Одна случайная команда мастера. Возвращает (имя, операция, ответ, штук «Уже сделано») или None — нечего делать."""
    tasks, progress, _, _ = _state(now)
    live = [task for task in tasks.values() if task.status is ProductionStatus.RUNNING]
    if not live:
        return None
    task = rng.choice(live)
    operation = rng.choice(task.operations)
    url = f"/api/production/tasks/{task.id}/operations/{operation.id}"
    kind = rng.choice(("снять", "назначить", "доля", "перенос", "авторасчёт", "уже сделано"))
    if kind == "снять":
        if len(operation.shares) < 2:
            return None
        who = rng.choice(operation.shares).operator_id
        return kind, operation.id, client.post(f"{url}/share", json={
            "version": task.version, "operator_id": str(who), "remove": True}), None
    if kind == "назначить":
        crew = rng.sample(people, rng.choice((1, 2)))
        return kind, operation.id, client.post(f"{url}/assign", json={
            "version": task.version, "operator_ids": [str(value) for value in crew], "requested_start": None}), None
    if kind == "доля":
        return kind, operation.id, client.post(f"{url}/share", json={
            "version": task.version, "operator_id": str(rng.choice(people)),
            "quantity": rng.randint(1, task.quantity), "requested_start": None}), None
    if kind == "перенос":
        if not operation.shares:
            return None
        source = rng.choice(operation.shares).operator_id
        target = rng.choice([value for value in people if value != source])
        return kind, operation.id, client.post("/api/production/board/move", json={
            "operation_id": str(operation.id), "task_id": str(task.id), "task_version": task.version,
            "from_operator_id": str(source), "to_operator_id": str(target), "requested_start": None}), None
    if kind == "авторасчёт":
        batch = rng.choice((1, max(1, task.quantity // 3), task.quantity))
        return kind, operation.id, client.post(f"/api/production/tasks/{task.id}/schedule/apply", json={
            "version": task.version, "replan": rng.random() < 0.5, "max_crew": rng.choice((1, 2)),
            "transfer_batch": batch}), None
    made = progress.by_operation.get(operation.id, Decimal(0))
    left = int(task.required_units(operation.id) - made)
    if left <= 0 or not operation.shares:
        return None
    good = rng.randint(1, left)
    who = rng.choice(operation.shares).operator_id
    return kind, operation.id, client.post(f"{url}/manual-output", json={
        "good_quantity": good, "operator_id": str(who), "fill_inputs": True}), Decimal(good)


@pytest.mark.parametrize("seed", range(GENERATED))
def test_generated_plans_keep_the_invariants_after_every_command(production_api, seed):
    client, operator_id = production_api
    rng = random.Random(1217_000 + seed)
    people((SECOND, "second"), (THIRD, "third"))
    crew = (operator_id, SECOND, THIRD)
    start = at(21, 9) + timedelta(minutes=rng.randint(0, 90), seconds=rng.randint(0, 59))
    clock(start)
    for who in crew:
        response = client.put(f"/api/production/skills/{who}", json={"skills": [
            {"operation_code": code, "allowed": True, "stars": 5, "coefficient": rng.choice(("1", "1", "0.8", "1.5"))}
            for code in CODES
        ]})
        assert response.status_code == 204, response.text
    holidays = ["2026-09-28"] if rng.random() < 0.3 else []
    absences = [(rng.choice(crew), "2026-09-24", "2026-09-25")] if rng.random() < 0.3 else []
    put_calendar(client, holidays=holidays, absences=absences)
    # Задания: план на понедельник, часть этапов сдана, одна работа взята.
    for number in range(2):
        quantity = rng.randint(4, 12)
        task = launch_production(LaunchProductionCommand(
            idempotency_key=f"gen-{seed}-{number}", project="614К.1", item=f"КБ{seed}-{number}", name="Жгут",
            quantity=quantity, fulfillment_request_id=None, deadline=None,
            operations=_shape(rng, number, quantity), actor=MASTER, now=start,
        ), app.state.production_uow_factory())
        current = fresh(client, str(task.id))
        for item in sorted(current["operations"], key=lambda value: value["position"]):
            current = fresh(client, str(task.id))
            url = f"/api/production/tasks/{task.id}/operations/{item['id']}"
            if rng.random() < 0.5:
                team = rng.sample(crew, rng.choice((1, 2)))
                client.post(f"{url}/assign", json={"version": current["version"], "operator_ids": [str(v) for v in team], "requested_start": None})
            else:
                first, second = rng.sample(crew, 2)
                part = rng.randint(1, quantity - 1)
                response = client.post(f"{url}/share", json={"version": current["version"], "operator_id": str(first), "quantity": part, "requested_start": None})
                if response.status_code == 200:
                    current = response.json()["task"]
                    client.post(f"{url}/share", json={"version": current["version"], "operator_id": str(second), "quantity": quantity - part, "requested_start": None})
    clock(start + timedelta(hours=2, seconds=17))
    for task in [value for value in _state(start)[0].values()]:
        for operation in task.operations:
            if operation.shares and rng.random() < 0.35:
                who = rng.choice(operation.shares).operator_id
                client.post(f"/api/production/tasks/{task.id}/operations/{operation.id}/manual-output", json={
                    "good_quantity": rng.randint(1, max(1, task.quantity // 2)), "operator_id": str(who), "fill_inputs": True})
        first = min(task.operations, key=lambda value: value.position)
        if first.shares and rng.random() < 0.5:
            who = rng.choice(first.shares).operator_id
            client.post(f"/api/production/tasks/{task.id}/operations/{first.id}/work/start?on_behalf_of={who}", json={})
    now = rng.choice(MOMENTS)
    clock(now)
    done = 0
    for _ in range(40):
        if done >= 8:
            break
        before = _state(now)
        command = _command(rng, client, now, crew)
        if command is None:
            continue
        name, target, response, good = command
        after = _state(now)
        if response.status_code != 200:
            # Отказ ничего не меняет.
            assert _shares(after[0]) == _shares(before[0]) and after[1].by_operation == before[1].by_operation, (name, response.text)
            continue
        _check(name, target, before, after, now, response.json(), good)
        done += 1
    assert done >= 4, f"зерно {seed}: прошло только {done} команд — генератор ничего не проверил"
