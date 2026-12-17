"""PRJ-08 (17.12.2026): «КБ набрана» берётся из заявки или ручной отметки; сам этап «В работе» её не ставит, этапы после него — ставят."""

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


def test_a_stage_after_work_implies_the_kit_without_a_request_from_facts_and_by_hand():
    """Сделанное, проверенное, отгруженное собрано из комплектующих — и у переносных проектов без заявки в ERP."""
    key = kit_stage_key(PROJECT, "КБ1")
    for fact, stage in (("made", "Готово"), ("qc", "ОТК"), ("shipped", "Отгружено")):
        by_fact = _stage({fact: {key}})
        assert (by_fact.status, by_fact.kit, by_fact.kits[0].kit) == (stage, True, True), fact
    for stage in ("Готово", "ОТК", "Упаковано"):
        by_hand = _stage({}, stage)
        assert (by_hand.status, by_hand.kit) == (stage, True), stage
    # «Новый» и ручное «В работе» комплект не подразумевают.
    assert _stage({}, "Новый").kit is False and _stage({}, "В работе").kit is False


def test_a_project_without_kbs_at_a_later_stage_is_picked_and_the_manual_mark_still_wins():
    stage = project_stage(PROJECT, (), {}, marks=summarize_kit_marks((
        PlanEvent(PROJECT, NOW, "Мастер", PLAN_KINDS["stage"], value="Готово"),
    )))
    assert (stage.status, stage.kit) == ("Готово", True)
    assert project_markers(stage, {"kit_picked": "нет"}).kit_picked is False
