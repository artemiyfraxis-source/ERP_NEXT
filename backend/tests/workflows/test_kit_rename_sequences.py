"""Партия, набранная под красный провод, не оказывается под именем синего — ни при какой последовательности правок состава
(ревью #1674). Имя в заявке меняет только сама правка строки, и только когда у артикула в КБ эта строка одна; пересчёт
сверяет позиции по артикулу и имени, как до этого правила. Каждый тест в конце называет, какая партия под каким именем лежит."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
import json
import os
from pathlib import Path

import pytest

from app.modules.fulfillment.application import (
    CreateExtraIssueCommand, ExtraIssueLine, VersionedFulfillmentCommand, create_extra_issue, return_to_kitting,
)
from app.modules.fulfillment.domain import FulfillmentStatus
from app.workflows import kitset_reserve
from tests.workflows.test_kit_request_rename import (  # noqa: F401 — sessions: фикстура
    BY, NOW, PROJECT, WIRE, bound, card, change_run, edit, events, fulfillment, line, lot, part, put, request, sessions, stored,
    techcards,
)

RED, BLUE, GREEN, CYAN, PINK = "Красный", "Синий", "Зелёный", "Голубой", "Розовый"
A, B = "FRX.26.0000001", "FRX.26.0000002"


def two_wires(sessions, *, shelf: bool = False):  # noqa: F811
    """Две строки одного артикула, каждая под своей партией: «Красный» — A, «Синий» — B."""
    card(sessions, part(WIRE, RED), part(WIRE, BLUE))
    kit = request(line(WIRE, RED, "20"), line(WIRE, BLUE, "20"))
    lots = lot("20", A), lot("20", B)
    put(sessions, *lots, kit)
    bound(sessions, kit, RED, lots[0])
    bound(sessions, kit, BLUE, lots[1])
    if shelf:
        to_shelf(sessions, kit)
    return kit


def to_shelf(sessions, kit) -> None:  # noqa: F811
    now_ = stored(sessions, kit)
    put(sessions, replace(now_, status=FulfillmentStatus.READY, handout_location="Зона выдачи", version=now_.version + 1))


def off_shelf(sessions, kit) -> None:  # noqa: F811
    return_to_kitting(VersionedFulfillmentCommand(kit.id, stored(sessions, kit).version, BY, NOW), fulfillment(sessions)())


def name(sessions, pos: int, value: str) -> list[str]:  # noqa: F811
    """Правка имени одной строки → причины, по которым заявки остались при своём ("" — переименована)."""
    return [item.reason for item in edit(sessions, (pos, {"name": value}))[3]]


def by_lot(sessions, kit) -> dict[str, str]:  # noqa: F811
    return {item.lot.grn: item.name for item in stored(sessions, kit).lines if item.lot is not None}


PICKED = {A: RED, B: BLUE}
SEVERAL = f"у артикула {WIRE} несколько строк — пересчитайте заявку"


def refused(result) -> bool:
    return "сначала снимите ГРН" in result.kit_error


def test_s1_names_shifted_one_after_another(sessions):  # noqa: F811
    kit = two_wires(sessions)
    assert name(sessions, 0, BLUE) == [SEVERAL] and name(sessions, 1, CYAN) == [SEVERAL]
    assert refused(change_run(sessions, "10"))
    assert by_lot(sessions, kit) == PICKED and events(sessions) == []


def test_s2_one_more_rename_after_the_shift(sessions):  # noqa: F811
    kit = two_wires(sessions)
    name(sessions, 0, BLUE), name(sessions, 1, CYAN)
    assert name(sessions, 1, f"{CYAN} 2") == [SEVERAL]
    assert by_lot(sessions, kit) == PICKED


@pytest.mark.parametrize("shelf", [False, True])
def test_the_row_that_took_the_other_rows_name_is_renamed_again(sessions, shelf):  # noqa: F811
    """После сдвига «Синий» в составе — уже первая строка, а в заявке под этим именем партия второй."""
    kit = two_wires(sessions, shelf=shelf)
    name(sessions, 0, BLUE), name(sessions, 1, CYAN)
    if shelf:
        off_shelf(sessions, kit)
    assert name(sessions, 0, PINK) == [SEVERAL]
    assert by_lot(sessions, kit) == PICKED


@pytest.mark.parametrize("pos", [0, 1])
@pytest.mark.parametrize("state", ["набирается", "на полке", "отменена"])
@pytest.mark.parametrize("at_once", [False, True])
def test_after_a_swap_the_names_agree_and_the_lots_do_not(sessions, pos, state, at_once):  # noqa: F811
    """Имена поменяли местами: в составе и заявке они снова одни и те же, но партия A набрана для первой строки, где теперь
    «Синий». По именам этого не видно — ни по какой строке такого артикула имя в заявку не идёт."""
    kit = two_wires(sessions, shelf=state == "на полке")
    if state == "отменена":
        now_ = stored(sessions, kit)
        put(sessions, replace(now_, status=FulfillmentStatus.CANCELLED, version=now_.version + 1))
    swap(sessions, at_once)
    if state == "на полке":
        off_shelf(sessions, kit)
    if state == "отменена":  # вернули вместе с партиями
        now_ = stored(sessions, kit)
        put(sessions, replace(now_, status=FulfillmentStatus.UNDERFILLED, version=now_.version + 1))
    assert name(sessions, pos, PINK) == [SEVERAL]
    assert by_lot(sessions, kit) == PICKED and events(sessions) == []


def swap(sessions, at_once: bool) -> None:  # noqa: F811
    if at_once:
        edit(sessions, (0, {"name": BLUE}), (1, {"name": RED}))
    else:
        name(sessions, 0, BLUE), name(sessions, 1, RED)


def extra_of(sessions, kit, *names: str):  # noqa: F811
    """«Довыдать…» по закрытой заявке: позиции копируются из неё, какой бы состав ни был сейчас."""
    return create_extra_issue(CreateExtraIssueCommand(
        request_id=kit.id, idempotency_key="extra", reason="брак", actor=BY, now=NOW,
        lines=tuple(ExtraIssueLine(article=WIRE, name=value, unit="шт", quantity=Decimal("20")) for value in names),
    ), fulfillment(sessions)())


@pytest.mark.parametrize("pos", [0, 1])
@pytest.mark.parametrize("at_once", [False, True])
def test_an_extra_issue_of_a_closed_kit_after_a_swap(sessions, pos, at_once):  # noqa: F811
    """Ревью #1674 на 7dc359256: заявка закрыта → имена строк поменяли местами → «Довыдать…» берёт прежние имена → ещё одна
    правка. Партия B, набранная под «Синий» второй строки, оказывалась под именем первой."""
    card(sessions, part(WIRE, RED), part(WIRE, BLUE))
    main = request(line(WIRE, RED, "20"), line(WIRE, BLUE, "20"), status=FulfillmentStatus.DONE)
    lots = lot("20", A), lot("20", B)
    put(sessions, *lots, main)
    swap(sessions, at_once)
    extra = extra_of(sessions, main, RED, BLUE)
    bound(sessions, extra, RED, lots[0])
    bound(sessions, extra, BLUE, lots[1])
    assert name(sessions, pos, PINK) == ["пересчёт по спецификации довыдачу не меняет"]
    assert by_lot(sessions, extra) == PICKED and events(sessions) == []


def test_s3_two_edits_in_one_save(sessions):  # noqa: F811
    kit = two_wires(sessions)
    *_, outcome = edit(sessions, (0, {"name": GREEN}), (1, {"name": RED}))
    assert [item.reason for item in outcome] == [SEVERAL] and by_lot(sessions, kit) == PICKED
    assert refused(change_run(sessions, "10"))
    assert by_lot(sessions, kit) == PICKED


def test_s4_renamed_while_the_kit_is_on_the_shelf(sessions):  # noqa: F811
    kit = two_wires(sessions, shelf=True)
    for pos, value in ((0, GREEN), (1, RED)):
        (why,) = name(sessions, pos, value)
        assert why.startswith("комплект на полке выдачи")
    off_shelf(sessions, kit)
    assert refused(change_run(sessions, "10"))
    assert name(sessions, 1, PINK) == [SEVERAL]  # «Красный» в заявке — партия первой строки
    assert by_lot(sessions, kit) == PICKED


@pytest.mark.parametrize("zero", [False, True])
def test_s5_a_deleted_row_is_not_the_added_one(sessions, zero):  # noqa: F811
    """Строку убрали и добавили другую того же артикула (или включили соседнюю с нулём) — это другая деталь."""
    rows = [part(WIRE, RED, manual=True), *([part(WIRE, BLUE, per="0", manual=True)] if zero else [])]
    card(sessions, *rows, part("XHP-4", "Колодка"))
    kit, stock = request(line(WIRE, RED, "20"), line("XHP-4", "Колодка", "20")), lot("20", A)
    put(sessions, stock, kit)
    bound(sessions, kit, RED, stock)
    kitset_reserve.remove_row(PROJECT, "КБ1", WIRE, BY, NOW, techcards(sessions), fulfillment(sessions))
    if zero:
        edit(sessions, (0, {"per": "2"}))
    else:
        kitset_reserve.add_row(PROJECT, "КБ1", part(WIRE, BLUE), BY, NOW, techcards(sessions), fulfillment(sessions))
    assert refused(change_run(sessions, "10"))
    assert by_lot(sessions, kit) == {A: RED} and events(sessions) == []


@pytest.mark.parametrize("second", ["КБ1А", "КБ1.1"])
def test_two_assemblies_with_one_number_are_one_kit_for_a_request(sessions, second):  # noqa: F811
    """Заявка знает только номер КБ («КБ1»): «КБ1А» и «КБ1.1» — тоже она. Чью строку переименовали, по ней не видно."""
    kitset = card(sessions, part(WIRE, RED))
    with techcards(sessions)() as uow:
        uow.kitsets.save(replace(kitset, version=2, assemblies=(
            kitset.assemblies[0], replace(kitset.assemblies[0], index=second))))
        uow.commit()
    kit, stock = request(line(WIRE, RED, "20")), lot("20", A)
    put(sessions, stock, kit)
    kit = bound(sessions, kit, RED, stock)
    for index in (second, "КБ1"):
        *_, outcome = kitset_reserve.save_rows(
            PROJECT, [{"index": index, "art": WIRE, "pos": 0, "name": BLUE}], BY, NOW, techcards(sessions), fulfillment(sessions))
        assert [(item.reason, item.item_index) for item in outcome] == [
            (f"у КБ1 и {second} один номер — пересчитайте заявку", index)]
    assert stored(sessions, kit) == kit and by_lot(sessions, kit) == {A: RED}


def test_a_row_the_calc_dropped_leaves_its_lot_under_its_own_name(sessions):  # noqa: F811
    """Расчёт убрал одну из двух строк артикула. Раньше оставшаяся получала имя убранной, пересчёт — её партию, и возврат
    имени вёл синий провод под «Красный». Теперь чужого имени она не берёт: какая из двух осталась, не видно — строка из
    расчёта, прежние названы, а партия B остаётся под «Синим», пока её не снимут."""
    from app.modules.techcards.kitsets import CalcKitset
    from app.workflows import project_kitset as flow

    kitset = card(sessions, part(WIRE, RED), part(WIRE, BLUE))
    kit, stock = request(line(WIRE, RED, "20"), line(WIRE, BLUE, "20")), lot("20", B)
    put(sessions, stock, kit)
    bound(sessions, kit, BLUE, stock)
    result = flow.load_kitset(flow.LoadKitsetCommand(
        data=CalcKitset(PROJECT, "АО «Новый»", "", (replace(kitset.assemblies[0], components=(part(WIRE),)),)),
        number=PROJECT, deadline=None, ship={}, actor=BY, now=NOW,
    ), techcards(sessions), None, None)
    assert result.notes == (
        f"КБ1, артикул {WIRE}: в расчёте изменилось число строк — значения взяты из расчёта. Было: «{RED}» на 1 шт 2; "
        f"«{BLUE}» на 1 шт 2. Проверьте и задайте заново.",)
    with techcards(sessions)() as uow:
        assert [row.name for row in uow.kitsets.get(PROJECT).assembly("КБ1").components] == [""]
    before = stored(sessions, kit)
    assert refused(change_run(sessions, "10"))
    edit(sessions, (0, {"name": RED}))
    assert refused(change_run(sessions, "10"))
    assert stored(sessions, kit) == before and by_lot(sessions, kit) == {B: BLUE}


# ── Перебор: строки артикула × правка × состояние позиции ──────────────────────────────────────────────────────────

ROWS = {"одна": (RED,), "две": (RED, BLUE), "с нулевой": (RED, BLUE)}
STATES = ("ждёт", "под ГРН", "выдана", "на полке")
# Правка: шаги (каждый — одно сохранение: место → новое имя); второй строки нет — её шаг достаётся первой.
EDITS = {
    "новое имя": [{0: GREEN}],
    "имя соседа": [{0: BLUE}],
    "обмен в два сохранения": [{0: BLUE}, {1: RED}],
    "обмен и ещё раз первая": [{0: BLUE}, {1: RED}, {0: PINK}],
    "сдвиг в два сохранения": [{0: BLUE}, {1: CYAN}],
    "сдвиг и ещё раз первая": [{0: BLUE}, {1: CYAN}, {0: PINK}],
    "две правки сразу": [{0: GREEN, 1: RED}],
    "удалена и добавлена": [],
}
# Только для одной строки артикула: что было с ней или с заявкой до правки.
ALONE = {
    "имя и обратно": [{0: GREEN}, {0: RED}],
    "вторую строку добавили и убрали": [{0: GREEN}],
    "в заявке два имени": [{0: GREEN}],
    "довыдача после закрытия": [{0: GREEN}],
}
CELLS = [*((rows, change, state) for rows in ROWS for change in EDITS for state in STATES),
         *(("одна", change, state) for change in ALONE for state in STATES)]
# Вход каждой ячейки и чем кончается на нём пересчёт у кода main; как обновить — kit_rename_recount.py рядом.
AS_MAIN = Path(__file__).parent / "fixtures" / "kit_rename_recount_as_main.json"


def expected_names(rows: str, change: str, state: str) -> list[str]:
    """Имена строк артикула в заявке после правок, до пересчёта. Несколько строк — всегда как было."""
    before = [RED, BLUE] if rows == "две" or change == "в заявке два имени" else [RED]
    if rows != "одна" or change in {"удалена и добавлена", "в заявке два имени"} or state == "на полке":
        return before
    return [list({**EDITS, **ALONE}[change][-1].values())[0]]  # каждая правка доходит


def composition(sessions, change) -> None:  # noqa: F811
    """Состав КБ меняет не правка строки, а «Обновить из расчёта»: ``change`` — новый список строк по прежнему."""
    with techcards(sessions)() as uow:
        now_ = uow.kitsets.get(PROJECT)
        kb = now_.assemblies[0]
        uow.kitsets.save(replace(now_, version=now_.version + 1, assemblies=(
            replace(kb, components=tuple(change(kb.components))),)))
        uow.commit()


def shown(kit) -> list[str]:
    return [f"{item.name} {item.requirement.normalize():f} "
            + ("выдано" if item.issued else item.lot.grn if item.lot else "ждёт") for item in kit.lines]


@pytest.mark.parametrize(("rows", "change", "state"), CELLS)
def test_every_edit_of_every_position(sessions, rows, change, state):  # noqa: F811
    wires = [part(WIRE, value, per="0" if rows == "с нулевой" and pos else "2") for pos, value in enumerate(ROWS[rows])]
    card(sessions, *wires, part("XHP-4", "Колодка"))
    held_names = expected_names(rows, change, "на полке")  # с чем заявка начинает
    mine = [line(WIRE, value, "20") for value in held_names]
    kit = request(*mine, line("XHP-4", "Колодка", "20"))
    if change == "довыдача после закрытия":
        put(sessions, replace(kit, status=FulfillmentStatus.DONE))
        kit = extra_of(sessions, kit, RED)
        mine = [item for item in kit.lines if item.article == WIRE]
    if state == "выдана":
        issued = replace(mine[0], issued=Decimal("20"), off_book=True)
        kit = replace(kit, lines=(issued, *kit.lines[1:]), status=FulfillmentStatus.UNDERFILLED, version=kit.version + 1)
    if kit.version != 1 or change != "довыдача после закрытия":
        put(sessions, kit)
    picked = {}
    for item, grn in zip(mine, (A, B)):
        if state != "ждёт" and not (state == "выдана" and item is mine[0]):
            stock = lot("20", grn)
            put(sessions, stock)
            bound(sessions, kit, item.name, stock)
            picked[grn] = item.name
    if state == "на полке":
        to_shelf(sessions, kit)
    before = stored(sessions, kit)

    if change == "удалена и добавлена":
        composition(sessions, lambda old: (*old[1:], part(WIRE, GREEN)))
    if change == "вторую строку добавили и убрали":
        composition(sessions, lambda old: (*old, part(WIRE, BLUE)))
        composition(sessions, lambda old: old[:-1])
    said = []
    for step in {**EDITS, **ALONE}[change]:
        cells: dict[int, str] = {}
        for pos, value in step.items():
            cells.setdefault(pos if pos < len(wires) else 0, value)
        *_, outcome = edit(sessions, *((pos, {"name": value}) for pos, value in cells.items()))
        said.append([item.reason for item in outcome])

    after = stored(sessions, kit)
    expected = expected_names(rows, change, state)
    others = [item.name for item in before.lines if item.article != WIRE]
    assert [item.name for item in after.lines] == [*expected, *others]
    assert [replace(item, name="") for item in after.lines] == [replace(item, name="") for item in before.lines]
    assert after.status is before.status
    renamed = rows == "одна" and state != "на полке" and change not in {"удалена и добавлена", "в заявке два имени"}
    assert by_lot(sessions, kit) == ({grn: expected[0] for grn in picked} if renamed else picked)
    if renamed:
        assert said == [[""]] * len(said) and len(events(sessions)) == len(said)
    else:
        assert after == before and events(sessions) == []  # ни версии, ни записи
        assert all(reason for reasons in said for reason in reasons) and (not said or said[0])  # и человеку сказано
        if rows != "одна" and state != "на полке" and said:
            assert said[0] == [SEVERAL]

    if change == "довыдача после закрытия":
        assert "уже оформлена довыдача" in change_run(sessions, "10").kit_error  # пересчёт довыдачу не трогает
        assert stored(sessions, kit) == after
        return
    if state == "на полке":
        assert "на полке выдачи" in change_run(sessions, "10").kit_error
        off_shelf(sessions, kit)
    lots, held = by_lot(sessions, kit), {item.id: item.name for item in stored(sessions, kit).lines if not item.waiting}
    asked = recount_input(sessions, stored(sessions, kit))
    problem = change_run(sessions, "10").kit_error
    final = stored(sessions, kit)
    assert (problem == "") is not refused_text(problem)
    assert by_lot(sessions, kit) == lots  # пересчёт имён партий не трогает, выданного — тоже
    assert {item.id: item.name for item in final.lines if item.id in held} == held
    cell = f"{rows} | {change} | {state}"
    if os.environ.get("KIT_RENAME_RECOUNTS"):  # снять входы для кода main
        with open(os.environ["KIT_RENAME_RECOUNTS"], "a", encoding="utf-8") as out:
            out.write(json.dumps({"cell": cell, **asked}, ensure_ascii=False) + "\n")
        return
    result = "отказ" if refused_text(problem) else shown(final)
    assert {**asked, "recount": result} == json.loads(AS_MAIN.read_text(encoding="utf-8"))["cells"][cell]


def refused_text(problem: str) -> bool:
    return "сначала снимите ГРН" in problem


def recount_input(sessions, kit) -> dict:  # noqa: F811
    from app.modules.techcards.kitsets import issue_tasks

    with techcards(sessions)() as uow:
        (task,) = issue_tasks(uow.kitsets.get(PROJECT), set())
    return {
        "needs": [[item.article, item.name, item.unit, str(item.need)] for item in task.items],
        "lines": [[item.article, item.name, f"{item.requirement.normalize():f}", f"{item.issued.normalize():f}", item.off_book,
                   item.lot.grn if item.lot else ""] for item in kit.lines],
    }
