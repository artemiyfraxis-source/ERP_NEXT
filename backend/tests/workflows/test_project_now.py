"""«Проекты» таблицей (UX 09.12.2026): факты строки списка — срок, рабочие дни, изготовлено / отгружено, приход."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.modules.production.plan import KIT_STAGES, PROJECT_TERMINALS, SupplySummary
from app.modules.fulfillment.domain import item_index_key
from app.workflows import project_now


def _kitset(project, *runs):
    assemblies = [SimpleNamespace(index=f"КБ{number}", run=Decimal(run)) for number, run in enumerate(runs, start=1)]
    return SimpleNamespace(project=project, assemblies=assemblies, live_assemblies=assemblies)


def _good(project, accepted, sent, item="КБ2"):
    return SimpleNamespace(project=project, item_index=item, accepted=Decimal(accepted), sent=Decimal(sent))


def test_made_is_accepted_into_finished_goods_and_shipped_is_what_left_the_plant():
    facts = project_now.project_facts(
        [_kitset("614К.1", "100", "40")], events=(), snapshots=(), cards=(),
        goods=[_good("614К.1", "40", "20"), _good("708К.2", "5", "5")], today=date(2026, 12, 10),
    )["614К.1"]
    assert (facts.ordered, facts.made, facts.shipped) == (Decimal("140"), Decimal("40"), Decimal("20"))
    assert facts.payload()["ordered"] == "140" and facts.payload()["made"] == "40"


def test_deadline_from_the_registry_counts_shop_work_days_and_skips_holidays():
    snapshot = SimpleNamespace(project="713К.4", deadline=date(2026, 12, 25), terminal=False, status="")
    facts = project_now.project_facts(
        [_kitset("713К.4", "25")], events=(), snapshots=[snapshot], cards=(), goods=(), today=date(2026, 12, 10),
        holidays=frozenset({date(2026, 12, 24)}),
    )["713К.4"]
    # 11.12, 14–18.12, 21–23.12 и 25.12 — 10 рабочих дней (24.12 — праздник цеха).
    assert (facts.deadline, facts.work_days_left, facts.terminal) == (date(2026, 12, 25), 10, False)


def test_parts_arrival_shows_only_while_something_is_still_missing():
    waiting = SupplySummary(total=3, stock=1, eta="29.12.2026")
    done = SupplySummary(total=3, stock=3, eta="20.12.2026")
    facts = project_now.project_facts(
        [_kitset("614К.1", "1"), _kitset("708К.2", "1")], events=(), snapshots=(), cards=(), goods=(), today=date(2026, 12, 10),
        supply={"614К.1": waiting, "708К.2": done},
    )
    assert facts["614К.1"].kit_eta == date(2026, 12, 29)
    assert facts["708К.2"].kit_eta is None


def test_a_cancelled_registry_project_is_terminal():
    snapshot = SimpleNamespace(project="500К.1", deadline=None, terminal=True, status="Отменён")
    facts = project_now.project_facts(
        [_kitset("500К.1", "1")], events=(), snapshots=[snapshot], cards=(), goods=(), today=date(2026, 12, 10),
    )["500К.1"]
    assert facts.terminal is True and facts.work_days_left is None


def test_made_and_shipped_count_only_the_kitset_kb_and_never_above_their_run():
    """Ревью #1330: ГП КБ вне набора и сверх тиража (передача из запаса) не делают «Сделано» больше «Тиража»."""
    kitset = _kitset("614К.1", "10", "5")
    goods = [_good("614К.1", "12", "12", "КБ1"), _good("614К.1", "3", "0", "КБ2"), _good("614К.1", "7", "7", "КБ9")]
    assert project_now.made_and_shipped(kitset, goods) == (Decimal("15"), Decimal("13"), Decimal("10"))


EXPECTED_STEPS = {
    "Новый": "Выпустить ТК", "В работе": "Изготовить 6 шт", "Готово": "Сдать в ОТК", "ОТК": "Проверить в ОТК",
    "ОТК пройден": "Принять на склад ГП", "Принято складом": "Отгрузить 4 шт", "Упаковано": "Отгрузить 4 шт", "Отгружено": "",
}


@pytest.mark.parametrize("stage", [*KIT_STAGES, *PROJECT_TERMINALS])
def test_next_step_follows_every_stage_of_the_ladder(stage):
    """«Дальше» по этапу (ревью #1330): сделано 100 из 100, коробки в ОТК — это «Проверить в ОТК», а не «Изготовить»."""
    step = project_now.next_step(stage, terminal=stage in PROJECT_TERMINALS, tc_ready=stage != "Новый", kit_picked=False,
                                 ordered=Decimal("10"), made=Decimal("4"), shipped=Decimal("0"))
    assert step == EXPECTED_STEPS.get(stage, "")
    assert set(EXPECTED_STEPS) == set(KIT_STAGES)


def test_a_new_project_asks_for_the_techcard_then_the_kit_then_the_launch():
    def step(tc, kit):
        return project_now.next_step("Новый", terminal=False, tc_ready=tc, kit_picked=kit, ordered=Decimal("10"), made=Decimal("0"), shipped=Decimal("0"))
    assert (step(False, False), step(True, False), step(True, True)) == ("Выпустить ТК", "Набрать комплект", "Запустить в цех")


EXPECTED_PLACES = {
    "Новый": "tc", "В работе": "shop", "Готово": "shop", "ОТК": "qc", "ОТК пройден": "stock",
    "Принято складом": "stock", "Упаковано": "stock", "Отгружено": "",
}


@pytest.mark.parametrize("stage", [*KIT_STAGES, *PROJECT_TERMINALS])
def test_every_next_step_names_the_place_where_it_is_done(stage):
    """Действие строки живёт в строке: у каждого шага — место, где он делается (экран открывает его по праву читателя)."""
    text, place = project_now.next_action(stage, terminal=stage in PROJECT_TERMINALS, tc_ready=stage != "Новый",
                                          kit_picked=False, ordered=Decimal("10"), made=Decimal("4"), shipped=Decimal("0"))
    assert (text, place) == (EXPECTED_STEPS.get(stage, ""), EXPECTED_PLACES.get(stage, ""))
    assert place in (*project_now.STEP_PLACES, "")


def test_a_new_project_with_the_techcard_goes_to_kitting_then_to_the_shop():
    def action(kit):
        return project_now.next_action("Новый", terminal=False, tc_ready=True, kit_picked=kit, ordered=Decimal("10"), made=Decimal("0"), shipped=Decimal("0"))
    assert (action(False), action(True)) == (("Набрать комплект", "kit"), ("Запустить в цех", "shop"))


def _request(status, closed=None):
    return SimpleNamespace(status=SimpleNamespace(value=status), remainder_closed=closed, number="REQ.26.0000001")


def test_the_kit_column_speaks_the_ladder_word_and_a_closed_remainder_is_not_issued():
    """Одно состояние — одно слово (§5): набрана ли КБ, решает лестница этапов (чип шапки «КБ набрана»); комплект,
    у которого закрыли остаток, выдан не весь — не «выдан» и не «набран» (лестница считает его КБ не набранной)."""
    closed = SimpleNamespace(kb_quantity=20, by="Кладовщик", at=None, reason="нет на складе")
    assert project_now.kit_word(None, picked=False) == "не отправлена"
    assert project_now.kit_word(None, picked=True) == "набрана"
    assert project_now.kit_word(_request("Новая"), picked=False) == "отправлена"
    assert project_now.kit_word(_request("Недоукомплектован"), picked=False) == "набирается"
    assert project_now.kit_word(_request("КБ Выдана"), picked=True) == "набрана"
    for status in ("КБ Выдана", "Готово", "Выдана частично"):
        assert project_now.kit_word(_request(status, closed), picked=True) == "остаток закрыт"


def test_kb_rows_take_the_kit_word_from_the_ladder():
    assemblies = [
        SimpleNamespace(index="КБ1", name="Жгут", run=Decimal("100")),
        SimpleNamespace(index="КБ2", name="Жгут", run=Decimal("40")),
    ]
    kitset = SimpleNamespace(project="614К.1", assemblies=assemblies, live_assemblies=assemblies)
    rows = project_now.kb_rows(kitset, rights=project_now.NowRights(kitting=True), kit_picked={item_index_key("КБ1"): True})
    assert [row.kit for row in rows] == ["набрана", "не отправлена"]


def test_a_manual_kit_mark_wins_in_the_row_too_and_the_closed_remainder_stays_in_the_tooltip():
    """Ревью #1343: ручная «КБ набрана» и заявка с закрытым остатком — чип шапки «КБ набрана», строка — «набрана ·
    отмечено вручную» (не «остаток закрыт»); закрытый остаток остаётся подсказкой."""
    closed = SimpleNamespace(kb_quantity=20, by="Кладовщик", at=None, reason="нет на складе")
    assemblies = [SimpleNamespace(index="КБ1", name="Жгут", run=Decimal("20"))]
    kitset = SimpleNamespace(project="614К.1", assemblies=assemblies, live_assemblies=assemblies)
    row = project_now.kb_rows(kitset, rights=project_now.NowRights(kitting=True), kit_manual=True,
                              kit_requests={item_index_key("КБ1"): _request("КБ Выдана", closed)})[0]
    assert (row.kit, row.kit_note) == ("набрана · отмечено вручную", "Комплект выдан не полностью — остаток закрыт")
    auto = project_now.kb_rows(kitset, rights=project_now.NowRights(kitting=True),
                               kit_requests={item_index_key("КБ1"): _request("КБ Выдана", closed)})[0]
    assert (auto.kit, auto.payload()["kit_note"]) == ("остаток закрыт", "Комплект выдан не полностью — остаток закрыт")
