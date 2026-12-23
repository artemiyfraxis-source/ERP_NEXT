from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.modules.references.technology import (
    AMBIGUOUS_ENTRY,
    AMBIGUOUS_ROW,
    ARCHIVED_TWIN,
    FOR_SEVERAL,
    NO_ENTRY,
    NO_RANGE,
    NO_ROW,
    NO_SECTION,
    NO_VALUE,
    OUT_OF_RANGE,
    PAIRING_UNKNOWN,
    TerminalMatch,
    TerminalRecord,
    OperationWorkload,
    WireWorkload,
    calculate_operation_time,
    WireSection,
    crimp_entry,
    fold_wire_section,
    joint_wire_section,
    match_terminal,
    matching_terminal_records,
    normalize_crimp_text,
    operation_minutes,
    parse_crimp_profiles,
    resolve_terminal,
    row_wire_section,
    scaled_crimp_height,
    stated_core_section,
    terminal_card,
    terminal_record_for_section,
    terminal_rows,
    wire_section,
)


def test_wire_section_uses_explicit_awg_gost_map_and_owner_override():
    assert wire_section("UL1007 24 AWG").awg == 24
    assert wire_section("ПВАМ 0,35 жёлтый", {"0.35": 22}) == WireSection(22, Decimal("0.35"))
    assert wire_section("ПВ-3 1,0 мм²", {"1": 17}) == WireSection(18, Decimal("1.0"))
    assert wire_section("Неизвестный провод").awg == 0


def test_folded_wire_uses_doubled_cross_section_for_crimp_selection():
    folded = fold_wire_section(WireSection(26, Decimal("0.12")))
    assert folded == WireSection(24, Decimal("0.240"))
    assert folded.label == "0,24 мм² (24 AWG)"


def test_crimp_profile_prefers_exact_awg_over_range_and_keeps_pull_force():
    text = "28–22 AWG: 0,65 - 0,85 (4,9 Н); 24 AWG: 0,76 - 0,81 (29,3 Н)"
    profiles = parse_crimp_profiles(text)
    selected = crimp_entry(text, 24)

    assert len(profiles) == 2
    assert selected.height == "0,76 - 0,81"
    assert selected.pull_force == "29,3"
    assert selected.range is False


def test_terminal_row_prefers_exact_section_over_compatible_range():
    rows = (
        TerminalRecord(article="5034290000", awg_from="28", awg_to="22", crimp_height="0,7 - 0,9"),
        TerminalRecord(article="5034290000", awg_from="24", awg_to="24", crimp_height="0,76 - 0,81"),
    )
    assert terminal_record_for_section(rows, WireSection(24, Decimal("0.2"))) == rows[1]


def test_a_section_outside_the_rows_takes_the_applicator_and_no_plain_value_of_the_first_row():
    """The row's one height is of its own 26–22 AWG: printed for a wire of 28 AWG it would be somebody else's norm beside the
    warning that there is none (coordinator 23.12.2026; before — the first row's plain values)."""
    plain = TerminalRecord(
        article="T-1", applicator="AP-1", awg_from="26", awg_to="22",
        crimp_height="0,85", pull_force_min="50", pull_force_max="70",
    )
    result = resolve_terminal((plain,), "T-1", (WireSection(28, Decimal("0.08")),))
    assert (result.crimp_height, result.applicator, result.pull_force) == ("", "AP-1", "")
    assert result.by_section[0].found is False
    assert result.by_section[0].calculated is False

    listed = TerminalRecord(
        article="T-2", applicator="AP-2", awg_from="26", awg_to="22",
        crimp_height="24 AWG: 0,76 - 0,81; 22 AWG: 0,84 - 0,89", pull_force_min="24 AWG: 29,3; 22 AWG: 44,1",
    )
    result = resolve_terminal((listed,), "T-2", (WireSection(26, Decimal("0.13")),))
    assert (result.crimp_height, result.applicator, result.pull_force) == ("", "AP-2", "")
    assert (result.by_section[0].found, result.by_section[0].calculated) == (False, False)


SYM = TerminalRecord(
    article="SYM-001T-P0.6", maker="JST", applicator="S11/M11/A7", awg_from="28", awg_to="22",
    crimp_height="28 AWG: 0,76 - 0,80\n26 AWG: 0,80 - 0,90\n24 AWG: 0,85 - 0,95\n22 AWG: 0,90 - 1,00",
    pull_force_min="28 AWG: 9,8\n26 AWG: 14,7\n24 AWG: 19,6\n22 AWG: 34,3",
)


def _contact(article: str, maker: str, pull_20: str) -> TerminalRecord:
    return TerminalRecord(article=article, maker=maker, awg_from="24", awg_to="20",
                          crimp_height="20 AWG: 1,00 - 1,10", pull_force_min=f"22 AWG: 40; 20 AWG: {pull_20}")


def test_section_thicker_than_maker_table_takes_nearest_height_plus_ten_percent():
    """Owner 10.12.2026, 713К.4 КБ1: SYM-001T-P0.6 ends at 22 AWG, the wire is 0,5 мм² (20 AWG) — «от ближайшего
    +10%»; the pull-off force is the one other JST contacts carry for 20 AWG (most frequent)."""
    others = (*(_contact(f"J-{n}", "JST", "63,7") for n in range(3)), *(_contact(f"K-{n}", "JST", "60") for n in range(2)),
              *(_contact(f"M-{n}", "Molex", "58,7") for n in range(5)))
    result = resolve_terminal((SYM, *others), "SYM-001T-P0.6", (wire_section("0,5 мм²"),))
    item = result.by_section[0]
    assert (item.section, item.crimp_height, item.pull_force) == ("0,5 мм² (20 AWG)", "0,99–1,10", "63,7")
    assert (item.found, item.calculated, item.height_from, item.pull_maker) == (False, True, "22 AWG", "JST")
    assert item.height_note == "расчётная: вне диапазона производителя, от 22 AWG +10 % — подтвердить на пробных образцах"
    assert item.pull_note == "по сечению, как у других контактов JST"
    assert (result.crimp_height, result.pull_force, result.applicator) == ("0,99–1,10", "63,7", "S11/M11/A7")


def test_calculated_pull_force_falls_back_to_all_makers_and_takes_the_smaller_on_a_tie():
    molex_only = (_contact("M-1", "Molex", "58,7"), _contact("M-2", "Molex", "58,7"), _contact("T-1", "TE", "70"))
    item = resolve_terminal((SYM, *molex_only), "SYM-001T-P0.6", (WireSection(20, Decimal("0.52")),)).by_section[0]
    assert (item.pull_force, item.pull_maker, item.pull_note) == ("58,7", "", "по сечению, как у контактов других производителей")

    tie = (_contact("J-1", "JST", "63,7"), _contact("J-2", "JST", "60"), _contact("M-1", "Molex", "58,7"))
    item = resolve_terminal((SYM, *tie), "SYM-001T-P0.6", (WireSection(20, Decimal("0.52")),)).by_section[0]
    assert (item.pull_force, item.pull_maker) == ("60", "JST")

    item = resolve_terminal((SYM,), "SYM-001T-P0.6", (WireSection(20, Decimal("0.52")),)).by_section[0]
    assert (item.crimp_height, item.pull_force, item.pull_calculated, item.pull_note) == ("0,99–1,10", "", False, "")


def test_calculated_pull_force_is_borrowed_only_from_parts_of_the_same_kind():
    """Review #1382: a lug or ferrule of the same AWG (and maker) is not a crimp contact — its pull-off is not taken,
    neither for the maker nor across makers."""
    lugs = (replace(_contact("L-1", "JST", "90"), kind="обжимная клемма"), replace(_contact("L-2", "JST", "90"), kind="обжимная клемма"),
            replace(_contact("L-3", "КВТ", "100"), kind="обжимная клемма"))
    item = resolve_terminal((SYM, *lugs, _contact("J-1", "JST", "63,7")), "SYM-001T-P0.6",
                            (WireSection(20, Decimal("0.52")),)).by_section[0]
    assert (item.pull_force, item.pull_maker) == ("63,7", "JST")
    item = resolve_terminal((SYM, *lugs, _contact("M-1", "Molex", "58,7")), "SYM-001T-P0.6",
                            (WireSection(20, Decimal("0.52")),)).by_section[0]
    assert (item.pull_force, item.pull_maker) == ("58,7", "")
    item = resolve_terminal((SYM, *lugs), "SYM-001T-P0.6", (WireSection(20, Decimal("0.52")),)).by_section[0]
    assert (item.crimp_height, item.pull_force, item.pull_calculated) == ("0,99–1,10", "", False)
    # the kind is «Тип разъема» (not the series `terComponent`), without it — the lug rule
    assert TerminalRecord.from_fields({"Тип разъема": "Обжимная клемма", "terComponent": "FLVDDF", "terArticle": "FLVDDF2-250"}).kind == "обжимная клемма"
    assert TerminalRecord.from_fields({"terArticle": "НШВИ 0.5-8", "terComponent": "НШВИ"}).kind == "обжимная клемма"  # no «Тип разъема»: the lug rule
    assert TerminalRecord.from_fields({"connType": "Обжимной контакт", "terArticle": "SYM-001T-P0.6", "terComponent": "SM, RCY"}).kind == "обжимной контакт"


def test_section_the_maker_lists_without_a_height_is_not_calculated():
    """Review #1382: the row's AWG range covers 20 AWG but the table gives no height for it (empty profile or no
    profile) — the maker lists the section, «не задано» stays; no value from 22 AWG."""
    no_profile = replace(SYM, awg_to="20")
    item = resolve_terminal((no_profile, _contact("J-1", "JST", "63,7")), "SYM-001T-P0.6",
                            (WireSection(20, Decimal("0.52")),)).by_section[0]
    assert (item.crimp_height, item.pull_force, item.found, item.calculated) == ("", "", False, False)
    empty_profile = replace(SYM, crimp_height=SYM.crimp_height + "\n20 AWG: —")
    item = resolve_terminal((empty_profile,), "SYM-001T-P0.6", (WireSection(20, Decimal("0.52")),)).by_section[0]
    assert (item.crimp_height, item.calculated) == ("", False)
    plain_empty = TerminalRecord(article="T-9", awg_from="22", awg_to="18", crimp_height="")
    item = resolve_terminal((plain_empty, TerminalRecord(article="T-9", awg_from="26", awg_to="24", crimp_height="26 AWG: 0,75 - 0,80; 24 AWG: 0,80 - 0,85")),
                            "T-9", (WireSection(18, Decimal("0.82")),)).by_section[0]
    assert (item.crimp_height, item.calculated) == ("", False)


def test_calculated_height_rounding_and_forms():
    assert scaled_crimp_height("0,90 - 1,00") == "0,99–1,10"
    assert scaled_crimp_height("0,855-0,945") == "0,94–1,04"
    assert scaled_crimp_height("1,15 ± 0,05") == "1,27 ± 0,05"
    assert scaled_crimp_height("0,85") == "0,94"
    assert scaled_crimp_height("по аппликатору") == ""
    # A terminal with one plain height (no AWG profiles) is never calculated (review #1382).
    plain = TerminalRecord(article="T-1", awg_from="26", awg_to="22", crimp_height="0,85", pull_force_min="50")
    result = resolve_terminal((plain,), "T-1", (WireSection(18, Decimal("0.75")),))
    assert (result.crimp_height, result.by_section[0].crimp_height, result.by_section[0].calculated) == ("", "", False)


def test_the_section_is_resolved_once_and_a_maker_value_for_it_is_never_calculated():
    """Review #1382: the calculation starts only after the normal lookup with the SAME section found nothing — the
    workshop ГОСТ → AWG map puts 0,5 мм² on the table's 22 AWG row: the maker's value, no note; the same wire without
    the map is 20 AWG, thicker than the table: calculated."""
    mapped = resolve_terminal((SYM,), "SYM-001T-P0.6", (wire_section("ПВАМ 0,5", {"0,5": 22}),)).by_section[0]
    assert (mapped.section, mapped.crimp_height, mapped.found, mapped.calculated, mapped.height_note) == (
        "0,5 мм² (22 AWG)", "0,90 - 1,00", True, False, "")
    plain = resolve_terminal((SYM,), "SYM-001T-P0.6", (wire_section("ПВАМ 0,5"),)).by_section[0]
    assert (plain.section, plain.crimp_height, plain.found, plain.calculated) == ("0,5 мм² (20 AWG)", "0,99–1,10", False, True)


def test_section_inside_the_table_span_or_without_table_is_not_calculated():
    gap = TerminalRecord(article="G-1", maker="JST", awg_from="26", awg_to="20",
                         crimp_height="26 AWG: 0,80 - 0,90; 24 AWG: 0,85 - 0,95; 20 AWG: 1,00 - 1,10")
    item = resolve_terminal((gap, _contact("J-1", "JST", "63,7")), "G-1", (WireSection(22, Decimal("0.33")),)).by_section[0]
    assert (item.crimp_height, item.found, item.calculated) == ("", False, False)

    bare = TerminalRecord(article="B-1", maker="JST")
    item = resolve_terminal((bare, _contact("J-1", "JST", "63,7")), "B-1", (WireSection(20, Decimal("0.52")),)).by_section[0]
    assert (item.crimp_height, item.pull_force, item.calculated) == ("", "", False)

    item = resolve_terminal((_contact("J-1", "JST", "63,7"),), "NOPE", (WireSection(20, Decimal("0.52")),)).by_section[0]
    assert (item.crimp_height, item.calculated) == ("", False)


def test_terminal_resolution_matches_manufacturer_prefix_and_reports_each_section():
    rows = (
        TerminalRecord(
            article="5034290000",
            applicator="M49/A8",
            awg_from="28",
            awg_to="22",
            crimp_height="24 AWG: 0,76 - 0,81; 22 AWG: 0,84 - 0,89",
            pull_force_min="24 AWG: 29,3; 22 AWG: 44,1",
        ),
    )
    result = resolve_terminal(
        rows,
        "MOLEX 5034290000",
        (WireSection(24, Decimal("0.2")), WireSection(22, Decimal("0.33"))),
    )

    assert result.applicator == "M49/A8"
    assert result.crimp_height == "24 AWG: 0,76 - 0,81; 22 AWG: 0,84 - 0,89"
    assert result.pull_force == "24 AWG: 29,3; 22 AWG: 44,1"
    assert all(item.found for item in result.by_section)


def test_operation_time_is_per_unit_and_setup_is_once_per_batch():
    assert operation_minutes(
        operation_seconds="12",
        setup_seconds="60",
        units=4,
        batch_quantity=3,
    ) == Decimal("3.40")


def test_terminal_time_multiplies_multicore_wire_and_batch():
    lines = calculate_operation_time(OperationWorkload(
        operation_type="press",
        terminal_kind="ins",
        operation_seconds="12",
        setup_seconds="60",
        batch_quantity=4,
        wires=(WireWorkload("Кабель", quantity=2, cores=3),),
    ))
    assert [line.minutes for line in lines] == [Decimal("5.80")]


def test_cut_time_splits_setup_once_between_wire_rows():
    lines = calculate_operation_time(OperationWorkload(
        operation_type="cutWire",
        operation_seconds="30",
        setup_seconds="60",
        batch_quantity=2,
        wires=(
            WireWorkload("Красный", quantity=1),
            WireWorkload("Чёрный", quantity=2),
        ),
    ))
    assert [line.minutes for line in lines] == [Decimal("1.50"), Decimal("2.50")]


def test_splice_and_coax_time_multiply_operation_units():
    splice = calculate_operation_time(OperationWorkload(
        operation_type="splice",
        operation_seconds="20",
        setup_seconds="60",
        batch_quantity=2,
        units=3,
    ))
    coax = calculate_operation_time(OperationWorkload(
        operation_type="coaxCrimp",
        operation_seconds="30",
        setup_seconds="0",
        batch_quantity=2,
        units=2,
    ))
    assert splice[0].minutes == Decimal("3.00")
    assert coax[0].minutes == Decimal("2.00")


def test_gost_awg_comes_from_the_spr_kab_awg_table_like_supplymap():
    from app.modules.references.technology import gost_awg_from_wire_table

    rows = [{"AWG": "22", "ГОСТ": "0,35"}, {"AWG": "17", "ГОСТ": "1"}, {"AWG": "1/0", "ГОСТ": "50"}, {"AWG": "20", "ГОСТ": "—"}]
    assert gost_awg_from_wire_table(rows) == {"0.35": 22, "1": 17}


MOLEX = TerminalRecord(
    article="39000079", maker="Molex", applicator="S10/M10/M19/M49/A8", awg_from="16", awg_to="16",
    crimp_height="16 AWG: 1,14 - 1,24", pull_force_min="68,5",
)


def _contact_18(article: str, maker: str, pull_18: str) -> TerminalRecord:
    return TerminalRecord(article=article, maker=maker, awg_from="20", awg_to="18",
                          crimp_height="18 AWG: 1,10 - 1,20", pull_force_min=f"18 AWG: {pull_18}")


def test_section_thinner_than_maker_table_takes_thinnest_height_minus_ten_percent():
    """389К.3: МГТФ 1,0 мм² (18 AWG by the owner's override) on a contact tabled for 16 AWG only (1,31 мм²). The pull-off
    force is the existing per-section pick (other contacts of the maker at 18 AWG), not scaled."""
    others = (_contact_18("M-1", "Molex", "108"), _contact_18("M-2", "Molex", "108"), _contact_18("J-1", "JST", "90"))
    result = resolve_terminal((MOLEX, *others), "39000079", (wire_section("МГТФ 1,0 мм²"),))
    item = result.by_section[0]
    assert (item.crimp_height, item.pull_force, item.found, item.calculated) == ("1,03–1,12", "68,5", False, True)
    assert (item.height_from, item.height_thinner, item.pull_own_from) == ("16 AWG", True, "16 AWG")
    assert item.pull_note == "по самому тонкому сечению таблицы, 16 AWG"
    assert item.height_note == "расчётная: вне диапазона производителя, от 16 AWG −10 % — подтвердить на пробных образцах"
    assert (result.crimp_height, result.pull_force) == ("1,03–1,12", "68,5")
    # No pick for the section, the own value exists: the own one.
    assert resolve_terminal((MOLEX,), "39000079", (wire_section("МГТФ 1,0 мм²"),)).by_section[0].pull_force == "68,5"


def test_thinner_wire_pull_is_the_smaller_of_pick_and_own_value():
    low = (_contact_18("M-1", "Molex", "50"), _contact_18("M-2", "Molex", "50"))
    item = resolve_terminal((MOLEX, *low), "39000079", (wire_section("1,0 мм²"),)).by_section[0]
    assert (item.pull_force, item.pull_own_from, item.pull_maker) == ("50", "", "Molex")
    assert item.pull_note == "по сечению, как у других контактов Molex"
    # Non-numeric own value: ignored, the pick stays; non-numeric and no pick: nothing.
    text = replace(MOLEX, pull_force_min="по аппликатору")
    pick = (_contact_18("M-1", "Molex", "108"),)
    assert resolve_terminal((text, *pick), "39000079", (wire_section("1,0 мм²"),)).by_section[0].pull_force == "108"
    assert resolve_terminal((text,), "39000079", (wire_section("1,0 мм²"),)).by_section[0].pull_force == ""
    # A thicker wire keeps the pick as before, the own value is not consulted.
    thick = resolve_terminal((replace(MOLEX, awg_from="18", awg_to="18", crimp_height="18 AWG: 1,10 - 1,20", pull_force_min="18 AWG: 30"),
                              replace(_contact_18("M-1", "Molex", "40"), pull_force_min="16 AWG: 40")), "39000079", (WireSection(16, Decimal("1.31")),)).by_section[0]
    assert (thick.height_thinner, thick.pull_own_from, thick.pull_force) == (False, "", "40")


def test_thinner_wire_goes_minus_ten_thicker_plus_ten_and_inside_the_table_is_untouched():
    table = replace(SYM, awg_from="24", awg_to="22", crimp_height="24 AWG: 0,85 - 0,95; 22 AWG: 0,90 - 1,00")
    inside = resolve_terminal((table,), "SYM-001T-P0.6", (WireSection(22, Decimal("0.33")),)).by_section[0]
    assert (inside.crimp_height, inside.found, inside.calculated) == ("0,90 - 1,00", True, False)
    thin = resolve_terminal((table,), "SYM-001T-P0.6", (WireSection(26, Decimal("0.15")),)).by_section[0]
    assert (thin.crimp_height, thin.height_from, thin.height_thinner, thin.calculated) == ("0,77–0,86", "24 AWG", True, True)
    thick = resolve_terminal((table,), "SYM-001T-P0.6", (WireSection(20, Decimal("0.52")),)).by_section[0]
    assert (thick.crimp_height, thick.height_thinner, thick.calculated) == ("0,99–1,10", False, True)
    assert thick.height_note.endswith("от 22 AWG +10 % — подтвердить на пробных образцах")


def test_wire_too_thin_for_the_table_has_no_norm():
    """Below 0,7 of the thinnest section's copper (0,13 / 0,33 here) — «не задано» as before; the 0,7 edge is inclusive."""
    table = replace(SYM, awg_from="22", awg_to="22", crimp_height="22 AWG: 0,90 - 1,00")
    too_thin = resolve_terminal((table,), "SYM-001T-P0.6", (WireSection(26, Decimal("0.13")),)).by_section[0]
    assert (too_thin.crimp_height, too_thin.calculated, too_thin.found) == ("", False, False)
    edge = resolve_terminal((table,), "SYM-001T-P0.6", (WireSection(24, Decimal("0.231")),)).by_section[0]
    assert (edge.crimp_height, edge.calculated) == ("0,81–0,90", True)
    just_under = resolve_terminal((table,), "SYM-001T-P0.6", (WireSection(24, Decimal("0.2")),)).by_section[0]
    assert (just_under.crimp_height, just_under.calculated) == ("", False)
    unknown = resolve_terminal((table,), "SYM-001T-P0.6", (WireSection(),)).by_section
    assert unknown == ()


def test_scaled_height_down_forms_and_missing_value():
    low = Decimal("0.90")
    assert scaled_crimp_height("1,14 - 1,24", low) == "1,03–1,12"
    assert scaled_crimp_height("1,10 ± 0,05", low) == "0,99 ± 0,05"
    assert scaled_crimp_height("по аппликатору", low) == ""
    no_value = replace(MOLEX, crimp_height="16 AWG: —")
    item = resolve_terminal((no_value,), "39000079", (wire_section("1,0 мм²"),)).by_section[0]
    assert (item.crimp_height, item.calculated) == ("", False)
    tolerance = replace(MOLEX, crimp_height="16 AWG: 1,10 ± 0,05")
    item = resolve_terminal((tolerance,), "39000079", (wire_section("1,0 мм²"),)).by_section[0]
    assert (item.crimp_height, item.calculated) == ("0,99 ± 0,05", True)


# ── 22.12.2026: an article by any decimal sign, several wires in one contact, why a section has no norm ──

SIZES = {"0.2": 24, "0.35": 22, "0.5": 20, "0.75": 18, "1": 17, "1.5": 16, "2.5": 14, "4": 12}
LUG = TerminalRecord(article="НВИ 2.5-4", maker="КВТ", kind="обжимная клемма", applicator="M32", strip="5–6", awg_from="16", awg_to="14",
                     mm2_from="1,5", mm2_to="2,5", pull_force_min="16 AWG: 135; 14 AWG: 200")
SMALL_LUG = replace(LUG, article="НВИ 1.5-4", applicator="M31", awg_from="20", mm2_from="0,5", mm2_to="1,5", awg_to="16",
                    pull_force_min="20 AWG: 60; 18 AWG: 90; 16 AWG: 135")


def _wires(*names: str) -> WireSection:
    return joint_wire_section([wire_section(name, SIZES) for name in names])


def _joint(record: TerminalRecord | tuple[TerminalRecord, ...], *names: str):
    records = record if isinstance(record, tuple) else (record,)
    return resolve_terminal(records, records[0].article, (_wires(*names),), SIZES).by_section[0]


@pytest.mark.parametrize(("stored", "asked"), [
    ("НВИ 2.5-4", "НВИ 2,5-4"), ("НВИ 2,5-4", "НВИ 2.5-4"), ("НВИ 2.5-4", "нви 2,5 - 4"),
    ("РПИ-М(н) 1,5-(6,3)", "РПИ-М(н) 1.5-(6,3)"),  # one of its two signs written the other way
    ("НВИ 2.5-4", "КВТ НВИ 2,5-4"),  # after the maker's name
    ("SYM-001T-P0.6", "JST SYM-001T-P0,6(N)"),  # JST's reel mark
])
def test_an_article_finds_its_row_whichever_decimal_sign_it_is_written_with(stored, asked):
    row = replace(LUG, article=stored)
    assert matching_terminal_records((SMALL_LUG, row), asked) == (row,)
    bag = replace(LUG, article="REEL-1", article_bag=stored)
    assert matching_terminal_records((SMALL_LUG, bag), asked) == (bag,)


@pytest.mark.parametrize(("whole", "part"), [("НШВ 10-12", "НШВ 1{}0-12"), ("НВИ 25-4", "НВИ 2{}5-4")])
@pytest.mark.parametrize("sign", [",", "."])
def test_the_decimal_sign_is_part_of_the_size(whole, part, sign):
    """«1,0» is not «10», «2.5» is not «25»: another lug, ten times the copper (review of #1622)."""
    part = part.format(sign)
    ten, one = replace(LUG, article=whole, mm2_from="10", mm2_to="10"), replace(LUG, article=part, mm2_from="1", mm2_to="1")
    for asked in (part, part.replace("-", " - ")):  # letter by letter, and by the reading of the article
        assert matching_terminal_records((ten,), asked) == ()
        assert matching_terminal_records((ten, one), asked) == matching_terminal_records((one, ten), asked) == (one,)
    for asked in (whole, whole.replace("-", " - ")):
        assert matching_terminal_records((one,), asked) == ()
        assert matching_terminal_records((one, ten), asked) == (ten,)


def test_two_active_rows_of_one_article_are_refused_and_both_named():
    """Whatever the card writes, one of them letter by letter too: whose norm it is nobody can say (coordinator 23.12.2026)."""
    comma, dot = replace(LUG, article="НВИ 2,5-4", mm2_to="2,5"), replace(LUG, article="НВИ 2.5-4", mm2_from="4", mm2_to="6")
    for records in ((comma, dot), (dot, comma)):
        for asked in ("НВИ 2,5 - 4", "НВИ 2,5-4", "НВИ 2.5-4", "КВТ НВИ 2.5-4"):
            match = match_terminal(records, asked)
            assert match.rows == () and set(match.rivals) == {"НВИ 2,5-4", "НВИ 2.5-4"}, asked
        refused = resolve_terminal(records, "НВИ 2,5-4", (wire_section("НВ4 1,5", SIZES), _wires("НВ4 1,5", "НВ4 0,75")))
        assert [(item.found, item.pull_force, item.reason) for item in refused.by_section] == [(False, "", AMBIGUOUS_ROW)] * 2
        assert (refused.pull_force, refused.applicator, set(refused.rivals)) == ("", "⚠ НЕТ ДАННЫХ", {"НВИ 2,5-4", "НВИ 2.5-4"})
    # Rows of one article, a section each, are one terminal.
    rows = tuple(replace(SYM, awg_from=awg, awg_to=awg) for awg in ("24", "22"))
    assert match_terminal(rows, "SYM 001T P0.6") == TerminalMatch(rows)


def _read(*rows: tuple[str, bool], bag: str = "") -> dict[str, TerminalRecord]:
    """The rows of a base as the lookup gets them (`terminal_rows`): (article, is it in the archive)."""
    base = [SimpleNamespace(id=number, fields={"terArticle": article, **({"terArticleBag": bag} if bag and archived else {})})
            for number, (article, archived) in enumerate(rows)]
    shelved = {item.id for item, (_article, archived) in zip(base, rows) if archived}
    return {fields["terArticle"]: TerminalRecord.from_fields(fields) for fields in terminal_rows(base, shelved)}


@pytest.mark.parametrize(("archived", "active"), [
    ("НВИ 2,5-4", "НВИ 2.5-4"), ("НВИ 2.5-4", "НВИ 2,5-4"), ("43030-0001", "430300001"),
    ("SPH-002T-P0.5S(N)", "SPH-002T-P0.5S"), ("SPH-002T-P0.5S", "SPH-002T-P0.5S(N)"),  # JST's reel mark: the same contact
])
def test_an_active_row_wins_over_an_archived_one_of_the_same_terminal_however_the_card_writes_it(archived, active):
    """Owner's archive (coordinator 22–23.12.2026): a card that wrote the archived row letter by letter takes the active one."""
    for rows in (((archived, True), (active, False)), ((active, False), (archived, True))):
        records = _read(*rows)
        for asked in (archived, active, archived.lower(), archived.replace("-", " ")):
            assert matching_terminal_records(records.values(), asked) == (records[active],), asked
    alone = _read((archived, True))
    assert matching_terminal_records(alone.values(), archived) == (alone[archived],)  # nobody else has it: the card keeps its norm
    # Both in the archive: the one the card writes; by the bag article only the archived row has — that row.
    both = _read((archived, True), (active, True))
    assert matching_terminal_records(both.values(), archived) == (both[archived],)
    bag = _read((archived, True), (active, False), bag="BAG-1")
    assert matching_terminal_records(bag.values(), "BAG-1") == (bag[archived],)
    assert "archived_twin" not in terminal_card({"terArticle": archived})  # not a cell of the contact card


def test_the_reel_mark_alone_makes_no_second_row_of_two_active_ones():
    """«X» and «X(N)» may both be rows of the base: each is found by its own article (as before, coordinator 23.12.2026)."""
    rows = _read(("SPH-002T-P0.5S(N)", False), ("SPH-002T-P0.5S", False))
    for article, row in rows.items():
        assert match_terminal(rows.values(), article) == TerminalMatch((row,))


def test_only_an_archived_row_that_is_not_alone_is_marked():
    row = lambda key, article, **cells: SimpleNamespace(id=key, fields={"terArticle": article, **cells})  # noqa: E731
    rows = (row(1, "НВИ 2,5-4"), row(2, "НВИ 2.5-4"), row(3, "НВИ 25-4"), row(4, "НШВ 1-8", terArticleBag="нви 25 4"), row(5, "SXH-1(N)"), row(6, "SXH-1"))
    assert [dict(fields) for fields in terminal_rows(rows, ())] == [item.fields for item in rows]
    marked = lambda archived: [number for number, fields in enumerate(terminal_rows(rows, archived), 1) if ARCHIVED_TWIN in fields]  # noqa: E731
    assert (marked({1}), marked({1, 2})) == ([1], [1, 2])
    assert marked({3}) == [3]  # by the bag article of an active row; «2.5» is no «25»
    assert (marked({5}), marked({6}), marked({5, 6})) == ([5], [6], [5, 6])  # JST's reel mark
    alone = (*rows[:1], row(7, "НВИ 9,5-4"))
    assert [ARCHIVED_TWIN in fields for fields in terminal_rows(alone, {1, 7})] == [False, False]


def test_wires_of_one_contact_are_one_section_the_sum_of_theirs():
    joint = _wires("НВ4 1,5 красный", "НВ4 1,5 чёрный")
    assert (joint.mm2, joint.awg, joint.wires, joint.label) == (Decimal("3"), 0, 2, "3 мм² (два провода)")
    assert _wires("НВ4 0,2", "НВ4 0,2", "НВ4 0,35").label == "0,75 мм² (три провода)"
    assert _wires("UL1007 26AWG", "UL1007 26AWG").label == "0,26 мм² (два провода)"
    assert _wires("UL1007 32AWG", "UL1007 32AWG").mm2 == Decimal("0.064")  # a size outside the AWG table: by the formula
    # One wire is that wire; a wire of unknown section leaves the joint unknown — never the known one alone.
    assert _wires("НВ4 1,5") == wire_section("НВ4 1,5", SIZES)
    unknown = _wires("НВ4 1,5", "Жгут покупной")
    assert (unknown.label, unknown.copper, unknown.wires, unknown.key) == ("", 0, 2, NO_SECTION)


def test_two_wires_in_one_lug_are_judged_by_their_copper_together():
    one = resolve_terminal((LUG,), "НВИ 2,5-4", (wire_section("НВ4 1,5", SIZES),))
    assert (one.pull_force, one.applicator, one.by_section[0].found, one.by_section[0].reason) == ("135", "M32", True, "")

    two = resolve_terminal((LUG,), "НВИ 2,5-4", (_wires("НВ4 1,5", "НВ4 1,5"),), SIZES)
    [row] = two.by_section
    assert (row.section, row.crimp_height, row.pull_force, row.found, row.calculated) == ("3 мм² (два провода)", "", "", False, False)
    assert (row.reason, two.crimp_height, two.pull_force, two.applicator) == (OUT_OF_RANGE, "", "", "M32")
    # The maker's mm² decide even where the row's AWG cells are wrong (14–12 beside 1,5–2,5 мм²): 12 AWG is no way in.
    wrong = replace(LUG, awg_from="14", awg_to="12", pull_force_min="14 AWG: 200; 12 AWG: 275")
    assert _joint(wrong, "НВ4 1,5", "НВ4 1,5").reason == OUT_OF_RANGE


@pytest.mark.parametrize(("wires", "pull"), [
    (("НВ4 0,75", "НВ4 0,75"), "135"),  # 1,5 мм² together: not the 90 of one 0,75
    (("НВ4 0,5", "НВ4 0,5"), "90"),  # 1 мм²: a lug's «18 AWG» is the ГОСТ sections 0,75 and 1 of the sizes table
    (("НВ4 0,5", "НВ4 0,35"), ""), (("НВ4 0,5", "НВ4 0,3"), "90"), (("НВ4 0,5", "НВ4 0,4"), "90"),  # 0,85: over 10 % from both; 0,8 and 0,9 not
    (("НВ4 0,75", "НВ4 0,6"), "135"), (("НВ4 0,35", "НВ4 0,2"), "60"),  # 1,35 and 0,55: the edge of ±10 %
    (("НВ4 0,6", "НВ4 0,6"), ""),  # 1,2 мм²: inside the lug's 0,5–1,5, a fifth from both 1 and 1,5
    (("НВ4 0,2", "НВ4 0,2"), ""), (("НВ4 0,75", "НВ4 1"), ""),  # 0,4 and 1,75: beyond the lug
])
def test_a_joint_in_a_lug_takes_the_norm_of_a_section_within_ten_percent(wires, pull):
    row = _joint(SMALL_LUG, *wires)
    assert (row.pull_force, row.found, row.reason) == (pull, bool(pull), "" if pull else OUT_OF_RANGE)
    assert row.applicator == ("M31" if pull else "")


@pytest.mark.parametrize(("wires", "height", "pull"), [
    (("UL1007 26AWG", "UL1007 28AWG"), "0,85 - 0,95", "19,6"),  # 0,21 мм²: 24 AWG (0,2)
    (("UL1007 26AWG", "UL1007 26AWG"), "", ""),  # 0,26 мм² is a fifth under the 0,33 of 22 AWG, though the nearest size
    (("UL1007 24AWG", "UL1007 24AWG"), "", ""), (("UL1007 22AWG", "UL1007 22AWG"), "", ""),  # beyond 22 AWG
    (("НВ4 0,2", "НВ4 0,1"), "0,90 - 1,00", "34,3"), (("НВ4 0,2", "НВ4 0,09"), "", ""),  # 0,3 within ±10 % of 0,33; 0,29 not
])
def test_a_joint_in_a_contact_takes_the_norm_of_an_awg_within_ten_percent_of_its_copper(wires, height, pull):
    row = _joint((SYM, _contact("J-1", "JST", "63,7")), *wires)
    assert (row.crimp_height, row.pull_force, row.found) == (height, pull, bool(height))
    assert (row.reason, row.calculated) == ("" if height else OUT_OF_RANGE, False)  # the «nearest +10 %» is for one wire


@pytest.mark.parametrize(("article", "awg", "mm2", "pull", "wires", "nearest"), [
    # 1,5 мм² is 14,5 % over the 1,31 of 16 AWG, though the row's own cell ends at 1,5
    ("SVH-41T-P1.1", ("20", "16"), ("0,5", "1,5"), "20 AWG: 63,7; 18 AWG: 78,4; 16 AWG: 98", ("НВ4 0,75", "НВ4 0,75"), "16 AWG (1,31 мм²)"),
    # 0,7 мм² is 14,6 % under the 0,82 of 18 AWG, though within ±10 % of the cell 0,75
    ("SVH-21T-P1.1", ("22", "18"), ("0,35", "0,75"), "22 AWG: 39,2; 20 AWG: 63,7; 18 AWG: 78,4", ("НВ4 0,35", "НВ4 0,35"), "18 AWG (0,82 мм²)"),
])
def test_a_contacts_awg_is_a_size_at_the_ends_of_its_range_too(article, awg, mm2, pull, wires, nearest):
    """The mm² cells say what fits the contact, never whose norm it is (coordinator 23.12.2026)."""
    contact = TerminalRecord(article=article, maker="JST", awg_from=awg[0], awg_to=awg[1], mm2_from=mm2[0], mm2_to=mm2[1], pull_force_min=pull)
    row = _joint(contact, *wires)
    assert (row.pull_force, row.found, row.reason, row.nearest, row.range) == ("", False, OUT_OF_RANGE, nearest, "")
    # Beyond the cells the contact does not take the joint at all: the range is named, not a section of it.
    beyond = _joint(contact, "НВ4 1", "НВ4 1")
    assert (beyond.reason, beyond.nearest, beyond.range) == (OUT_OF_RANGE, "", f"{awg[0]}–{awg[1]} AWG ({mm2[0]}–{mm2[1]} мм²)")
    assert _joint(contact, "НВ4 0,25", "НВ4 0,25").pull_force == "63,7"  # 0,5 мм²: 20 AWG (0,52) within ±10 %


# JST Application Tooling Guide: two wires in one contact; the row's AWG and мм² are those of each wire.
PAIRS = TerminalRecord(article="SLF-42T-P1.3E", maker="JST", applicator="APLMK SLF/M42-13E", strip="3,0 - 3,5", awg_from="22", awg_to="20",
                       mm2_from="0,3", mm2_to="0,5", crimp_height="22+22 AWG: 1,00–1,10; 22+20 AWG: 1,05–1,15; 20+20 AWG: 1,10–1,20",
                       pull_force_min="22+22 AWG: 44,1; 20+20 AWG: 63,7")


@pytest.mark.parametrize(("wires", "height", "pull"), [
    (("UL1007 22AWG", "UL1007 22AWG"), "1,00–1,10", "44,1"), (("НВ4 0,35", "НВ4 0,35"), "1,00–1,10", "44,1"),
    (("UL1007 20AWG", "UL1007 22AWG"), "1,05–1,15", ""), (("НВ4 0,35", "НВ4 0,5"), "1,05–1,15", ""),  # in any order; the maker gives no force
    (("НВ4 0,5", "НВ4 0,5"), "1,10–1,20", "63,7"),
    (("UL1007 24AWG", "UL1007 24AWG"), "", ""),  # 0,4 мм²: inside the 0,3–0,5 of ONE wire
    (("НВ4 0,2", "НВ4 0,5"), "", ""),  # 0,7 мм², as 0,35+0,35 — other wires
    (("НВ4 0,2", "НВ4 0,2", "НВ4 0,2"), "", ""), (("UL1007 22AWG", "UL1007 22AWG", "UL1007 22AWG"), "", ""),
])
def test_a_contact_listed_by_wires_together_gives_exactly_these_wires_their_norm(wires, height, pull):
    row = _joint(PAIRS, *wires)
    assert (row.crimp_height, row.pull_force, row.found, row.range_only) == (height, pull, bool(height), False)
    listed = "22+22, 22+20, 20+20 AWG"
    assert (row.reason, row.listed, row.applicator) == (("", "", "APLMK SLF/M42-13E") if height else (OUT_OF_RANGE, listed, ""))


def test_a_list_of_wires_together_is_no_norm_of_one_wire_nor_of_an_unknown_one():
    for name in ("UL1007 22AWG", "НВ4 0,5"):
        one = resolve_terminal((PAIRS,), PAIRS.article, (wire_section(name, SIZES),))
        [row] = one.by_section
        assert (row.crimp_height, row.pull_force, row.found, row.calculated) == ("", "", False, False)
        assert (row.reason, row.listed, one.crimp_height, one.pull_force) == (FOR_SEVERAL, "", "", "")
    thin = resolve_terminal((PAIRS,), PAIRS.article, (wire_section("UL1007 28AWG"),)).by_section[0]
    assert (thin.reason, thin.range, thin.listed) == (OUT_OF_RANGE, "22–20 AWG (0,3–0,5 мм²)", "")
    unknown = resolve_terminal((PAIRS,), PAIRS.article, (WireSection(),))
    assert (unknown.crimp_height, unknown.pull_force, unknown.row_value) == ("", "", False)
    # Beside a list for one wire: each kind by its own.
    both = replace(PAIRS, awg_from="20", awg_to="18", mm2_from="", mm2_to="", crimp_height="20 AWG: 0,9; 20 + 20 AWG: 1,2", pull_force_min="20 AWG: 60")
    assert _joint(both, "UL1007 20AWG").crimp_height == "0,9"
    row = _joint(both, "UL1007 20AWG", "UL1007 20AWG")
    assert (row.crimp_height, row.pull_force) == ("1,2", "")
    assert _joint(both, "UL1007 22AWG", "UL1007 26AWG").listed == "20+20 AWG"  # 0,46 мм²: near 20 AWG, but the maker lists his joints
    assert _joint(both, "UL1007 18AWG").reason == NO_ENTRY  # neither for one 18 AWG nor for several


def test_wires_together_are_known_each_by_its_copper():
    """1 мм² is «18 AWG» for the lists of one wire, but two of them are 2 мм², a fifth over 18+18 AWG (coordinator 22.12.2026: ±10 %)."""
    wide = replace(PAIRS, awg_from="20", awg_to="18", mm2_from="0,5", mm2_to="1", crimp_height="18+18 AWG: 1,5", pull_force_min="")
    assert (_joint(wide, "НВ4 0,75", "НВ4 0,75").crimp_height, _joint(wide, "НВ4 1", "НВ4 1").crimp_height) == ("1,5", "")
    # A force without any height is a norm; beside heights that do not have these wires it is not.
    force = replace(wide, crimp_height="", pull_force_min="18+18 AWG: 90")
    assert (_joint(force, "НВ4 0,75", "НВ4 0,75").pull_force, _joint(force, "НВ4 0,75", "НВ4 0,75").found) == ("90", True)
    assert _joint(replace(force, crimp_height="20+20 AWG: 1,2"), "НВ4 0,75", "НВ4 0,75").pull_force == ""
    dash = _joint(replace(wide, crimp_height="18+18 AWG: —"), "НВ4 0,75", "НВ4 0,75")
    assert (dash.reason, dash.listed) == (NO_ENTRY, "")
    # A row may write the wires in either order, and apart; the reason names them as the row does.
    for label in ("20+22 AWG", "22 + 20 AWG"):
        turned = replace(PAIRS, crimp_height=f"{label}: 1,05–1,15", pull_force_min="")
        assert _joint(turned, "UL1007 22AWG", "UL1007 20AWG").crimp_height == "1,05–1,15"
        assert _joint(turned, "НВ4 0,5", "НВ4 0,5").listed == label.replace(" + ", "+")


# TE 114-20045, the row of the repository's mirror: one wire by AWG, two wires by their мм².
SPLICED = TerminalRecord(article="284263-1", maker="TE", strip="3,0 - 3,5", awg_from="17", awg_to="16", mm2_from="1", mm2_to="1,5",
                         crimp_height="17 AWG: 1,45 ± 0,05\n16 AWG: 1,52 ± 0,05\nсдвоенный провод 0,5+0,5 мм²: 1,45 ± 0,05\n"
                                      "сдвоенный провод 1,0+0,5 мм²: 1,52 ± 0,05")


@pytest.mark.parametrize(("wires", "height"), [
    (("НВ4 0,5", "НВ4 0,5"), "1,45 ± 0,05"), (("UL1007 20AWG", "UL1007 20AWG"), "1,45 ± 0,05"),
    (("НВ4 0,5", "НВ4 1"), "1,52 ± 0,05"), (("НВ4 1", "НВ4 0,5"), "1,52 ± 0,05"),
    (("НВ4 0,75", "НВ4 0,75"), ""),  # 1,5 мм² together, as 1,0+0,5 — other wires
    (("НВ4 0,5", "НВ4 0,75"), ""),  # 1,25 мм²: near 16 AWG, but the maker lists his joints
])
def test_wires_together_are_read_by_their_mm2_too(wires, height):
    row = _joint(SPLICED, *wires)
    assert (row.crimp_height, row.found) == (height, bool(height))
    assert (row.reason, row.listed) == (("", "") if height else (OUT_OF_RANGE, "0,5+0,5 мм², 1,0+0,5 мм²"))


def test_one_wire_of_that_row_is_read_by_its_awg_as_before():
    assert _joint(SPLICED, "НВ4 1,5").crimp_height == "1,52 ± 0,05"
    # 1 мм² is «18 AWG» for a crimp: the row's range holds it, its list does not — the cell is not empty.
    assert (_joint(SPLICED, "НВ4 1").reason, _joint(SPLICED, "НВ4 1").found) == (NO_ENTRY, False)


# ── 23.12.2026: from the first word for several wires to the end of the cell nothing is for ONE wire (coordinator, rounds 4–6 of #1622) ──
# Whatever the layout; the property over a grammar of cells — `test_crimp_cells.py`.

TWO_AWG = ["сдвоенный провод 22 AWG", "Сдвоенный 22 AWG", "сдв. провод 22 AWG", "двойной обжим 22 AWG", "2 x 22 AWG", "2х22 AWG", "2 × 22 AWG", "два провода 22 AWG",
           "2 провода по 22 AWG", "2*22 AWG", "2-х проводов 22 AWG", "двумя проводами 22 AWG", "2пр 22 AWG", "2 жилы 22 AWG", "две жилы 22 AWG", "пара 22 AWG", "парный провод 22 AWG",
           "double wire 22 AWG", "twin 22 AWG", "dual 22 AWG", "two wires 22 AWG", "22 AWG (2 провода)", "22 AWG x2", "2 x 22 AWG (0,33 мм²)", "22+22 AWG", "22 AWG + 22 AWG"]
TWO_MM2 = ["сдвоенный провод 0,5 мм²", "2 x 0,5 мм²", "2х0,5 мм2", "два провода 0,5 мм²", "0,5 мм² (сдвоенный провод)", "сдвоенный провод 0,5 + 0,5 мм²"]
BOTH = replace(SPLICED, awg_from="24", awg_to="18", mm2_from="0,2", mm2_to="1", applicator="AP-1")


def _as_written_and_as_saved(cell: str) -> tuple[TerminalRecord, TerminalRecord]:
    """The row with the cell, and with what the form of the «Терминалы» screen shows and saves of it."""
    return replace(BOTH, crimp_height=cell), replace(BOTH, crimp_height=normalize_crimp_text(cell))


@pytest.mark.parametrize("between", ["; ", "\n"])
@pytest.mark.parametrize("label", TWO_AWG)
def test_an_awg_entry_for_two_wires_serves_exactly_these_two_and_never_one(label, between):
    for record in _as_written_and_as_saved(f"24 AWG: 0,85{between}{label}: 1,10"):
        assert _joint(record, "UL1007 24AWG").crimp_height == "0,85"
        one = _joint(record, "UL1007 22AWG")
        assert (one.crimp_height, one.found, one.reason) == ("", False, FOR_SEVERAL)
        for pair in (("UL1007 22AWG", "UL1007 22AWG"), ("НВ4 0,35", "UL1007 22AWG")):
            assert (_joint(record, *pair).crimp_height, _joint(record, *pair).range_only) == ("1,10", False)
        # 0,33 мм² together is the copper of ONE 22 AWG; three wires; two others.
        for others in (("UL1007 26AWG", "UL1007 24AWG"), ("UL1007 22AWG",) * 3, ("UL1007 20AWG", "UL1007 22AWG")):
            row = _joint(record, *others)
            assert (row.crimp_height, row.found, row.reason, row.listed) == ("", False, OUT_OF_RANGE, "22+22 AWG")


@pytest.mark.parametrize("between", ["; ", "\n"])
@pytest.mark.parametrize("label", TWO_MM2)
def test_an_entry_by_mm2_for_two_wires_serves_exactly_these_two_and_never_one(label, between):
    for record in _as_written_and_as_saved(f"0,35 мм²: 1,20{between}{label}: 1,52 ± 0,05"):
        assert _joint(record, "НВ4 0,5").crimp_height == "0,35 мм²: 1,20"  # one wire: the cell as before, without the two wires' height
        assert _joint(record, "НВ4 0,5", "НВ4 0,5").crimp_height == "1,52 ± 0,05"
        for others in (("НВ4 0,25", "НВ4 0,25"), ("НВ4 0,2", "НВ4 0,14"), ("НВ4 0,75", "НВ4 0,25")):  # 0,5 together; 0,34, near one 0,35; 1 мм² too, other wires
            row = _joint(record, *others)
            assert (row.crimp_height, row.reason, row.listed) == ("", OUT_OF_RANGE, "0,5+0,5 мм²")


@pytest.mark.parametrize("label", [label for label in TWO_AWG if label[0] != "2" or label.startswith(("2 ", "2х", "2п", "2-"))])
def test_glued_to_the_value_before_it_the_word_may_belong_to_either_side(label):
    """On one line «22 AWG: 1,10 сдвоенный 20 AWG: 1,20» can be read both ways: nobody takes either number, and the form keeps the text."""
    for cell in (f"24 AWG: 0,85 {label}: 1,10", f"24 AWG: 0,85 сдвоенный {label}: 1,10; 20 AWG: 1,20"):
        for record in _as_written_and_as_saved(cell):
            for wires in (("UL1007 22AWG",), ("UL1007 20AWG",), ("UL1007 26AWG", "UL1007 24AWG"), ("UL1007 24AWG",) * 2):
                assert _joint(record, *wires).crimp_height == "", record.crimp_height


@pytest.mark.parametrize("cell", [
    "Сдвоенный провод 0,5+0,5 мм²\n1,45 ± 0,05",  # the label on one line, its value on the next
    "Сдвоенный провод (UL1007)\n22 AWG: 1,10\n20 AWG: 1,20", "Сдвоенный провод:\nUL1007:\n22 AWG: 1,10\nUL1061:\n20 AWG: 1,05",  # sub-headings
    "Сдвоенный провод:\nбез уплотнителя\n22 AWG: 1,10\n20 AWG: 1,20", "Сдвоенный провод:\nПВХ: 22 AWG: 1,10\n20 AWG: 1,20", "Пара проводов:\n22 AWG: 1,10\n20 AWG: 1,20",
    "22 AWG: 1,10 (x2); 20 AWG: 1,20", "22 AWG: 1,10 (пара); 20 AWG: 1,20", "22 AWG: 1,10 (2 жилы)\n20 AWG: 1,20", "22 AWG: 1,10 x2\n20 AWG: 1,20", "22 AWG: 1,10\nx2\n20 AWG: 1,20",
    "22 AWG: 1,10 (обжим; 2 провода); 20 AWG: 1,20", "двa провода 22 AWG: 1,10; 20 AWG: 1,20", "dоuble 22 AWG: 1,10; 20 AWG: 1,20",  # a Latin «a», a Cyrillic «о»
    "2 x 22 AWG: 1,10\n1,30 мм 20 AWG: 1,20 (провод ПВХ; single)", "2\nпровода 22 AWG: 1,10; 20 AWG: 1,20", "2-х\nпроводов 22 AWG: 1,10; 20 AWG: 1,20", "медный: 2\nпр. 22 AWG: 1,10; 20 AWG: 1,20",
    "22\n+20 AWG: 1,10", "22 AWG: 1,10 сдвоенный 20 AWG: 1,20",
    "22AWGx2: 1,10; 20 AWG: 1,20", "0,5мм²x2: 1,10; 20 AWG: 1,20", "AWG 22 + AWG 20: 1,10; 20 AWG: 1,20",
    "1,5+0,22+0,14 мм²: 1,10; 20 AWG: 1,20", "4+0,5: 1,10; 20 AWG: 1,20", "2 x 22 AWG: 1,10; инструмент 2151002-1 провод ПВХ; 20 AWG: 1,20", "0,5+0,5: 1,45", "22+20\n1,05",
    "сплайс 22 AWG: 1,10; 20 AWG: 1,20", "несколько проводов 22 AWG: 1,10; 20 AWG: 1,20", "по 2 в контакт 22 AWG: 1,10; 20 AWG: 1,20", "cдвоенный 22 AWG: 1,10; 20 AWG: 1,20",  # a Latin «c»
    "сдвоенный провод ПВХ 22 AWG: 1,10\nпровод ФЭП 20 AWG: 1,20\n20 AWG: 1,20",
])
def test_one_wire_takes_nothing_from_the_first_word_for_several_wires_on(cell):
    for before in ("", "24 AWG: 0,85; ", "24 AWG: 0,85\n"):
        for record in _as_written_and_as_saved(before + cell):
            for name in ("UL1007 22AWG", "UL1007 20AWG", "НВ4 0,5"):
                row = _joint(record, name)
                assert (row.crimp_height, row.found) == ("", False), record.crimp_height
                assert row.reason in (FOR_SEVERAL, NO_ENTRY) and (before or row.reason == FOR_SEVERAL)
            assert _joint(record, "UL1007 24AWG").crimp_height == ("0,85" if before else "")  # what stands before is its own


@pytest.mark.parametrize("cell", [
    "Сдвоенный провод:\nОдинарная изоляция:\n22 AWG: 1,10\nДвойная изоляция:\n22 AWG: 1,05",  # the make of the wire, not how many there are
    "Сдвоенный провод:\n22 AWG: 1,10 (1-жильный)\n20 AWG: 1,20", "Сдвоенный провод:\n22 AWG: 1,10 (одиночный — 1,05)",
    "2 x 22 AWG: 1,10\nОдиночный провод:\n22 AWG: 0,95\n20 AWG: 1,05", "2 x 22 AWG: 1,10; одиночный провод 22 AWG: 0,95; 20 AWG: 1,05",
    "2 x 22 AWG: 1,10\n1 провод: 22 AWG: 0,95; 20 AWG: 1,05", "2 x 22 AWG: 1,10; single wire\n22 AWG: 0,95; 20 AWG: 1,05", "2 x 22 AWG: 1,10; 1 x 22 AWG: 0,95; 20 AWG: 1,05",
])
def test_no_word_gives_the_cell_back_to_one_wire(cell):
    """The words for one wire that did so in round 5 handed out a pair's norm: they may be said of the wire's make."""
    for before in ("", "24 AWG: 0,85\n"):
        for record in _as_written_and_as_saved(before + cell):
            for name in ("UL1007 22AWG", "UL1007 20AWG"):
                row = _joint(record, name)
                assert (row.crimp_height, row.found) == ("", False) and row.reason in (FOR_SEVERAL, NO_ENTRY), record.crimp_height
            assert _joint(record, "UL1007 24AWG").crimp_height == ("0,85" if before else "")
    # The norms of one wire are written first.
    for record in _as_written_and_as_saved("Одиночный провод:\n22 AWG: 0,95\n20 AWG: 1,05\nСдвоенный провод:\n22 AWG: 1,10"):
        assert [_joint(record, *wires).crimp_height for wires in (("UL1007 22AWG",), ("UL1007 20AWG",), ("UL1007 22AWG",) * 2)] == ["0,95", "1,05", "1,10"]


@pytest.mark.parametrize("cell", [
    *(f"{heading}\n22 AWG: 1,10\n20 AWG: 1,20" for heading in ("Более одного провода", "Более\nодного провода:", "Оба провода:", "Провода вместе", "Совместный обжим:", "Групповой обжим", "2 в 1:", "По 2:",
                                                             "Multi-wire", "Провода 22 и 20 AWG вместе:", "Параллельно:")),
    *(f"22 AWG: 1,10 ({note}); 20 AWG: 1,20" for note in ("2 кабеля", "2 pcs", "2 conductors", "в паре", "22/22", "22&22", "2", "для 2", "с другим проводом")),
    *(f"{label}: 1,10; 20 AWG: 1,20" for label in ("22/22 AWG", "22 / 22 AWG", "22&22 AWG", "22 и 22 AWG", "22 AWG и 22 AWG", "22/22", "22 /\n22 AWG", "22\nи 22 AWG", "22-22 AWG", "22/20 AWG", "(2) 22 AWG", "2-22 AWG", "2 @ 22 AWG", "2#22 AWG", "2 AWG 22", "22 AWG (2)", "22\\22 AWG")),
])
def test_other_words_and_signs_for_several_wires_hold_the_cell_back_too(cell):
    """What the reviewer found unrecognised in round 6, and its kin (the lists of `test_crimp_cells.py`)."""
    for record in _as_written_and_as_saved(f"24 AWG: 0,85\n{cell}"):
        assert [_joint(record, f"UL1007 {awg}AWG").crimp_height for awg in (24, 22, 20)] == ["0,85", "", ""], record.crimp_height


@pytest.mark.parametrize(("label", "pair"), [("22 AWG (2 кабеля)", True), ("22 AWG (2 pcs)", True), ("оба провода 22 AWG", True), ("22+22 AWG вместе", True), ("совместный обжим 22+22 AWG", True),
                                             ("22/22 AWG", False), ("22&22 AWG", False), ("22 и 22 AWG", False), ("более одного провода 22 AWG", False), ("2*22 AWG", True)])
def test_what_says_which_wires_gives_them_their_norm(label, pair):
    """And what does not say it in so many words is nobody's, named as the row writes it."""
    for record in _as_written_and_as_saved(f"24 AWG: 0,85; {label}: 1,10"):
        row, others = _joint(record, "UL1007 22AWG", "UL1007 22AWG"), _joint(record, "UL1007 20AWG", "UL1007 20AWG")
        assert (row.crimp_height, row.reason) == (("1,10", "") if pair else ("", OUT_OF_RANGE))
        assert _joint(record, "UL1007 26AWG", "UL1007 28AWG").crimp_height == ""  # 0,21 мм² is near 24 AWG, but the row lists its joints
        assert (others.crimp_height, others.listed) == ("", "22+22 AWG" if pair else f"«{label}»")


@pytest.mark.parametrize("cell", [
    "22 AWG: 1,10*\n* для двух проводов", "22 AWG: 1,10*\n20 AWG: 1,20\n* 2 провода", "22 AWG: 1,10¹; 20 AWG: 1,20\n¹ сдвоенный провод\n18 AWG: 1,40", "22 AWG: 1,10 1)\n1) для двух проводов\n20 AWG: 1,20",
    "22 AWG: 1,10 (прим.)\n20 AWG: 1,20; Прим.: обжим двух проводов\n18 AWG: 1,40", "22 AWG: 1,10; 20 AWG: 1,20\nдля двух проводов", "22 AWG: 1,10\n20 AWG: 1,20\n(1) для двух проводов",
])
def test_a_note_for_two_wires_may_be_said_of_any_value_of_the_cell(cell):
    """Whose value a footnote is about the cell alone cannot tell; nor a line of words under the last value (coordinator 23.12.2026)."""
    for record in _as_written_and_as_saved(cell):
        for wires in (("UL1007 22AWG",), ("UL1007 20AWG",), ("UL1007 22AWG",) * 2, ("UL1007 26AWG", "UL1007 24AWG")):
            row = _joint(record, *wires)
            assert (row.crimp_height, row.found) == ("", False) and row.reason, record.crimp_height
        assert _joint(record, "UL1007 22AWG").reason == FOR_SEVERAL
    # An empty heading is no note, nor is a numbered one; a footnote about something else holds nothing back.
    for cell in ("22 AWG: 1,10\nСдвоенный провод:", "22 AWG: 1,10*\n* справочно", "22 AWG: 1,10\nсправочно", "1) Одиночный провод:\n22 AWG: 1,10\n2) Сдвоенный провод:\n22 AWG: 1,45",
                 "* Один провод:\n22 AWG: 1,10\n* Два провода:\n22 AWG: 1,45"):
        assert _joint(replace(BOTH, crimp_height=cell), "UL1007 22AWG").crimp_height.startswith("1,10")


@pytest.mark.parametrize("cell", ["сдвоенный провод 22 AWG: 80", "2 x 0,5 мм²: 80; 3 x 0,2 мм²: 90", "80 (сдвоенный провод)", "Сдвоенный провод\n80"])
def test_a_cell_only_for_several_wires_gives_one_wire_nothing(cell):
    for forces in (False, True):
        record = replace(BOTH, crimp_height="" if forces else cell, pull_force_min=cell if forces else "")
        one = resolve_terminal((record,), record.article, (wire_section("НВ4 0,5", SIZES),), SIZES)
        assert (one.crimp_height, one.pull_force, one.by_section[0].reason) == ("", "", FOR_SEVERAL)
        unknown = resolve_terminal((record,), record.article, (WireSection(),))
        assert (unknown.crimp_height, unknown.pull_force, unknown.row_value) == ("", "", False)
    # What is left without them are words alone: no value of one wire.
    assert _joint(replace(BOTH, crimp_height=f"{cell}\nОдиночный провод:"), "НВ4 0,5").reason == FOR_SEVERAL
    # Before a value for several wires: that value alone, for a wire of unknown section too.
    both = replace(BOTH, crimp_height="", pull_force_min=f"60; {cell}", pull_force_max=f"75; {cell}")
    assert _joint(both, "НВ4 0,5").pull_force == "60 - 75"
    unknown = resolve_terminal((replace(both, crimp_height=f"0,85; {cell}"),), both.article, (WireSection(),))
    assert (unknown.crimp_height, unknown.pull_force, unknown.row_value) == ("0,85", "60 - 75", True)


def test_a_norm_of_several_wires_is_neither_the_base_of_a_calculated_one_nor_a_force_of_the_section():
    """20 AWG is thicker than the table: +10 % of its thickest section for ONE wire, 24 AWG; the force — of other contacts' one wire."""
    record = replace(BOTH, awg_to="22", crimp_height="24 AWG: 0,80\nСдвоенный провод:\n22 AWG: 1,10")
    other = replace(_contact("J-1", "TE", "63,7"), pull_force_min="20 AWG: 63,7\nПара:\n20 AWG: 120")
    row = resolve_terminal((record, other), record.article, (wire_section("UL1007 20AWG"),)).by_section[0]
    assert (row.crimp_height, row.height_from, row.pull_force) == ("0,88", "24 AWG", "63,7")


def test_a_force_without_a_label_belongs_to_the_wires_the_heights_are_for():
    """A row whose heights are only for two wires: «80» beside them is no force of one (coordinator 23.12.2026)."""
    two = replace(BOTH, awg_from="22", awg_to="22", mm2_from="", mm2_to="", crimp_height="Сдвоенный провод: 1,45", pull_force_min="80")
    for cell in ("Сдвоенный провод: 1,45", "Сдвоенный провод 22 AWG: 1,45", "UL1007:\nСдвоенный провод:\n22 AWG: 1,45", "22 AWG: 1,45*\n* для двух проводов"):
        for force in ("80", "22 AWG: 80"):
            record = replace(two, crimp_height=cell, pull_force_min=force)
            one = resolve_terminal((record,), record.article, (wire_section("UL1007 22AWG"),))
            assert (one.crimp_height, one.pull_force, one.by_section[0].pull_force, one.by_section[0].reason) == ("", "", "", FOR_SEVERAL)
            unknown = resolve_terminal((record,), record.article, (WireSection(),))
            assert (unknown.crimp_height, unknown.pull_force, unknown.row_value) == ("", "", False)
            # Nor is it the force of one 22 AWG for another contact whose table ends before it.
            thin = TerminalRecord(article="T-9", maker="TE", awg_from="26", awg_to="24", crimp_height="24 AWG: 0,80")
            assert resolve_terminal((thin, record), "T-9", (wire_section("UL1007 22AWG"),)).by_section[0].pull_force == ""
            assert resolve_terminal((thin, replace(record, crimp_height="")), "T-9", (wire_section("UL1007 22AWG"),)).by_section[0].pull_force == "80"
    # It is the force of the one joint the heights name; of two joints it does not say whose it is.
    named = replace(two, crimp_height="Сдвоенный провод 22 AWG: 1,45", pull_force_max="90")
    assert (_joint(named, "UL1007 22AWG", "UL1007 22AWG").crimp_height, _joint(named, "UL1007 22AWG", "UL1007 22AWG").pull_force) == ("1,45", "80 - 90")
    several = replace(named, awg_to="20", crimp_height="22+22 AWG: 1,45; 22+20 AWG: 1,50")
    assert (_joint(several, "UL1007 22AWG", "UL1007 22AWG").crimp_height, _joint(several, "UL1007 22AWG", "UL1007 22AWG").pull_force) == ("1,45", "")
    # Heights of one wire first: the row's force is one wire's, as before.
    both = replace(named, crimp_height="22 AWG: 1,10; 2 x 22 AWG: 1,45")
    assert (_joint(both, "UL1007 22AWG").pull_force, _joint(both, "UL1007 22AWG", "UL1007 22AWG").pull_force) == ("80 - 90", "")


@pytest.mark.parametrize("cell", [
    "24 AWG: 0,85\nСдвоенный провод:\n22 AWG: 1,10\n20 AWG: 1,20", "24 AWG: 0,85; сдвоенный провод; 22 AWG: 1,10; 20 AWG: 1,20",  # so the form of today cuts it
    "24 AWG: 0,85; 22 +; 22 AWG: 1,10; 2 x\n20 AWG: 1,20", "24 AWG: 0,85\n22 AWG: 1,10\n(2 провода)\n20 AWG: 1,20 (2 провода)", "24 AWG: 0,85\nПара проводов:\n22 AWG: 1,10\n20 AWG: 1,20",
    "24 AWG: 0,85\nСдвоенный провод: 22 AWG: 1,10; 20 AWG: 1,20", "24 AWG: 0,85\nСдвоенный провод\n(справочно)\n22 AWG: 1,10\n20 AWG: 1,20",
    "24 AWG: 0,85; 22 AWG: 1,10 (обжим; 2 провода); 2 x 20 AWG: 1,20", "Одиночный провод:\n24 AWG: 0,85\nДвойной обжим: 2 провода по 22 AWG: 1,10\n2 x 20 AWG: 1,20",
    # The entry of one wire after those of two: two wires have theirs, one has nothing — the cell is held back to its end.
    "Сдвоенный провод\n22 AWG: 1,10\n20 AWG: 1,20\nОдиночный провод\n24 AWG: 0,85", "2 провода: 22 AWG: 1,10, 20 AWG: 1,20\nОдиночный провод:\n24 AWG: 0,85",
])
def test_a_heading_for_two_wires_gives_two_wires_the_entries_under_it(cell):
    first = "24 AWG" in cell.split("22")[0]
    for record in _as_written_and_as_saved(cell):
        assert _joint(record, "UL1007 24AWG").crimp_height == ("0,85" if first else "")
        assert [_joint(record, name).reason for name in ("UL1007 22AWG", "UL1007 20AWG")] == [FOR_SEVERAL] * 2
        assert _joint(record, "UL1007 22AWG", "UL1007 22AWG").crimp_height.startswith("1,10")
        assert _joint(record, "UL1007 20AWG", "UL1007 20AWG").crimp_height.startswith("1,20")
        assert _joint(record, "UL1007 26AWG", "UL1007 24AWG").listed == "22+22, 20+20 AWG"


@pytest.mark.parametrize("heading", ["Сдвоенный провод (ПВХ):", "Сдвоенный провод, TE 114-18081:", "Двойной обжим, инструмент 2151002-1:", "Сдвоенный провод (UL1007)"])
@pytest.mark.parametrize("between", ["\n", " "])
def test_a_heading_with_other_words_leaves_its_entries_to_nobody(heading, between):
    for record in _as_written_and_as_saved(f"24 AWG: 0,85\n{heading}{between}22 AWG: 1,10; 20 AWG: 1,20"):
        assert [_joint(record, name).crimp_height for name in ("UL1007 24AWG", "UL1007 22AWG", "UL1007 20AWG")] == ["0,85", "", ""]
        for pair in (("UL1007 22AWG",) * 2, ("UL1007 20AWG",) * 2, ("UL1007 26AWG", "UL1007 24AWG")):
            assert _joint(record, *pair).crimp_height == "" and _joint(record, *pair).reason in (OUT_OF_RANGE, NO_ENTRY)


@pytest.mark.parametrize(("label", "listed"), [
    ("сдвоенный провод 24–22 AWG", None), ("сдвоенный провод ПВХ 22 AWG", None), ("2 x 22+20 AWG", None), ("сдвоенный провод 22+22+22 AWG", None),
    ("20 AWG (2 x 0,25 мм²)", None), ("22 AWG (0,3–0,35 мм²) x2", None), ("сдвоенный провод ≤0,35 мм²", None), ("2 x 22 AWG*", None), ("сплайс 22 AWG", None),
    ("3-жильный 22 AWG", None), ("cдвоенный провод 22 AWG", None), ("22 AWG: 1,10 сдвоенный", "22 AWG: 1,10 сдвоенный: 1,10"),
])
def test_an_entry_for_several_wires_that_does_not_say_which_is_nobodys(label, listed):
    """Named as the row writes it: the technologist reads it himself, the ETK takes no number from it."""
    for record in _as_written_and_as_saved(f"24 AWG: 0,85; {label}: 1,10"):
        assert (_joint(record, "UL1007 22AWG").found, _joint(record, "UL1007 20AWG").found) == (False, False)
        for pair in (("UL1007 22AWG",) * 2, ("UL1007 24AWG",) * 2, ("UL1007 26AWG", "UL1007 24AWG"), ("НВ4 0,25",) * 2):
            row = _joint(record, *pair)
            assert (row.crimp_height, row.found, row.reason, row.listed) == ("", False, OUT_OF_RANGE, f"«{listed or label}»")


@pytest.mark.parametrize("label", ["провод ПВХ 22 AWG", "для 22 AWG", "22 AWG (7/0,25)", "22 AWG (TXL)", "до 0,35 мм²", "0,35 мм² (FLU)", "провод ПВХ 24–20 AWG",
                                   "22 AWG (max 2)", "22 AWG (7x0,25)", "22 AWG (7 жил)", "встроенный 22 AWG", "0,35 мм2 провод ПВХ", "0,35 мм² (провод UL1007)", "0,35 мм2*", "многожильный 22 AWG"])
def test_an_entry_with_other_words_is_not_taken_for_a_joint(label):
    """What else it asks for the cell alone cannot tell: no norm, never a guess (coordinator 23.12.2026)."""
    for record in _as_written_and_as_saved(f"24 AWG: 0,85; {label}: 1,10"):
        row = _joint(record, "UL1007 26AWG", "UL1007 24AWG")  # 0,33 мм²
        assert (row.crimp_height, row.found, row.reason) == ("", False, NO_ENTRY)
        assert _joint(record, "UL1007 26AWG", "UL1007 28AWG").crimp_height == "0,85"  # 0,21 мм²: the entry that says only a size
        assert _joint(record, "UL1007 22AWG").reason == NO_ENTRY  # one wire: by its AWG alone, as before
    # The same in a row of that one section: its text is no value without a list («AWG 22 (TXL)» — TE 1418884-1 of the mirror).
    for text in (f"{label}: 1,10", "AWG 22 (TXL): 1,10"):
        one = replace(BOTH, awg_from="22", awg_to="22", mm2_from="", mm2_to="", crimp_height=text)
        assert _joint(one, "UL1007 26AWG", "UL1007 24AWG").reason == NO_ENTRY
        assert _joint(one, "UL1007 22AWG").crimp_height == text  # one wire: the whole text, as before


def test_words_above_a_list_are_said_of_a_joint_as_on_one_line():
    """One wire reads its AWG under any heading that is not for several, as before; for a joint «Провод ПВХ:» above «22 AWG» is «провод ПВХ 22 AWG»."""
    thin = ("UL1007 26AWG", "UL1007 24AWG")  # 0,33 мм²
    for heading in ("Провод ПВХ:", "Провод ПВХ", "Провод UL1007:", "Одиночный провод:"):
        for record in _as_written_and_as_saved(f"{heading}\n24 AWG: 0,85\n22 AWG: 0,95\n2 x 22 AWG: 1,10"):
            assert [_joint(record, name).crimp_height for name in ("UL1007 24AWG", "UL1007 22AWG")] == ["0,85", "0,95"]
            assert (_joint(record, "UL1007 22AWG", "UL1007 22AWG").crimp_height, _joint(record, *thin).listed) == ("1,10", "22+22 AWG")
        alone = _joint(replace(BOTH, crimp_height=f"{heading}\n24 AWG: 0,85\n22 AWG: 0,95"), *thin)
        assert (alone.crimp_height, alone.reason) == ("", NO_ENTRY)


def test_what_only_looks_like_several_wires_stays_a_value_of_one():
    """A tolerance, a height with a width, the strands of a wire: read as before. «x 2» may be a width of 2 мм — then there is no norm, never a guess."""
    for value in ("1,10 +0,05", "1,10 +0,05/-0,02", "1,10+0,05", "1,10 x 1,80", "1,10 (7 жил)", "1,10 (26x0,16)", "80 +10", "1,0 / 1,1", "не более 1,10", "1,10 (по 5 Н)", "1,10 (7/0,25)",
                  "1,10 (для каждого сечения)", "1,10 (многожильный)", "1,10 (провод 2,5 мм²)", "1,10 (один провод 4 мм²)", "1,10 (провод 2)", "1,10 (на 5 Н больше)", "1,10 (для 4 мм²)", "1,10 (для 3 класса)", "1,10 (для 5 Н)", "1,10 (для 2 мм)"):
        record = replace(BOTH, crimp_height=f"24 AWG: 0,85; 22 AWG: {value}; 20 AWG: 1,20")
        assert _joint(record, "UL1007 22AWG").crimp_height == value.split(" (")[0] and _joint(record, "UL1007 20AWG").crimp_height == "1,20"
        assert _joint(replace(BOTH, crimp_height=value), "UL1007 22AWG").crimp_height == value
    width = replace(BOTH, crimp_height="24 AWG: 0,85; 22 AWG: 1,10 x 2; 20 AWG: 1,20")
    assert [_joint(width, f"UL1007 {awg}AWG").crimp_height for awg in (24, 22, 20)] == ["0,85", "", ""]
    assert _joint(width, "UL1007 22AWG", "UL1007 22AWG").listed == "«22 AWG: 1,10 x 2»"


def test_a_joint_takes_the_nearest_of_two_sections_within_ten_percent():
    """Rows of the repository's mirror (TE 114-18081, 114-78011): the first within ±10 % is not the nearest (review of #1622)."""
    fine = TerminalRecord(article="965914-1", maker="TE", awg_from="24", awg_to="20", mm2_from="0,2", mm2_to="0,5",
                          crimp_height="0,20 мм2: 0,92 - 0,98\n0,22 мм2: 0,93 - 0,99\n0,25 мм2: 0,94 - 1,00\n0,35 мм2: 1,00 - 1,06\n0,50 мм2: 1,07 - 1,13")
    noted = TerminalRecord(article="3-1447221-3", maker="TE", awg_from="18", awg_to="16", mm2_from="0,75", mm2_to="1,5",
                           crimp_height="18 AWG (0,75 мм²): 1,00 ± 0,05 \n18 AWG (0,85 мм²): 1,05 ± 0,05 \n16 AWG (1,25 мм²): 1,20 ± 0,05")
    for record, wires, height in (
        (fine, ("НВ4 0,12", "НВ4 0,12"), "0,94 - 1,00"),  # 0,24: 9 % over 0,22, 4 % under 0,25
        (fine, ("UL1007 26AWG", "UL1007 28AWG"), "0,93 - 0,99"), (fine, ("НВ4 0,12", "НВ4 0,08"), "0,92 - 0,98"),  # 0,21; 0,2 — exactly the first
        (fine, ("НВ4 0,12", "НВ4 0,1"), "0,93 - 0,99"),  # 0,22 — exactly the second, though 0,2 comes first
        (noted, ("НВ4 0,6", "НВ4 0,2"), "1,05 ± 0,05"), (noted, ("НВ4 0,55", "НВ4 0,2"), "1,00 ± 0,05"),  # 0,8; 0,75
    ):
        lines = record.crimp_height.split("\n")
        for cell in (record.crimp_height, "\n".join(reversed(lines))):  # by the distance, not by the order
            assert _joint(replace(record, crimp_height=cell), *wires).crimp_height == height, (record.article, wires)
        rows = tuple(replace(record, crimp_height=line, mm2_from=size, mm2_to=size, awg_from="", awg_to="") for line in lines
                     for size in [line.split(" мм")[0].split("(")[-1]])  # a row per section
        assert _joint(rows, *wires).crimp_height == _joint(rows[::-1], *wires).crimp_height == height
    # The same of the wires listed together, and of a force in a cell of its own.
    pairs = replace(PAIRS, crimp_height="0,22+0,22 мм²: 0,9; 0,25+0,25 мм²: 1,0", pull_force_min="0,25+0,25 мм²: 60; 0,22+0,22 мм²: 50")
    assert (_joint(pairs, "НВ4 0,24", "НВ4 0,24").crimp_height, _joint(pairs, "НВ4 0,24", "НВ4 0,24").pull_force) == ("1,0", "60")
    # Two wires are as far as the farther of them: 0,24+0,5 is nearer to 0,25+0,52 (4 %) than to 0,22+0,5 (9 % by one wire).
    assert _joint(replace(pairs, crimp_height="0,22+0,5 мм²: 0,9; 0,25+0,52 мм²: 1,0"), "НВ4 0,24", "НВ4 0,5").crimp_height == "1,0"
    # The nearest says «—»: there is no norm, and the neighbour's is not taken instead.
    dash = _joint(replace(fine, crimp_height="0,22 мм2: 0,93 - 0,99; 0,25 мм2: —"), "НВ4 0,12", "НВ4 0,12")
    assert (dash.crimp_height, dash.reason) == ("", NO_ENTRY)


def test_of_two_equally_near_norms_none_is_picked():
    listed = lambda cell, **cells: replace(BOTH, crimp_height=cell, **cells)  # noqa: E731
    half = ("НВ4 0,25", "НВ4 0,25")
    for record, wires, between in (
        (listed("0,5 мм²: 1,1; 0,5 мм²: 1,2"), half, "0,5 мм²"),  # one section twice
        (listed("0,2 мм²: 0,9; 0,242 мм²: 1,0"), ("НВ4 0,12", "НВ4 0,1"), "0,2 мм², 0,242 мм²"),  # 0,22: ten percent from each
        (listed("0,2–0,5 мм²: 1,1; 0,5–1,0 мм²: 1,3"), half, "0,2–0,5 мм², 0,5–1,0 мм²"),  # the end of both ranges
        (listed("0,35–1 мм²: 1,1; 22–18 AWG: 1,3", kind="обжимная клемма"), half, "0,35–1 мм², 22–18 AWG"),  # one range, by мм² and by a lug's AWG
        (listed("22+22 AWG: 1,1; сдвоенный провод 22 AWG: 1,2"), ("UL1007 22AWG",) * 2, "22+22 AWG"),
        (listed("0,5 мм²: 1,1", pull_force_min="0,5 мм²: 60; 0,5 мм²: 70"), half, "0,5 мм²"),  # one height, two forces
    ):
        for cell in (record, replace(record, crimp_height="; ".join(reversed(record.crimp_height.split("; "))))):
            row = _joint(cell, *wires)
            assert (row.crimp_height, row.pull_force, row.applicator, row.found, row.reason) == ("", "", "", False, AMBIGUOUS_ENTRY), record
            assert set(row.nearest.split(", ")) == set(between.split(", "))
    rows = tuple(replace(BOTH, awg_from="", awg_to="", mm2_from="0,5", mm2_to="0,5", crimp_height=height) for height in ("1,1", "1,2"))
    assert (_joint(rows, *half).reason, _joint(rows, *half).nearest) == (AMBIGUOUS_ENTRY, "0,5 мм²")
    # Rows that complete each other do not contradict: a height before a force alone, a force beside none.
    whole, bare = replace(rows[0], pull_force_min="60"), replace(rows[0], pull_force_min="")
    for pair in ((whole, bare), (whole, replace(whole, crimp_height="", pull_force_min="70"))):
        for order in (pair, pair[::-1]):
            assert (_joint(order, *half).crimp_height, _joint(order, *half).pull_force) == ("1,1", "60")
    # The same said twice is one norm; a range inside another, a row of one section among many — the closer statement of the two.
    assert _joint(listed("0,5 мм²: 1,1; 0,5 мм²: 1,1"), *half).crimp_height == "1,1"
    assert _joint(listed("0,2–1,0 мм²: 1,3; 0,35–0,75 мм²: 1,1"), *half).crimp_height == "1,1"
    assert _joint((listed("0,5 мм²: 1,3"), rows[0]), *half).crimp_height == _joint((rows[0], listed("0,5 мм²: 1,3")), *half).crimp_height == "1,1"


def test_the_nearest_section_is_told_of_the_cell_that_decides():
    """Heights up to 26 AWG beside a force for 22 AWG: 0,33 мм² has no height, and the nearest one is that of 26 AWG — not «22 AWG, further than 10 %»."""
    row = _joint(replace(SYM, crimp_height="28 AWG: 0,76; 26 AWG: 0,80"), "UL1007 26AWG", "UL1007 24AWG")
    assert (row.pull_force, row.reason, row.nearest) == ("", OUT_OF_RANGE, "26 AWG (0,13 мм²)")
    # The force of these two wires without their height: what the row lists for others — or that it has no value for them.
    force = replace(BOTH, crimp_height="22 AWG: 0,9", pull_force_min="22+22 AWG: 60")
    assert (_joint(force, "UL1007 22AWG", "UL1007 22AWG").reason, _joint(force, "UL1007 22AWG", "UL1007 22AWG").listed) == (NO_ENTRY, "")
    assert _joint(force, "UL1007 24AWG", "UL1007 24AWG").listed == "22+22 AWG"


# TE 114-18081, the mirror's row: every height by a section in мм².
BY_MM2 = TerminalRecord(article="962942-1", maker="TE", awg_from="24", awg_to="20", mm2_from="0,2", mm2_to="0,5",
                        crimp_height="0,20 мм2: 0,95 - 1,01\n0,25 мм2: 0,97 - 1,03\n0,35 мм2: 1,02 - 1,08\n0,50 мм2: 1,09 - 1,15")


@pytest.mark.parametrize(("wires", "height", "nearest"), [
    (("НВ4 0,25", "НВ4 0,25"), "1,09 - 1,15", ""), (("НВ4 0,2", "НВ4 0,14"), "1,02 - 1,08", ""),
    (("НВ4 0,2", "НВ4 0,2"), "", "0,35 мм²"),  # 0,4 мм²: none of the four heights is for it
])
def test_a_joint_takes_from_a_list_by_mm2_only_the_height_of_its_section(wires, height, nearest):
    row = _joint(BY_MM2, *wires)
    assert (row.crimp_height, row.found, row.nearest) == (height, bool(height), nearest)
    assert row.reason == ("" if height else OUT_OF_RANGE)


@pytest.mark.parametrize(("wire", "height", "edge", "note"), [
    ("НВ4 0,75", "1,20–1,27", "0,5 мм²", "расчётная: вне диапазона производителя, от 0,5 мм² +10 % — подтвердить на пробных образцах"),
    ("НВ4 0,14", "0,86–0,91", "0,2 мм²", "расчётная: вне диапазона производителя, от 0,2 мм² −10 % — подтвердить на пробных образцах"),  # 0,7 of the copper: the edge is in
    ("НВ4 0,12", "", "", ""),  # too thin
])
def test_a_wire_outside_a_list_by_mm2_takes_its_norm_by_the_rule_of_a_list_by_awg(wire, height, edge, note):
    """One rule for both lists (coordinator 23.12.2026): the nearest height +10 %, −10 % for a thinner wire. Before, a list by мм² gave nothing."""
    row = _joint(BY_MM2, wire)
    assert (row.crimp_height, row.found, row.height_from, row.height_note, row.reason) == (height, False, edge, note, "" if height else OUT_OF_RANGE)
    # The same contact listed by AWG answers the same.
    by_awg = replace(BY_MM2, crimp_height="24 AWG: 0,95 - 1,01; 22 AWG: 1,02 - 1,08; 20 AWG: 1,09 - 1,15")
    assert _joint(by_awg, wire).crimp_height == height
    # Inside the range — the maker's list, as before.
    assert _joint(BY_MM2, "НВ4 0,35").crimp_height == BY_MM2.crimp_height and _joint(BY_MM2, "НВ4 0,35").found


def test_a_list_by_mm2_names_the_wire_itself_where_the_range_of_the_row_does_not():
    """TE 5-1534116-1 and 1241860-2 of the mirror: the list gives 0,5 мм², the row's range ends at 0,35 or is not filled."""
    ends = TerminalRecord(article="5-1534116-1", maker="TE", applicator="AP-5", awg_from="24", awg_to="22", mm2_from="0,2", mm2_to="0,35", crimp_height="0,35 - 0,5 мм2: 0,80")
    row = _joint(ends, "НВ4 0,5")
    assert (row.crimp_height, row.found, row.calculated, row.range_only, row.applicator, row.reason) == ("0,80", True, False, True, "AP-5", "")
    two = "0,50 мм2: 1,13 - 1,23 (текущий) / 1,10 - 1,20 (SMBT)\n1,00 мм2: 1,31 - 1,41 (текущий) / 1,15 - 1,25 (SMBT)"
    open_ended = TerminalRecord(article="1241860-2", maker="TE", awg_from="20", mm2_from="0,5", crimp_height=two)
    assert _joint(open_ended, "НВ4 0,5").crimp_height == "1,13 - 1,23 (текущий) / 1,10 - 1,20 (SMBT)"
    assert _joint(open_ended, "НВ4 0,75").reason == NO_RANGE  # a fifth and more from both
    assert (_joint(open_ended, "НВ4 1,5").crimp_height, _joint(open_ended, "НВ4 1,5").reason) == ("", NO_RANGE)  # two values: nothing to calculate from
    # Of two heights equally near none is picked; an entry with other words is for nobody, and no table stands on it.
    assert _joint(replace(ends, crimp_height="0,5 мм²: 0,80; 0,5 мм²: 0,90"), "НВ4 0,5").reason == OUT_OF_RANGE
    for wire in ("НВ4 0,5", "НВ4 0,75"):
        assert _joint(replace(ends, crimp_height="0,5 мм² (FLU): 0,80"), wire).reason == OUT_OF_RANGE
    # What the row gives for two wires is not in the table of one.
    pair = replace(ends, crimp_height="0,35 мм²: 0,80; сдвоенный провод 0,5 мм²: 1,20")
    assert [_joint(pair, wire).crimp_height for wire in ("НВ4 0,5", "НВ4 0,75")] == ["0,88", "0,88"]


def test_the_force_of_a_wire_outside_a_list_by_mm2():
    """As of a list by AWG: other contacts' for the section; of a thinner wire — no more than the contact's own at its thinnest section."""
    other = replace(_contact("J-1", "TE", "63,7"), awg_from="28", pull_force_min="26 AWG: 18; 18 AWG: 90")
    def pull(record: TerminalRecord, wire: WireSection) -> tuple[str, str]:
        row = resolve_terminal((record, other), record.article, (wire,), SIZES).by_section[0]
        return row.pull_force, row.pull_note
    thin = WireSection(26, Decimal("0.14"))
    assert pull(BY_MM2, wire_section("НВ4 0,75", SIZES)) == ("90", "по сечению, как у других контактов TE")
    assert pull(BY_MM2, thin) == ("18", "по сечению, как у других контактов TE")
    for cell in ("0,20 мм²: 15; 0,50 мм²: 60", "24 AWG: 15; 20 AWG: 60"):
        assert pull(replace(BY_MM2, pull_force_min=cell), thin) == ("15", "по самому тонкому сечению таблицы, 0,2 мм²")
    assert pull(replace(BY_MM2, awg_from="24", awg_to="24", mm2_from="0,2", mm2_to="0,2", crimp_height="0,20 мм2: 0,95 (12 Н)"), thin) == ("12", "по самому тонкому сечению таблицы, 0,2 мм²")
    # A wire without an AWG has no force of a section to borrow — nor that of a contact whose row states no AWG.
    assert pull(BY_MM2, WireSection(mm2=Decimal("0.15"))) == pull(replace(BY_MM2, crimp_height="0,20 мм2: 0,95"), WireSection(mm2=Decimal("0.6"))) == ("", "")
    nameless = TerminalRecord(article="N-1", maker="TE", crimp_height="1,0", pull_force_min="77")
    assert resolve_terminal((BY_MM2, nameless), BY_MM2.article, (WireSection(mm2=Decimal("0.6")),)).by_section[0].pull_force == ""


def test_a_label_of_awg_and_mm2_names_the_mm2_the_maker_says():
    contact = TerminalRecord(article="282110-1", maker="TE", awg_from="18", awg_to="16", mm2_from="0,75", mm2_to="1,5",
                             crimp_height="18 AWG (0,75 мм²): 1,14 ± 0,05; 17 AWG (1,0 мм²): 1,22 ± 0,05; 16 AWG (1,5 мм²) : 1,40 ± 0,05")
    assert (_joint(contact, "НВ4 0,75", "НВ4 0,75").crimp_height, _joint(contact, "НВ4 0,5", "НВ4 0,5").crimp_height) == ("1,40 ± 0,05", "1,22 ± 0,05")
    assert _joint(contact, "НВ4 0,75", "НВ4 0,5").nearest == "16 AWG (1,5 мм²)"  # 1,25 мм²


def test_a_cell_without_a_list_is_a_joints_only_in_a_row_of_its_one_section():
    """A height for the whole range says of no section that it is its own (coordinator 23.12.2026)."""
    one = TerminalRecord(article="45750-3111", maker="Molex", awg_from="16", awg_to="16", crimp_height="1,14 - 1,24", pull_force_min="68", pull_force_max="75")
    row = _joint(one, "UL1007 18AWG", "UL1007 20AWG")  # 1,34 мм²: 16 AWG is 1,31
    assert (row.crimp_height, row.pull_force, row.found) == ("1,14 - 1,24", "68 - 75", True)
    assert _joint(one, "UL1007 20AWG", "UL1007 20AWG").reason == OUT_OF_RANGE
    # Its мм² cells say what fits it, not whose the value is: 1,5 мм² is 14,5 % over 16 AWG (1,31), 1,42 is not.
    both = replace(one, mm2_from="1,5", mm2_to="1,5")
    assert (_joint(both, "НВ4 0,75", "НВ4 0,75").reason, _joint(both, "UL1007 18AWG", "НВ4 0,6").crimp_height) == (NO_ENTRY, "1,14 - 1,24")
    many = replace(one, awg_from="22", awg_to="16")
    row = _joint(many, "UL1007 18AWG", "UL1007 20AWG")
    assert (row.crimp_height, row.pull_force, row.found, row.reason) == ("", "", False, NO_ENTRY)
    assert _joint(many, "UL1007 18AWG").crimp_height == "1,14 - 1,24"  # one wire — as before
    lug = TerminalRecord(article="НШВИ 1,5-8", maker="КВТ", kind="обжимная клемма", mm2_from="1,5", mm2_to="1,5", pull_force_min="135")
    assert (_joint(lug, "НВ4 0,75", "НВ4 0,75").pull_force, _joint(lug, "НВ4 0,5", "НВ4 0,5").pull_force) == ("135", "")


def test_what_the_row_lacks_is_named_as_it_is():
    """«Не заполнена» only of an empty cell; a filled one has no value for this section, or no range (coordinator 23.12.2026)."""
    half = TerminalRecord(article="1241844-2", maker="TE", awg_from="17", mm2_from="1", crimp_height="17 AWG: 1,31–1,41; 16 AWG: 1,50–1,71", pull_force_min="17 AWG: 100")
    for wires in (("НВ4 1,5",), ("НВ4 0,75", "НВ4 0,75")):
        assert _joint(half, *wires).reason == NO_RANGE
        assert _joint(replace(half, crimp_height="", pull_force_min=""), *wires).reason == NO_VALUE
        ranged = replace(half, awg_to="14", mm2_to="2,5", crimp_height="17 AWG: 1,31–1,41", pull_force_min="")
        assert _joint(ranged, *wires).reason == (NO_ENTRY if len(wires) == 1 else OUT_OF_RANGE)
        assert _joint(replace(ranged, crimp_height=""), *wires).reason == NO_VALUE
    # The cell names the section of the two wires and says it has no value for it.
    dash = replace(half, awg_to="14", mm2_to="2,5", crimp_height="17 AWG: 1,31–1,41; 16 AWG: —", pull_force_min="16 AWG: 98")
    assert _joint(dash, "UL1007 18AWG", "UL1007 20AWG").reason == NO_ENTRY
    # A force of other sections in a row without heights: the row was «found» without a word before.
    assert (_joint(replace(LUG, awg_to="12", mm2_to="4"), "НВ4 4").found, _joint(replace(LUG, awg_to="12", mm2_to="4"), "НВ4 4").reason) == (False, NO_ENTRY)


def test_two_joints_that_read_the_same_do_not_take_each_others_norm():
    """0,35+0,35 and 0,2+0,5 are both «0,7 мм² (два провода)» on the sheet: a norm of either would be read for the other."""
    pair, other = _wires("НВ4 0,35", "НВ4 0,35"), _wires("НВ4 0,2", "НВ4 0,5")
    assert pair.label == other.label and pair != other
    for sections in ((pair, other), (other, pair)):
        [row] = resolve_terminal((PAIRS,), PAIRS.article, sections).by_section
        assert (row.section, row.crimp_height, row.found, row.reason) == ("0,7 мм² (два провода)", "", False, OUT_OF_RANGE)
    [same] = resolve_terminal((PAIRS,), PAIRS.article, (pair, _wires("НВ4 0,35 б", "НВ4 0,35 ч"))).by_section
    assert same.crimp_height == "1,00–1,10"
    # A norm by the copper is the same for both.
    wide = replace(SYM, awg_to="18", crimp_height="28–18 AWG: 0,9")
    [row] = resolve_terminal((wide,), wide.article, (pair, other), SIZES).by_section
    assert (row.crimp_height, row.found) == ("0,9", True)


def test_a_joint_takes_the_narrowest_statement_of_the_rows():
    # Rows per AWG: 0,26 мм² is neither the 0,2 of one nor the 0,33 of the other, though the terminal spans both.
    per_awg = tuple(replace(SYM, awg_from=awg, awg_to=awg, crimp_height=f"{awg} AWG: 0,{awg}") for awg in ("24", "22"))
    assert _joint(per_awg, "UL1007 26AWG", "UL1007 26AWG").reason == OUT_OF_RANGE
    assert _joint(per_awg, "UL1007 26AWG", "UL1007 28AWG").crimp_height == "0,24"
    # A value the maker gives for a range of sizes is that of everything in it; a size of its own goes before a range that holds it.
    whole = replace(SYM, crimp_height="28–22 AWG: 0,9", pull_force_min="28–22 AWG: 20")
    row = _joint(whole, "UL1007 26AWG", "UL1007 26AWG")
    assert (row.crimp_height, row.pull_force, row.range_only) == ("0,9", "20", True)
    both = replace(SYM, crimp_height="28–24 AWG: 0,7; 24 AWG: 0,8 (15 Н)", pull_force_min="")
    row = _joint(both, "UL1007 26AWG", "UL1007 28AWG")
    assert (row.crimp_height, row.pull_force, row.range_only) == ("0,8", "15", False)
    assert _joint((replace(whole, applicator="WIDE"), replace(per_awg[0], applicator="NARROW")), "UL1007 26AWG", "UL1007 28AWG").applicator == "NARROW"


def test_no_other_value_is_read_as_the_norm_of_a_joint_without_one():
    plain = TerminalRecord(article="T-1", applicator="AP-1", awg_from="26", awg_to="22", crimp_height="0,85", pull_force_min="50")
    for joint in (_wires("UL1007 22AWG", "UL1007 22AWG"), _wires("UL1007 26AWG", "Жгут покупной"), WireSection(wires=2, unknown=PAIRING_UNKNOWN)):
        two = resolve_terminal((plain,), "T-1", (joint,))
        assert (two.crimp_height, two.pull_force, two.applicator, two.row_value) == ("", "", "AP-1", False)
        assert two.by_section[0].reason == (joint.unknown or OUT_OF_RANGE)
    # Heights listed without a line for the joint: the force its cell does give is no norm of it either.
    half = replace(SYM, pull_force_min="28–22 AWG: 20")
    row = _joint(half, "UL1007 26AWG", "UL1007 26AWG")
    assert (row.crimp_height, row.pull_force, row.reason) == ("", "", OUT_OF_RANGE)


def test_beside_a_crimp_without_a_norm_the_operations_values_say_whose_they_are():
    """The operation's one height reads for all its wires: with a wire or a joint that has none it is named (coordinator
    23.12.2026)."""
    single = wire_section("UL1007 24AWG")
    for other in (wire_section("UL1007 32AWG"), _wires("UL1007 24AWG", "UL1007 24AWG"), WireSection()):  # thinner than all; a joint; unknown
        mixed = resolve_terminal((SYM,), "SYM-001T-P0.6", (single, other))
        assert (mixed.crimp_height, mixed.pull_force) == ("24 AWG: 0,85 - 0,95", "24 AWG: 19,6")
    for sections in ((single,), (single, wire_section("НВ4 0,2", SIZES))):  # every wire has it
        assert resolve_terminal((SYM,), "SYM-001T-P0.6", sections).crimp_height == "0,85 - 0,95"


def test_a_number_given_without_a_section_is_known_for_what_it_is():
    """A wire of unknown section still gets the row's plain value (as before): the card must be able to say so."""
    plain = TerminalRecord(article="T-1", awg_from="26", awg_to="22", crimp_height="0,85", pull_force_min="26 AWG: 10")
    unknown = resolve_terminal((plain,), "T-1", (WireSection(),))
    assert (unknown.crimp_height, unknown.pull_force, unknown.by_section, unknown.row_value) == ("0,85", "", (), True)
    assert resolve_terminal((plain,), "T-1", (WireSection(), wire_section("UL1007 24AWG"))).row_value is False  # the 24 AWG's own
    listed = resolve_terminal((SYM,), "SYM-001T-P0.6", (WireSection(),))
    assert (listed.crimp_height, listed.pull_force, listed.row_value) == ("", "", False)


def test_an_empty_norm_says_why():
    def reason(records, article, section) -> str:
        return resolve_terminal(records, article, (section,), SIZES).by_section[0].reason

    thin = wire_section("UL1007 30AWG")
    assert reason((SYM,), "NOPE", thin) == reason((SYM,), "NOPE", _wires("UL1007 30AWG", "UL1007 30AWG")) == NO_ROW
    assert reason((replace(SYM, awg_from="28", awg_to="26", crimp_height="28 AWG: 0,76; 26 AWG: 0,80"),), "SYM-001T-P0.6", thin) == OUT_OF_RANGE
    assert reason((LUG,), "НВИ 2,5-4", wire_section("НВ4 0,75", SIZES)) == OUT_OF_RANGE
    # The row is there and covers the wire: its cell has no value for it, is empty — or the row states no range: not «out of range».
    assert reason((replace(SYM, awg_to="20"),), "SYM-001T-P0.6", wire_section("UL1007 20AWG")) == NO_ENTRY
    assert reason((replace(SYM, crimp_height="", pull_force_min=""),), "SYM-001T-P0.6", wire_section("UL1007 24AWG")) == NO_VALUE
    assert reason((TerminalRecord(article="B-1", crimp_height="22 AWG: 0,9"),), "B-1", wire_section("UL1007 30AWG")) == NO_RANGE
    # 0,3 мм² between two rows of the sizes table has no AWG: inside SYM's range, only no line for it.
    assert reason((SYM,), "SYM-001T-P0.6", row_wire_section({"Сечение, мм2": "0,3"}, SIZES)) == NO_ENTRY
    # The same for a joint: a row with nothing for it, a dash, or no range to judge it by.
    joint = _wires("НВ4 0,75", "НВ4 0,75")
    for cell, why in (("", NO_VALUE), ("16 AWG: —; 14 AWG: 200", NO_ENTRY)):
        assert reason((replace(LUG, pull_force_min=cell),), "НВИ 2,5-4", joint) == why
    assert reason((TerminalRecord(article="B-1", crimp_height="0,9"),), "B-1", joint) == NO_RANGE
    # A row with neither a height nor a force is no norm of one wire either: not a silent «found» (coordinator 23.12.2026).
    bare = resolve_terminal((replace(LUG, pull_force_min=""),), "НВИ 2,5-4", (wire_section("НВ4 1,5", SIZES),))
    assert (bare.by_section[0].found, bare.by_section[0].reason, bare.applicator) == (False, NO_VALUE, "M32")
    # What the rows do give is told with «out of range», the way they write it.
    ranges = lambda record, section: resolve_terminal((record,), record.article, (section,), SIZES).by_section[0].range  # noqa: E731
    assert ranges(LUG, wire_section("НВ4 0,75", SIZES)) == ranges(LUG, _wires("НВ4 1,5", "НВ4 1,5")) == "1,5–2,5 мм²"
    assert ranges(SYM, wire_section("UL1007 32AWG")) == "28–22 AWG (0,08–0,33 мм²)"
    assert ranges(replace(SYM, awg_from="24", awg_to="24", crimp_height="0,9"), wire_section("UL1007 30AWG")) == "24 AWG (0,2 мм²)"
    # A maker's norm and a calculated one leave nothing to explain.
    assert reason((SYM,), "SYM-001T-P0.6", wire_section("UL1007 26AWG")) == ""
    assert reason((SYM,), "SYM-001T-P0.6", wire_section("UL1007 20AWG")) == ""


@pytest.mark.parametrize(("name", "section"), [
    ("ВВГнг(А)-0,66 2x1,5", "1.5"), ("ВВГнг 3Х2.5-0,66 чёрный", "2.5"), ("КДВВГ 3х1,0", "1"), ("ВВГнг 3×1,5 ХЛ", "1.5"),
    ("КСПЭВ 2х0,50", "0"),  # signal marks write the core's diameter there
    ("U/UTP Cat 5e 4x2x0,52", "0"), ("U/UTP 2x2x1,5", "0"), ("ШТСПЭн 2х2-А", "0"), ("Комби 4x2x0,52 + 2x1,5", "0"),
    ("Экран ВВГнг 2x1,5", "0"),  # the braid of the cable, not its core
    ("Сервопривод покупной", "0"), ("", "0"),
])
def test_a_cable_name_proposes_its_core_section_only_where_it_can_be_nothing_else(name, section):
    assert stated_core_section(name) == Decimal(section)
    assert wire_section(name, SIZES).label == ""  # a proposal for the cable base: the name gives the norm nothing
