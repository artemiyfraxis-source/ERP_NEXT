"""How much thicker than the last wire of a contact's table a wire may be and still take the «+10 %» height. Owner 28.12.2026, answering «Во сколько раз провод может быть
толще последнего в таблице обжима?»: «не более 2 шагов по авг у больших и не больше 1 шага у маленьких». Beyond it — no height, no pull-off force, the reason instead."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.modules.references.technology import (
    LARGE_CONTACT_AWG, TerminalRecord, WireSection, fold_wire_section, outside_range_reason, resolve_terminal, shared_contact, wire_section,
)

WORKSHOP = {"0.35": 22, "0.5": 20, "0.75": 18, "1": 17, "1.5": 16, "2.5": 14, "4": 12, "6": 10}  # СПР.КАБ of the shop; 1 мм² is 18 for a crimp
LENDER = TerminalRecord(article="L-1", maker="JST", awg_from="30", awg_to="4", pull_force_min="; ".join(f"{awg} AWG: {400 - awg * 10}" for awg in range(4, 31)))


def contact(end: int, **more) -> TerminalRecord:
    """A contact whose table is 28 AWG … `end`."""
    return TerminalRecord(article="T-1", maker="JST", applicator="A7", **{"awg_from": "28", "awg_to": str(end), "crimp_height": f"28 AWG: 0,50; {end} AWG: 1,00", **more})


def ask(end: int, wire: WireSection, **more):
    [item] = resolve_terminal((contact(end, **more), LENDER), "T-1", (wire,)).by_section
    return item


def reason(end: int, steps: str, limit: int) -> str:
    return f"провод толще последнего в таблице контакта ({end} AWG) на {steps} по AWG, допустимо не больше {limit}"


@pytest.mark.parametrize(("end", "last", "past", "steps", "limit"), [
    (22, 20, 18, "2 шага", 1), (20, 18, 16, "2 шага", 1), (18, 14, 12, "3 шага", 2), (17, 14, 12, "2,5 шага", 2), (16, 12, 10, "3 шага", 2),
    (19, 17, 16, "1,5 шага", 1), (18, 14, 13, "2,5 шага", 2), (17, 13, 12, "2,5 шага", 2)])  # odd gauges are half a step
def test_the_last_wire_that_has_a_calculated_norm_and_the_first_that_has_none(end, last, past, steps, limit):
    allowed = ask(end, WireSection(last))
    assert (allowed.crimp_height, allowed.pull_force, allowed.height_from, allowed.gap) == ("1,10", str(400 - last * 10), f"{end} AWG", "")
    refused = resolve_terminal((contact(end), LENDER), "T-1", (WireSection(past),))
    [item] = refused.by_section
    assert (item.crimp_height, item.pull_force, item.calculated, item.height_note, item.pull_note, item.found, item.gap) == ("", "", False, "", "", False, reason(end, steps, limit))
    assert (refused.crimp_height, refused.pull_force, refused.applicator) == ("", "", "A7")


@pytest.mark.parametrize(("end", "allowed", "refused"), [(22, "0,5", "0,75"), (20, "0,75", "1,5"), (20, "1", "1,5"), (18, "2,5", "4"), (17, "2,5", "4"), (16, "4", "6")])
@pytest.mark.parametrize("table", [WORKSHOP, None], ids=["карта цеха", "без карты"])
def test_a_wire_named_by_its_section_goes_by_the_gauge_of_the_workshop(end, allowed, refused, table):
    assert ask(end, wire_section(f"НВ4 {allowed}", table)).crimp_height == "1,10"
    assert ask(end, wire_section(f"НВ4 {refused}", table)).gap.startswith("провод толще последнего в таблице контакта")


def test_the_reason_of_the_walkthrough_and_its_numbers_in_words():
    """804К.1 КБ6: 2,5 мм² on SXH-001T-P0.6 had 0,77–0,88 мм and 311 Н, the height of 0,5 мм²."""
    assert ask(22, wire_section("НВ4 2,5", WORKSHOP)).gap == "провод толще последнего в таблице контакта (22 AWG) на 4 шага по AWG, допустимо не больше 1"
    assert [ask(26, WireSection(awg)).gap.partition(" на ")[2].partition(" по ")[0] for awg in (22, 16, 15, 4)] == ["2 шага", "5 шагов", "5,5 шага", "11 шагов"]


def test_a_folded_core_is_its_doubled_section():
    """0,35 мм² folded is 0,7 мм² — 18 AWG: two steps past 22 AWG, one past 20 AWG."""
    folded = fold_wire_section(wire_section("НВ4 0,35", WORKSHOP), WORKSHOP)
    assert (folded.awg, folded.mm2) == (18, Decimal("0.700"))
    assert (ask(20, folded).crimp_height, ask(22, folded).gap) == ("1,10", reason(22, "2 шага", 1))
    assert ask(22, wire_section("НВ4 0,35", WORKSHOP)).found
    # 2,5 мм² folded is 5 мм², 10 AWG
    folded = fold_wire_section(wire_section("НВ4 2,5", WORKSHOP), WORKSHOP)
    assert (ask(14, folded).crimp_height, ask(16, folded).gap) == ("1,10", reason(16, "3 шага", 2))


def test_wires_together_in_one_contact_are_judged_by_their_own_rule():
    """Nothing is calculated by «+10 %» for them, so nothing changes: the reason is that of their copper (`_shared_norm`)."""
    pair = shared_contact((WireSection(18, Decimal("0.75")), WireSection(18, Decimal("0.75"))))
    [item] = resolve_terminal((contact(22, mm2_from="0,08", mm2_to="0,35"), LENDER), "T-1", (pair,)).by_section
    assert item.gap == "сумма сечений 1,5 мм² вне диапазона терминала 0,08–0,35 мм² — нужен другой терминал или запись «18+18 AWG» в справочнике терминала".replace("18+18 AWG", pair.entry)


def test_beside_a_wire_with_a_reason_the_other_wire_keeps_its_norm():
    result = resolve_terminal((contact(22), LENDER), "T-1", (WireSection(22), WireSection(20), WireSection(16)))
    assert [(item.crimp_height, bool(item.gap)) for item in result.by_section] == [("1,00", False), ("1,10", False), ("", True)]
    assert (result.crimp_height, result.pull_force) == ("22 AWG: 1,00; 20 AWG: 1,10", "20 AWG: 200")


def test_the_table_of_a_contact_is_the_heights_not_its_range():
    """The class and the steps go by the last wire WITH a height — the «+10 %» is taken from it. A row whose sections go further than its heights: 0,5 мм² is two steps past 24 AWG."""
    row = {"awg_from": "", "awg_to": "", "mm2_from": "0,2", "mm2_to": "0,5", "crimp_height": "24 AWG: 0,80", "pull_force_min": "33"}
    held = ask(24, wire_section("НВ4 0,5", WORKSHOP), **row)
    assert (held.crimp_height, held.pull_force, held.gap) == ("", "", reason(24, "2 шага", 1))
    assert ask(24, wire_section("НВ4 0,35", WORKSHOP), **row).crimp_height == "0,88"


def test_never_a_calculated_norm_beyond_the_limit_and_never_a_change_inside_the_table():
    """Every end of a table × every gauge: past the limit — a reason and no number; within it — the «+10 %»; a wire of the table — the maker's own; a thinner one — as before."""
    seen = {"maker": 0, "+10 %": 0, "reason": 0, "−10 %": 0}
    for end in range(28, 5, -1):
        table = "; ".join(f"{awg} AWG: 0,{awg}" for awg in range(28, end - 1, -1))
        for awg in range(32, 3, -1):
            wire, limit = WireSection(awg), (2 if end <= LARGE_CONTACT_AWG else 1)
            item = ask(end, wire, crimp_height=table)
            if end <= awg <= 28:
                assert (item.crimp_height, item.found, item.gap) == (f"0,{awg}", True, "")
                seen["maker"] += 1
            elif awg > 28:
                assert not item.gap and (not item.calculated or item.height_thinner)
                seen["−10 %"] += 1
            elif Decimal(end - awg) / 2 <= limit:
                assert item.calculated and item.crimp_height and not item.gap
                seen["+10 %"] += 1
            else:
                assert not item.calculated and (item.crimp_height, item.pull_force) == ("", "") and item.gap.endswith(f"допустимо не больше {limit}")
                seen["reason"] += 1
    assert min(seen.values()) > 50, seen


def test_a_contact_with_one_height_for_all_is_left_as_it_was():
    """Not a «+10 %» norm: only counted for the owner (28.12.2026)."""
    result = resolve_terminal((contact(22, crimp_height="0,85", pull_force_min="50"), LENDER), "T-1", (WireSection(10),))
    assert (result.crimp_height, result.pull_force, result.by_section[0].gap) == ("0,85", "50", "")


def test_the_range_of_the_terminal_is_told_only_when_it_proves_the_wire_out():
    row = lambda **ends: TerminalRecord(article="T-1", **ends)  # noqa: E731
    half, by_awg, by_mm2 = wire_section("НВ4 0,5", WORKSHOP), row(awg_from="28", awg_to="22"), row(mm2_from="1", mm2_to="1,5")
    assert outside_range_reason([by_mm2], half) == "провод вне диапазона терминала 1–1,5 мм²"
    assert outside_range_reason([by_awg], half) == "провод вне диапазона терминала 28–22 AWG"
    assert outside_range_reason([by_awg, by_mm2], half) == "провод вне диапазона терминала 28–22 AWG, 1–1,5 мм²"
    assert outside_range_reason([row(awg_from="16", awg_to="16")], half) == "провод вне диапазона терминала 16 AWG"
    # one row holds it; one has no range; the wire has nothing to compare; there is no row
    assert [outside_range_reason(rows, wire) for rows, wire in (
        ([by_awg, row(awg_from="22", awg_to="18")], half), ([by_awg, row()], half), ([by_awg], WireSection(0, Decimal(10))), ([], half))] == ["", "", "", ""]
    # within 10 % of the range — the row is taken, as before
    assert outside_range_reason([row(mm2_from="0,55", mm2_to="1,5")], half) == ""


def test_the_lookup_says_out_of_range_beside_the_reasons_not_instead_of_them():
    thin = ask(22, WireSection(32))
    assert (thin.gap, thin.outside, thin.crimp_height) == ("", "провод вне диапазона терминала 28–22 AWG", "")
    calculated, too_thick, own, between = ask(22, WireSection(20)), ask(22, WireSection(14)), ask(22, WireSection(28)), ask(22, WireSection(24))
    assert [item.outside for item in (calculated, too_thick, own, between)] == ["", "", "", ""] and between.found is False
