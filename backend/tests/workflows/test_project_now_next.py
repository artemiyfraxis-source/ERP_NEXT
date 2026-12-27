"""«Дальше» и «Комплектация» по одним фактам (PRJ-08, обход 17.12.2026): ТК не готова — «Выпустить ТК» и на этапе
«В работе» (как в «Сроках проектов»); без заявки этап не говорит «набрана»."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.modules.fulfillment.domain import item_index_key
from app.modules.production.plan import KitStage, ProjectStage
from app.modules.production.qc_pieces import BoxRejectCounts
from app.modules.techcards.kitsets import KitAssembly, KitComponent
from app.workflows import project_now
from app.workflows.project_deadlines_api import blocking_step, blocking_steps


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


# ── «Дальше»: одна таблица случаев на сервер и на кнопки карточки (`ProjectCardView.test.tsx`) ─────────────────────────────


def _table(name):
    return json.loads((Path(__file__).parents[3] / f"frontend/src/{name}.cases.json").read_text(encoding="utf-8"))


NEXT = _table("projectNextStep")


@pytest.mark.parametrize("case", NEXT, ids=[case["name"] for case in NEXT])
def test_the_next_step_names_what_holds_the_project(case):
    facts = {name: Decimal(case[name]) for name in ("ordered", "made", "shipped")}
    steps = project_now.next_actions(
        case["stage"], terminal=False, tc_ready=case["tc_ready"], kit_picked=case["kit_picked"], **facts,
        no_run=case["no_run"], remainder=case["remainder"], make_rest=case.get("make_rest", False), to_send=case["to_send"],
        to_ship=case["shelf"] > 0,
    )
    assert [list(step) for step in steps] == case["steps"]
    assert {place for _text, place in steps} <= set(project_now.STEP_PLACES)


@pytest.mark.parametrize("case", [case for case in NEXT if case["shelf"]], ids=lambda case: case["name"])
def test_the_list_says_how_many_to_ship_instead_of_the_button_words(case):
    """Список проектов кнопки не знает: там «Отгрузить N шт» ссылкой, как и было."""
    facts = {name: Decimal(case[name]) for name in ("ordered", "made", "shipped")}
    text, _place = project_now.next_action(case["stage"], terminal=False, tc_ready=case["tc_ready"], kit_picked=case["kit_picked"],
                                           to_send=case["to_send"], no_run=case["no_run"], remainder=case["remainder"],
                                           make_rest=case.get("make_rest", False), **facts)
    words = [step[0] for step in case["steps"]]
    assert text == (f"Отгрузить {facts['made'] - facts['shipped']} шт" if words == ["Заявка на отгрузку"] else " · ".join(words))


@pytest.mark.parametrize("case", [case for case in NEXT if "kbs" in case], ids=lambda case: case["name"])
def test_the_run_of_the_project_is_whole_only_when_every_kb_has_one(case):
    """Числа случая — из самих КБ; «всё уехало» и «всё на складе ГП» без тиража одной из них сказать нельзя, снятая не в счёт."""
    live = [SimpleNamespace(index=kb["index"], run=Decimal(kb["run"])) for kb in case["kbs"] if not kb["excluded"]]
    goods = [SimpleNamespace(project="801К.1", item_index=kb["index"], accepted=Decimal(kb["accepted"]), shipped=Decimal(kb["sent"]),
                             sent=Decimal(kb["sent"])) for kb in case["kbs"]]
    facts = _facts(SimpleNamespace(project="801К.1", live_assemblies=live), goods)
    assert [project_now._number(value) for value in (facts.ordered, facts.made, facts.shipped)] == [case["ordered"], case["made"], case["shipped"]]
    assert list(facts.no_run) == case["no_run"]
    closes = ["Закрыть проект", "close"] in case["steps"]
    assert (facts.all_shipped, facts.work_over("Готово"), facts.work_days_left is None) == (closes, closes, closes)


@pytest.mark.parametrize("case", [case for case in NEXT if any("pieces" in kb for kb in case.get("kbs", ()))], ids=lambda case: case["name"])
def test_the_rest_of_the_run_follows_the_pieces_of_each_kb(case):
    """Списанному от ОТК ничего не нужно; ждущее решения, на доработке и проверенное, но не принятое, — нужно."""
    live = [SimpleNamespace(index=kb["index"], run=Decimal(kb["run"])) for kb in case["kbs"]]
    goods = [SimpleNamespace(project="801К.1", item_index=kb["index"], accepted=Decimal(kb["accepted"]), shipped=Decimal(kb["sent"]),
                             sent=Decimal(kb["sent"])) for kb in case["kbs"]]
    stage = ProjectStage(case["stage"], tuple(KitStage(kb["index"], case["stage"]) for kb in case["kbs"]))
    pieces = {item_index_key(kb["index"]): project_now.KbPieces(**{name: Decimal(value) for name, value in kb["pieces"].items()}) for kb in case["kbs"]}
    rest = project_now.rest_of_run(_facts(SimpleNamespace(project="801К.1", live_assemblies=live), goods), stage, lambda: pieces)
    assert (rest.get("remainder", False), rest.get("make_rest", False)) == (case["remainder"], case["make_rest"])


def test_many_kbs_without_a_run_do_not_stretch_the_line():
    names = [f"КБ{number}" for number in range(2, 7)]
    assert project_now.next_step("Новый", terminal=False, tc_ready=True, kit_picked=True, ordered=Decimal(7), made=Decimal(7),
                                 shipped=Decimal(7), no_run=names) == "Задать тираж КБ2, КБ3, КБ4 и ещё 2"


# ── «Остаток N: доделать или закрыть» — по каждой КБ и только когда сдавать больше нечего ─────────────────────────────────


@pytest.mark.parametrize(("stage", "kbs", "handed", "expected"), [
    # (тираж, принято, уехало, этап КБ) каждой КБ; сдано цехом / проверено ОТК по КБ
    ("Готово", [(90, 80, 80, "Готово")], {}, True),
    ("Готово", [(90, 80, 80, "Готово")], {"КБ1": 80}, True),
    ("Готово", [(60, 60, 60, "Отгружено"), (70, 50, 50, "Готово")], {}, True),
    # Сдано или проверено больше принятого — это шаг ОТК или приёмки.
    ("Готово", [(70, 50, 50, "Готово")], {"КБ1": 70}, False),
    ("Готово", [(60, 60, 60, "Отгружено"), (70, 50, 50, "Готово")], {"КБ2": 51}, False),
    ("ОТК", [(70, 50, 50, "ОТК")], {"КБ1": 70}, False),
    ("ОТК пройден", [(70, 50, 50, "ОТК пройден")], {}, False),
    ("Готово", [(10, 10, 10, "Отгружено"), (70, 50, 50, "ОТК пройден"), (5, 1, 1, "Готово")], {}, False),
    # КБ1 уехала вся, КБ2 «Готово» руками и на склад не сдана ни разу.
    ("Готово", [(60, 60, 60, "Отгружено"), (40, 0, 0, "Готово")], {}, False),
    # Принятое ещё не всё уехало — отстающей или соседней КБ.
    ("Готово", [(70, 50, 30, "Готово")], {}, False),
    ("Готово", [(60, 60, 0, "Принято складом"), (70, 50, 50, "Готово")], {}, False),
    ("В работе", [(70, 50, 50, "В работе")], {}, False),
    ("Упаковано", [(70, 50, 50, "Упаковано")], {}, False),
    ("Готово", [(70, 70, 70, "Готово")], {}, False),
])
def test_the_remainder_is_a_choice_only_when_nothing_more_was_handed_in(stage, kbs, handed, expected):
    names = [f"КБ{number}" for number in range(1, len(kbs) + 1)]
    facts = _facts(_kitset(*(str(run) for run, *_rest in kbs)), [
        SimpleNamespace(project="801К.1", item_index=name, accepted=Decimal(accepted), shipped=Decimal(sent), sent=Decimal(sent))
        for name, (_run, accepted, sent, _stage) in zip(names, kbs)])
    ladder = ProjectStage(stage, tuple(KitStage(name, kb[3], manual=True) for name, kb in zip(names, kbs)))
    pieces = {item_index_key(name): project_now.KbPieces(handed=Decimal(value)) for name, value in handed.items()}
    assert project_now.rest_of_run(facts, ladder, lambda: pieces).get("remainder", False) is expected


def test_pieces_given_from_stock_do_not_hide_what_the_shop_handed_in():
    """Из 50 принятых 30 передали из запаса: цех сдал 25 — пять ждут ОТК или приёмки."""
    good = SimpleNamespace(project="801К.1", item_index="КБ1", accepted=Decimal(50), shipped=Decimal(50), sent=Decimal(50), transferred=Decimal(30))
    facts = _facts(_kitset("70"), [good])
    stage = ProjectStage("Готово", (KitStage("КБ1", "Готово", manual=True),))
    for handed, open_ in ((25, False), (20, True)):
        pieces = {item_index_key("КБ1"): project_now.KbPieces(handed=Decimal(handed))}
        assert project_now.rest_of_run(facts, stage, lambda: pieces).get("remainder", False) is open_


def test_the_shop_is_read_only_for_a_run_that_waits_for_quality_control():
    def read():
        raise AssertionError("читать нечего")
    for status in ("Новый", "В работе", "Принято складом", "Упаковано", "Отгружено"):
        assert project_now.rest_of_run(_facts(_kitset("70"), [_good("30")]), ProjectStage(status, ()), read) == {}
    assert project_now.rest_of_run(_facts(_kitset("70"), [_good("70")]), ProjectStage("Готово", ()), read) == {}


def test_handed_in_takes_the_largest_of_the_shop_the_boxes_and_the_manual_quantities():
    from app.modules.production.plan import KbProgress
    from app.modules.production.traceability import BoxStatus
    final = SimpleNamespace(id="op")
    task = SimpleNamespace(id="t", number="ПЗ-1", item="КБ1", quantity=70, status=SimpleNamespace(value="Запущено"), final_operation=final)
    box = SimpleNamespace(id="b", task_id="t", operation_id="op", status=BoxStatus.OPERATOR_CLOSED, quantity=20)
    kit = KitStage("КБ1", "Готово", progress=KbProgress(run=70, started=70, done=60, qc=55))
    delivered = {"801К.1|1": SimpleNamespace(item_index="КБ1", delivered=Decimal(50), tasks=(SimpleNamespace(number="ПЗ-1", delivered=Decimal(50)),))}

    def count(**facts):
        values = {"tasks": [task], "delivered": {}, "boxes": [box], "rejects": {}, **facts}
        return project_now.shop_pieces(values.pop("stage", ProjectStage("Готово", ())), **values)[item_index_key("КБ1")]
    found = [count(), count(delivered=delivered), count(delivered=delivered, stage=ProjectStage("Готово", (kit,)))]
    assert [(own.handed, own.in_work) for own in found] == [(20, 50), (50, 20), (60, 20)]
    closed = SimpleNamespace(**{**vars(task), "status": SimpleNamespace(value="Выполнено")})
    assert count(tasks=[closed]).in_work == 0  # закрытое с недостачей замену не делает: её запускают новым заданием
    # Брак коробки: списанное (и «как есть» старых решений) — одно, ждущее решения и доработка — другое.
    own = count(rejects={"t": BoxRejectCounts(pending=1, rework=2, rechecking=3, use_as_is=1, scrapped=4, conceded=5)})
    assert (own.written_off, own.undecided) == (5, 6)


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


# ── «Сроки проектов»: чей шаг ────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("words", "facts", "expected"), [
    # Отправка на комплектацию и выпуск ТК идут параллельно: у каждого шага свой человек.
    (["Отправить на комплектацию", "Выпустить ТК"], {"no_etk": True}, [("Отправить на комплектацию", "менеджер", "project"), ("Выпустить ТК", "технолог", "techcards")]),
    (["Отправить на комплектацию", "Выпустить ТК"], {}, [("Отправить на комплектацию", "менеджер", "project"), ("Выпустить ТК", "технолог", "techcards")]),
    (["Отправить на комплектацию"], {"no_etk": True}, [("Отправить на комплектацию", "менеджер", "project"), ("Выпустить ТК", "технолог", "techcards")]),
    (["Отправить на комплектацию"], {}, [("Отправить на комплектацию", "менеджер", "project")]),
    (["Отправить на комплектацию", "Изготовить 34 шт"], {"unassigned": 2}, [("Отправить на комплектацию", "менеджер", "project"), ("Распределить 2 ПФ", "мастер", "plan")]),
    (["Отправить на комплектацию", "Выпустить ТК"], {"blocker": "СТОП"}, [("Проект на СТОП", "менеджер", "project")]),
    # Отгруженный — закрыть, что бы ни оставалось незаполненным; «Остаток» — после норм, ЭТК и раздачи ПФ.
    (["Закрыть проект"], {"no_etk": True, "unknown_operations": 3, "unassigned": 2}, [("Закрыть проект", "менеджер", "project")]),
    (["Остаток 10: доделать или закрыть"], {"unknown_operations": 3}, [("Задать нормы времени: 3 оп.", "технолог", "techcards")]),
    (["Остаток 10: доделать или закрыть"], {"no_etk": True}, [("Выпустить ТК", "технолог", "techcards")]),
    (["Остаток 10: доделать или закрыть"], {"unassigned": 2}, [("Распределить 2 ПФ", "мастер", "plan")]),
    (["Остаток 10: доделать или закрыть"], {}, [("Остаток 10: доделать или закрыть", "менеджер", "project")]),
    (["Отгрузить 30 шт"], {}, [("Отгрузить 30 шт", "менеджер", "project")]),
    # Весь тираж на складе ГП — слово списка; пока цех делает остальное, его шаги впереди.
    (["Отгрузить 30 шт"], {"no_etk": True, "unassigned": 2, "all_made": True}, [("Отгрузить 30 шт", "менеджер", "project")]),
    (["Отгрузить 30 шт"], {"no_etk": True}, [("Выпустить ТК", "технолог", "techcards")]),
    (["Задать тираж КБ2", "Выпустить ТК"], {}, [("Задать тираж КБ2", "менеджер", "project"), ("Выпустить ТК", "технолог", "techcards")]),
    ([], {}, []),
])
def test_every_step_of_the_deadlines_screen_has_its_owner(words, facts, expected):
    values = {"blocker": "", "blocker_text": "", "unknown_operations": 0, "no_etk": False, "unassigned": 0, **facts}
    assert [(step.text, step.owner, step.place) for step in blocking_steps(words, **values)] == expected


@pytest.mark.parametrize(("stage", "terminal", "all_shipped", "over"), [
    ("Готово", False, True, True), ("Готово", False, False, False), ("Отгружено", False, False, True), ("Отменён", False, False, True),
    ("В работе", True, False, True),
])
def test_one_rule_says_there_is_no_more_work(stage, terminal, all_shipped, over):
    assert project_now.work_over(stage, terminal=terminal, all_shipped=all_shipped) is over


# ── «Можно отправить на комплектацию»: сервер и экран ────────────────────────────────────────────────────────────────────


CASES = _table("sendToKitting")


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


def test_the_shelf_counts_only_the_kbs_in_the_order_and_never_below_zero():
    def good(item, accepted, picked):
        return SimpleNamespace(item_index=item, accepted=Decimal(accepted), shipped=Decimal(picked), sent=Decimal(0))
    kitset = _kitset("40", "40")
    assert project_now.waiting_to_pack(kitset, [good("КБ1", "22", "20"), good("КБ2", "5", "9"), good("КБ9", "7", "0")]) == Decimal("2")
