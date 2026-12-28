"""«Принять по УПД»: a hookup wire of another series or section is asked about (28.12.2026). The words of «Провод НВ-4 0,20
черный» and «Провод НВ-4 0,35 черный» match at 0,83, «UL1007» is a code of its own: «22AWG» was ticked onto «26AWG», even with
the right order beside it. The opposite is worse: a false question stops a normal delivery (review of #1791), so one wire is
written here in every way a paper writes it. The expectation is the generator's own wire, never the reader under test."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from itertools import combinations
import json
from pathlib import Path
from random import Random

import pytest
from sqlalchemy import select

from app.modules.receiving.infrastructure import ReceivingLineRow
from app.modules.references.cables import hookup_series
from app.modules.references.domain import TechOperationTab
from app.modules.references.importers import hookup_seed
from app.modules.references.load_mirror import BUNDLED_MIRROR, read_mirror
from app.shared.persistence import AuditEventRow
from app.workflows.item_names import ReferenceNames
from app.workflows.receiving_by_upd import Waiting, propose
from app.workflows.wire_read import another_wire, read_mark, read_wire, wire_differs
from tests.warehouse.test_receipts import stand  # noqa: F401  (fixture)
from tests.workflows.test_receiving_by_upd import BOOK, HEADER, _answer, _colourless, _main, by_id, line, row as upd_row
from tests.workflows.test_receiving_wire_colour import _accept, _outcome, _wire_order, book, laid, order, printed, wires  # noqa: F401  (fixture)


@pytest.fixture(scope="module")
def reference():
    """«Монтажные провода» of the bundled mirror: a mark found there is read the same way as the text."""
    snapshot = read_mirror(BUNDLED_MIRROR)
    names = ReferenceNames(record for records in snapshot.tables.values() for record in records)
    return lambda: names


@pytest.mark.parametrize(("in_upd", "ordered", "differs"), [
    ("НВ-4 0,20", "НВ-4 0,35", True), ("НВ-4 0,20", "НВ4 0.2 мм2", False), ("НВ-4 600 0,20", "НВ-4 0,20", False),
    ("НВ-4 600 0,20", "НВ-4 1000 0,20", False), ("НВ-4 600 0,20", "НВ-4 600 0,35", True), ("НВ-4 0,20", "НВ-4 600 0,35", True),
    # the order of the numbers, the voltage with its unit, a length (review of #1791)
    ("НВ-4 0,5 600", "НВ-4 600 0,5", False), ("НВ-4 600 В 0,20", "НВ-4 0,20", False), ("НВ-4 600 0,20 100 м", "НВ-4 0,20", False),
    ("ПВАМ 0,35 100 м", "ПВАМ 0,35 500 м", False), ("НВ-4 600-0,20", "НВ-4 0,20", False), ("НВМ-0,50 4 600", "НВМ 0,5", False),
    # the voltage is never compared, however it is written; a temperature, one core
    ("ПуГВ 1,5 450/750 В", "ПуГВ 1х1,5 750 В", False), ("ПуГВ 0,66 кВ 1,5", "ПуГВ 1*1,5", False), ("ПуГВ 1 жила 1,5 мм²", "ПуГВ 1х1,5", False),
    ("ПуГВ 1*1,5", "ПуГВ 1*2,5", True), ("UL1007 80°C 300V 22AWG", "UL1007 22AWG", False), ("UL1007 80°C 300V 22AWG", "UL1007 26AWG", True),
    ("ПВАМ 0,35 1,5 метра", "ПВАМ 0,35", False), ("UL1007 1х22AWG", "UL1007 22AWG", False), ("UL1007 22AWG*1C 80C", "UL1007 22AWG", False),
    # one wire, other words before it; read from the text or from its row of the base
    ("Силикон 28AWG", "Силиконовый провод 28AWG", False), ("Провод силиконовый 28AWG", "Силиконовый 28AWG", False), ("Кабель МГТФ 0,35", "МГТФ 0,35", False),
    ("Силикон 28AWG", "Силиконовый провод 30AWG", True), ("Кабель МГТФ 0,35", "Провод монтажный МГТФ 0,12", True),
    # gauges and mm² by the table of gauges
    ("UL1007 22AWG", "UL1007 26AWG", True), ("UL1007 22AWG", "UL1007 22 AWG", False), ("UL1007 AWG22", "UL1007 AWG 22", False), ("UL1007 AWG22", "UL1007 26AWG", True),
    ("UL1007 22AWG", "UL1007 0,35 мм²", False), ("UL1007 22AWG", "UL1007 0,5 мм²", True), ("UL1007 20AWG", "UL1007 0,5 мм²", False), ("UL1007 18AWG", "UL1007 0,75 мм²", False),
    ("UL1007 22AWG 0,33 мм²", "UL1007 0,35 мм²", False), ("UL1007 0,33 мм²", "UL1007 0,35 мм²", False), ("UL1007 0,35 мм²", "UL1007 0,5 мм²", True),
    ("Силикон 8AWG", "Силикон 8,37 мм²", False), ("Силикон 8AWG", "Силикон 10 мм²", False), ("Силикон 8AWG", "Силикон 16 мм²", True),
    ("Силикон 10 мм²", "Силикон 16 мм²", True), ("ПВАМ 0,33", "ПВАМ 0,35", True),
    ("UL1007 22AWG", "UL1061 22AWG", True), ("ПВАМ 0,35", "МГТФ 0,35", True), ("ПуГВ 1х1,0", "ПуГВ 1,0", False), ("ПуГВ 1х1,0", "ПуГВ 1х1,5", True),
    ("МС 16-13 0,08", "МС16-13-0,08", False), ("МС 16-13 0,08", "МС 15-11 0,08", True), ("НВ-4 красный 0,35 мм²", "НВ-4 0,35", False),
])
def test_two_wires(in_upd, ordered, differs):
    assert another_wire(read_wire(f"Провод {in_upd} черный"), read_wire(f"{ordered} красный")) is differs
    assert another_wire(read_wire(ordered), read_wire(in_upd)) is differs


@pytest.mark.parametrize("text", [
    "НВ-4", "НВ-4 черный", "НВ-4 600", "Провод", "Наконечник НВИ 1,5-4", "Наконечник для провода НВ-4 0,5", "Трубка ТУТ 3/1,5", "МГТФЭ 0,2", "UL10610 28AWG",
    "ПуГВ 2х1,0", "ПВАМ 0,35 0,5", "ПВАМ 0,35 черный 0,5", "ПВАМ 0,35 0,5 черный", "ПВАМ 0,35/0,5 мм²", "НВ-4 красный 2 шт", "НВ-4 красный 0,35", "ПВАМ 0,5 м",
    # a bare whole number is never a section, nor a gauge
    "ПуГВ 4", "ПуГВ 1х16", "UL1007 22", "UL1007 80°C 300V 22", "UL1007 22-26AWG", "UL1007 0AWG", "UL1007 1,6мм", "UL1007 22AWG 0,5 мм²", "ПуГВ 3 жилы 1,5 мм²",
    # a length, a diameter, a multiplier beside the section
    "ПВАМ 1,5 метра", "ПВАМ 1,5 метр", "ПВАМ 1,5 метров", "ПВАМ 1,5 мтр", "ПВАМ 1,5 пог.м", "UL1007 1,6", "UL1007 0,35", "Силикон 1,6",
    "UL1007 22AWG*2C", "UL1007 22AWGx2C", "UL1007 22AWG х 2C", "UL1007 22AWG×2", "UL1007 22AWG 2C", "UL1007 AWG22*2C", "UL1007 2х22AWG", "UL1007 2*22 AWG", "UL1007 2 x AWG22",
    "ПуГВ 1,5*2", "ПуГВ 1,5*2 мм²", "ПуГВ 1,5 мм² х 2", "ПуГВ 3G1,5 мм²",
    "НВМ. ГОСТ 17515-72", "", None])
def test_what_is_not_read_for_sure_is_not_read(text):
    assert read_wire(text) is None


def test_the_parts_of_a_text():
    read = read_wire("Провод НВ-4 600, 0,20 мм², (Красный), бухта 100 м, ГОСТ 17515-72")
    assert (read.series, read.mm2, read.shown) == ("НВ-4", .2, "НВ-4 0,20")
    read = read_wire("Провод UL1007 22 AWG 1,6мм 100 м белый")
    assert (read.awg, read.mm2, read.shown) == (22, None, "UL1007 22AWG")


def test_every_wire_of_the_reference_reads_as_its_own_cells_say():
    """«Сечение, мм2» and «AWG» of the bundled mirror — typed by people beside the mark, not taken from it."""
    read_, unread = 0, []
    for record in read_mirror(BUNDLED_MIRROR).tables[TechOperationTab.WIRE]:
        mark, area, gauge = (str(record.fields.get(name) or "").strip().replace(",", ".") for name in ("Марка", "Сечение, мм2", "AWG"))
        read = read_wire(mark)
        if read is None:
            unread.append(mark)
            continue
        read_ += 1
        assert read.awg is None or read.awg == int(gauge), mark
        assert read.mm2 is None or read.mm2 == float(area), mark
    assert read_ > 40 and [mark for mark in unread if hookup_series(mark)] == ["AGR2 Core 0.3"]  # «Core» is no part of a size


def test_every_wire_of_the_hookup_seed_is_its_own():
    seed = hookup_seed(json.loads((Path(__file__).parents[2] / "data/cables/hookup-wires.json").read_text(encoding="utf-8")))
    found = [(size, read_wire(size.mark)) for series in seed.series for size in series.sizes]
    assert len(found) == 97 and [size.mark for size, read in found if read is None] == ["ПВАМ 4", "ПВАМ 6", "ПуГВ 4", "ПуГВ 6", "ПуГВ 10", "ПуГВ 16"]
    found = [(size, read) for size, read in found if read]  # a bare whole number is no section
    for size, read in found:
        assert (str(read.awg) == size.awg) if read.awg else read.mm2 == float(size.section_mm2), size.mark
    for (one, left), (other, right) in combinations(found, 2):
        assert another_wire(left, right) is (one.mark != other.mark), (one.mark, other.mark)


def test_the_words_of_the_question():
    upd, orders = read_wire("НВ-4 0,20 черный"), [("артикуле", read_wire("НВ-4 0,20")), ("заказе", read_wire("Провод НВ-4 0,35")), ("счёте", read_wire("ПВАМ 0,20"))]
    assert wire_differs(upd, orders[:2]) == "в УПД — НВ-4 0,20, в заказе — НВ-4 0,35 — проверьте размер"
    assert wire_differs(upd, orders) == "в УПД — НВ-4 0,20, в заказе — НВ-4 0,35, в счёте — ПВАМ 0,20 — проверьте марку"
    assert wire_differs(upd, orders[:1]) == wire_differs(upd, []) == wire_differs(None, orders) == ""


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


def test_an_article_and_a_name_of_two_wires_name_none(reference):
    """Which of the two the scan misread is not known: the row goes as on `main`."""
    rows = [upd_row(0, "НВ-4 0,35", "500", "м", name="Провод НВ-4 0,20 черный")]
    orders = [Waiting(line(1, article="", name="Провод НВ-4 0,35 черный", ordered="500", unit="м"))]
    assert _colourless(propose(HEADER, rows, orders, BOOK, names=reference)) == _main(HEADER, rows, orders)
    assert _answer(propose(HEADER, rows, orders, BOOK, names=reference))["rows"][0].get("mark") in (None, "")
    agreed = [replace(rows[0], article="НВ-4 0,20 600")]
    assert _answer(propose(HEADER, agreed, orders, BOOK, names=reference))["rows"][0]["mark"] == "НВ-4 0,20"


def test_a_mark_of_no_series_is_told_by_the_base():
    names = book("чёрный", mark="ПВ-3 0,5")().wire_rows
    assert another_wire(read_mark("ПВ-3 0,50 черный", names("ПВ-3 0,50 черный")), read_wire("НВ-4 0,5"))
    assert not another_wire(read_mark("ПВ-3 0,50 черный", names("ПВ-3 0,50 черный")), read_mark("Провод ПВ-3 0.5", names("Провод ПВ-3 0.5")))
    assert read_mark("Провод ПВ-3 0,75", names("Провод ПВ-3 0,75")) is None  # not in the base: nothing is known of it


def test_a_gauge_is_not_silently_another_section():
    """Review of #1791: the green row was ticked onto «0,5» — a gauge against mm² was no difference at all."""
    orders = [order(1, "черный", mark="UL1007 22AWG"), order(2, "зеленый", mark="UL1007 0,5 мм²")]
    assert laid([printed(0, "зеленый", mark="UL1007 22AWG")], orders) == {"SM-01": (False, [0]), "SM-02": (False, [])}


def test_two_spellings_of_one_wire_add_up_on_a_questioned_line():
    rows = [printed(0, "черный", mark="НВ-4 600 0,20", quantity="300", article=False), printed(1, "черный", mark="НВ-4 0,20", quantity="200", article=False)]
    [item] = propose(HEADER, rows, [order(1, "красный", mark="НВ-4 0,20", article=False)], BOOK).lines
    assert (sorted(index for index, _ in item.rows), str(item.document_quantity), item.ticked) == ([0, 1], "500", False)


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


# (series, the section: mm² or a gauge) — the generator's own wire → how a paper may call the series
SERIES = {"НВ-4": ("НВ-4", "НВ4", "НВ 4", "HB-4"), "ПВАМ": ("ПВАМ",), "МГТФ": ("МГТФ",), "ПуГВ": ("ПуГВ", "ПУГВ"), "UL1007": ("UL1007", "UL 1007"),
          "силикон": ("Силиконовый провод", "Силикон", "Силиконовый")}
WIRES = [("НВ-4", .2), ("НВ-4", .35), ("НВ-4", .5), ("ПВАМ", .35), ("ПВАМ", .5), ("МГТФ", .35), ("ПуГВ", 1.0), ("ПуГВ", 1.5),
         ("UL1007", 22), ("UL1007", 26), ("UL1007", 28), ("силикон", 28), ("силикон", 30)]


def spelled(rnd: Random, wire: tuple[str, float], colour: str = "черный", *, bare: bool = False) -> str:
    """One of the many ways to write the wire; `bare` — also what is not read: «ПуГВ 1», «UL1007 0,35»."""
    series, size = wire
    volts = ""
    if series in ("UL1007", "силикон"):
        section = rnd.choice((f"{size}AWG", f"{size} AWG", f"AWG{size}", f"AWG {size}", f"{size}awg"))
        if bare and size == 22 and rnd.random() < .2:
            section = "0,35"
        volts = rnd.choice(("", "", "", "300V", "80°C 300V", "80°C", "200 °C 600 В"))
    else:
        number = rnd.choice((f"{size:g}", f"{size:.2f}" if size < 1 else f"{size:.1f}"))
        number = number.replace(".", rnd.choice((",", ",", ".")))
        units = (" мм²", "мм2", " кв.мм") if number == "1" and not bare else ("", "", " мм²", "мм2", " кв.мм", "мм")
        section = rnd.choice(("", "", "1х", "1*", "1 x ")) + number + rnd.choice(units)
        if rnd.random() < .05:
            section = f"1 жила {number} мм²"
        if series == "НВ-4":
            volts = rnd.choice(("", "", "600", "600 В", "600В", "1000 В"))
        elif series == "ПуГВ":
            volts = rnd.choice(("", "", "450/750 В", "750 В", "0,66 кВ", "450/750В"))
    parts = rnd.choice(([volts, section], [section, volts]))
    text = " ".join(filter(None, [rnd.choice(SERIES[series]), *parts]))
    lead = "" if text.lower().startswith("силиконовый провод") else rnd.choice(("", "Провод ", "Провод монтажный ", "Кабель ", "Пров. "))
    paint = rnd.choice((f" {colour}", f" ({colour})", f", {colour}", " черн."))
    return lead + text + paint + rnd.choice(("", "", " 100 м", " 100 метров", " 1,5 метра", ", бухта 500 м", " ГОСТ 17515-72"))


def test_one_wire_in_any_two_spellings_is_no_question(reference):
    rnd, ticked = Random(1791), 0
    for _ in range(4000):
        wire = rnd.choice(WIRES)
        upd, name, invoice = spelled(rnd, wire, bare=True), spelled(rnd, wire, bare=True), rnd.choice(("", spelled(rnd, wire, bare=True)))
        article = rnd.choice(("", name, spelled(rnd, wire, "черный")))
        orders = [Waiting(replace(line(1, article=article, name=name, ordered="500", unit="м"), document_name=invoice))]
        rows = [upd_row(0, rnd.choice(("", upd, article)), "500", "м", name=upd)]
        [item] = propose(HEADER, rows, orders, BOOK, names=reference).lines
        [before] = _main(HEADER, rows, orders)["lines"]
        assert item.wire_ok, (upd, name, invoice)
        assert (item.ticked, len(item.rows)) == (before["ticked"], len(before["rows"])), (upd, name)
        ticked += item.ticked
    assert ticked > 2000


def test_no_row_lands_silently_on_another_series_or_section(reference):
    rnd, crossed = Random(28), 0
    for _ in range(2000):
        ordered = [rnd.choice(WIRES) for _ in range(rnd.randint(1, 5))]
        said = [rnd.choice(WIRES) for _ in range(rnd.randint(1, 5))]
        orders, named = [], []
        for number, wire in enumerate(ordered, start=1):
            name = spelled(rnd, wire)
            billed = rnd.choice(WIRES) if rnd.random() < .15 else wire  # the invoice may name another wire: the lot is called by it
            invoice = spelled(rnd, billed) if billed != wire or rnd.random() < .3 else ""
            named.append({wire, billed})
            orders.append(Waiting(replace(line(number, article=rnd.choice(("", name)), name=name, ordered=rnd.choice(("100", "500")), unit="м",
                                               arrival=date(2026, 10, number)), document_name=invoice)))
        rows = []
        for index, wire in enumerate(said):
            text = spelled(rnd, wire)
            rows.append(upd_row(index, rnd.choice(("", text)), rnd.choice(("100", "500", "600")), "м", name=text))
        proposal, before = propose(HEADER, rows, orders, BOOK, names=reference), _main(HEADER, rows, orders)
        for item in proposal.lines:
            wires_of = named[int(item.line.legacy_id[3:]) - 1]
            for index, _share in item.rows:
                assert not item.ticked or wires_of == {said[index]}, (rows[index].name, item.line.name, item.line.document_name)
        placed = {index for item in proposal.lines for index, _ in item.rows}
        assert placed | set(proposal.unmatched) == set(range(len(rows))) and not placed & set(proposal.unmatched)
        crossed += any(item["ticked"] and any(named[int(item["line"]["id"][3:]) - 1] != {said[share["index"]]} for share in item["rows"]) for item in before["lines"])
    assert crossed > 600, crossed


def test_what_the_reader_does_not_read_goes_as_on_main(reference):
    """No size, several cores, two sizes, a mark nobody knows, another item: the frozen copy of the matching to the byte."""
    rnd = Random(7)
    unread = ("Провод НВ-4", "ПуГВ 4", "ПуГВ 6", "UL1007 22", "UL1007 26", "UL1007 1,6", "UL1007 22AWG*2C", "UL1007 2х22AWG", "UL1007 26AWGx2C", "ПВАМ 1,5 метра", "ПуГВ 2х1,0", "ПуГВ 3х1,5", "ПВАМ 0,35 0,5", "МГТФЭ 0,2", "Провод ПВ-9 1,0", "Наконечник для провода НВ-4 0,5", "Трубка ТУТ 3/1,5", "UL10610 28AWG")
    for _ in range(1500):
        pool = rnd.choice((unread, (*unread, spelled(rnd, rnd.choice(WIRES)))))  # among them one wire that is read
        orders = [Waiting(line(number, article=rnd.choice(("", text)), name=f"{text} черный", ordered=rnd.choice(("100", "500")), unit="м", arrival=date(2026, 10, number)))
                  for number, text in enumerate((rnd.choice(pool) for _ in range(rnd.randint(1, 4))), start=1)]
        rows = [upd_row(index, "", rnd.choice(("100", "500")), "м", name=f"{rnd.choice(pool)} черный") for index in range(rnd.randint(1, 4))]
        assert _colourless(propose(HEADER, rows, orders, BOOK, names=reference)) == _main(HEADER, rows, orders)


BLACK_35 = "Провод НВ-4 600 0,35 черный"


def test_the_server_asks_about_the_size_and_keeps_the_answer(wires):  # noqa: F811
    client, sessions = wires
    line_id = _wire_order(sessions, 1, "черный")  # НВ-4 600 0,20
    question = "в УПД — НВ-4 0,35, в заказе — НВ-4 0,20 — проверьте размер"
    before_release = _accept(client, sessions, line_id, BLACK_35, article="НВ-4 600 0,35", confirm_color=True)  # a window that asks only about the colour
    assert before_release.status_code == 422 and "Обновите страницу (вышла новая версия)" in before_release.json()["detail"]
    refused = _accept(client, sessions, line_id, BLACK_35, article="НВ-4 600 0,35", confirm_size=False)
    assert refused.status_code == 422 and refused.json()["detail"].startswith(f"SM-01: {question}. Подтвердите провод в строке")
    with sessions() as session:
        assert session.get(ReceivingLineRow, line_id).status == "В пути"
    assert _accept(client, sessions, line_id, BLACK_35, article="НВ-4 600 0,35", confirm_size=True).status_code == 200  # the colour agrees: one question
    _found, journal, lot = _outcome(sessions, line_id)
    assert journal["wire_colour"] == {"question": question, "name": lot["name"], "document": BLACK_35}


def test_both_questions_need_both_answers_and_peresort_needs_none(wires):  # noqa: F811
    client, sessions = wires
    green = "Провод НВ-4 600 0,35 зеленый"
    line_id = _wire_order(sessions, 1, "черный")
    for answer in ({"confirm_size": True}, {"confirm_size": False, "confirm_color": True}):
        refused = _accept(client, sessions, line_id, green, article="НВ-4 600 0,35", **answer)
        assert refused.status_code == 422 and "проверьте размер; в УПД — зелёный" in refused.json()["detail"]
    goes_back = _accept(client, sessions, line_id, green, article="НВ-4 600 0,35", confirm_size=False, deviation="peresort", quality_state=None, quality_basis="")
    assert goes_back.status_code == 200
    with sessions() as session:
        assert session.get(ReceivingLineRow, line_id).status == "Возврат"
        [event] = [item for item in session.scalars(select(AuditEventRow)) if item.event_type == "receiving.delivery_accepted"]
    assert "wire_colour" not in event.details["lines"][0]
