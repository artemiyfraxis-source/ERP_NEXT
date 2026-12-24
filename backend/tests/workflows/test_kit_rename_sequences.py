"""Партия, набранная под красный провод, не оказывается под именем синего — ни при какой последовательности правок состава
(ревью #1674). Имя в заявке меняет только сама правка одной строки, когда спутать её не с чем; пересчёт сверяет позиции по
артикулу и имени, как до этого правила. Каждый тест в конце называет, какая партия под каким именем лежит."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
import json
import os
from pathlib import Path

import pytest

from app.modules.fulfillment.application import VersionedFulfillmentCommand, return_to_kitting
from app.modules.fulfillment.domain import FulfillmentKind, FulfillmentStatus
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
    """После сдвига «Синий» в составе — уже первая строка, а в заявке под этим именем партия второй. Все условия самой
    правки выполнены (одна строка, имя одно, нового в заявке нет) — выдаёт сдвиг то, что имена разошлись ещё до неё."""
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
    «Синий». По именам этого не видно — заявка помнит, что за артикулом уже не успела, и дальше его не переименовывает."""
    kit = two_wires(sessions, shelf=state == "на полке")
    if state == "отменена":
        now_ = stored(sessions, kit)
        put(sessions, replace(now_, status=FulfillmentStatus.CANCELLED, version=now_.version + 1))
    if at_once:
        edit(sessions, (0, {"name": BLUE}), (1, {"name": RED}))
    else:
        name(sessions, 0, BLUE), name(sessions, 1, RED)
    if state == "на полке":
        off_shelf(sessions, kit)
    if state == "отменена":  # вернули вместе с партиями
        now_ = stored(sessions, kit)
        put(sessions, replace(now_, status=FulfillmentStatus.UNDERFILLED, version=now_.version + 1))
    assert name(sessions, pos, PINK) == [SEVERAL]
    assert by_lot(sessions, kit) == PICKED and events(sessions) == []
    kept = events(sessions, "fulfillment.names_kept")
    assert [event.details["article"] for event in kept] == [WIRE]  # одна запись на заявку и артикул


def test_an_extra_made_of_the_kits_lines_remembers_what_the_kit_did_not_follow(sessions):  # noqa: F811
    """«Выдать набранное» переносит строки в довыдачу как есть: имена и партии те же, память о них — у основной заявки."""
    kit = two_wires(sessions)
    name(sessions, 0, BLUE), name(sessions, 1, RED)
    now_ = stored(sessions, kit)
    extra = request(line(WIRE, "x", "1"), number=2, kind=FulfillmentKind.EXTRA)
    put(sessions, replace(now_, lines=(line("XHP-4", "Колодка", "20"),), status=FulfillmentStatus.DONE, version=now_.version + 1))
    put(sessions, replace(extra, lines=now_.lines, status=FulfillmentStatus.UNDERFILLED))
    name(sessions, 0, PINK)
    assert by_lot(sessions, extra) == PICKED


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
CELLS = [(rows, change, state) for rows in ROWS for change in EDITS for state in STATES]
# Чем кончается пересчёт у `resized` из main на том же входе (снято кодом main a90a15830, ключ — ячейка).
AS_MAIN = Path(__file__).parent / "fixtures" / "kit_rename_recount_as_main.json"


def expected_names(rows: str, change: str, state: str) -> list[str]:
    """Имена строк заявки после правок, до пересчёта: переименована или как была."""
    before = [RED] if rows != "две" else [RED, BLUE]
    if state == "на полке" or change == "удалена и добавлена":
        return before
    if rows == "одна":  # спутать не с чем
        return [list(EDITS[change][-1].values())[-1]]  # каждая правка доходит
    return [GREEN, *before[1:]] if change == "новое имя" else before


def shown(kit) -> list[str]:
    return [f"{item.name} {item.requirement.normalize():f} "
            + ("выдано" if item.issued else item.lot.grn if item.lot else "ждёт") for item in kit.lines]


@pytest.mark.parametrize(("rows", "change", "state"), CELLS)
def test_every_edit_of_every_position(sessions, rows, change, state):  # noqa: F811
    wires = [part(WIRE, value, per="0" if rows == "с нулевой" and pos else "2") for pos, value in enumerate(ROWS[rows])]
    card(sessions, *wires, part("XHP-4", "Колодка"))
    mine = [line(WIRE, value, "20") for value in ROWS[rows][:2 if rows == "две" else 1]]
    kit = request(*mine, line("XHP-4", "Колодка", "20"))
    if state == "выдана":
        issued = replace(mine[0], issued=Decimal("20"), off_book=True)
        kit = replace(kit, lines=(issued, *kit.lines[1:]), status=FulfillmentStatus.UNDERFILLED)
    put(sessions, kit)
    for item, grn in zip(mine, (A, B)):
        if state != "ждёт" and not (state == "выдана" and item is mine[0]):
            stock = lot("20", grn)
            put(sessions, stock)
            bound(sessions, kit, item.name, stock)
    if state == "на полке":
        to_shelf(sessions, kit)
    before = stored(sessions, kit)

    if change == "удалена и добавлена":
        with techcards(sessions)() as uow:  # как «Обновить из расчёта»: строки нет, вместо неё другая
            now_ = uow.kitsets.get(PROJECT)
            kb = now_.assemblies[0]
            uow.kitsets.save(replace(now_, version=now_.version + 1, assemblies=(
                replace(kb, components=(*kb.components[1:], part(WIRE, GREEN))),)))
            uow.commit()
    for step in EDITS[change]:
        cells = {pos if pos < len(wires) else 0: value for pos, value in step.items()}
        edit(sessions, *((pos, {"name": value}) for pos, value in cells.items()))

    after = stored(sessions, kit)
    expected = expected_names(rows, change, state)
    assert [item.name for item in after.lines] == [*expected, "Колодка"]
    assert [replace(item, name="") for item in after.lines] == [replace(item, name="") for item in before.lines]
    assert after.status is before.status
    if expected == [item.name for item in mine] and len(events(sessions)) == 0:
        assert after == before  # не переименована — ни версии, ни записи

    if state == "на полке":
        assert "на полке выдачи" in change_run(sessions, "10").kit_error
        off_shelf(sessions, kit)
    held = {item.id: item.name for item in stored(sessions, kit).lines if not item.waiting}
    problem = change_run(sessions, "10").kit_error
    final = stored(sessions, kit)
    result = "отказ" if refused_text(problem) else shown(final)
    if os.environ.get("KIT_RENAME_RECOUNTS"):  # снять вход для кода main: см. AS_MAIN
        dump(sessions, after, f"{rows} | {change} | {state}", result)
        return
    assert (problem == "") is (result != "отказ")
    assert {item.id: item.name for item in final.lines if item.id in held} == held  # пересчёт имён партий не трогает
    assert result == json.loads(AS_MAIN.read_text(encoding="utf-8"))[f"{rows} | {change} | {state}"]


def refused_text(problem: str) -> bool:
    return "сначала снимите ГРН" in problem


def dump(sessions, kit, cell: str, result) -> None:  # noqa: F811
    from app.modules.techcards.kitsets import issue_tasks

    with techcards(sessions)() as uow:
        (task,) = issue_tasks(uow.kitsets.get(PROJECT), set())
    with open(os.environ["KIT_RENAME_RECOUNTS"], "a", encoding="utf-8") as out:
        out.write(json.dumps({
            "cell": cell, "result": result,
            "needs": [[item.article, item.name, item.unit, str(item.need)] for item in task.items],
            "lines": [[item.article, item.name, str(item.requirement), str(item.issued), item.off_book,
                       item.lot.grn if item.lot else ""] for item in kit.lines],
        }, ensure_ascii=False) + "\n")
