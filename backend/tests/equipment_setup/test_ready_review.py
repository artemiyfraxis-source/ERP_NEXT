"""«Готова» only on trials: the server recomputes the verdicts from the last trial of each checked parameter of the PINNED
recipe version; no trial → refused, out of tolerance → refused unless an explicit override with a reason, all in the audit."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from app.modules.equipment_setup.application import SetupAction
from app.modules.equipment_setup.domain import SetupStatus, SetupValidationError
from app.modules.equipment_setup.recipe_application import RecordTrialCommand, record_trial
from app.modules.equipment_setup.recipes import ManualRecipeVersion, RecipeField, review, trial_verdict
from tests.equipment_setup.test_application import NOW, U2, assign, change, env, principal
from tests.equipment_setup.test_recipe_application import recipe_env

FIELDS = (RecipeField("Длина провода", "325,00", "мм", "0,5"), RecipeField("Зачистка с начала", "6,00", "мм", "0,3"),
          RecipeField("Диаметр реза", "0,79", "мм", "0,05"))


def started(recipe_env):
    """A task in work whose pinned recipe version checks three parameters."""
    task = change(recipe_env, assign(recipe_env), SetupAction.START)
    recipe_env[0].recipes.versions[(task.recipe.recipe_id, task.recipe.version)] = ManualRecipeVersion(
        task.recipe.recipe_id, task.recipe.version, U2, "Резка", FIELDS, (RecipeField("Скорость", "120"),), "Панель", uuid4(), datetime.now(UTC))
    return task


def trial(recipe_env, label, value, minute):
    uow = recipe_env[0]
    task = next(iter(uow.tasks.items.values())) if isinstance(uow.tasks.items, dict) else uow.tasks.items[0]
    current = uow.tasks.get(task.id)
    return record_trial(RecordTrialCommand(uuid4(), current.id, current.version, label, Decimal(value), "мм"), uow,
                        principal=principal(recipe_env[2]), now=NOW + timedelta(minutes=current.version))


def ready(recipe_env, task, **changes):
    return change(recipe_env, recipe_env[0].tasks.get(task.id), SetupAction.READY, **changes)


def test_ready_without_any_trial_is_refused_naming_the_parameters(recipe_env):
    task = started(recipe_env)
    with pytest.raises(SetupValidationError, match="Нет проб: длина провода, зачистка с начала, диаметр реза — запишите пробы"):
        ready(recipe_env, task)
    assert recipe_env[0].tasks.get(task.id).status is SetupStatus.IN_PROGRESS


def test_ready_with_a_parameter_still_unmeasured_is_refused_even_with_an_override(recipe_env):
    task = started(recipe_env)
    trial(recipe_env, "Длина провода", "325.2", 1)
    with pytest.raises(SetupValidationError, match="Нет проб: зачистка с начала, диаметр реза"):
        ready(recipe_env, task, override=True, reason="проверил вручную")


def test_out_of_tolerance_without_override_is_refused_and_leaves_the_task_in_work(recipe_env):
    task = started(recipe_env)
    trial(recipe_env, "Длина провода", "325.2", 1)
    trial(recipe_env, "Зачистка с начала", "6.5", 2)
    trial(recipe_env, "Диаметр реза", "0.80", 3)
    with pytest.raises(SetupValidationError, match="Вне допуска: зачистка с начала"):
        ready(recipe_env, task)
    assert recipe_env[0].tasks.get(task.id).status is SetupStatus.IN_PROGRESS


def test_override_needs_a_reason(recipe_env):
    task = started(recipe_env)
    for label, value, minute in (("Длина провода", "325.2", 1), ("Зачистка с начала", "6.5", 2), ("Диаметр реза", "0.80", 3)):
        trial(recipe_env, label, value, minute)
    with pytest.raises(SetupValidationError, match="причину"):
        ready(recipe_env, task, override=True, reason="  ")
    with pytest.raises(SetupValidationError, match="только при готовности"):
        change(recipe_env, recipe_env[0].tasks.get(task.id), SetupAction.BLOCK, override=True, reason="x", machine_available=True)


def test_override_with_a_reason_confirms_and_the_audit_holds_the_details(recipe_env):
    uow = recipe_env[0]
    task = started(recipe_env)
    for label, value, minute in (("Длина провода", "325.2", 1), ("Зачистка с начала", "6.5", 2), ("Диаметр реза", "0.80", 3)):
        trial(recipe_env, label, value, minute)
    done = ready(recipe_env, task, override=True, reason="Подрезка по месту, допуск КД шире")
    assert done.status is SetupStatus.READY
    event = next(item for item in uow.audit.items if item.event_type == "equipment_setup.ready")
    assert event.actor.id == recipe_env[2].actor.id
    details = event.details
    assert details["override"] == "true" and details["override_reason"] == "Подрезка по месту, допуск КД шире"
    assert json.loads(details["out_of_tolerance"]) == ["Зачистка с начала"]
    verdicts = {item["label"]: item for item in json.loads(details["verdicts"])}
    assert verdicts["Зачистка с начала"] == {"label": "Зачистка с начала", "unit": "мм", "nominal": "6,00", "tolerance": "0.3",
                                             "measured": "6.5", "deviation": "+0.50", "verdict": "bad"}
    assert verdicts["Длина провода"]["verdict"] == "ok" and verdicts["Диаметр реза"]["verdict"] == "ok"


def test_all_in_tolerance_confirms_without_override_and_records_no_override(recipe_env):
    uow = recipe_env[0]
    task = started(recipe_env)
    for label, value, minute in (("Длина провода", "325.2", 1), ("Зачистка с начала", "6.5", 2), ("Диаметр реза", "0.80", 3)):
        trial(recipe_env, label, value, minute)
    trial(recipe_env, "Зачистка с начала", "6.2", 4)  # the LAST trial of a parameter decides
    assert ready(recipe_env, task).status is SetupStatus.READY
    details = next(item for item in uow.audit.items if item.event_type == "equipment_setup.ready").details
    assert details["override"] == "false" and details["override_reason"] == "" and json.loads(details["out_of_tolerance"]) == []


def test_a_recipe_without_checked_parameters_needs_no_trials(recipe_env):
    task = change(recipe_env, assign(recipe_env), SetupAction.START)
    recipe_env[0].recipes.versions[(task.recipe.recipe_id, task.recipe.version)] = ManualRecipeVersion(
        task.recipe.recipe_id, task.recipe.version, U2, "Резка", (), (RecipeField("Скорость", "120"),), "Панель", uuid4(), datetime.now(UTC))
    assert ready(recipe_env, task).status is SetupStatus.READY


def test_the_verdict_belongs_to_the_recipe_version_of_the_trial_not_to_a_later_one():
    old = ManualRecipeVersion(uuid4(), 1, U2, "Резка", (RecipeField("Длина", "325", "мм", "0.5"),), (RecipeField("С", "1"),), "п", uuid4(), datetime.now(UTC))
    newer = replace(old, version=2, geometry=(RecipeField("Длина", "325", "мм", "5"),))
    from app.modules.equipment_setup.recipes import SetupTrialMeasurement
    measured = SetupTrialMeasurement(uuid4(), uuid4(), old.recipe_id, 1, "Длина", Decimal("327"), "мм", uuid4(), datetime.now(UTC))
    assert trial_verdict(old, measured)["verdict"] == "bad"
    assert trial_verdict(newer, measured)["verdict"] == "ok"  # what a wrongly loaded newer recipe would claim
    assert review(newer, [measured])[0].verdict == "missing"  # a trial of version 1 never counts for version 2


@pytest.mark.parametrize("tolerance", ["-0,1", "abc", "1e2", "0,1234567", "NaN", "1,2,3"])
def test_a_bad_tolerance_is_refused_with_the_parameter_name(tolerance):
    with pytest.raises(ValueError, match="Допуск «Длина»"):
        RecipeField("Длина", "325", "мм", tolerance)


def test_a_tolerance_needs_a_numeric_value_and_is_stored_with_a_dot():
    with pytest.raises(ValueError, match="значение должно быть числом"):
        RecipeField("Режим", "авто", "", "0,5")
    assert RecipeField("Длина", "325", "мм", "0,50").tolerance == "0.50"


@pytest.mark.parametrize(("measured", "verdict"), [("6.30", "ok"), ("5.70", "ok"), ("6.300001", "bad"), ("5.699999", "bad"), ("6.00", "ok")])
def test_the_edge_of_the_tolerance_is_inside_and_one_step_beyond_is_outside(measured, verdict):
    from app.modules.equipment_setup.recipes import SetupTrialMeasurement
    recipe = ManualRecipeVersion(uuid4(), 1, U2, "Р", (RecipeField("Зачистка", "6.00", "мм", "0.3"),), (RecipeField("С", "1"),), "п", uuid4(), datetime.now(UTC))
    trial_ = SetupTrialMeasurement(uuid4(), uuid4(), recipe.recipe_id, 1, "Зачистка", Decimal(measured), "мм", uuid4(), datetime.now(UTC))
    assert review(recipe, [trial_])[0].verdict == verdict


def test_two_trials_of_one_parameter_in_the_same_instant_the_second_one_is_the_last(recipe_env):
    uow = recipe_env[0]
    task = started(recipe_env)
    moment = NOW + timedelta(minutes=30)
    def record(value):
        current = uow.tasks.get(task.id)
        return record_trial(RecordTrialCommand(uuid4(), current.id, current.version, "Длина провода", Decimal(value), "мм"), uow,
                            principal=principal(recipe_env[2]), now=moment)
    first, second = record("326.5"), record("325.1")
    assert first.measured_at < second.measured_at  # strictly later, never equal
    recipe = uow.recipes.get(task.recipe.recipe_id, task.recipe.version)
    for listed in ([first, second], [second, first]):  # whatever order the repository hands them over in
        assert next(item for item in review(recipe, listed) if item.label == "Длина провода").verdict == "ok"


# --- no silent road to «Готова»: «Настроено по заданию» runs the same review and writes the same event ---

from app.modules.equipment_setup.application import ready_by_configuration  # noqa: E402


def by_configuration(recipe_env, task, **changes):
    current = recipe_env[0].tasks.get(task.id)
    return ready_by_configuration(task.id, current.version, recipe_env[0], principal=principal(recipe_env[2]),
                                  now=NOW + timedelta(minutes=current.version + 5), record=lambda uow, done: None, **changes)


def ready_event(uow):
    return [item for item in uow.audit.items if item.event_type == "equipment_setup.ready"]


def test_configuration_road_without_trials_is_allowed_but_records_the_parameters_without_a_trial(recipe_env):
    task = started(recipe_env)
    assert by_configuration(recipe_env, task).status is SetupStatus.READY
    [event] = ready_event(recipe_env[0])
    assert event.details["by"] == "configuration"
    assert json.loads(event.details["without_trials"]) == ["Длина провода", "Зачистка с начала", "Диаметр реза"]
    assert event.details["override"] == "false"


def test_configuration_road_records_existing_verdicts_and_what_is_still_unmeasured(recipe_env):
    task = started(recipe_env)
    trial(recipe_env, "Длина провода", "325.2", 1)
    by_configuration(recipe_env, task)
    [event] = ready_event(recipe_env[0])
    verdicts = {item["label"]: item["verdict"] for item in json.loads(event.details["verdicts"])}
    assert verdicts == {"Длина провода": "ok", "Зачистка с начала": "missing", "Диаметр реза": "missing"}
    assert json.loads(event.details["without_trials"]) == ["Зачистка с начала", "Диаметр реза"]


def test_configuration_road_needs_override_and_reason_for_an_out_of_tolerance_trial(recipe_env):
    task = started(recipe_env)
    trial(recipe_env, "Зачистка с начала", "6.5", 1)
    with pytest.raises(SetupValidationError, match="Вне допуска: зачистка с начала"):
        by_configuration(recipe_env, task)
    with pytest.raises(SetupValidationError, match="причину"):
        by_configuration(recipe_env, task, override=True, reason=" ")
    assert recipe_env[0].tasks.get(task.id).status is SetupStatus.IN_PROGRESS
    assert by_configuration(recipe_env, task, override=True, reason="Допуск КД шире").status is SetupStatus.READY
    [event] = ready_event(recipe_env[0])
    assert event.details["override"] == "true" and event.details["override_reason"] == "Допуск КД шире"


@pytest.mark.parametrize("road", ["button", "configuration-from-new", "configuration-from-blocked", "configuration-from-in-progress"])
def test_every_road_into_ready_writes_the_event_with_a_by(recipe_env, road):
    """The roads into READY: the button (from IN_PROGRESS) and «Настроено по заданию» from each open status. `_move` refuses
    READY without reviewed details, so a road that skipped the review cannot be written; each one leaves the event."""
    from app.modules.equipment_setup import application
    assert set(application._TO_READY) == {SetupStatus.NEW, SetupStatus.BLOCKED, SetupStatus.IN_PROGRESS}  # every open status
    task = assign(recipe_env)
    recipe_env[0].recipes.versions[(task.recipe.recipe_id, task.recipe.version)] = ManualRecipeVersion(
        task.recipe.recipe_id, task.recipe.version, U2, "Резка", (), (RecipeField("Скорость", "120"),), "Панель", uuid4(), datetime.now(UTC))
    if road != "configuration-from-new":
        task = change(recipe_env, task, SetupAction.START)
    if road == "configuration-from-blocked":
        task = change(recipe_env, task, SetupAction.BLOCK, reason="Нет ножей", machine_available=True)
    done = ready(recipe_env, task) if road == "button" else by_configuration(recipe_env, task)
    assert done.status is SetupStatus.READY
    [event] = ready_event(recipe_env[0])
    assert event.details["by"] == ("trials" if road == "button" else "configuration")


def test_move_refuses_ready_without_the_reviewed_details(recipe_env):
    from app.modules.equipment_setup import application
    task = started(recipe_env)
    person = recipe_env[0].context.person(recipe_env[2].actor.id)
    with pytest.raises(SetupValidationError, match="только после проверки"):
        application._move(task, SetupAction.READY, person, NOW + timedelta(minutes=9), recipe_env[0])
