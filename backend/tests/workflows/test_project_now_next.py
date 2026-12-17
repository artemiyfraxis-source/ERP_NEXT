"""«Дальше» и «Комплектация» по одним фактам (PRJ-08, обход 17.12.2026): ТК не готова — «Выпустить ТК» и на этапе
«В работе» (как в «Сроках проектов»); без заявки этап не говорит «набрана»."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from app.workflows import project_now
from app.workflows.project_deadlines_api import blocking_step


def _next(stage, *, tc_ready, kit_picked=False):
    return project_now.next_action(stage, terminal=False, tc_ready=tc_ready, kit_picked=kit_picked,
                                   ordered=Decimal("40"), made=Decimal("6"), shipped=Decimal("0"))


def test_at_work_without_a_ready_techcard_the_next_step_is_to_issue_it():
    assert _next("В работе", tc_ready=False) == ("Выпустить ТК", "tc")
    assert _next("В работе", tc_ready=True) == ("Изготовить 34 шт", "shop")


def test_the_deadlines_screen_and_the_header_agree_on_the_step():
    text = project_now.next_step("В работе", terminal=False, tc_ready=False, kit_picked=False,
                                 ordered=Decimal("40"), made=Decimal("6"), shipped=Decimal("0"))
    step = blocking_step(blocker="", blocker_text="", next_step=text, unknown_operations=0, no_etk=False, unassigned=0)
    assert step is not None and step.text == "Выпустить ТК"


def _request(status):
    return SimpleNamespace(status=SimpleNamespace(value=status), remainder_closed=None, number="REQ.26.0000001")


def test_the_kit_word_follows_the_request_and_the_stage_never_says_picked():
    assert project_now.kit_word(None, picked=False) == "не отправлена"
    assert project_now.kit_word(_request("Недоукомплектован"), picked=False) == "набирается"
    assert project_now.kit_word(None, picked=False, manual=True) == "набрана · отмечено вручную"
