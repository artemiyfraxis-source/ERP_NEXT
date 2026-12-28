"""«Принять по УПД» lays a hookup wire by its colour (28.12.2026): one article stands for every colour of a mark, so a green
УПД row was ticked onto a black order, and with both on order the colours crossed. The colour that counts is that of the name
the LOT gets: the invoice's «Наименование» when there is one, else the order's."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from itertools import permutations
from random import Random
from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy import select

from app.modules.references.domain import TechOperationTab
from app.modules.receiving.infrastructure import ReceivingLineRow
from app.shared.persistence import AuditEventRow, OutboxMessageRow
from app.workflows import receiving_by_upd, receiving_by_upd_api
from app.workflows.item_names import ReferenceNames
from app.workflows.receiving_by_upd import Waiting, propose
from app.workflows.wire_names import pair_question, series_and_size
from tests.warehouse.test_receipts import stand  # noqa: F401  (fixture)
from tests.workflows.test_receiving_by_upd import (
    BOOK, HEADER, RECOGNISED, _answer, _as, _colourless, _main, _scan, _supplier, _waiting, by_id, line, row,
)

MARK = "НВ-4 600 0,20"


def order(number: int, colour: str, invoice: str | None = None, *, mark: str = MARK, article: bool = True, coded: str = "", ordered: str = "500",
          **extra) -> Waiting:
    """`colour` — in the order's name; `invoice` — in the invoice's one, the name of the lot; None — no invoice name; `coded` —
    in the order's article."""
    item = line(number, article=f"{mark} {coded}".strip() if article else "", name=f"Провод {mark} {colour}".strip(), ordered=ordered, unit="м", arrival=date(2026, 10, number), **extra)
    return Waiting(replace(item, document_name="" if invoice is None else f"Пров. монт. {mark} {invoice}".strip()))


def printed(index: int, colour: str, *, mark: str = MARK, quantity: str = "500", article: bool = True):
    return row(index, mark if article else "", quantity, "м", name=f"Провод {mark} {colour}".strip())


def book(*colours: str, mark: str = MARK):
    found = ReferenceNames([SimpleNamespace(tab=TechOperationTab.WIRE, fields={"Марка": mark, "Цвет": colour}) for colour in colours])
    return lambda: found


def laid(rows, orders, **extra) -> dict[str, tuple[bool, list[int]]]:
    return {name: (item.ticked, [index for index, _ in item.rows]) for name, item in by_id(propose(HEADER, rows, orders, BOOK, **extra)).items()}


def test_the_photo_two_colours_on_order_never_cross():
    for first, second in permutations(("черный", "зеленый")):
        orders = [order(1, "чёрный"), order(2, "зелен.")]
        found = laid([printed(0, first), printed(1, second)], orders)
        assert found == {"SM-01": (True, [0 if first == "черный" else 1]), "SM-02": (True, [0 if first == "зеленый" else 1])}


# The colour of the УПД, of the order, of the invoice → ticked at once; the colours are what a person reads.
COLOURS = {"чёрный": "чёрный", "черн.": "чёрный", "зелёный": "зелёный", "синий": "синий", "": ""}


@pytest.mark.parametrize("coded", ["", "черный", "зеленый"])
@pytest.mark.parametrize("invoice", [None, "черн.", "зелёный", ""])
@pytest.mark.parametrize("ordered", ["чёрный", "зелёный", ""])
@pytest.mark.parametrize("said", ["чёрный", "зелёный", "синий", ""])
def test_the_lot_is_called_by_the_colour_of_the_upd_or_it_is_asked(said, ordered, invoice, coded):
    [item] = propose(HEADER, [printed(0, said)], [order(1, ordered, invoice, coded=coded)], BOOK).lines
    came, calc, billed = COLOURS[said], COLOURS[ordered], None if invoice is None else COLOURS[invoice]
    article = {"": "", "черный": "чёрный", "зеленый": "зелёный"}[coded]
    lot = (calc if invoice is None else billed) or article  # a lot whose name is silent stands under the article's colour
    agreed = bool(came) and lot == came and calc in ("", came) and article in ("", came)
    nobody = not came and not calc and not billed and not article
    assert item.rows and item.ticked == (agreed or nobody)
    if not item.ticked:  # answered — ticked at once: nothing else was wrong
        assert item.ticks


def test_the_three_failures_of_the_review():
    """The colour was read from the order's name, the lot took the invoice's."""
    assert laid([printed(0, "черный")], [order(1, "черный", "зеленый")])["SM-01"][0] is False  # ticked, the lot green
    assert laid([printed(0, "черный")], [order(1, "черный", "")])["SM-01"][0] is False  # ticked, the lot without a colour
    [item] = _answer(propose(HEADER, [printed(0, "зеленый")], [order(1, "черный", "зеленый")], BOOK))["lines"]
    assert not item["ticked"] and item["colors"] == ["зелёный"]  # the button said «Пришёл чёрный», the lot was green
    assert item["says"] == [["заказе", ["чёрный"]], ["счёте", ["зелёный"]]]
    # the article says black, the name and the УПД green: a green lot would stand under a black article
    [item] = _answer(propose(HEADER, [printed(0, "зеленый")], [order(1, "зеленый", coded="черный")], BOOK))["lines"]
    assert not item["ticked"] and item["says"] == [["артикуле", ["чёрный"]], ["заказе", ["зелёный"]]]


def test_an_order_without_an_article_says_its_name_once():
    """Its name stands in the article: «в артикуле — красный, в заказе — красный» repeated itself."""
    name = f"Провод {MARK} красный"
    orders = [Waiting(line(1, article=name, name=name, ordered="500", unit="м"))]
    [item] = _answer(propose(HEADER, [printed(0, "синий")], orders, BOOK))["lines"]
    assert item["says"] == [["заказе", ["красный"]]] and item["colors"] == ["красный"] and not item["ticked"]
    assert laid([printed(0, "красный")], orders) == {"SM-01": (True, [0])}


@pytest.mark.parametrize("by_article", [True, False], ids=["article", "name only"])
@pytest.mark.parametrize("printed_article", [True, False], ids=["article in the УПД", "no article in the УПД"])
@pytest.mark.parametrize("on_order", [("черный",), ("черный", "зеленый"), ("зеленый", "черный"), ("",), ("", "черный")])
@pytest.mark.parametrize(("said", "colour"), [("чёрн.", "черный"), ("зелёный", "зеленый"), ("красный", "красный"), ("", ""), ("черный/красный", "оба")])
def test_colours_on_order_by_the_colour_of_the_upd(on_order, said, colour, by_article, printed_article):
    orders = [order(number, one, article=by_article) for number, one in enumerate(on_order, start=1)]
    found = laid([printed(0, said, article=printed_article)], orders)
    [(name, (ticked, _rows))] = [(name, item) for name, item in found.items() if item[1]]  # one row on one line, never lost
    took = on_order[int(name[-1]) - 1]
    if colour and colour in on_order:
        assert ticked and took == colour
    elif not colour and "" in on_order and took == "":
        assert ticked  # neither names a colour: as before
    else:
        assert not ticked
        if colour not in ("", "оба") and "" in on_order:
            assert took == ""  # an order of an unknown colour rather than one of another


def test_a_line_of_another_colour_is_taken_by_the_row_of_its_own():
    orders = [order(1, "черный")]
    for rows in ([printed(0, "зеленый"), printed(1, "черный")], [printed(0, "черный"), printed(1, "зеленый")], [printed(0, ""), printed(1, "черный")]):
        black = next(item.index for item in rows if "черный" in item.name)
        assert laid(rows, orders) == {"SM-01": (True, [black])}
        assert propose(HEADER, rows, orders, BOOK).unmatched == [1 - black]  # left in «Строки УПД» for the storekeeper


@pytest.mark.parametrize("ordered", ["", "красный"])
def test_questioned_rows_of_one_colour_add_up_as_on_main(ordered):
    rows = [printed(0, "черный", quantity="300"), printed(1, "чёрн.", quantity="200"), printed(2, "синий", quantity="100")]
    [item] = propose(HEADER, rows, [order(1, ordered)], BOOK).lines
    assert ([index for index, _ in item.rows], str(item.document_quantity), item.ticked) == ([0, 1], "500", False)


def test_the_right_colour_of_another_size_is_no_match():
    orders = [order(1, "черный"), order(2, "зеленый", mark="НВ-4 600 0,35")]
    assert laid([printed(0, "зеленый")], orders) == {"SM-01": (False, [0]), "SM-02": (False, [])}


def test_a_question_does_not_tick_what_was_unticked_for_another_reason():
    five_reels = replace(printed(0, "зеленый", quantity="5"), unit="бухта")
    [item] = propose(HEADER, [five_reels], [order(1, "черный")], BOOK).lines
    assert item.rows and not item.ticks and _answer(propose(HEADER, [five_reels], [order(1, "черный")], BOOK))["lines"][0]["ticks"] is False


@pytest.mark.parametrize(("text", "mark"), [
    ("НВ-4 600 0,20 черный", ("НВ-4", (600, .2))), ("Провод НВ4 600, 0.2 мм2 зеленый, бухта 100 м", ("НВ-4", (600, .2))),
    ("Провод UL1007 22 AWG красный", ("UL1007", (22,))), ("Провод", None), ("НВ-4 черный", None),
])
def test_series_and_size(text, mark):
    assert series_and_size(text) == mark


ZAKAZ = "заказе"


@pytest.mark.parametrize(("in_upd", "lot", "says", "question"), [  # the window says the same (`colorQuestion`, ReceivingByUpd.test.tsx)
    (("зелёный",), ("зелёный",), ((ZAKAZ, ("зелёный",)),), ""),
    (("зелёный",), ("чёрный",), ((ZAKAZ, ("чёрный",)),), "в УПД — зелёный, в заказе — чёрный — проверьте цвет"),
    ((), ("чёрный",), ((ZAKAZ, ("чёрный",)),), "в УПД цвет не указан, в заказе — чёрный — проверьте цвет"),
    (("чёрный",), (), ((ZAKAZ, ()),), "в УПД — чёрный, в заказе цвет не указан — проверьте цвет"),
    ((), (), ((ZAKAZ, ()),), ""),
    (("чёрный", "красный"), ("чёрный", "красный"), ((ZAKAZ, ("чёрный", "красный")),), "в УПД — чёрный, красный, в заказе — чёрный, красный — проверьте цвет"),
    (("чёрный",), ("зелёный",), ((ZAKAZ, ("чёрный",)), ("счёте", ("зелёный",))), "в УПД — чёрный, в заказе — чёрный, в счёте — зелёный — проверьте цвет"),
    (("чёрный",), (), ((ZAKAZ, ("чёрный",)), ("счёте", ())), "в УПД — чёрный, в заказе — чёрный, в счёте цвет не указан — проверьте цвет"),
    (("чёрный",), ("чёрный",), ((ZAKAZ, ()), ("счёте", ("чёрный",))), ""),
    (("зелёный",), ("зелёный",), (("артикуле", ("чёрный",)), (ZAKAZ, ("зелёный",))), "в УПД — зелёный, в артикуле — чёрный, в заказе — зелёный — проверьте цвет"),
])
def test_the_question_by_the_colours(in_upd, lot, says, question):
    assert pair_question(in_upd, lot, says) == question


def test_several_orders_of_one_colour_share_the_row_as_before():
    orders = [order(1, "черный", ordered="300"), order(2, "черный", ordered="300"), order(3, "зеленый", ordered="300")]
    proposal = by_id(propose(HEADER, [printed(0, "черный", quantity="600")], orders, BOOK))
    assert [(name, item.ticked, str(item.document_quantity)) for name, item in proposal.items() if item.rows] == [
        ("SM-01", True, "300"), ("SM-02", True, "300")]


def test_any_delivery_of_wires_ticks_only_lots_called_by_the_colour_of_the_upd():
    """The colours are the generator's own words, the expectation is the name the lot gets (`document_name or name`)."""
    rnd, crossed = Random(1228), 0
    words = {"черный": "чёрный", "зелен.": "зелёный", "красный": "красный", "ж/з": "жёлто-зелёный", "": ""}
    marks = (MARK, "ПВАМ 0,35")
    for _ in range(2000):
        several = rnd.random() < .75
        palette = list(words) if several else ["черный"]
        colours, orders = {}, []
        for number in range(1, rnd.randint(1, 5) + 1):
            calc, billed = rnd.choice(palette), rnd.choice([None, None, *palette]) if several else rnd.choice([None, "черный"])
            coded = rnd.choice(["", "", *palette]) if several else ""
            with_article = rnd.random() < .7
            orders.append(order(number, calc, billed, mark=rnd.choice(marks), article=with_article, coded=coded, ordered=rnd.choice(("100", "500"))))
            article = words[coded] if with_article else ""
            colours[f"SM-{number:02d}"] = (words[calc], words[calc if billed is None else billed] or article, article)
        said = [rnd.choice(palette) for _ in range(rnd.randint(1, 5))]
        rows = [printed(index, one, mark=rnd.choice(marks), quantity=rnd.choice(("100", "500", "600")), article=rnd.random() < .7) for index, one in enumerate(said)]
        proposal, before = propose(HEADER, rows, orders, BOOK), _main(HEADER, rows, orders)
        for item in proposal.lines:
            calc, lot, article = colours[item.line.legacy_id]
            assert item.line.lot_name == (item.line.document_name or item.line.name)
            for index, _share in item.rows:
                came = words[said[index]]
                right = lot == came and calc in ("", came) and article in ("", came)
                assert not item.ticked or right, (item.line.name, item.line.document_name, said[index])
            assert len({words[said[index]] for index, _ in item.rows}) <= 1  # one line — one colour
        placed = {index for item in proposal.lines for index, _ in item.rows}
        assert placed | set(proposal.unmatched) == set(range(len(rows))) and not placed & set(proposal.unmatched)
        if several:
            crossed += any(item["ticked"] and any(words[said[share["index"]]] != colours[item["line"]["id"]][1] for share in item["rows"]) for item in before["lines"])
        else:
            assert _colourless(proposal) == before
    assert crossed > 700  # what main ticked under another colour


def test_a_mark_outside_the_series_typed_a_cable_is_told_by_the_base():
    mark = "ПВ-3 0,5"

    def given(colour: str, number: int) -> Waiting:
        return Waiting(line(number, article=mark, name=f"{mark} {colour}", ordered="500", unit="м", arrival=date(2026, 10, number)))
    rows = [row(0, mark, "500", "м", name=f"{mark} зеленый"), row(1, mark, "500", "м", name=f"{mark} черный")]
    names = book("чёрный", "зелёный", mark=mark)
    assert laid(rows, [given("черный", 1), given("зеленый", 2)], names=names) == {"SM-01": (True, [1]), "SM-02": (True, [0])}
    assert laid(rows[:1], [given("черный", 1)], names=names) == {"SM-01": (False, [0])}


def test_a_colour_outside_the_palette_is_the_bases():
    names = book("хаки", "чёрный")
    assert laid([printed(0, "хаки")], [order(1, "черный"), order(2, "хаки")], names=names) == {"SM-01": (False, []), "SM-02": (True, [0])}
    assert laid([printed(0, "хаки")], [order(1, "черный")], names=names) == {"SM-01": (False, [0])}


def test_a_delivery_of_a_hundred_rows_reads_the_base_once_and_every_text_once(monkeypatch):
    reads, read = [], []
    names, original = book("чёрный", "зелёный"), receiving_by_upd.said_colours

    def base():
        reads.append(1)
        return names()

    monkeypatch.setattr(receiving_by_upd, "said_colours", lambda rows, *texts: read.append(texts) or original(rows, *texts))
    orders = [order(number, colour, supplier="Элитан СПб" if number <= 20 else "Чужой") for number, colour in zip(range(1, 28), ("черный", "зелен.", "") * 9)]
    propose(HEADER, [printed(index, ("черный", "зелёный", "")[index % 3]) for index in range(100)], orders, BOOK, names=base)
    assert len(reads) == 1 and len(read) <= 100 + 20 * 4  # not rows × orders; the orders of other suppliers are not read at all
    reads.clear()
    propose(HEADER, [row(index, name="Разъём XH-2P") for index in range(100)], [Waiting(line(1))], BOOK, names=base)
    assert not reads  # no colour, no wire — nothing is read


def test_other_items_carry_no_colours():
    answer = _answer(propose(HEADER, [row(0, name="Разъём XH-2P белый")], [Waiting(line(1, name="Разъём XH чёрный"))], BOOK))
    assert answer["lines"][0]["ticked"] and not any({"colors", "wire", "says"} & set(part) for part in (*answer["lines"], *answer["rows"]))


# --- the API ------------------------------------------------------------------------------------------------------------


@pytest.fixture()
def wires(stand, monkeypatch):  # noqa: F811
    client, sessions = stand
    monkeypatch.setattr(receiving_by_upd_api, "wire_book", lambda _request: book("чёрный", "зелёный", "синий")())
    _as("edit")
    _supplier(sessions, "ООО «Элитан»", "7801234567", aliases=["Элитан СПб"])
    return client, sessions


def _wire_order(sessions, number: int, colour: str, invoice: str | None = None, article: str = MARK) -> UUID:
    found = _waiting(sessions, number, article=article, order=f"З-{number}", ordered="500")
    with sessions() as session:
        item = session.get(ReceivingLineRow, found)
        item.name, item.item_type, item.unit = f"Провод {MARK} {colour}".strip(), "Провод Монтажный", "м"
        item.document_name = "" if invoice is None else f"Пров. монт. {MARK} {invoice}".strip()
        session.commit()
    return found


def _accept(client, sessions, line_id, *upd_names, old_window=False, version=1, **extra):
    item = {"grn_category": "PPM", "quality_state": "RELEASED", "quality_basis": "ОТК: годен", "id": str(line_id), "version": version,
            "document_quantity": "500", "storage_location": "1F4", **extra}
    if not old_window:
        item["upd_rows"] = [{"article": MARK, "name": name} for name in upd_names]
    return client.post("/api/receiving/upd/accept", json={
        "lines": [item], "document_number": "771", "document_date": "2026-10-20", "warehouse": "ЦАР", "scan_file": _scan(sessions), "recognised": RECOGNISED})


def _outcome(sessions, line_id) -> tuple[ReceivingLineRow, dict, dict]:
    """(the line, its row in the journal of the delivery, the lot as the warehouse gets it)."""
    with sessions() as session:
        found = session.get(ReceivingLineRow, line_id)
        [event] = [item for item in session.scalars(select(AuditEventRow)) if item.event_type == "receiving.delivery_accepted"]
        [lot] = [item.payload for item in session.scalars(select(OutboxMessageRow)) if item.topic == "warehouse.received"]
        return found, event.details["lines"][0], lot


BLACK, GREEN, BLUE = (f"Провод {MARK} {colour}" for colour in ("черный", "зеленый", "синий"))


def test_the_ordered_colour_came_the_lot_is_called_by_the_order(wires):
    client, sessions = wires
    line_id = _wire_order(sessions, 1, "черный")
    refused = _accept(client, sessions, line_id, GREEN)
    assert refused.status_code == 422 and refused.json()["detail"] == (
        "SM-01: в УПД — зелёный, в заказе — чёрный — проверьте цвет. Подтвердите цвет в строке, отметьте «Пересорт» "
        "или выберите для строки УПД другую позицию")
    with sessions() as session:
        assert session.get(ReceivingLineRow, line_id).status == "В пути"  # nothing was taken
    assert _accept(client, sessions, line_id, GREEN, confirm_color=True).status_code == 200
    found, journal, lot = _outcome(sessions, line_id)
    assert lot["name"] == BLACK and not found.nonconformity_description
    assert journal["wire_colour"] == {"question": "в УПД — зелёный, в заказе — чёрный — проверьте цвет", "name": BLACK, "document": GREEN}


def test_another_colour_goes_back_by_peresort_without_an_answer_about_the_colour(wires):
    """The true way out: nothing lands on stock, nobody says «the ordered colour came»."""
    client, sessions = wires
    line_id = _wire_order(sessions, 1, "черный")
    answered = _accept(client, sessions, line_id, GREEN, deviation="peresort", quality_state=None, quality_basis="")  # as the window sends it
    assert answered.status_code == 200, answered.text
    with sessions() as session:
        found = session.get(ReceivingLineRow, line_id)
        [event] = [item for item in session.scalars(select(AuditEventRow)) if item.event_type == "receiving.delivery_accepted"]
        lots = [item for item in session.scalars(select(OutboxMessageRow)) if item.topic == "warehouse.received"]
    assert found.status == "Возврат" and not lots and "wire_colour" not in event.details["lines"][0]
    # another deviation is no answer: the reel stays with the order
    held = _wire_order(sessions, 2, "черный")
    assert _accept(client, sessions, held, GREEN, deviation="no_quality_doc").status_code == 422


def test_the_row_taken_off_the_line_leaves_nothing_to_ask(wires):
    """«— не принимать —»: the line came by hand, without a УПД row — as on main."""
    client, sessions = wires
    line_id = _wire_order(sessions, 1, "черный")
    assert _accept(client, sessions, line_id).status_code == 200
    assert "wire_colour" not in _outcome(sessions, line_id)[1]


def test_every_questioned_row_of_a_line_is_named(wires):
    client, sessions = wires
    line_id = _wire_order(sessions, 1, "черный")
    refused = _accept(client, sessions, line_id, GREEN, BLUE).json()["detail"]
    assert "в УПД — зелёный" in refused and "в УПД — синий" in refused
    assert _accept(client, sessions, line_id, GREEN, BLUE, confirm_color=True).status_code == 200
    asked = _outcome(sessions, line_id)[1]["wire_colour"]
    assert asked["document"] == f"{GREEN} · {BLUE}" and asked["question"].count("проверьте цвет") == 2


def test_an_agreeing_colour_is_not_asked_and_an_old_window_is_told_to_reload(wires):
    client, sessions = wires
    line_id = _wire_order(sessions, 1, "черный")
    old = _accept(client, sessions, line_id, old_window=True)
    assert old.status_code == 422 and "Обновите страницу (вышла новая версия)" in old.json()["detail"]
    assert _accept(client, sessions, line_id, f"Провод {MARK} чёрн.").status_code == 200
    assert "wire_colour" not in _outcome(sessions, line_id)[1]
    other = _waiting(sessions, 5)  # no wire: an old window accepts it as before
    assert _accept(client, sessions, other, old_window=True, document_quantity="10").status_code == 200


def test_a_line_changed_meanwhile_is_refused_by_its_version_not_by_the_colour(wires):
    client, sessions = wires
    line_id = _wire_order(sessions, 1, "черный")
    changed = _accept(client, sessions, line_id, GREEN, version=7)
    assert changed.status_code == 409, changed.text


def test_the_journal_says_the_name_the_lot_got(wires):
    client, sessions = wires
    line_id = _wire_order(sessions, 1, "черный", "зеленый")  # calculated black, billed green: the lot is green
    assert _accept(client, sessions, line_id, BLACK, confirm_color=True).status_code == 200
    _found, journal, lot = _outcome(sessions, line_id)
    assert lot["name"] == journal["wire_colour"]["name"] == f"Пров. монт. {MARK} зеленый"


def test_a_repeated_answer_makes_no_second_lot(wires):
    client, sessions = wires
    line_id, plain = _wire_order(sessions, 1, "черный"), _wire_order(sessions, 2, "черный")
    asked = [_accept(client, sessions, line_id, BLUE, confirm_color=True).status_code for _ in range(2)]
    agreed = [_accept(client, sessions, plain, BLACK).status_code for _ in range(2)]
    # the scan is stored anew by every request, so a repeat is «другие данные» with a question or without one, as on main
    assert asked == agreed
    with sessions() as session:
        assert len([item for item in session.scalars(select(OutboxMessageRow)) if item.topic == "warehouse.received"]) == 2
