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
