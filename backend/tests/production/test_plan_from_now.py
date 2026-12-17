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
            empty = schedule_task(**base, done=frozenset(), remaining={})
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
