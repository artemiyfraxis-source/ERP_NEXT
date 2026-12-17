"""PRJ-08 (17.12.2026): «КБ набрана» берётся из заявки на комплектацию или ручной отметки, а не из этапа «В работе»."""

from __future__ import annotations

from datetime import datetime

from app.modules.production.plan import (
    PLAN_KINDS, PlanEvent, kit_stage_key, project_markers, project_stage, summarize_kit_marks,
)

PROJECT = "713К.4"
NOW = datetime(2026, 12, 17, 9, 0)


def _stage(facts=None, *values):
    events = tuple(
        PlanEvent(PROJECT, NOW.replace(minute=index), "Мастер", PLAN_KINDS["stage"], item_index="КБ1", value=value)
        for index, value in enumerate(values)
    )
    return project_stage(PROJECT, ("КБ1",), facts or {}, marks=summarize_kit_marks(events))


def test_the_work_stage_alone_never_marks_the_kit_picked():
    manual = _stage({}, "В работе")
    assert (manual.status, manual.kit, manual.kits[0].kit) == ("В работе", False, False)
    started = _stage({"work": {kit_stage_key(PROJECT, "КБ1")}})
    assert (started.status, started.kit) == ("В работе", False)
    assert project_markers(started).kit_picked is False


def test_a_picked_kit_request_marks_the_kb_picked_and_a_request_in_picking_does_not():
    key = kit_stage_key(PROJECT, "КБ1")
    assert _stage({"kit": {key}}).kit is True
    # A request still being picked is not in facts["kit"]: the stage cannot make it «набрана».
    assert _stage({"work": {key}}).kit is False


def test_the_manual_kit_mark_wins_over_the_missing_request():
    started = _stage({"work": {kit_stage_key(PROJECT, "КБ1")}})
    assert project_markers(started, {"kit_picked": "да"}).kit_picked is True
    assert project_markers(_stage({"kit": {kit_stage_key(PROJECT, "КБ1")}}), {"kit_picked": "нет"}).kit_picked is False


def test_a_project_without_kbs_is_not_picked_by_its_stage_either():
    stage = project_stage(PROJECT, (), {}, marks=summarize_kit_marks((
        PlanEvent(PROJECT, NOW, "Мастер", PLAN_KINDS["stage"], value="В работе"),
    )))
    assert (stage.status, stage.kit) == ("В работе", False)
