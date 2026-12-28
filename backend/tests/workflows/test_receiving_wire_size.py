"""«Принять по УПД»: a hookup wire of another series or size is asked about (28.12.2026). The words of «Провод НВ-4 0,20 черный»
and «Провод НВ-4 0,35 черный» match at 0,83, «UL1007» is a code of its own: «22AWG» was ticked onto «26AWG», even with the right
order beside it. The expectation is the generator's own (series, size), never the reader under test."""

from __future__ import annotations

from random import Random

import pytest
from sqlalchemy import select

from app.modules.receiving.infrastructure import ReceivingLineRow
from app.shared.persistence import AuditEventRow
from app.workflows.receiving_by_upd import propose
from app.workflows.wire_names import another_mark, mark_of, size_question
from tests.warehouse.test_receipts import stand  # noqa: F401  (fixture)
from tests.workflows.test_receiving_by_upd import BOOK, HEADER, _answer, _colourless, _main, by_id
from tests.workflows.test_receiving_wire_colour import _accept, _outcome, _wire_order, book, laid, order, printed, wires  # noqa: F401  (fixture)


@pytest.mark.parametrize(("in_upd", "ordered", "differs"), [
    ("НВ-4 0,20", "НВ-4 0,35", True), ("НВ-4 0,20", "НВ4 0.2 мм2", False), ("НВ-4 600 0,20", "НВ-4 0,20", False), ("НВ-4 600 0,20", "НВ-4 1000 0,20", True),
    ("НВ-4 600 0,20", "НВ-4 600 0,35", True), ("НВ-4 0,20", "НВ-4 600 0,35", True), ("UL1007 22AWG", "UL1007 26AWG", True), ("UL1007 22AWG", "UL1007 22 AWG", False),
    ("UL1007 22AWG", "UL1007 0,35", False), ("UL1007 22AWG", "UL1061 22AWG", True), ("ПВАМ 0,35", "МГТФ 0,35", True), ("ПВАМ 0,35", "ПВАМ 0,350 100 м", False),
    ("МС 16-13 0,08", "МС16-13-0,08", False), ("МС 16-13 0,08", "МС 15-11 0,08", True), ("Силиконовый провод 28AWG", "Силиконовый провод 30AWG", True),
])
def test_two_marks(in_upd, ordered, differs):
    assert another_mark(mark_of(f"Провод {in_upd} черный"), mark_of(f"{ordered} красный")) is differs
    assert another_mark(mark_of(ordered), mark_of(in_upd)) is differs


@pytest.mark.parametrize("text", ["НВ-4", "НВ-4 черный", "Провод", "Наконечник НВИ 1,5-4", "Трубка ТУТ 3/1,5", "МГТФЭ 0,2", "UL10610 28AWG", "", None])
def test_a_text_without_a_known_mark_and_size_names_none(text):
    assert mark_of(text) is None


def test_the_words_of_the_question():
    upd, orders = mark_of("НВ-4 0,20 черный"), [("артикуле", mark_of("НВ-4 0,20")), ("заказе", mark_of("Провод НВ-4 0,35")), ("счёте", mark_of("ПВАМ 0,20"))]
    assert size_question(upd, orders[:2]) == "в УПД — НВ-4 0,20, в заказе — НВ-4 0,35 — проверьте размер"
    assert size_question(upd, orders) == "в УПД — НВ-4 0,20, в заказе — НВ-4 0,35, в счёте — ПВАМ 0,20 — проверьте марку"
    assert size_question(upd, orders[:1]) == size_question(upd, []) == size_question(None, orders) == ""


PAIRS = [("НВ-4 0,20", "НВ-4 0,35"), ("UL1007 22AWG", "UL1007 26AWG"), ("ПВАМ 0,35", "МГТФ 0,35")]


@pytest.mark.parametrize(("one", "other"), PAIRS)
@pytest.mark.parametrize("article", [True, False], ids=["article", "name only"])
def test_the_row_goes_to_its_own_size_or_is_asked_about(one, other, article):
    row = printed(0, "черный", mark=one, article=article)
    alone = by_id(propose(HEADER, [row], [order(1, "черный", mark=other, article=article)], BOOK))["SM-01"]
    assert alone.rows and not alone.ticked and alone.ticks  # an answer ticks it: nothing else was wrong
    for first, second in ((one, other), (other, one)):  # whichever is awaited first
        orders = [order(1, "черный", mark=first, article=article), order(2, "черный", mark=second, article=article)]
        right = "SM-01" if first == one else "SM-02"
        assert laid([row], orders) == {right: (True, [0]), ("SM-02" if right == "SM-01" else "SM-01"): (False, [])}


def test_the_right_size_of_another_colour_is_nearer_than_the_right_colour_of_another_size():
    orders = [order(1, "черный", mark="НВ-4 0,35"), order(2, "красный", mark="НВ-4 0,20")]
    assert laid([printed(0, "черный", mark="НВ-4 0,20")], orders) == {"SM-01": (False, []), "SM-02": (False, [0])}


def test_a_line_takes_no_other_size_on_top_of_its_own():
    rows = [printed(0, "черный", mark="НВ-4 0,20"), printed(1, "черный", mark="НВ-4 0,35")]
    proposal = propose(HEADER, rows, [order(1, "черный", mark="НВ-4 0,35")], BOOK)
    assert laid(rows, [order(1, "черный", mark="НВ-4 0,35")]) == {"SM-01": (True, [1])} and proposal.unmatched == [0]


def test_a_mark_of_no_series_is_told_by_the_base():
    names = book("чёрный", mark="ПВ-3 0,5")().wire_rows
    assert another_mark(mark_of("ПВ-3 0,50 черный", names("ПВ-3 0,50 черный")), mark_of("НВ-4 0,5"))
    assert mark_of("Провод ПВ-3 0,75", names("Провод ПВ-3 0,75")) is None  # not in the base: nothing is known of it


def test_the_answer_for_the_window():
    """Every order says which printed marks are another wire than its own: a row laid on it by hand is asked about by that."""
    rows = [printed(0, "черный", mark="НВ-4 0,20"), printed(1, "черный", mark="НВ-4 0,35"), printed(2, "черный", mark="НВ-4 0,2")]
    answer = _answer(propose(HEADER, rows, [order(1, "черный", mark="НВ-4 0,35"), order(2, "черный", mark="НВ-4 0,20")], BOOK))
    assert [item.get("mark") for item in answer["rows"]] == ["НВ-4 0,20", "НВ-4 0,35", "НВ-4 0,2"]
    found = {item["line"]["id"]: item for item in answer["lines"]}
    said = "в заказе — НВ-4 0,35 — проверьте размер"  # the article says the same: once
    assert found["SM-01"]["mark"] == "НВ-4 0,35"
    assert found["SM-01"]["another_wire"] == {shown: f"в УПД — {shown}, {said}" for shown in ("НВ-4 0,20", "НВ-4 0,2")}
    assert set(found["SM-02"]["another_wire"]) == {"НВ-4 0,35"}


def test_no_row_lands_silently_on_another_series_or_size():
    rnd, crossed, same = Random(28), 0, 0
    # (the generator's own series and size) → how a paper may write it
    marks = {("НВ-4", .2): ("НВ-4 0,20", "НВ4 0,2мм2", "НВ-4 600 0,20"), ("НВ-4", .35): ("НВ-4 0,35", "НВ-4 0.35"), ("НВ-4", .5): ("НВ-4 0,50", "НВ-4 600 0,5"),
             ("ПВАМ", .35): ("ПВАМ 0,35", "ПВАМ 0,35 мм2"), ("UL1007", 22): ("UL1007 22AWG", "UL1007 22 AWG"), ("UL1007", 26): ("UL1007 26AWG",)}
    silent = {("", 0): ("НВ-4", "МГТФЭ 0,2", "монтажный")}  # no size, no known series: nothing speaks against anything
    for _ in range(2000):
        kind = rnd.choice(("many", "many", "one", "silent"))
        pool = list((marks | silent).items()) if kind == "many" else [rnd.choice(list(marks.items()))] if kind == "one" else list(silent.items())
        orders, true = [], {}
        for number in range(1, rnd.randint(1, 5) + 1):
            mark, texts = rnd.choice(pool)
            billed = rnd.choice(texts) if rnd.random() < .3 else None
            item = order(number, "черный", mark=rnd.choice(texts), article=rnd.random() < .7, ordered=rnd.choice(("100", "500")))
            if billed:
                item = order(number, "черный", "черный", mark=billed, article=False, ordered=rnd.choice(("100", "500")))
            orders.append(item)
            true[f"SM-{number:02d}"] = mark
        rows, said = [], []
        for index in range(rnd.randint(1, 5)):
            mark, texts = rnd.choice(pool)
            said.append(mark)
            rows.append(printed(index, "черный", mark=rnd.choice(texts), quantity=rnd.choice(("100", "500", "600")), article=rnd.random() < .7))
        proposal, before = propose(HEADER, rows, orders, BOOK), _main(HEADER, rows, orders)
        nothing = ("", 0)
        for item in proposal.lines:
            for index, _share in item.rows:
                known = nothing not in (said[index], true[item.line.legacy_id])
                assert not (item.ticked and known and said[index] != true[item.line.legacy_id]), (rows[index].name, item.line.name)
        placed = {index for item in proposal.lines for index, _ in item.rows}
        assert placed | set(proposal.unmatched) == set(range(len(rows))) and not placed & set(proposal.unmatched)
        if kind == "many":
            crossed += any(item["ticked"] and any(nothing not in (said[share["index"]], true[item["line"]["id"]]) and said[share["index"]] != true[item["line"]["id"]]
                                                  for share in item["rows"]) for item in before["lines"])
        else:
            same += 1
            assert _colourless(proposal) == before
    assert crossed > 300 and same > 700, (crossed, same)


BLACK_35 = "Провод НВ-4 600 0,35 черный"


def test_the_server_asks_about_the_size_and_keeps_the_answer(wires):  # noqa: F811
    client, sessions = wires
    line_id = _wire_order(sessions, 1, "черный")  # НВ-4 600 0,20
    question = "в УПД — НВ-4 600 0,35, в заказе — НВ-4 600 0,20 — проверьте размер"
    before_release = _accept(client, sessions, line_id, BLACK_35, confirm_color=True)  # a window that asks only about the colour
    assert before_release.status_code == 422 and "Обновите страницу (вышла новая версия)" in before_release.json()["detail"]
    refused = _accept(client, sessions, line_id, BLACK_35, confirm_size=False)
    assert refused.status_code == 422 and refused.json()["detail"].startswith(f"SM-01: {question}. Подтвердите провод в строке")
    with sessions() as session:
        assert session.get(ReceivingLineRow, line_id).status == "В пути"
    assert _accept(client, sessions, line_id, BLACK_35, confirm_size=True).status_code == 200  # the colour agrees: one question
    _found, journal, lot = _outcome(sessions, line_id)
    assert journal["wire_colour"] == {"question": question, "name": lot["name"], "document": BLACK_35}


def test_both_questions_need_both_answers_and_peresort_needs_none(wires):  # noqa: F811
    client, sessions = wires
    green = "Провод НВ-4 600 0,35 зеленый"
    line_id = _wire_order(sessions, 1, "черный")
    for answer in ({"confirm_size": True}, {"confirm_size": False, "confirm_color": True}):
        refused = _accept(client, sessions, line_id, green, **answer)
        assert refused.status_code == 422 and "проверьте размер; в УПД — зелёный" in refused.json()["detail"]
    goes_back = _accept(client, sessions, line_id, green, confirm_size=False, deviation="peresort", quality_state=None, quality_basis="")
    assert goes_back.status_code == 200
    with sessions() as session:
        assert session.get(ReceivingLineRow, line_id).status == "Возврат"
        [event] = [item for item in session.scalars(select(AuditEventRow)) if item.event_type == "receiving.delivery_accepted"]
    assert "wire_colour" not in event.details["lines"][0]
