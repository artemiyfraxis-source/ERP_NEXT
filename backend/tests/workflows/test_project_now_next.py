"""«Дальше» и «Комплектация» по одним фактам (PRJ-08, обход 17.12.2026): ТК не готова — «Выпустить ТК» и на этапе
«В работе» (как в «Сроках проектов»); без заявки этап не говорит «набрана»."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.modules.production.plan import KitStage, ProjectStage
from app.modules.techcards.kitsets import KitAssembly, KitComponent
from app.workflows import project_now
from app.workflows.project_deadlines_api import MANAGER, PLACE_PROJECT, blocking_step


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


# ── Отгруженный проект (PRJ-15, обход 26.12.2026) ───────────────────────────────────────────────────────────────────────


def _step(stage, ordered, made, shipped, **more):
    return project_now.next_action(stage, terminal=False, tc_ready=False, kit_picked=True, ordered=Decimal(ordered),
                                   made=Decimal(made), shipped=Decimal(shipped), **more)


@pytest.mark.parametrize(("stage", "ordered", "made", "shipped", "by_hand", "expected"), [
    # Весь тираж уехал — закрыть, какой бы этап ни стоял и кто бы его ни поставил.
    ("Готово", "70", "70", "70", True, ("Закрыть проект", "close")),
    ("В работе", "70", "70", "70", False, ("Закрыть проект", "close")),
    # Сделанное уехало, тираж не добран, «Готово» поставлено руками: решает человек.
    ("Готово", "90", "80", "80", True, ("Остаток 10: доделать или закрыть", "close")),
    ("Готово", "70", "50", "50", True, ("Остаток 20: доделать или закрыть", "close")),
    ("ОТК пройден", "70", "50", "50", True, ("Остаток 20: доделать или закрыть", "close")),
    # На складе ничего не осталось — «Отгрузить» нечего.
    ("Упаковано", "70", "50", "50", False, ("Остаток 20: доделать или закрыть", "close")),
    # «Готово» по фактам цеха: остаток сделан и ждёт ОТК.
    ("Готово", "90", "80", "80", False, ("Сдать в ОТК", "shop")),
    # Часть ещё на складе — её отгружают, а не закрывают.
    ("Упаковано", "70", "50", "30", True, ("Отгрузить 20 шт", "stock")),
    ("Готово", "70", "50", "30", True, ("Сдать в ОТК", "shop")),
    # «Готово» руками, а на склад ничего не приняли: этап человека остаётся.
    ("Готово", "70", "0", "0", True, ("Сдать в ОТК", "shop")),
    # Тиража нет — закрывать нечего.
    ("Готово", "0", "0", "0", True, ("Сдать в ОТК", "shop")),
    ("Отгружено", "70", "70", "70", False, ("", "")),
])
def test_a_shipped_project_is_never_sent_back_to_quality_control(stage, ordered, made, shipped, by_hand, expected):
    assert _step(stage, ordered, made, shipped, by_hand=by_hand) == expected


def test_work_with_every_made_piece_shipped_still_says_how_many_to_make():
    assert project_now.next_action("В работе", terminal=False, tc_ready=True, kit_picked=True, ordered=Decimal("1000"),
                                   made=Decimal("80"), shipped=Decimal("80")) == ("Изготовить 920 шт", "shop")


def _kitset(*runs):
    assemblies = [SimpleNamespace(index=f"КБ{number}", run=Decimal(run)) for number, run in enumerate(runs, start=1)]
    return SimpleNamespace(project="801К.1", assemblies=assemblies, live_assemblies=assemblies)


def _good(sent, item="КБ1"):
    return SimpleNamespace(project="801К.1", item_index=item, accepted=Decimal(sent), sent=Decimal(sent))


def _facts(kitset, goods):
    snapshot = SimpleNamespace(project="801К.1", deadline=date(2026, 12, 31), terminal=False, status="")
    return project_now.project_facts([kitset], events=(), snapshots=[snapshot], cards=(), goods=goods,
                                     today=date(2026, 12, 28))["801К.1"]


def test_a_fully_shipped_project_does_not_burn_and_tells_what_went_above_the_run():
    facts = _facts(_kitset("70"), [_good("300")])
    assert (facts.made, facts.shipped, facts.over_shipped) == (Decimal("70"), Decimal("70"), Decimal("230"))
    assert (facts.burning, facts.work_days_left, facts.terminal) == (False, None, False)
    assert facts.payload()["over_shipped"] == "230"


def test_a_partly_shipped_project_keeps_burning_and_a_plain_one_ships_nothing_above_the_run():
    facts = _facts(_kitset("90"), [_good("80")])
    assert facts.burning is True and facts.work_days_left == 3 and facts.payload()["over_shipped"] == "0"
    # Лишнее одной КБ не закрывает недостачу другой: по каждой КБ — не больше её тиража.
    two = _facts(_kitset("70", "10"), [_good("300")])
    assert two.all_shipped is False and two.over_shipped == Decimal("230")


def test_the_stage_is_held_by_hand_only_when_no_fact_holds_it():
    def stage(*kits):
        return ProjectStage("Готово", tuple(KitStage(f"КБ{n}", status, manual) for n, (status, manual) in enumerate(kits, 1)))
    assert project_now.held_by_hand(stage(("Готово", True), ("Отгружено", False))) is True
    assert project_now.held_by_hand(stage(("Готово", True), ("Готово", False))) is False
    assert project_now.held_by_hand(ProjectStage("Готово", (), manual=True)) is True


@pytest.mark.parametrize("text", ["Закрыть проект", "Остаток 10: доделать или закрыть", "Отправить на комплектацию"])
def test_the_deadlines_screen_keeps_the_new_steps(text):
    step = blocking_step(blocker="", blocker_text="", next_step=text, unknown_operations=0, no_etk=False, unassigned=0)
    assert step is not None and (step.text, step.owner, step.place) == (text, MANAGER, PLACE_PROJECT)


# ── «Отправить на комплектацию»: «Дальше» и главная кнопка — одно правило ────────────────────────────────────────────────


@pytest.mark.parametrize("stage", ["Новый", "В работе"])
@pytest.mark.parametrize("tc_ready", [True, False])
def test_an_unsent_kb_is_the_next_step_like_the_main_button(stage, tc_ready):
    def step(**more):
        values = {"ordered": Decimal("40"), "made": Decimal("0"), "kit_picked": False, "to_send": True, **more}
        return project_now.next_action(stage, terminal=False, tc_ready=tc_ready, shipped=Decimal("0"), **values)
    assert step() == ("Отправить на комплектацию", "send")
    # Кнопки нет, когда набор отмечен набранным или всё уже изготовлено, — «Дальше» про неё тоже молчит.
    for silent in ({"kit_picked": True}, {"made": Decimal("40")}, {"to_send": False}):
        assert step(**silent)[0] != "Отправить на комплектацию"


CASES = json.loads((Path(__file__).parents[3] / "frontend/src/sendToKitting.cases.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_the_send_rule_is_the_one_of_the_screen(case):
    """Одна таблица случаев на сервер (`unsent_kbs`) и на экран (`canSendKb`, `projectSpecApi.test.ts`)."""
    components = {
        "нет": (), "есть": (KitComponent(article="XHP-4", type="Соед", name="Корпус", per_unit=Decimal("1")),),
        "нечего": (KitComponent(article="XHP-4", type="Соед", name="Корпус", per_unit=Decimal("0")),),
    }[case["items"]]
    assembly = KitAssembly(index="КБ1", name="Жгут", run=Decimal("10"), components=components)
    kitset = SimpleNamespace(project="713К.4", live_assemblies=(assembly,))
    requests = [_kit_request(case["request"])] if case["request"] else []
    stage = ProjectStage("Новый", (KitStage("КБ1", "Новый"),))
    found = project_now.unsent_kbs(kitset, stage, project_now.requests_by_project(requests))
    assert (found == ("КБ1",)) is case["send"]


def _kit_request(status, purpose="713К.4 · КБ1"):
    from app.modules.fulfillment.domain import FulfillmentKind, FulfillmentStatus
    return SimpleNamespace(purpose=purpose, kind=FulfillmentKind.MAIN, status=FulfillmentStatus(status))


def test_a_picked_kb_a_foreign_request_and_a_shop_without_kitting():
    assembly = KitAssembly(index="КБ1", name="Жгут", run=Decimal("10"), components=(
        KitComponent(article="XHP-4", type="Соед", name="Корпус", per_unit=Decimal("1")),))
    kitset = SimpleNamespace(project="713К.4", live_assemblies=(assembly,))
    waiting = ProjectStage("Новый", (KitStage("КБ1", "Новый"),))
    foreign = project_now.requests_by_project([_kit_request("Новая", "713К.40 · КБ1")])
    assert project_now.unsent_kbs(kitset, waiting, foreign) == ("КБ1",)
    assert project_now.unsent_kbs(kitset, ProjectStage("ОТК", (KitStage("КБ1", "ОТК", kit=True),)), {}) == ()
    assert project_now.unsent_kbs(kitset, waiting, None) == ()


# ── «В работе»: задания цеха и количества, внесённые вручную ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("launched", "started", "accepted", "in_work"), [
    ("0", 10, "0", "10"),     # отметили «Начато 10» без задания цеха (PRJ-11)
    ("40", 10, "0", "40"),    # задание больше отметки
    ("20", 60, "22", "38"),   # отметка больше задания, часть уже на складе
    ("0", 10, "22", "0"),     # отметку обогнала приёмка
    ("0", None, "0", "0"),
    ("0", 90, "0", "60"),     # тираж уменьшили после отметки: не больше тиража
])
def test_manual_quantities_and_task_runs_make_one_number(launched, started, accepted, in_work):
    from app.modules.production.plan import KbProgress
    assembly = SimpleNamespace(index="КБ1", name="Жгут", run=Decimal("60"))
    kitset = SimpleNamespace(project="802К.3", live_assemblies=(assembly,))
    delivered = {"t": SimpleNamespace(item_index="КБ1", run=Decimal(launched))} if launched != "0" else {}
    goods = [SimpleNamespace(item_index="КБ1", accepted=Decimal(accepted), shipped=Decimal(0), sent=Decimal(0))]
    row = project_now.kb_rows(kitset, rights=project_now.NowRights(work=True), delivered=delivered, goods=goods,
                              progress={"КБ1": KbProgress(run=60, started=started)})[0]
    assert row.payload()["in_work"] == in_work


@pytest.mark.parametrize(("stage", "made", "shipped"), [("В работе", "22", "2"), ("Принято складом", "40", "0"), ("Новый", "5", "0")])
def test_goods_on_the_shelf_are_the_next_step_of_who_ships_them(stage, made, shipped):
    """Главная кнопка карточки — «Заявка на отгрузку», пока на складе ГП лежит неупакованное: «Дальше» — те же слова."""
    def step(to_ship):
        return project_now.next_action(stage, terminal=False, tc_ready=True, kit_picked=True, ordered=Decimal("40"),
                                       made=Decimal(made), shipped=Decimal(shipped), to_ship=to_ship)
    assert step(True) == ("Заявка на отгрузку", "ship")
    assert step(False)[0] != "Заявка на отгрузку"


def test_the_shelf_counts_only_the_kbs_in_the_order_and_never_below_zero():
    def good(item, accepted, picked):
        return SimpleNamespace(item_index=item, accepted=Decimal(accepted), shipped=Decimal(picked), sent=Decimal(0))
    kitset = _kitset("40", "40")
    assert project_now.waiting_to_pack(kitset, [good("КБ1", "22", "20"), good("КБ2", "5", "9"), good("КБ9", "7", "0")]) == Decimal("2")
