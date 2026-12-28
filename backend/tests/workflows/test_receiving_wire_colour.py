"""«Принять по УПД» lays a hookup wire by its colour (28.12.2026): one article stands for every colour of a mark, so a green
УПД row was ticked onto a black order, and with both on order the colours crossed."""

from __future__ import annotations

from datetime import date
from itertools import permutations
from random import Random
from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy import select

from app.modules.references.core_colors import name_colours
from app.modules.references.domain import TechOperationTab
from app.modules.receiving.infrastructure import ReceivingLineRow
from app.shared.persistence import AuditEventRow
from app.workflows.item_names import ReferenceNames
from app.workflows.receiving_by_upd import Waiting, known_wires, order_colours, propose, row_colours
from app.workflows.wire_names import pair_question, same_mark
from tests.warehouse.test_receipts import stand  # noqa: F401  (fixture)
from tests.workflows.test_receiving_by_upd import (
    BOOK, HEADER, RECOGNISED, _answer, _as, _colourless, _main, _scan, _supplier, _waiting, by_id, line, row,
)

MARK = "НВ-4 600 0,20"


def order(number: int, colour: str, *, mark: str = MARK, article: bool = True, ordered: str = "500", **extra) -> Waiting:
    return Waiting(line(number, article=mark if article else "", name=f"Провод {mark} {colour}".strip(), ordered=ordered, unit="м",
                        arrival=date(2026, 10, number), **extra))


def printed(index: int, colour: str, *, mark: str = MARK, quantity: str = "500", article: bool = True):
    return row(index, mark if article else "", quantity, "м", name=f"Провод {mark} {colour}".strip())


def laid(rows, orders) -> dict[str, tuple[bool, list[int]]]:
    return {name: (item.ticked, [index for index, _ in item.rows]) for name, item in by_id(propose(HEADER, rows, orders, BOOK)).items()}


def test_the_photo_two_colours_on_order_never_cross():
    for first, second in permutations(("черный", "зеленый")):
        orders = [order(1, "чёрный"), order(2, "зелен.")]
        found = laid([printed(0, first), printed(1, second)], orders)
        assert found == {"SM-01": (True, [0 if first == "черный" else 1]), "SM-02": (True, [0 if first == "зеленый" else 1])}


# УПД colour → how it stands to the colours on order
@pytest.mark.parametrize("by_article", [True, False], ids=["article", "name only"])
@pytest.mark.parametrize("printed_article", [True, False], ids=["article in the УПД", "no article in the УПД"])
@pytest.mark.parametrize("on_order", [("черный",), ("черный", "зеленый"), ("зеленый", "черный"), ("",), ("", "черный")])
@pytest.mark.parametrize("said", ["чёрн.", "зелёный", "красный", "", "черный/красный"])
def test_colours_on_order_by_the_colour_of_the_upd(on_order, said, by_article, printed_article):
    orders = [order(number, colour, article=by_article) for number, colour in enumerate(on_order, start=1)]
    upd = printed(0, said, article=printed_article)
    proposal = propose(HEADER, [upd], orders, BOOK)
    [target] = [item for item in proposal.lines if item.rows]  # one row of 500 on one line of 500, never lost
    colour, of_order = row_colours(upd), order_colours(target.candidate.waiting)
    known = [order_colours(item) for item in orders]
    if len(colour) == 1 and colour in known:
        assert target.ticked and of_order == colour
    elif colour == of_order == ():
        assert target.ticked  # neither names a colour: as before
    else:
        assert not target.ticked and pair_question(colour, of_order)
        if len(colour) == 1 and () in known:
            assert of_order == ()  # an order of an unknown colour rather than one of another


def test_a_row_of_another_colour_takes_no_line_from_the_row_of_its_own():
    orders = [order(1, "черный")]
    for rows in ([printed(0, "зеленый"), printed(1, "черный")], [printed(0, "черный"), printed(1, "зеленый")], [printed(0, ""), printed(1, "черный")]):
        proposal = propose(HEADER, rows, orders, BOOK)
        black = next(item.index for item in rows if "черный" in item.name)
        assert laid(rows, orders) == {"SM-01": (True, [black])}
        assert proposal.unmatched == [1 - black]  # left in «Строки УПД» for the storekeeper


def test_the_right_colour_of_another_size_is_no_match():
    orders = [order(1, "черный"), order(2, "зеленый", mark="НВ-4 600 0,35")]
    assert laid([printed(0, "зеленый")], orders) == {"SM-01": (False, [0]), "SM-02": (False, [])}


@pytest.mark.parametrize(("one", "other", "same"), [
    ("НВ-4 600 0,20 черный", "Провод НВ4 600, 0.2 мм2 зеленый, бухта 100 м", True), ("НВ-4 0,20", "НВ-4 0,35", False),
    ("UL1007 22AWG", "Провод UL1007 22 AWG красный", True), ("UL1007 22AWG", "UL1061 22AWG", False), ("НВ-4 0,20", "Провод", None),
])
def test_the_same_mark(one, other, same):
    assert same_mark(one, other) is same


@pytest.mark.parametrize(("in_upd", "in_order", "question"), [  # the window says the same (`colorQuestion`, ReceivingByUpd.test.tsx)
    (("зелёный",), ("зелёный",), ""), (("зелёный",), ("чёрный",), "в УПД — зелёный, в заказе — чёрный — проверьте цвет"),
    ((), ("чёрный",), "в УПД цвет не указан, в заказе — чёрный — проверьте цвет"), (("чёрный",), (), "в УПД — чёрный, в заказе цвет не указан — проверьте цвет"),
    ((), (), ""), (("чёрный", "красный"), ("чёрный", "красный"), "в УПД — чёрный, красный, в заказе — чёрный, красный — проверьте цвет"),
])
def test_the_question_by_the_colours(in_upd, in_order, question):
    assert pair_question(in_upd, in_order) == question


def test_several_orders_of_one_colour_share_the_row_as_before():
    orders = [order(1, "черный", ordered="300"), order(2, "черный", ordered="300"), order(3, "зеленый", ordered="300")]
    proposal = by_id(propose(HEADER, [printed(0, "черный", quantity="600")], orders, BOOK))
    assert [(name, item.ticked, str(item.document_quantity)) for name, item in proposal.items() if item.rows] == [
        ("SM-01", True, "300"), ("SM-02", True, "300")]


def test_any_delivery_of_wires_ticks_only_agreeing_colours_and_one_colour_reads_as_on_main():
    rnd, crossed = Random(1228), 0
    colours = ("черный", "зеленый", "красный", "ж/з", "", "черный/красный")
    for _ in range(1500):
        several = rnd.random() < .7
        palette = colours if several else ("черный",)
        orders = [order(number, rnd.choice(palette), mark=rnd.choice((MARK, "ПВАМ 0,35")), article=rnd.random() < .7, ordered=rnd.choice(("100", "500")))
                  for number in range(1, rnd.randint(1, 5) + 1)]
        rows = [printed(index, rnd.choice(palette), mark=rnd.choice((MARK, "ПВАМ 0,35")), quantity=rnd.choice(("100", "500", "600")), article=rnd.random() < .7)
                for index in range(rnd.randint(1, 5))]
        proposal, before = propose(HEADER, rows, orders, BOOK), _main(HEADER, rows, orders)
        for item in proposal.lines:
            pairs = [(row_colours(rows[index]), order_colours(item.candidate.waiting)) for index, _ in item.rows]
            if item.ticked:
                assert all(one == other and len(one) < 2 for one, other in pairs)
        placed = {index for item in proposal.lines for index, _ in item.rows}
        assert placed | set(proposal.unmatched) == set(range(len(rows))) and not placed & set(proposal.unmatched)
        if several:
            crossed += any(item["ticked"] and any(row_colours(rows[share["index"]]) != name_colours(orders[int(item["line"]["id"][3:]) - 1].line.name)
                                                 for share in item["rows"]) for item in before["lines"])
        else:
            assert _colourless(proposal) == before
    assert crossed > 500  # what main ticked across colours


def test_a_mark_outside_the_series_typed_a_cable_is_told_by_the_base():
    mark = "ПВ-3 0,5"

    def given(colour: str, number: int) -> Waiting:
        return Waiting(line(number, article=mark, name=f"{mark} {colour}", ordered="500", unit="м", arrival=date(2026, 10, number)))
    book = ReferenceNames([SimpleNamespace(tab=TechOperationTab.WIRE, fields={"Марка": mark, "Цвет": colour}) for colour in ("чёрный", "зелёный")])
    rows = [row(0, mark, "500", "м", name=f"{mark} зеленый"), row(1, mark, "500", "м", name=f"{mark} черный")]
    known = known_wires(rows, [given("черный", 1), given("зеленый", 2)], lambda: book)
    assert laid(*known) == {"SM-01": (True, [1]), "SM-02": (True, [0])}
    assert laid(*known_wires(rows[:1], [given("черный", 1)], lambda: book)) == {"SM-01": (False, [0])}


def test_a_delivery_without_a_colour_word_reads_no_base():
    def never():
        raise AssertionError("read")
    known_wires([row(0, name="Разъём XH-2P")], [Waiting(line(1))], never)


def test_other_items_carry_no_colours():
    answer = _answer(propose(HEADER, [row(0, name="Разъём XH-2P белый")], [Waiting(line(1, name="Разъём XH чёрный"))], BOOK))
    assert answer["lines"][0]["ticked"] and not any({"colors", "wire"} & set(part) for part in (*answer["lines"], *answer["rows"]))


# --- the API ------------------------------------------------------------------------------------------------------------


def _wire_order(sessions, number: int, colour: str) -> UUID:
    found = _waiting(sessions, number, article=MARK, order=f"З-{number}", ordered="500")
    with sessions() as session:
        item = session.get(ReceivingLineRow, found)
        item.name, item.item_type, item.unit = f"Провод {MARK} {colour}", "Провод Монтажный", "м"
        session.commit()
    return found


def _accept(client, sessions, line_id, upd_name, **extra):
    lines = [{"grn_category": "PPM", "quality_state": "RELEASED", "quality_basis": "ОТК: годен", "id": str(line_id), "version": 1,
              "document_quantity": "500", "storage_location": "1F4", **extra}]
    if upd_name is not None:
        lines[0]["upd_rows"] = [{"article": MARK, "name": upd_name}]
    return client.post("/api/receiving/upd/accept", json={
        "lines": lines, "document_number": "771", "document_date": "2026-10-20", "warehouse": "ЦАР", "scan_file": _scan(sessions), "recognised": RECOGNISED})


def test_the_server_asks_about_another_colour_and_the_journal_keeps_the_answer(stand):  # noqa: F811
    client, sessions = stand
    _as("edit")
    _supplier(sessions, "ООО «Элитан»", "7801234567", aliases=["Элитан СПб"])
    black = _wire_order(sessions, 1, "черный")
    body = client.post("/api/receiving/upd/proposal", json={"recognised": RECOGNISED, "lines": [
        {"article": MARK, "name": f"Провод {MARK} зеленый", "quantity": "500", "unit": "м"}]}).json()
    assert body["matched"] == 0 and [(item["ticked"], item["colors"], len(item["rows"])) for item in body["lines"]] == [(False, ["чёрный"], 1)]
    assert (body["rows"][0]["colors"], body["rows"][0]["wire"]) == (["зелёный"], True)

    refused = _accept(client, sessions, black, f"Провод {MARK} зеленый")
    assert refused.status_code == 422
    assert refused.json()["detail"] == ("SM-01: в УПД — зелёный, в заказе — чёрный — проверьте цвет. Подтвердите цвет в строке или "
                                        "выберите для строки УПД другую позицию")
    with sessions() as session:
        assert session.get(ReceivingLineRow, black).status == "В пути"  # nothing was taken
    answered = _accept(client, sessions, black, f"Провод {MARK} зеленый", confirm_color=True)
    assert answered.status_code == 200, answered.text
    with sessions() as session:
        event = next(item for item in session.scalars(select(AuditEventRow)) if item.event_type == "receiving.delivery_accepted")
    assert event.details["lines"][0]["wire_colour"] == {
        "question": "в УПД — зелёный, в заказе — чёрный — проверьте цвет", "name": f"Провод {MARK} черный", "document": f"Провод {MARK} зеленый"}


@pytest.mark.parametrize("upd_name", [f"Провод {MARK} чёрн.", None])
def test_an_agreeing_colour_and_a_window_of_the_old_version_are_not_asked(stand, upd_name):  # noqa: F811
    client, sessions = stand
    _as("edit")
    _supplier(sessions, "ООО «Элитан»", "7801234567", aliases=["Элитан СПб"])
    answered = _accept(client, sessions, _wire_order(sessions, 1, "черный"), upd_name)
    assert answered.status_code == 200, answered.text
    with sessions() as session:
        event = next(item for item in session.scalars(select(AuditEventRow)) if item.event_type == "receiving.delivery_accepted")
    assert "wire_colour" not in event.details["lines"][0]
