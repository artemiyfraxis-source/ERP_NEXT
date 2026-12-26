"""Several wires in one contact (coordinator 26.12.2026): who shares a contact is what the card says, wire by wire (`wires_by_contact`), and their norm is one for all of them together
(`resolve_terminal` of a `SharedContact`) — an entry that names these wires, else the height for their copper together, marked so; else a reason that says what to add to the base. The
height of ONE of the wires is never theirs. The force is that of one wire, the smaller one: a pull test pulls one of them."""

from __future__ import annotations

from dataclasses import asdict, replace
from decimal import Decimal
from random import Random
import re

import pytest

from app.modules.references.technology import (
    ONE_EACH, TWICE, UNKNOWN_COPPER, UNREAD, UNSAID, CrimpedWire, SharedContact, TerminalRecord, WireSection, read_shared_cell, resolve_terminal, shared_contact, wire_section, wires_by_contact,
)
from tests.references.test_crimp_cells import SEEDS, Cells

GOST = {"0.5": 20, "0.35": 22, "0.75": 18, "1.5": 16, "2.5": 14}
wire = lambda name: wire_section(name if "мм" in name or "AWG" in name or "Экран" in name else f"НВ4 {name}", GOST)  # noqa: E731
contact = lambda *names: shared_contact(map(wire, names))  # noqa: E731
ROW = TerminalRecord(article="T-1", maker="JST", applicator="A7", strip="2,5", awg_from="24", awg_to="16", mm2_from="0,2", mm2_to="1,5")
LENDER = replace(ROW, article="L-1", awg_from="30", awg_to="10", mm2_from="0,05", mm2_to="6", crimp_height="22 AWG: 9111; 20 AWG: 9222; 17 AWG: 9333", pull_force_min="22 AWG: 9444; 20 AWG: 9555")


def _ask(rows, *names: str, unsaid: bool = False):
    """(height, force, what stands beside the height, the reason) of these wires in one contact — of its line and of the operation's common fields alike."""
    rows = [rows] if isinstance(rows, TerminalRecord) else rows
    resolution = resolve_terminal([*rows, LENDER], "T-1", (shared_contact(map(wire, names), unsaid=UNSAID if unsaid else ""),))
    [item] = resolution.by_section
    assert (resolution.crimp_height, resolution.pull_force) == (item.crimp_height, item.pull_force)
    assert not item.gap or [value for name, value in asdict(item).items() if value and name not in ("section", "applicator", "gap")] == []
    return item.crimp_height, item.pull_force, item.height_note, item.gap


def _needs(why: str, entry: str) -> str:
    return f"{why} запись «{entry}» в справочнике терминала"


# --- who shares a contact

SAID = {
    # (the wires of an end: name, conductors, contacts), wires in each contact, contacts marked as double → what every contact holds
    "по одному": ([("22 AWG", 1, "1"), ("20 AWG", 1, "2")], 1, (), ["22 AWG", "20 AWG"]),
    "контакты не названы": ([("22 AWG", 2, ""), ("20 AWG", 1, "")], 1, (), ["22 AWG", "22 AWG", "20 AWG"]),
    "контакт дважды": ([("22 AWG", 1, "1"), ("22 AWG", 1, "1"), ("20 AWG", 1, "2")], 1, (), ["2×22 AWG", "20 AWG"]),
    "одно сечение и вместе, и отдельно": ([("20 AWG", 1, "3"), ("20 AWG", 1, "1"), ("20 AWG", 1, "1")], 1, (), ["20 AWG", "2×20 AWG"]),
    "жилы кабеля": ([("22 AWG", 4, "1 2 2 3")], 1, (), ["22 AWG", "2×22 AWG", "22 AWG"]),
    "три провода": ([("22 AWG", 1, "1"), ("20 AWG", 1, "1"), ("22 AWG", 1, "1")], 1, (), ["2×22 AWG + 20 AWG"]),
    "экран кабеля": ([("22 AWG", 1, "1"), ("Экран UL2464 22 AWG", 1, "1"), ("Экран UL2464 22 AWG", 1, "2")], 1, (), ["провод без сечения + 22 AWG", "22 AWG"]),
    "отметка и оба провода": ([("22 AWG", 1, "1"), ("20 AWG", 1, "1"), ("20 AWG", 1, "")], 1, ("1",), ["22 AWG + 20 AWG", "20 AWG"]),
    "отметка, второй провод не назван": ([("22 AWG", 1, "1"), ("20 AWG", 1, ""), ("18 AWG", 1, "2")], 1, ("1",), ["18 AWG", "22 AWG + 20 AWG"]),
    "отметка, второй — один из двух": ([("22 AWG", 1, "1"), ("20 AWG", 1, ""), ("18 AWG", 1, "")], 1, ("1",), ["22 AWG, 20 AWG, 18 AWG вместе"]),
    "отметка, оба не названы": ([("22 AWG", 1, ""), ("20 AWG", 2, "")], 1, ("7",), ["22 AWG, 20 AWG вместе"]),
    "отметка, не названы одинаковые": ([("20 AWG", 1, "1"), ("22 AWG", 1, "2"), ("20 AWG", 2, "")], 1, ("1",), ["22 AWG", "2×20 AWG", "20 AWG"]),
    "отметка, один провод на два места": ([("20 AWG", 1, "")], 1, ("7",), ["20 AWG"]),
    "отметка осталась от снятого провода": ([("22 AWG", 1, "1"), ("20 AWG", 1, "2")], 1, ("1",), ["22 AWG", "20 AWG"]),
    "двойной, одинаковые": ([("20 AWG", 4, "")], 2, (), ["2×20 AWG", "2×20 AWG"]),
    "двойной, нечётное число": ([("20 AWG", 1, ""), ("20 AWG", 2, "")], 2, (), ["2×20 AWG", "20 AWG"]),
    "двойной, нечётное число, контакты названы": ([("20 AWG", 1, "1"), ("20 AWG", 1, "1"), ("20 AWG", 1, "2")], 2, (), ["2×20 AWG", "20 AWG"]),
    "двойной, одинаковые, назван один контакт": ([("20 AWG", 3, "1 1")], 2, (), ["2×20 AWG", "20 AWG"]),
    "двойной, все в одном": ([("22 AWG", 1, "1"), ("20 AWG", 1, "")], 2, (), ["22 AWG + 20 AWG"]),
    "двойной, контакты разделяют пару листа": ([("22 AWG", 1, "1"), ("20 AWG", 1, "2"), ("22 AWG", 1, ""), ("20 AWG", 1, "")], 2, (), ["22 AWG, 20 AWG вместе"]),
    "двойной, одинаковые, контакты названы у половины": ([("20 AWG", 4, "1 2")], 2, (), ["2×20 AWG", "2×20 AWG"]),
    "жил здесь нет, только экран": ([("22 AWG", 0, ""), ("Экран LiYCY 4x0,5", 1, "3"), ("20 AWG", 1, "3")], 1, (), ["провод без сечения + 20 AWG"]),
    "двойной, как в листе": ([("22 AWG", 1, ""), ("20 AWG", 1, ""), ("20 AWG", 1, ""), ("20 AWG", 1, "")], 2, (), ["22 AWG + 20 AWG", "2×20 AWG"]),
    "двойной, контакты согласны с листом": ([("22 AWG", 1, "1"), ("20 AWG", 1, "1"), ("22 AWG", 1, "2"), ("20 AWG", 1, "2")], 2, (), ["22 AWG + 20 AWG"] * 2),
    "двойной, контакты против листа": ([("22 AWG", 1, "1"), ("20 AWG", 1, "2"), ("22 AWG", 1, "1"), ("20 AWG", 1, "2")], 2, (), ["22 AWG, 20 AWG вместе"]),
    "двойной, строки по две жилы, контакты названы": ([("22 AWG", 2, "1 2"), ("20 AWG", 2, "1 2")], 2, (), ["22 AWG + 20 AWG"] * 2),
    "двойной, строки по две жилы, контакты против листа": ([("22 AWG", 2, "1 1"), ("20 AWG", 2, "2 2")], 2, (), ["22 AWG, 20 AWG вместе"]),
    "двойной, строки по две жилы": ([("22 AWG", 2, ""), ("20 AWG", 2, "")], 2, (), ["22 AWG, 20 AWG вместе"]),
    "двойной, три в одном контакте": ([("20 AWG", 4, "1 1 1 2")], 2, (), ["20 AWG вместе"]),
    "двойной, три в одном, четвёртый не назван": ([("20 AWG", 4, "1 1 1")], 2, (), ["20 AWG вместе"]),
    "по три": ([("20 AWG", 1, ""), ("22 AWG", 1, ""), ("20 AWG", 1, "")], 3, (), ["22 AWG + 2×20 AWG"]),
}


@pytest.mark.parametrize("case", SAID)
def test_who_shares_a_contact_is_what_the_card_says(case):
    rows, per, doubled, expected = SAID[case]
    held = wires_by_contact([CrimpedWire.named(name, wire(name), count, contacts.split()) for name, count, contacts in rows], per=per, doubled=doubled)
    assert [what.label for what, _places in held] == expected and [what.label for what, _places in held if isinstance(what, SharedContact) and what.unsaid] == [name for name in expected if "вместе" in name]
    # every wire of the card is somewhere
    assert {place for _what, places in held for place in places} == {place for place, (_name, count, _contacts) in enumerate(rows) if count}


@pytest.mark.parametrize("rows, per", [([("22 AWG", 1, "1"), ("20 AWG", 1, "2")], 2), ([("20 AWG", 4, "1 2 3 4")], 2), ([("20 AWG", 1, str(contact)) for contact in range(1, 5)], 2),
                                       ([("20 AWG", 4, "1 1 2 3")], 2), ([("20 AWG", 4, "1 2 3")], 2), ([("20 AWG", 4, "1 2 3 4")], 3)])
def test_a_double_crimp_whose_contacts_are_named_one_by_one_contradicts_itself(rows, per):
    """The sheet says «двойной обжим» and names more contacts than that leaves: nobody can say what is crimped, so there is a reason of its own and no norm — not the sum either."""
    [(what, places)] = wires_by_contact([CrimpedWire.named(name, wire(name), count, contacts.split()) for name, count, contacts in rows], per=per)
    assert (what.unsaid, set(places)) == (ONE_EACH, set(range(len(rows))))
    [item] = resolve_terminal([replace(ROW, crimp_height="20 AWG: 1,00; 17 AWG: 1,30; 22+20 AWG: 1,12; 20+20 AWG: 1,33", pull_force_min="22 AWG: 44; 20 AWG: 60")], "T-1", (what,)).by_section
    assert (item.crimp_height, item.pull_force, item.gap) == ("", "", ONE_EACH)
    # one wire of a «двойной обжим» end, and as many contacts as the pairs need, are no contradiction
    assert wires_by_contact([CrimpedWire.named("20 AWG", wire("20 AWG"), 1, ["1"])], per=2) == [(wire("20 AWG"), (0,))]


def test_an_end_without_wires_holds_nothing():
    assert wires_by_contact([]) == wires_by_contact([], per=2) == []


# --- how they are named, by the card and by the base

def test_the_wires_of_a_contact_are_named_from_the_thinnest():
    assert [contact(*names).label for names in (("20 AWG", "22 AWG"), ("0,5", "0,5"), ("1", "0,5"), ("0,5", "22 AWG"), ("20 AWG",) * 3)] == [
        "22 AWG + 20 AWG", "2×0,5 мм² (20 AWG)", "0,5 мм² (20 AWG) + 1 мм² (18 AWG)", "22 AWG + 0,5 мм² (20 AWG)", "3×20 AWG"]
    assert contact("20 AWG", "22 AWG") == contact("22 AWG", "20 AWG") and contact("0,5", "0,5").copper == 1 and contact("0,5", "22 AWG").copper == Decimal("0.83")
    assert shared_contact([wire("22 AWG"), WireSection()]).copper == 0


@pytest.mark.parametrize("names", [("22 AWG", "20 AWG"), ("0,5", "0,5"), ("1", "0,5"), ("22 AWG", "0,5"), ("20 AWG",) * 3, ("17 AWG", "13 AWG"), ("0,2", "0,35", "1,5")])
def test_an_entry_written_as_the_reason_asks_gives_the_norm(names):
    """The reason names the entry the technologist has to add: added so, it must be read as the entry of these very wires, by both cells, and must not close the cell for one wire."""
    row = replace(ROW, awg_from="28", awg_to="10", mm2_from="0,08", mm2_to="6", crimp_height="20 AWG: 1,00; 16 AWG: 1,40", pull_force_min="20 AWG: 60")
    *_nothing, reason = _ask(row, *names)
    asked = re.search(r"запись «(.+?)»", reason)[1] if reason else contact(*names).entry
    added = replace(row, crimp_height=f"{row.crimp_height}; {asked}: 1,55 ± 0,05", pull_force_min=f"{row.pull_force_min}; {asked}: 70")
    assert _ask(added, *names) == ("1,55 ± 0,05", "70", "", "")
    [one] = resolve_terminal([added], "T-1", (wire("20 AWG"),)).by_section
    assert (one.crimp_height, one.pull_force) == ("1,00", "60")


# --- the norm: every case × the height and the force

HEIGHTS = {
    "запись этих проводов": ("22+20 AWG: 1,12 ± 0,03; 20 AWG: 1,00", ("20 AWG", "22 AWG"), "1,12 ± 0,03", "", ""),
    "записаны другие провода вместе": ("22+20 AWG: 1,12 ± 0,03; 17 AWG: 1,30", ("20 AWG", "20 AWG"), "", "", _needs("в ячейке записаны другие провода вместе — для этих нужна", "20+20 AWG")),
    "сумма точно": ("0,5 мм2: 0,95; 1 мм2: 1,22 - 1,30", ("0,5", "0,5"), "1,22 - 1,30", "1", ""),
    "сумма в пределах 10 %": ("20 AWG: 1,00; 17 AWG: 1,30", ("0,5", "0,5"), "1,30", "1", ""),
    "сумма между записями": ("20 AWG: 1,00; 18 AWG: 1,20", ("22 AWG", "22 AWG"), "", "", _needs("для суммы сечений 0,66 мм² в ячейке нет записи — нужна", "22+22 AWG")),
    "сумма вне диапазона контакта": ("20 AWG: 1,00; 16 AWG: 1,40", ("16 AWG", "16 AWG"), "", "",
                                     _needs("сумма сечений 2,62 мм² вне диапазона терминала 0,2–1,5 мм² — нужен другой терминал или", "16+16 AWG")),
    "ячейка разобрана не вся": ("20 AWG: 1,00; 17 AWG: 1,30 (лужёный)", ("20 AWG", "20 AWG"), "", "", f"{UNREAD}; несколько проводов вместе записывают «20+20 AWG»"),
    "карта не говорит, кто с кем": ("20 AWG: 1,00; 17 AWG: 1,30", ("20 AWG", "20 AWG", "?"), "", "", UNSAID),
}
# A contact whose base has no height at all (a lug): the force alone.
FORCES = {
    "запись этих проводов": ("22+20 AWG: 47; 20 AWG: 60; 22 AWG: 44", ("20 AWG", "22 AWG"), "47", ""),
    "записаны другие провода вместе": ("22+20 AWG: 47; 20 AWG: 60", ("20 AWG", "20 AWG"), "", _needs("в ячейке записаны другие провода вместе — для этих нужна", "20+20 AWG")),
    "сумма точно": ("20 AWG: 60; 17 AWG: 108; 16 AWG: 135", ("20 AWG", "20 AWG"), "60", ""),  # of one wire, not 108 of their copper together
    "сумма в пределах 10 %": ("20 AWG: 60; 18 AWG: 90", ("0,75", "0,75"), "90", ""),
    "сумма между записями": ("22 AWG: 44; 20 AWG: 60; 18 AWG: 90", ("22 AWG", "22 AWG"), "44", ""),
    "сумма вне диапазона контакта": ("16 AWG: 135", ("16 AWG", "16 AWG"), "", _needs("сумма сечений 2,62 мм² вне диапазона терминала 0,2–1,5 мм² — нужен другой терминал или", "16+16 AWG")),
    "ячейка разобрана не вся": ("20 AWG: 60; 18 AWG медный: 90", ("20 AWG", "20 AWG"), "", f"{UNREAD}; несколько проводов вместе записывают «20+20 AWG»"),
    "карта не говорит, кто с кем": ("20 AWG: 60", ("20 AWG", "20 AWG", "?"), "", UNSAID),
}
assert HEIGHTS.keys() == FORCES.keys() and len(HEIGHTS) == 8


@pytest.mark.parametrize("case", HEIGHTS)
def test_the_height_of_several_wires(case):
    cell, names, height, copper, reason = HEIGHTS[case]
    names, unsaid = [name for name in names if name != "?"], "?" in names
    note = f"по сумме сечений {copper} мм² — подтвердить на пробных образцах" if copper else ""
    # with the forces of single sizes beside it: the smaller one stands beside a height and never beside a reason
    force = {"22 AWG": "44"}.get(min(names, key=lambda name: wire(name).copper), "60") if height else ""
    assert _ask(replace(ROW, crimp_height=cell, pull_force_min="22 AWG: 44; 20 AWG: 60; 16 AWG: 135"), *names, unsaid=unsaid) == (height, force, note, reason)
    assert _ask(replace(ROW, crimp_height=cell), *names, unsaid=unsaid) == (height, "", note, reason)  # the base has no force: the sheet says «не задано»


@pytest.mark.parametrize("case", FORCES)
def test_the_force_of_several_wires_where_the_base_has_no_height(case):
    cell, names, force, reason = FORCES[case]
    names, unsaid = [name for name in names if name != "?"], "?" in names
    row = replace(ROW, mm2_to="1,4") if case == "сумма в пределах 10 %" else ROW
    assert _ask(replace(row, pull_force_min=cell), *names, unsaid=unsaid) == ("", force, "", reason)


def test_the_force_is_that_of_the_weaker_wire():
    of = lambda low, high="", height="17 AWG: 1,30; 0,85", *names: _ask(replace(ROW, crimp_height="20 AWG: 1,00; 18 AWG: 1,20; 17 AWG: 1,30", pull_force_min=low, pull_force_max=high), *(names or ("22 AWG", "20 AWG")))[1]  # noqa: E731
    assert [of(low) for low in ("22 AWG: 44; 20 AWG: 60", "22 AWG: 60; 20 AWG: 44", "22–20 AWG: 9,8–39,2", "55")] == ["44", "44", "9,8–39,2", "55"]
    assert of("22 AWG: 29; 20 AWG: 40", "22 AWG: 44; 20 AWG: 60") == "29–44" and of("22+20 AWG: 47", "22+20 AWG: 60") == "47–60"
    assert of("20 AWG: 60") == of("22+22 AWG: 44; 20+20 AWG: 60") == ""  # not given for each of them: the height alone, the sheet says «не задано»
    brackets = replace(ROW, crimp_height="22 AWG: 0,90 (44 Н); 20 AWG: 1,00 (60 Н); 18 AWG: 1,20 (90 Н)")
    assert _ask(brackets, "22 AWG", "20 AWG")[:2] == ("1,20", "44")
    assert _ask(replace(brackets, crimp_height="22+20 AWG: 1,12 (47 Н); 22 AWG: 0,90 (44 Н)"), "22 AWG", "20 AWG")[:2] == ("1,12", "47")


def test_a_contact_the_base_says_nothing_of():
    assert _ask([], "20 AWG", "20 AWG") == ("", "", "", "")  # no such terminal: said as of one wire
    assert _ask(ROW, "20 AWG", "20 AWG") == ("", "", "", "")  # an empty row: neither a number nor a reason, as of one wire
    lug = replace(ROW, awg_from="16", awg_to="14", mm2_from="1,5", mm2_to="2,5", pull_force_min="16 AWG: 135; 14 AWG: 200")
    assert _ask(lug, "0,75", "0,75") == ("", "", "", _needs("усилия отрыва для этих проводов в строке терминала нет — нужна", "0,75+0,75 мм²"))
    assert _ask(replace(ROW, awg_from="", awg_to="", mm2_from="", mm2_to="", crimp_height="20 AWG: 1,00"), "24 AWG", "24 AWG")[3] == _needs("для двух проводов в контакте нужна", "24+24 AWG")
    assert _ask(replace(ROW, awg_from="", awg_to="", mm2_from="", mm2_to="", crimp_height="20 AWG: 1,00"), *("24 AWG",) * 3)[3] == _needs("для трёх проводов в контакте нужна", "24+24+24 AWG")
    assert _ask(replace(ROW, crimp_height="20 AWG: 1,00"), "20 AWG", "провод мм")[3] == UNKNOWN_COPPER
    assert _ask(replace(ROW, crimp_height="20 AWG: 1,00; 20 AWG: 1,10"), "24 AWG", "24 AWG")[3] == TWICE


def test_of_the_entries_for_the_copper_the_nearest_size_goes_first():
    of = lambda cell, *names, **row: _ask(replace(ROW, crimp_height=cell, **row), *names)[::3]  # noqa: E731
    assert of("0,95 мм2: 1,10; 1,05 мм2: 1,20; 1,1 мм2: 1,30", "0,5", "0,5") == ("1,20", "")  # 1,05 is off by 5 %, 0,95 by 5,3 %
    assert of("28–16 AWG: 0,90; 17 AWG: 1,30", "0,5", "0,5") == ("1,30", "") and of("28–16 AWG: 0,90; 17 AWG: 1,30", "22 AWG", "22 AWG") == ("0,90", "")
    assert of("18 AWG (0,75 мм²): 1,00; 18 AWG (0,85 мм²): 1,05", "0,35", "0,35") == ("1,00", "")
    assert of("1,14 - 1,24", "22 AWG", "22 AWG") == ("1,14 - 1,24", "")  # one height for the whole row: their copper is in its range
    assert of("20 AWG: 1,00; 17 AWG: —", "20 AWG", "20 AWG") == ("", _needs("для суммы сечений 1,04 мм² в ячейке нет записи — нужна", "20+20 AWG"))
    assert of("0,99 мм2: 1,10; 18 AWG: 1,20", "0,5", "0,5")[1].startswith(UNREAD)  # gauges beside sections
    assert of("0,8 мм2: 1,10; 1,25 мм2: 1,20", "0,5", "0,5")[1].startswith("для суммы сечений 1 мм² в ячейке нет записи")
    assert of("1,152 мм2: 1,10; 1,25 мм2: 1,20", "0,6", "0,6") == ("", _needs("для суммы сечений 1,2 мм² в ячейке подходят две разные записи — нужна", "0,6+0,6 мм²"))  # equally near
    assert of("1,152 мм2: 1,10; 1,25 мм2: 1,10", "0,6", "0,6") == ("1,10", "")


def test_the_row_that_holds_their_copper_gives_the_norm():
    """Two rows of one contact: the wires alone are in the thin one, together in the thick one. Nothing is calculated for them by ±10 %, and a row that is not read may name them."""
    thin = replace(ROW, awg_from="24", awg_to="20", mm2_from="0,2", mm2_to="0,5", applicator="A1", strip="2,0", crimp_height="22 AWG: 0,90; 20 AWG: 1,00", pull_force_min="22 AWG: 44; 20 AWG: 60")
    thick = replace(ROW, awg_from="18", awg_to="16", mm2_from="0,8", mm2_to="1,5", applicator="A2", strip="3,0", crimp_height="17 AWG: 1,30; 16 AWG: 1,40", pull_force_min="17 AWG: 108")
    assert _ask([thin, thick], "20 AWG", "20 AWG") == ("1,30", "60", "по сумме сечений 1,04 мм² — подтвердить на пробных образцах", "")
    [item] = resolve_terminal([thin, thick], "T-1", (contact("20 AWG", "20 AWG"),)).by_section
    assert item.applicator == "A2"
    assert _ask([thin, replace(thick, crimp_height="17 AWG: 1,30 (2 провода)")], "20 AWG", "20 AWG")[3].startswith(UNREAD)
    assert _ask([replace(thin, crimp_height="20 AWG: 1,00 (2 провода)"), thick], "20 AWG", "20 AWG")[3].startswith(UNREAD)
    named = replace(thin, crimp_height="22 AWG: 0,90; 20+20 AWG: 1,33", pull_force_min="")
    assert _ask([thick, named], "20 AWG", "20 AWG") == ("1,33", "", "", "")  # the entry that names them goes before their copper, in whichever row
    assert _ask([replace(thick, crimp_height="16 AWG: 1,40 медный"), named], "20 AWG", "20 AWG")[0] == "1,33"
    far = _ask([thin], "20 AWG", "20 AWG")[3]
    assert far.startswith("сумма сечений 1,04 мм² вне диапазона терминала 0,2–0,5 мм²")


def test_the_entry_that_names_these_wires_is_read_to_the_last_sign():
    of = lambda cell, *names, **row: _ask(replace(ROW, crimp_height=cell, **row), *names)  # noqa: E731
    named = "3×20 AWG: 1,55; 20+20 AWG: 1,33; 0,5+0,5 мм²: 1,31"
    assert [of(named, *names)[0] for names in (("20 AWG",) * 3, ("20 AWG",) * 2, ("0,5",) * 2)] == ["1,55", "1,33", "1,31"]  # as many wires as it names; of two near entries the nearer
    # «—» is no height: neither the dash is printed, nor the height for the copper of both
    assert of("22+20 AWG: —; 18 AWG: 1,20", "22 AWG", "20 AWG")[::3] == ("", _needs("в ячейке записаны другие провода вместе — для этих нужна", "22+20 AWG"))
    assert of("22+20 AWG: 1,12", "22 AWG", "20 AWG", pull_force_min="20 AWG: 60 медный")[::3] == ("", UNREAD)  # a row with a cell that is not known gives nothing, as to one wire


def test_of_several_rows_the_one_for_their_copper_answers_alone():
    low = replace(ROW, mm2_from="0,2", mm2_to="0,5", awg_from="24", awg_to="20", applicator="A1", crimp_height="24+24 AWG: 0,80; 20 AWG: 1,00")
    high = replace(ROW, mm2_from="0,6", mm2_to="1,5", awg_from="18", awg_to="16", applicator="A2", crimp_height="17 AWG: 1,30; 16 AWG: 1,40")
    assert _ask([low, high], "20 AWG", "20 AWG")[0] == "1,30"  # wires named together in another row do not close this one
    assert _ask([high, replace(high, mm2_from="1", mm2_to="1", crimp_height="17 AWG: 1,33")], "20 AWG", "20 AWG")[0] == "1,33"  # a row of one size goes before a range
    assert resolve_terminal([low, high], "T-1", (contact("18 AWG", "18 AWG"),)).applicator == "A2"  # of the row for one of these wires, not of the first row
    # the force of each wire is that of its own row, and a row that is not known gives none
    named, other = replace(ROW, mm2_from="0,3", mm2_to="0,35", awg_from="22", awg_to="22", crimp_height="22+20 AWG: 1,12", pull_force_min="22 AWG: 44"), replace(ROW, mm2_from="0,5", mm2_to="1", awg_from="20", awg_to="18", crimp_height="20 AWG: 1,00", pull_force_min="20 AWG: 40")
    assert _ask([named, other], "22 AWG", "20 AWG") == ("1,12", "40", "", "")
    assert _ask([named, replace(other, crimp_height="20 AWG: 1,00 медный")], "22 AWG", "20 AWG") == ("1,12", "", "", "")


def test_the_range_of_a_contact_is_read_from_whichever_end_and_by_its_gauges_where_it_has_no_sections():
    for row in (replace(ROW, mm2_from="", mm2_to=""), replace(ROW, mm2_from="", mm2_to="", awg_from="16", awg_to="24"), replace(ROW, mm2_from="1,31", mm2_to="0,2")):
        row = replace(row, crimp_height="17 AWG: 1,30; 13 AWG: 1,80")
        assert _ask(row, "20 AWG", "20 AWG")[0] == "1,30"
        assert _ask(row, "16 AWG", "16 AWG")[3].startswith("сумма сечений 2,62 мм² вне диапазона терминала 0,2–1,31 мм²")


def test_a_height_taken_by_a_range_says_so():
    by_range = lambda cell, **row: resolve_terminal([replace(ROW, crimp_height=cell, **row)], "T-1", (contact("20 AWG", "20 AWG"),)).by_section[0].range_only  # noqa: E731
    assert [by_range("17 AWG: 1,30"), by_range("18–16 AWG: 1,30"), by_range("1,30"), by_range("1,30", mm2_from="1", mm2_to="1"), by_range("20+20 AWG: 1,33")] == [False, True, True, False, False]


def test_wires_together_and_alone_in_one_operation_have_a_line_each():
    row = replace(ROW, crimp_height="20 AWG: 1,00; 17 AWG: 1,30", pull_force_min="20 AWG: 60")
    resolution = resolve_terminal([row], "T-1", (contact("20 AWG", "20 AWG"), wire("20 AWG"), contact("20 AWG", "20 AWG")))
    assert [(item.section, item.crimp_height, item.pull_force, bool(item.height_note)) for item in resolution.by_section] == [("2×20 AWG", "1,30", "60", True), ("20 AWG", "1,00", "60", False)]
    assert (resolution.crimp_height, resolution.pull_force) == ("2×20 AWG: 1,30; 20 AWG: 1,00", "60")
    held = resolve_terminal([replace(row, crimp_height="20 AWG: 1,00")], "T-1", (contact("20 AWG", "20 AWG"), wire("20 AWG")))
    assert (held.crimp_height, held.pull_force) == ("20 AWG: 1,00", "20 AWG: 60")  # beside a contact with a reason the number says whose it is
    alone = resolve_terminal([replace(ROW, crimp_height="1,10", pull_force_min="55", mm2_to="0,5", awg_to="20")], "T-1", (contact("20 AWG", "20 AWG"),))
    assert (alone.crimp_height, alone.pull_force) == ("", "")  # nor the value of the whole row, which is one wire's


@pytest.mark.parametrize("seed", SEEDS)
def test_a_number_of_several_wires_is_theirs_or_there_is_a_reason(seed):
    """Random cells, clean and spoiled: a height is the entry that names these wires, or — marked — one for a size or a range within 10 % of their copper; beside a reason there is no number."""
    cells, random, seen = Cells(2026 + seed), Random(seed), {"named": 0, "summed": 0, "reason": 0}
    names = ("24 AWG", "22 AWG", "20 AWG", "18 AWG", "0,2", "0,35", "0,5", "0,75")
    for turn in range(700):
        (height, *_h), (force, *_f) = cells.known(False), cells.known(True)
        if turn % 4 == 0:
            height = cells.spoiled(height)
        both = [random.choice(names) for _ in range(random.choice((2, 2, 2, 3)))]
        if turn % 3 == 0:
            height = f"{height.rstrip('; ' + chr(10))}\n{contact(*both).entry}: 6,{turn:03d}"
        row, held = replace(ROW, awg_from="30", awg_to="10", mm2_from="0,05", mm2_to="6", crimp_height=height, pull_force_min=force), contact(*both)
        [item] = resolve_terminal([row, LENDER], "T-1", (held,)).by_section
        entries = read_shared_cell(height).entries
        if item.gap:
            seen["reason"] += 1
            assert (item.crimp_height, item.pull_force, item.height_note) == ("", "", "")
        elif not item.crimp_height:
            assert not height.strip() or height.strip() == "—"
        elif item.summed:
            seen["summed"] += 1
            assert not any(entry.wires for entry in entries)
            of = [entry for entry in entries if entry.value == item.crimp_height]
            assert of and all(not entry.listed or any(low * 9 <= held.copper * 10 and held.copper * 10 <= high * 11 for low, high in [
                entry.mm2 or tuple(WireSection(awg).copper for awg in entry.awg)]) for entry in of), (height, both)
        else:
            seen["named"] += 1
            [entry] = [entry for entry in entries if entry.wires and entry.value == item.crimp_height]
            assert len(entry.wires) == len(both) and all(its.copper * 9 <= own.copper * 10 and own.copper * 10 <= its.copper * 11 for own, its in zip(held.wires, entry.wires)), (height, both)
        assert not re.search(r"9\d{3}", f"{item.crimp_height} {item.pull_force}") and not item.pull_calculated and not item.calculated  # nothing is lent or calculated
    assert min(seen.values()) > 40, seen
