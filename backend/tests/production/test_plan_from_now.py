"""План не ставит работу в прошлое (обход 17.12.2026, PB-PAST).

Инвариант: при любом пересчёте в момент T новое или сдвинутое окно не начинается раньше T по смене (dispatch.plan_floor:
«сейчас», а вне смены — ближайший рабочий момент), сданные этапы и доли заново не планируются, планируется остаток
(нужное минус сданное). Проверяется на снятии с бригады (PROD-02), назначении этапа (PROD-05), авторасчёте (PROD-09) и
«Уже сделано» (PROD-17) — на границах смены, в перерыв, в пятницу вечером, в праздник и в отсутствие человека."""

from dataclasses import fields, replace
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
from app.modules.production.dispatch import DispatchCalendar, Progress, local, plan_floor, reflow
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
    # Те же факты полями: экран собирает строку в часовом поясе смотрящего.
    by_kind = {item.kind: item for item in plan.notices}
    assert by_kind["past"].start and by_kind["past"].now == now.isoformat()
    assert by_kind["overlap"].who and by_kind["overlap"].label and by_kind["overlap"].start and by_kind["overlap"].until
    assert by_kind["before_previous"].ready and by_kind["before_previous"].stage and by_kind["before_previous"].stage_name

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
from app.modules.production.scheduling import upstream_ids  # noqa: E402
from app.modules.production.domain import ProductionStatus, advance_clock, clock_between, clock_seconds  # noqa: E402

GENERATED = 150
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


class _Resolver:
    """Станки без каталога: проверка позиций ЭТК не нужна генератору, резервации — настоящие."""

    def validate(self, task, allocation, *, allow_missing=False):
        return ()

    def assert_legacy_available(self, resource, window, *, excluding=()):
        pass


def _resources_on() -> None:
    from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
    from app.modules.production.resource_assignment_infrastructure import SqlAlchemyProductionResources
    from app.modules.production.resource_infrastructure import ResourceGenerationRow

    sessions = app.state.production_uow_factory().session_factory
    with sessions() as session:
        session.add(ResourceGenerationRow(id=1, version=0))
        session.commit()
    app.state.production_uow_factory = lambda: SqlAlchemyProductionUnitOfWork(
        sessions, lambda session: SqlAlchemyProductionResources(session, _Resolver()))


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
    """Пары узлов плана одного человека или станка, чьи окна (затянувшиеся — от «сейчас») пересекаются; сданное не считается."""
    # Окна, целиком прошедшие до «сейчас», — история, а не план: их нахлёст не считается. Иначе урезанная взятая доля
    # (затянувшееся окно от «сейчас» пропало — штуки сданы) «давала» нахлёст двух старых окон в прошлом (зерно 1061).
    floor = plan_floor(now, calendar)
    nodes = [
        node for node in nodes_of(tasks.values(), progress, LoadClock(now, calendar, skills, progress)).values()
        if node.finish > floor
        and not node.task.stage_done(node.operation.id, progress.by_operation.get(node.operation.id, Decimal(0)))
        and not all(share.finished_at for share in node.operation.shares if share.operator_id in node.operator_ids)
    ]
    found = set()
    for index, one in enumerate(nodes):
        for other in nodes[index + 1:]:
            # Люди и станки; доли одной операции на её станке — одно назначение (бывшая бригада), не нахлёст.
            common = calendar.held(one) & calendar.held(other)
            if one.operation.id == other.operation.id:
                common -= calendar.machines_of(one.operation.id)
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


def _assert_closure(context, name, target, tasks0, tasks1, changed, calendar) -> None:
    shares0, shares1 = _shares(tasks0), _shares(tasks1)
    task_of = {operation.id: task for task in tasks1.values() for operation in task.operations}
    owner = task_of[target]
    if name == "авторасчёт":
        seeds = {key for key in changed if key[0] == owner.id}
    elif name == "уже сделано":
        upstream = upstream_ids(owner.operations, target) | {target}
        seeds = {key for key in changed if key[1] in upstream}
    else:
        seeds = {key for key in changed if key[1] == target}

    def held(key) -> set:
        return {key[2], *calendar.machines_of(key[1], (key[2],))}

    def window(shares, key):
        share = shares.get(key)
        return (share.planned_start, share.planned_finish) if share is not None and share.planned_start else None

    reached = set(seeds)
    grew = True
    while grew:
        grew = False
        for key in changed - reached:
            old, new = window(shares0, key), window(shares1, key)
            for other in reached:
                moved = window(shares1, other)
                before = window(shares0, other)
                depends = key[0] == other[0] and other[1] in upstream_ids(tasks1[key[0]].operations, key[1])
                shared = held(key) & held(other)
                hit = moved is not None and any(
                    span is not None and moved[0] < span[1] and span[0] < moved[1] for span in (old, new))
                pulled = (before is not None and old is not None and timedelta(0) <= old[0] - before[1] <= timedelta(hours=3))
                same = key[0] == other[0] and key[1] == other[1]  # бригада и доли одной операции
                if same or depends or (shared and (hit or pulled)):
                    reached.add(key)
                    grew = True
                    break
    def text(key):
        task = tasks1[key[0]]
        return (f"{task.number} этап {task.operation(key[1]).position} {str(key[2])[-1]}: "
                f"{window(shares0, key)} -> {window(shares1, key)} м{sorted(calendar.machines_of(key[1], (key[2],)))}")
    assert changed <= reached, (
        f"{context}: сдвинуто лишнее {len(changed - reached)} из {len(changed)}\nлишнее: "
        + "; ".join(text(key) for key in changed - reached) + "\nв замыкании: " + "; ".join(text(key) for key in reached))


def _check(name, target, before, after, now, response, manual_good=None):
    tasks0, progress0, calendar, skills = before
    tasks1, progress1, calendar1, _ = after  # станки после команды — по назначениям после неё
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
    fresh = _overlaps(tasks1, progress1, calendar1, skills, now) - _overlaps(tasks0, progress0, calendar, skills, now)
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
    # (6) команда трогает только своё (ревью #1470): сдвинутое лежит в замыкании — операция команды (у авторасчёта —
    # всё задание, у «Уже сделано» — и отбитые входы), работа тех же людей или станков, на которую залезло новое окно
    # (или подтянутая вплотную), и то, что от неё зависит по схеме. Просроченное, которого никто не задел, стоит.
    _assert_closure(context, name, target, tasks0, tasks1, changed, calendar)
    # (5) штуки: тираж не меняется; сданное — только у «Уже сделано», на своём этапе ровно на записанное.
    assert {key: task.quantity for key, task in tasks0.items()} == {key: task.quantity for key, task in tasks1.items()}
    if manual_good is None:
        assert progress1.by_operation == progress0.by_operation, context
    else:
        grown = progress1.by_operation.get(target, Decimal(0)) - progress0.by_operation.get(target, Decimal(0))
        assert grown == manual_good, context
        assert all(progress1.by_operation.get(key, Decimal(0)) >= value for key, value in progress0.by_operation.items())


def _binding(rng, machines) -> dict:
    if not machines or rng.random() < 0.4:
        return {}
    return {"machine_bindings": [{"etk_position": 1, "machine_id": rng.choice(machines)}]}


def _command(rng, client, now, people, machines=()):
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
            "version": task.version, "operator_ids": [str(value) for value in crew], "requested_start": None,
            **_binding(rng, machines)}), None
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


# 939 и 1061 — зёрна, на которых ревью #1470 поймало совместное окно станка и проверку нахлёста с урезанной взятой долей.
@pytest.mark.parametrize("seed", [*range(GENERATED), 939, 1061])
def test_generated_plans_keep_the_invariants_after_every_command(production_api, seed):
    client, operator_id = production_api
    rng = random.Random(1217_000 + seed)
    people((SECOND, "second"), (THIRD, "third"))
    crew = (operator_id, SECOND, THIRD)
    # Учёт оборудования включён (как на сервере): 2–3 общих станка, бригады на них, резервации других заданий.
    machines = tuple(str(UUID(int=rng.getrandbits(128))) for _ in range(rng.choice((0, 2, 3))))
    if machines:
        _resources_on()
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
                client.post(f"{url}/assign", json={"version": current["version"], "operator_ids": [str(v) for v in team],
                                                   "requested_start": None, **_binding(rng, machines)})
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
        command = _command(rng, client, now, crew, machines)
        if command is None:
            continue
        name, target, response, good = command
        after = _state(now)
        # Снятие человека планом не отказывается никогда; другой отказ из-за станка называет его.
        assert not (name == "снять" and response.status_code == 409), response.text
        # Отказ называет станок или работу (задание и этап), а не одно «Ресурс …» (ревью #1470, PB-MACHINE-HULL).
        assert response.status_code != 409 or any(word in response.text for word in ("станок", "этап", "завершите")), (name, response.text)
        if response.status_code != 200:
            # Отказ ничего не меняет.
            assert _shares(after[0]) == _shares(before[0]) and after[1].by_operation == before[1].by_operation, (name, response.text)
            continue
        _check(name, target, before, after, now, response.json(), good)
        done += 1
    assert done >= 4, f"зерно {seed}: прошло только {done} команд — генератор ничего не проверил"


# ── Второе ревью #1470: станки, взятый этап в авторасчёте, масштаб ────────────────────────────────────────────────

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.modules.production.application import (  # noqa: E402
    AssignShareCommand,
    ReplaceOperatorSkillsCommand,
    apply_auto_schedule,
    assign_share,
    replace_operator_skills,
)
from app.modules.production.domain import OperatorSkill  # noqa: E402
from app.modules.production.resource_assignments import MachineBinding  # noqa: E402
from app.modules.production.resource_claims import ResourceConflict  # noqa: E402
from app.shared.persistence import create_schema  # noqa: E402

ANNA, BORIS, CYRIL = (UUID(f"20000000-0000-0000-0000-00000000000{index}") for index in (1, 2, 3))
MACHINE = "5ad0f8a2-3c1e-4b7a-9d2e-1f0a6c3b8e41"


@pytest.fixture
def machine_shop():
    """Учёт оборудования включён, как на сервере: резервации людей и станков проверяются при записи."""
    from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
    from app.modules.production.resource_assignment_infrastructure import SqlAlchemyProductionResources
    from app.modules.production.resource_infrastructure import ResourceGenerationRow

    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    with sessions() as session:
        for who, login in ((ANNA, "anna"), (BORIS, "boris"), (CYRIL, "cyril")):
            session.add(IdentityUserRow(id=who, login=login, email=f"{login}@x.test", name=login.capitalize(),
                                        department="Производство", role="staff", site="ЦАР", active=True, shop_worker=True))
        session.add(ResourceGenerationRow(id=1, version=0))
        session.commit()
    yield lambda: SqlAlchemyProductionUnitOfWork(sessions, lambda session: SqlAlchemyProductionResources(session, _Resolver()))
    engine.dispose()


def _launch(factory, key, stages, now, units=(315,)):
    operations = tuple(ProductionOperation.create(
        position=position, code=f"OP-{position}", stage=f"Этап {position}", description="",
        seconds_per_unit=Decimal(units[min(position - 1, len(units) - 1)]), setup_seconds=Decimal(0), quantity=10,
    ) for position in range(1, stages + 1))
    if stages > 1:
        operations = link_inputs(operations, {position: ((position - 1, Decimal(1)),) for position in range(2, stages + 1)})
    return launch_production(LaunchProductionCommand(
        idempotency_key=key, project="614К.1", item=key, name="Жгут", quantity=10, fulfillment_request_id=None,
        deadline=None, operations=operations, actor=MASTER, now=now,
    ), factory())


def _assign_on(factory, task, position, crew, start, now, machine=True):
    operation = next(item for item in task.operations if item.position == position)
    return assign_production(AssignProductionCommand(
        task.id, task.version, operation.id, tuple(crew), start, MASTER, now,
        machine_bindings=(MachineBinding(1, MACHINE),) if machine else (),
    ), factory())[0]


def _get(factory, task_id):
    with factory() as uow:
        return uow.production.get(task_id)


def test_removal_from_a_crew_on_a_busy_machine_never_refuses(machine_shop):
    """Ревью п. 1: А+В бригадой на станке М в понедельник, Б на М в четверг 11:00, сейчас четверг 10:30 — снятие
    проходит: окно оставшихся встаёт мимо Б или Б сдвигается, ничего не пишется поверх станка."""
    factory = machine_shop
    first = _launch(factory, "КБ1", 2, at(21, 9))
    first = _assign_on(factory, first, 1, (ANNA, CYRIL), at(21, 9), at(21, 9))
    first = _assign_on(factory, first, 2, (ANNA,), None, at(21, 9), machine=False)
    second = _launch(factory, "КБ2", 1, at(21, 9))
    _assign_on(factory, second, 1, (BORIS,), at(24, 11), at(21, 9))

    for who in (CYRIL, ANNA):
        current = _get(factory, first.id)
        assign_share(AssignShareCommand(current.id, current.version, current.operations[0].id, who, None, None,
                                        MASTER, at(24, 10, 30), remove=True), factory())

    current, other = _get(factory, first.id), _get(factory, second.id)
    assert current.operations[0].shares == ()
    machine_windows = [
        (share.planned_start, share.planned_finish) for task in (current, other) for operation in task.operations
        for share in operation.shares if operation.id == other.operations[0].id
    ]
    assert machine_windows and all(local(start, at(24, 10)) >= at(24, 10, 30) for start, _ in machine_windows)


def test_removal_keeps_the_old_window_and_names_the_machine_when_nothing_fits(machine_shop, monkeypatch):
    """Снятие не отказывает и тогда, когда новое окно не встало при записи: окно оставшихся прежнее, станок назван."""
    from app.modules.production import application

    factory = machine_shop
    first = _launch(factory, "КБ1", 1, at(21, 9))
    first = _assign_on(factory, first, 1, (ANNA, CYRIL), at(21, 9), at(21, 9))
    second = _launch(factory, "КБ2", 1, at(21, 9))
    second = _assign_on(factory, second, 1, (BORIS,), at(24, 11), at(21, 9))
    with factory() as uow:  # Борис уже взял работу на станке — её окно не двигается
        stored = uow.production.get(second.id)
        operation = stored.operations[0]
        uow.production.add(stored.with_operations((operation.with_shares(tuple(
            replace(share, started_at=at(24, 10)) for share in operation.shares), operation.assigned_by),)))
        uow.commit()
    before = _get(factory, first.id).operations[0].shares
    real = application._crew_window

    def blocked(*args, **kwargs):
        # Новое окно — ровно на занятый станок (как будто план не знал о резервации).
        return at(24, 11), at(24, 12)
    monkeypatch.setattr(application, "_crew_window", blocked)
    current = _get(factory, first.id)
    _, _, lines = assign_share(AssignShareCommand(current.id, current.version, current.operations[0].id, CYRIL, None,
                                                  None, MASTER, at(24, 10, 30), remove=True), factory())
    monkeypatch.setattr(application, "_crew_window", real)

    after = _get(factory, first.id).operations[0].shares
    assert [share.operator_id for share in after] == [ANNA]
    assert (after[0].planned_start, after[0].planned_finish) == (before[0].planned_start, before[0].planned_finish)
    assert "оставлено прежним" in lines[0] and "ПЗ-0002 · этап 1" in lines[0] and "станок" in lines[0], lines


def test_autocalc_counts_batches_after_a_taken_overdue_stage_from_now(machine_shop):
    """Ревью п. 2: этап 1 (1000 с/шт) взят в понедельник и не сдан, этап 2 — 30 с/шт; авторасчёт в четверг 11:20 с
    «пересчитать», партия 1: этап 2 не раньше первых изделий этапа 1 от «сейчас», не в 11:20."""
    factory = machine_shop
    for who in (ANNA, BORIS):
        replace_operator_skills(ReplaceOperatorSkillsCommand(who, tuple(
            OperatorSkill(who, f"OP-{position}", True, 5, Decimal(1)) for position in (1, 2)), MASTER, at(21, 9)), factory())
    task = _launch(factory, "КБ1", 2, at(21, 9), units=(1000, 30))
    task = _assign_on(factory, task, 1, (ANNA,), at(21, 9), at(21, 9), machine=False)
    with factory() as uow:
        stored = uow.production.get(task.id)
        operation = stored.operations[0]
        uow.production.add(stored.with_operations((operation.with_shares(tuple(
            replace(share, started_at=at(21, 9)) for share in operation.shares), operation.assigned_by),)))
        uow.commit()
    task = _get(factory, task.id)

    updated, variant = apply_auto_schedule(AutoScheduleCommand(task.id, task.version, True, 1, MASTER, at(24, 11, 20)), 1, factory())

    stage = next(item for item in variant.operations if item.position == 2)
    # Этап 1 от 11:20 на 10 × 1000 с: первое изделие — не раньше ~11:40, конец этапа 2 — не раньше конца этапа 1.
    assert stage.start >= at(24, 11, 38)
    assert all("отметьте" not in text for text in variant.warnings)
    # Взятый этап в задании остался на своём окне (факт не переписан).
    assert _get(factory, task.id).operations[0].shares[0].started_at is not None


def test_autocalc_apply_with_everything_handed_in_is_a_harmless_no_op(production_api):
    """Ревью п. 6: «Применить», когда все этапы сданы, ничего не меняет и не отказывает; предпросмотр — 422."""
    client, operator_id = production_api
    clock(at(21, 9))
    _skills(client, operator_id)
    task = launch_from_card(client, "past-done-v1", "614К.1", "КБ9", 10, STAGES[:1]).json()["task"]
    manual(client, task, 1, 10)
    task = fresh(client, task["id"])

    preview = client.post(f"/api/production/tasks/{task['id']}/schedule", json={"version": task["version"], "replan": True})
    applied = client.post(f"/api/production/tasks/{task['id']}/schedule/apply", json={
        "version": task["version"], "replan": True, "transfer_batch": 10})

    assert preview.status_code == 422 and "сданы" in preview.json()["detail"]
    assert applied.status_code == 200, applied.text
    assert applied.json()["variant"]["warnings"] == [preview.json()["detail"]]
    assert fresh(client, task["id"])["version"] == task["version"]


def test_free_slot_is_not_blocked_by_a_later_stage_of_its_own_task():
    """Ревью п. 5: следующий этап той же сборки у того же человека не препятствие — его сдвигает reflow."""
    from app.modules.production.dispatch import free_slot

    task = _chain_task()
    first, second, _ = task.operations
    planned = task.with_operations((
        second.with_shares((OperationShare(SECOND, None, at(24, 10), at(24, 11)),), "Мастер"),
    ))
    calendar = DispatchCalendar(frozenset(), DEFAULT_SHIFT, {})

    window = free_slot(tasks=[planned], operation=first, operator_ids=(SECOND,), seconds=3600, earliest=at(24, 9, 30),
                       now=at(24, 9, 30), calendar=calendar, skills={}, progress=Progress.empty(), task=planned)

    assert window[0] == at(24, 9, 30)


def test_removal_on_a_plan_in_the_past_moves_a_handful_not_everything(machine_shop):
    """Ревью п. 4: план целиком в прошлом (20 заданий, 4 человека); снятие одного человека с бригады трогает своё
    задание и то, на что залезло новое окно, — а не всю просроченную работу цеха."""
    factory = machine_shop
    rng = random.Random(5)
    crew = (ANNA, BORIS, CYRIL)
    tasks = []
    for number in range(20):
        task = _launch(factory, f"КБ{number}", 4, at(14, 9))
        for position in range(1, 5):
            try:
                task = _assign_on(factory, task, position, tuple(rng.sample(crew, rng.choice((1, 2)))), None, at(14, 9),
                                  machine=False)
            except ResourceConflict:  # как в пробе ревью: редкий отказ ручного назначения (так и на main) — пропуск
                task = _get(factory, task.id)
        tasks.append(task)

    def windows():
        result = {}
        for task in tasks:
            for operation in _get(factory, task.id).operations:
                for share in operation.shares:
                    result[(task.id, operation.id, share.operator_id)] = (share.planned_start, share.planned_finish)
        return result

    target = next(task for task in tasks if len(task.operations[0].shares) == 2)
    target = _get(factory, target.id)
    before = windows()
    _, _, lines = assign_share(AssignShareCommand(
        target.id, target.version, target.operations[0].id, target.operations[0].shares[1].operator_id, None, None,
        MASTER, at(29, 11, 20), remove=True), factory())  # весь план — в прошлом
    after = windows()
    assert max(value[1] for value in before.values()) < at(29, 9).replace(tzinfo=None)

    moved = [key for key in after if before.get(key) != after[key]]
    assert {key[0] for key in moved} <= {target.id, *(task.id for task in tasks if any(
        line.startswith(f"Сдвинуто: {task.number} ") for line in lines))}
    assert len(moved) <= 12, (len(moved), lines)
    versions = {task.id: _get(factory, task.id).version for task in tasks}
    assert sum(versions[task.id] != task.version for task in tasks) <= 1 + len({key[0] for key in moved})


# ── Станок: совместное окно назначения, незавершённая работа, станок в той же команде (PB-MACHINE-HULL) ────────────

def _start(factory, task, who, name, moment):
    from app.modules.production.execution import StartWorkCommand, start_work

    return start_work(StartWorkCommand(task_id=task.id, operation_id=task.operations[0].id,
                                       actor=Actor(id=who, name=name, department="Производство"), now=moment,
                                       box_numbers=()), factory())


def _machine_windows(factory):
    from app.modules.production.resource_infrastructure import ResourceReservationRow

    with factory() as uow:
        return sorted((row.start, row.finish) for row in uow.session.scalars(
            __import__("sqlalchemy").select(ResourceReservationRow).where(ResourceReservationRow.resource_kind == "machine")))


def test_share_of_a_taken_crew_on_a_machine_keeps_machine_windows_apart(machine_shop):
    """А+В бригадой на М в понедельник, А взяла работу; С на М во вторник. В четверг В получает 5 шт: совместное
    окно станка считается по работе впереди (взятая доля А его не растягивает, PB-MACHINE-NAMES) — окна станка не
    пересекаются, и просроченную работу С никто не двигает."""
    factory = machine_shop
    first = _launch(factory, "КБ1", 1, at(21, 9))
    first = _assign_on(factory, first, 1, (ANNA, BORIS), at(21, 9), at(21, 9))
    second = _launch(factory, "КБ2", 1, at(21, 9))
    _assign_on(factory, second, 1, (CYRIL,), at(22, 10), at(21, 9))
    _start(factory, first, ANNA, "Anna", at(21, 9, 5))
    current = _get(factory, first.id)

    _, _, lines = assign_share(AssignShareCommand(current.id, current.version, current.operations[0].id, BORIS, 5,
                                                  None, MASTER, at(24, 10, 30)), factory())

    windows = _machine_windows(factory)
    assert all(left[1] <= right[0] for left, right in zip(windows, windows[1:])), windows
    assert not any("ПЗ-0002" in line for line in lines), lines


def test_open_work_holds_the_machine_until_its_end_and_a_later_window_is_allowed(machine_shop):
    """Б работает на М (окно до 10:00); назначение на М после его окна проходит, поверх — отказ с именами."""
    factory = machine_shop
    running = _launch(factory, "КБ2", 1, at(24, 8))
    running = _assign_on(factory, running, 1, (BORIS,), at(24, 9), at(24, 8))
    _start(factory, running, BORIS, "Boris", at(24, 9, 5))
    later = _launch(factory, "КБ1", 1, at(24, 8))

    placed = _assign_on(factory, later, 1, (ANNA,), at(24, 15), at(24, 9, 30))
    assert local(placed.operations[0].planned_start, at(24, 9)) == at(24, 15)

    other = _launch(factory, "КБ3", 1, at(24, 8))
    with pytest.raises(ResourceConflict) as refused:
        assign_production(AssignProductionCommand(
            other.id, other.version, other.operations[0].id, (CYRIL,), at(24, 9, 30), MASTER, at(24, 9, 30),
            machine_bindings=(MachineBinding(1, MACHINE),),
        ), factory())
    text = str(refused.value)
    assert "станок" in text and "ПЗ-0001 · этап 1" in text and "работает: Boris" in text, text


def test_share_with_the_machine_chosen_in_the_same_command_waits_for_the_machine(machine_shop):
    """Доля новому человеку со станком в этой же команде: окно — после занятости станка, как у назначения."""
    factory = machine_shop
    busy = _launch(factory, "КБ2", 1, at(21, 9))
    _assign_on(factory, busy, 1, (BORIS,), at(24, 10), at(21, 9))
    task = _launch(factory, "КБ1", 1, at(21, 9))

    updated, plan, _ = assign_share(AssignShareCommand(task.id, task.version, task.operations[0].id, CYRIL, 10, None,
                                                       MASTER, at(24, 10, 30), machine_bindings=(MachineBinding(1, MACHINE),)),
                                    factory())

    assert local(plan.start, at(24, 10)) >= at(24, 11)


def test_stage_without_input_and_a_past_start_gets_only_the_past_notice(production_api):
    """#1492: этап без входа со стартом в прошлом — одно предупреждение «в прошлом», без «раньше предыдущего этапа»."""
    client, operator_id = production_api
    task = launch_from_card(client, "past-alone-v1", "614К.1", "КБ11", 10, STAGES[:1]).json()["task"]

    _, plan = _assign(UUID(task["id"]), task["version"], UUID(task["operations"][0]["id"]), (operator_id,),
                      at(21, 9), at(24, 11), confirm=False)

    assert [item.kind for item in plan.notices] == ["past"]
    assert not [text for text in plan.warnings if "предыдущего этапа" in text]


def test_stage_with_an_unready_input_gets_one_before_previous_notice(production_api):
    """Этап с входом, который ещё не готов: ровно одно «before_previous»."""
    client, operator_id = production_api
    clock(at(21, 9))
    people((SECOND, "second"))
    task = launch_from_card(client, "past-input-v2", "614К.1", "КБ12", 10, STAGES[:2]).json()["task"]
    task = assign(client, task, 1, (SECOND,), "2026-09-24T14:00:00+03:00")["task"]

    _, plan = _assign(UUID(task["id"]), task["version"], UUID(operation(task, 2)["id"]), (operator_id,),
                      at(24, 12), at(24, 11), confirm=False)

    assert [item.kind for item in plan.notices] == ["before_previous"]
    assert plan.notices[0].stage == 1 and "этапа 1" in plan.notices[0].text, plan.notices
    assert sum("предыдущего этапа" in text for text in plan.warnings) == 1


# ── Имена в отказах «взял», взятая доля и совместное окно станка (PB-MACHINE-NAMES) ───────────────────────────────

def test_start_on_a_held_machine_names_who_holds_it_and_what_to_do(machine_shop):
    """«Взял» у станка, который держит чужая открытая работа: монтажник видит станок, задание, этап, кто работает,
    время и что делать."""
    factory = machine_shop
    first = _launch(factory, "КБ1", 1, at(21, 9))
    _assign_on(factory, first, 1, (BORIS,), at(24, 10), at(21, 9))
    second = _launch(factory, "КБ2", 1, at(21, 9))
    second = _assign_on(factory, second, 1, (ANNA,), at(24, 14), at(21, 9))
    _start(factory, second, ANNA, "Anna", at(24, 10, 30))

    with pytest.raises(ResourceConflict) as refused:
        _start(factory, _get(factory, first.id), BORIS, "Boris", at(24, 10, 40))

    text = str(refused.value)
    assert "станок" in text and "ПЗ-0002 · этап 1" in text and "работает: Anna" in text, text
    assert "сдать или снять работу должен тот, кто работает: Anna" in text and "24.09" in text, text


def test_taken_and_closed_share_does_not_stretch_the_machine_window_over_running_work(machine_shop):
    """А+В бригадой на М в понедельник: А взяла и сдала 3 шт (работа закрыта). С на М во вторник взял и работает.
    В четверг В получает 5 шт — проходит, и снять В тоже можно: взятая доля А не растягивает окно станка."""
    from app.modules.production.execution import SubmitWorkCommand, submit_work

    factory = machine_shop
    first = _launch(factory, "КБ1", 1, at(21, 9))
    first = _assign_on(factory, first, 1, (ANNA, BORIS), at(21, 9), at(21, 9))
    second = _launch(factory, "КБ2", 1, at(21, 9))
    second = _assign_on(factory, second, 1, (CYRIL,), at(22, 10), at(21, 9))
    work = _start(factory, first, ANNA, "Anna", at(21, 9, 5))
    submit_work(SubmitWorkCommand(session_id=work.id, actor=Actor(id=ANNA, name="Anna", department="Производство"),
                                  now=at(21, 9, 20), good_quantity=Decimal(3), defect_quantity=Decimal(0)), factory())
    _start(factory, second, CYRIL, "Cyril", at(22, 10, 5))
    current = _get(factory, first.id)

    assign_share(AssignShareCommand(current.id, current.version, current.operations[0].id, BORIS, 5, None, MASTER,
                                    at(24, 10, 30)), factory())
    current = _get(factory, first.id)
    assign_share(AssignShareCommand(current.id, current.version, current.operations[0].id, BORIS, None, None, MASTER,
                                    at(24, 10, 30), remove=True), factory())

    assert [share.operator_id for share in _get(factory, first.id).operations[0].shares] == [ANNA]


def test_taken_share_does_not_push_overdue_work_of_the_machine(machine_shop):
    """Взятая в понедельник доля А не растягивает окно станка: доля В в четверг не двигает просроченную работу С."""
    factory = machine_shop
    first = _launch(factory, "КБ1", 1, at(21, 9))
    first = _assign_on(factory, first, 1, (ANNA, BORIS), at(21, 9), at(21, 9))
    second = _launch(factory, "КБ2", 1, at(21, 9))
    second = _assign_on(factory, second, 1, (CYRIL,), at(22, 10), at(21, 9))
    _start(factory, first, ANNA, "Anna", at(21, 9, 5))
    before = _get(factory, second.id).operations[0].shares
    current = _get(factory, first.id)

    _, _, lines = assign_share(AssignShareCommand(current.id, current.version, current.operations[0].id, BORIS, 5,
                                                  None, MASTER, at(24, 10, 30)), factory())

    assert _get(factory, second.id).operations[0].shares == before and not lines


def test_legacy_check_without_an_exact_machine_names_the_work_and_the_time(production_api):
    """Старая проверка (назначение без точного станка): отказ называет задание, этап, кого и когда."""
    from app.modules.production.resource_claims import ResourceKey, ResourceKind, ResourceWindow
    from app.workflows.production_resource_context import SqlAlchemyProductionResourceContext

    client, operator_id = production_api
    clock(at(21, 9))
    task = launch_from_card(client, "legacy-v1", "614К.1", "КБ13", 10, STAGES[:1]).json()["task"]
    assign(client, task, 1, (operator_id,), "2026-09-24T10:00:00+03:00")
    sessions = app.state.production_uow_factory().session_factory

    with sessions() as session, pytest.raises(ResourceConflict) as refused:
        SqlAlchemyProductionResourceContext(session).assert_legacy_available(
            ResourceKey(ResourceKind.PERSON, str(operator_id)), ResourceWindow(at(24, 10, 30), at(24, 11, 30)))

    text = str(refused.value)
    assert "ПЗ-0001 · этап 1 (Оператор)" in text and "24.09 10:00–24.09 11:00" in text, text
