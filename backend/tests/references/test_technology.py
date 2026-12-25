from dataclasses import replace
from decimal import Decimal

import pytest

from app.shared.article_key import BOUNDARY_MARK, COMMA_MARK, DOT_MARK
from app.modules.references.technology import (
    TerminalRecord,
    OperationWorkload,
    UNKNOWN_WORDS,
    WireWorkload,
    calculate_operation_time,
    WireSection,
    crimp_entry,
    fold_wire_section,
    SeveralTerminals,
    _article_key,
    _decimal_article,
    find_terminal_records,
    matching_terminal_records,
    operation_minutes,
    parse_crimp_profiles,
    resolve_terminal,
    scaled_crimp_height,
    terminal_record_for_section,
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


def test_section_thinner_than_terminal_rows_falls_back_to_first_row_plain_values():
    plain = TerminalRecord(
        article="T-1", applicator="AP-1", awg_from="26", awg_to="22",
        crimp_height="0,85", pull_force_min="50", pull_force_max="70",
    )
    result = resolve_terminal((plain,), "T-1", (WireSection(28, Decimal("0.08")),))
    assert (result.crimp_height, result.applicator, result.pull_force) == ("0,85", "AP-1", "50 - 70")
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
    # A terminal with one plain height (no AWG profiles) keeps the old first-row fallback and is never calculated
    # (review #1382, `test_auto_build_uses_workshop_gost_awg_map_from_references`).
    plain = TerminalRecord(article="T-1", awg_from="26", awg_to="22", crimp_height="0,85", pull_force_min="50")
    result = resolve_terminal((plain,), "T-1", (WireSection(18, Decimal("0.75")),))
    assert (result.crimp_height, result.by_section[0].crimp_height, result.by_section[0].calculated) == ("0,85", "", False)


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
    assert (item.height_from, item.height_thinner, item.pull_own_awg) == ("16 AWG", True, 16)
    assert item.pull_note == "по самому тонкому сечению таблицы, 16 AWG"
    assert item.height_note == "расчётная: вне диапазона производителя, от 16 AWG −10 % — подтвердить на пробных образцах"
    assert (result.crimp_height, result.pull_force) == ("1,03–1,12", "68,5")
    # No pick for the section, the own value exists: the own one.
    assert resolve_terminal((MOLEX,), "39000079", (wire_section("МГТФ 1,0 мм²"),)).by_section[0].pull_force == "68,5"


def test_thinner_wire_pull_is_the_smaller_of_pick_and_own_value():
    low = (_contact_18("M-1", "Molex", "50"), _contact_18("M-2", "Molex", "50"))
    item = resolve_terminal((MOLEX, *low), "39000079", (wire_section("1,0 мм²"),)).by_section[0]
    assert (item.pull_force, item.pull_own_awg, item.pull_maker) == ("50", 0, "Molex")
    assert item.pull_note == "по сечению, как у других контактов Molex"
    # Words instead of the own value: the cell is not for one wire, so no pick and no calculated height stand beside its reason (coordinator 23.12.2026;
    # before it the pick was printed). No own value: the pick.
    pick, text = (_contact_18("M-1", "Molex", "108"),), replace(MOLEX, pull_force_min="по аппликатору")
    for records in ((text, *pick), (text,)):
        held = resolve_terminal(records, "39000079", (wire_section("1,0 мм²"),)).by_section[0]
        assert (held.crimp_height, held.pull_force, held.gap) == ("", "", UNKNOWN_WORDS)
    assert resolve_terminal((replace(MOLEX, pull_force_min=""), *pick), "39000079", (wire_section("1,0 мм²"),)).by_section[0].pull_force == "108"
    # A thicker wire keeps the pick as before, the own value is not consulted.
    thick = resolve_terminal((replace(MOLEX, awg_from="18", awg_to="18", crimp_height="18 AWG: 1,10 - 1,20", pull_force_min="18 AWG: 30"),
                              replace(_contact_18("M-1", "Molex", "40"), pull_force_min="16 AWG: 40")), "39000079", (WireSection(16, Decimal("1.31")),)).by_section[0]
    assert (thick.height_thinner, thick.pull_own_awg, thick.pull_force) == (False, 0, "40")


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


# ── An article by any decimal sign (#1622, coordinator 23.12.2026) ──

LUG = TerminalRecord(article="НВИ 2.5-4", maker="КВТ", kind="обжимная клемма", applicator="M32", awg_from="16", awg_to="14", mm2_from="1,5", mm2_to="2,5",
                     pull_force_min="16 AWG: 135; 14 AWG: 200")


@pytest.mark.parametrize(("stored", "asked"), [
    ("НВИ 2.5-4", "НВИ 2,5-4"), ("НВИ 2,5-4", "НВИ 2.5-4"), ("НВИ 2.5-4", "нви 2,5 - 4"),
    ("РПИ-М(н) 1,5-(6,3)", "РПИ-М(н) 1.5-(6,3)"),  # one of its two signs written the other way
    ("НВИ 2.5-4", "КВТ НВИ 2,5-4"),  # after the maker's name
    ("SYM-001T-P0.6", "SYM-001T-P0,6(N)"), ("SYM-001T-P0.6", "JST SYM-001T-P0,6(N)"),  # JST's reel mark
    ("45.7373.8006", "45,7373,8006"), ("СЦНК.685169.002", "СЦНК.685169,002"), ("СЦНК.757474,052-01", "СЦНК.757474.052-01"),  # a sign that only divides groups of digits
])
def test_an_article_finds_its_row_whichever_decimal_sign_it_is_written_with(stored, asked):
    other = replace(LUG, article="НВИ 1.5-4")
    for row in (replace(LUG, article=stored), replace(LUG, article="REEL-1", article_bag=stored)):
        assert matching_terminal_records((other, row), asked, any_sign=True) == (row,)
        assert resolve_terminal((other, row), asked, (wire_section("НВ4 1,5"),), any_sign=True).pull_force == "135"
        assert matching_terminal_records((other, row), asked) == ()  # a caller that does not ask for it — as before
        assert resolve_terminal((other, row), asked, (wire_section("НВ4 1,5"),)).pull_force == ""


@pytest.mark.parametrize(("stored", "asked"), [
    ("ABC 1005", "ABC 100,5"), ("ABC 100,5", "ABC 1005"), ("СЦНК.685169.002-02", "СЦНК.685169,00202"),  # a sign with three digits before it is no fraction, but no hyphen either
    ("НШВ 10-12", "НШВ 1,0-12"), ("НВИ 25-4", "НВИ 2,5-4"), ("НШВ 1,0-12", "НШВ 10-12"),  # ten times the copper
    ("НКИ 12.5", "НКИ 1-2,5"), ("НВИ 2.54", "НВИ 2,5-4"), ("X 1-25.4", "X 12,5.4"),  # where one number ends and the next begins
    ("X1.2", "X1, 2"), ("X1.2", "X1 ,2"), ("X1,2", "X1. 2 3"),  # a list, not a decimal sign
])
def test_another_number_is_another_terminal(stored, asked):
    assert matching_terminal_records((replace(LUG, article=stored),), asked, any_sign=True) == ()


@pytest.mark.parametrize(("stored", "asked"), [
    ("НВИ 25-4", "НВИ 2.5-4"), ("НВИ 2.5-4", "НВИ 25-4"), ("НШВ 10-12", "НШВ 1.0-12"), ("SYM-001T-P06", "SYM-001T-P0.6"),  # the dot was dropped: ten times the copper
    ("НВИ 2,54", "НВИ 2,5-4"), ("НВИ 2.54", "НВИ 2.5-4"), ("НВИ 2.5-4", "НВИ 2.54"), ("РПИ-М 1.5-(6.3)", "РПИ-М 1.5-(63)"),  # where the fraction ends
    ("НВИ 25-4", "КВТ НВИ 2.5-4"), ("SYM-001T-P06", "SYM-001T-P0.6(N)"), ("SYM-001T-P06", "JST SYM-001T-P0.6(N)"),
    ("НВИ 25-4", "НВИ 2.5.4"), ("НВИ 2.5-4", "НВИ 2.5.4"), ("НВИ 2-5-4", "НВИ 2.5-4"), ("НВИ 2-5-4", "НВИ 2. 5-4"), ("НВИ 5-4", "НВИ .5-4"), ("НВИ 5-4", "НВИ-.5-4"), ("НВИ 5-4", "НВИ . 5-4"), ("НВИ 5-4", "НВИ ,5-4"),
])
def test_a_fraction_is_another_number_for_every_crimp(stored, asked):
    """Main dropped the dot between two digits: the card of a 2,5 mm² lug got the row of a 25 mm² one, its height and force (review of #1645)."""
    for row in (replace(LUG, article=stored), replace(LUG, article="REEL-1", article_bag=stored)):
        for any_sign in (False, True):
            assert matching_terminal_records((row,), asked, any_sign=any_sign) == ()
            assert resolve_terminal((row,), asked, (wire_section("НВ4 1,5"),), any_sign=any_sign).pull_force == ""


@pytest.mark.parametrize(("stored", "asked"), [
    ("430300001", "43030-0001"), ("43030-0001", "430300001"), ("430300001", "Molex 43030-0001"), ("16020086", "Molex 16-02-0086"), ("500798000", "Molex 500798000"),  # Molex: without a fraction a hyphen says nothing
    ("SYM-001T-P0.6", "SYM-001T-P0.6(N)"), ("SYM-001T-P0.6", "JST SYM-001T-P0.6(N)"), ("SYM-001T-P0.6", "sym 001t p0.6"), ("НВИ 2.5-4", "нви2.5 - 4"), ("НВИ 2.5-4", "НВИ_2.5/4"),
    ("НВИ 2.5-4", "НВИ 2. 5-4"), ("НВИ 2,5-4", "НВИ 2 ,5-4"), ("НВИ 2.5-4", "КВТ НВИ 2.5-4"), ("РПИ-М 1.5-(6.3)", "РПИ-М 1.5-6.3"), ("X-1", "x1"),
    # dots that divide groups of digits: every such article of the base (18.12.2026), without them or with another divider
    ("45.7373.8006", "45-7373-8006"), ("45.7373.8006", "4573738006"), ("СЦНК.685169.002", "СЦНК 685169 002"), ("СЦНК.685169.002-02", "сцнк685169002-02"),
    ("СЦНК.757474.052", "СЦНК-757474-052"), ("СЦНК.757474.052-01", "СЦНК 757474.052 01"), ("СЦНК.685169.002", "СЦНК 685169 .002"), ("СЦНК.685169.002", "СЦНК.685169. 002"), ("X-12.10.2026", "x 12.10-2026"), ("FDFD1.25-187(8)", "fdfd 1.25 187 8"),
])
def test_another_spelling_of_the_same_numbers_finds_its_row_as_before(stored, asked):
    other = replace(LUG, article="НВИ 1.5-4")
    for row in (replace(LUG, article=stored), replace(LUG, article="REEL-1", article_bag=stored)):
        assert matching_terminal_records((other, row), asked) == matching_terminal_records((other, row), asked, any_sign=True) == (() if stored == "X-1" else (row,))


def test_a_sign_is_of_a_fraction_with_one_or_two_digits_before_it_and_at_most_three_after():
    """The rule of the key itself (review of #1673). Shown here with «·» for the mark of a dot, «,» of a comma and «|» of a boundary beside a fraction; by the second look a comma is a dot."""
    shown = lambda key: key.replace(DOT_MARK, "·").replace(COMMA_MARK, ",").replace(BOUNDARY_MARK, "|")  # noqa: E731
    fractions = {"НВИ 2.5-4": "нви2·5|4", "SYM-001T-P0.6": "sym001tp0·6", "FDFD1.25-187(8)": "fdfd1·25|1878", "1.5.2": "1·5·2", "v1.2": "v1·2", "12.10.2026": "12·10|2026", "НВИ 2.5.4": "нви2·5·4",
                 "НВИ .5-4": "нвиж·5|4", "НВИ 2. 5-4": "нви2·5|4", "НВИ 2 . 5-4": "нви2·5|4", "НВИ 2.125-4": "нви2·125|4", "РПИ-М 1.5-(6.3)": "рпим1·5|6·3", "ПМ 10-6-2.5": "пм106|2·5"}
    assert {article: shown(_article_key(article)) for article in fractions} == fractions == {article: shown(_decimal_article(article)) for article in fractions if "2026" not in article} | {"12.10.2026": "12·10|2026"}
    commas = {article.replace(".", ","): key.replace("·", ",") for article, key in fractions.items() if ". " not in article and " ." not in article and "2026" not in article}
    assert {article: shown(_article_key(article)) for article in commas} == commas
    assert {article: shown(_decimal_article(article)) for article in commas} == {article: key.replace(",", "·") for article, key in commas.items()}
    dividers = {"685169.002": "685169002", "45.7373.8006": "4573738006", "СЦНК.685169.002": "сцнк685169002", "СЦНК.757474.052-01": "сцнк75747405201", "43030.0001": "430300001", "123.4": "1234", "НВИ.5-4": "нви54", "43030-0001": "430300001"}
    assert {article: _article_key(article) for article in dividers} == dividers
    # By the second look a sign that only divides digits stays, comma and dot alike: dropped, it would make «X 100,5» «X 1005».
    kept = {"685169.002": "685169·002", "45,7373.8006": "45·7373·8006", "СЦНК.757474,052-01": "сцнк757474·052|01", "123,4": "123·4", "12.10.2026": "12·10·2026", "X 45.7373-12": "x45·7373|12", "НВИ.5-4": "нви54", "43030-0001": "430300001"}
    assert {article: shown(_decimal_article(article)) for article in kept} == kept


def test_a_bag_article_of_two_contacts_is_nobodys_by_its_key():
    """One BAG article in two rows of different REEL ones: letter for letter it is both, as on main (`test_article_spellings.py`); any other spelling is nobody's."""
    one, two = replace(LUG, article="REEL-1", article_bag="BAG-7"), replace(LUG, article="REEL-2", article_bag="BAG-7")
    for asked in ("bag 7", "TE BAG-7"):
        assert matching_terminal_records((one, two), asked, any_sign=True) == ()
        with pytest.raises(SeveralTerminals) as several:
            find_terminal_records((one, two), asked)
        assert several.value.articles == ("REEL-1", "REEL-2") and str(several.value) == "«REEL-1», «REEL-2»"
    assert find_terminal_records((one, replace(one, awg_from="14")), "BAG-7") == (one, replace(one, awg_from="14"))  # a row per section of one contact
    assert find_terminal_records((one, two), "BAG-8") == ()


def test_an_article_of_several_rows_by_its_key_is_nobodys():
    """«43030-0001» and «430300001» are two rows of the base: a card that writes neither gets neither — nor does the second look decide. One that writes a row's
    own article has that row."""
    hyphen, plain = replace(LUG, article="43030-0001"), replace(LUG, article="430300001", pull_force_min="16 AWG: 140")
    for rows in ((hyphen, plain), (plain, hyphen)):
        for any_sign in (False, True):
            assert [matching_terminal_records(rows, asked, any_sign=any_sign) for asked in ("43030 0001", "Molex 430300001", "43030-0001(N)")] == [(), (), ()]
            assert (matching_terminal_records(rows, "43030-0001", any_sign=any_sign), matching_terminal_records(rows, "430300001", any_sign=any_sign)) == ((hyphen,), (plain,))
            asked = resolve_terminal(rows, "43030 0001", (wire_section("НВ4 1,5"),), any_sign=any_sign)
            assert (asked.applicator, asked.pull_force, asked.by_section[0].found, asked.rivals) == ("⚠ НЕТ ДАННЫХ", "", False, ("43030-0001", "430300001"))
            assert resolve_terminal(rows, "43030-0001", (wire_section("НВ4 1,5"),), any_sign=any_sign).rivals == ()


def test_an_article_of_several_rows_by_its_sign_is_nobodys():
    """«НВИ 2.5-4» and «НВИ 2.5/4» are two articles of the base: whose norm «НВИ 2,5-4» asks for the order of the rows must not decide."""
    dot, slash = LUG, replace(LUG, article="НВИ 2.5/4", pull_force_min="16 AWG: 140")
    for rows in ((dot, slash), (slash, dot)):
        assert matching_terminal_records(rows, "НВИ 2,5-4", any_sign=True) == ()
        assert matching_terminal_records((*rows, replace(LUG, article="НВИ 2.54")), "НВИ 2,5-4", any_sign=True) == ()
    # A row per section of one article is one terminal; so is the row beside another number.
    thin, thick = replace(LUG, awg_to="16"), replace(LUG, article="нви 2.5-4", awg_from="14")
    assert matching_terminal_records((thin, thick, replace(LUG, article="НВИ 2.54")), "НВИ 2,5-4", any_sign=True) == (thin, thick)


def test_an_article_that_is_found_is_found_as_before():
    """Both spellings in the base: each card has the row it writes, letter by letter — nobody's row changes."""
    dot, comma = LUG, replace(LUG, article="НВИ 2,5-4", pull_force_min="16 AWG: 140")
    for rows in ((dot, comma), (comma, dot)):
        for any_sign in (False, True):
            assert matching_terminal_records(rows, "НВИ 2.5-4", any_sign=any_sign) == matching_terminal_records(rows, "нви 2.5 4", any_sign=any_sign) == (dot,)
            assert matching_terminal_records(rows, "НВИ 2,5-4", any_sign=any_sign) == matching_terminal_records(rows, "нви 2,5 4", any_sign=any_sign) == (comma,)
