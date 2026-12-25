"""13.12.2026 (ETK review of 130 issued cards): a card's wire finds its row of the cable bases although the card and the
reference write the mark differently — one normalisation for both sides, the listed type synonyms, the colour split off,
a similar mark only warned about, the AWG of a section-only row for the terminal norm (`references.wire_marks`,
`techcard_build`)."""

import pytest

from app.modules.references.cable_structure import WireGauge
from app.modules.references.technology import WireSection, fold_wire_section, row_wire_section, wire_section
from app.modules.references.wire_marks import WireMarks, mark_key, mark_words, split_colour
from app.modules.techcards.etk_builder import build_etk
from app.workflows.techcard_build import enrich_terminal_norms, enrich_wire_diameters

from .test_etk_builder import CARDS, SYM_RECORDS, _diameter_config, _one_side_cut

PVVS_4 = {"Марка": "ПВВС 4×0,35", "AWG": "22", "Сечение, мм2": "0,35", "Наружный диаметр, мм": ""}
PVVS_2 = {"Марка": "ПВВС 2×0,35", "Сечение, мм2": "0,35"}
SILICONE = [{"Марка": f"Силиконовый провод {awg}AWG", "Цвет": colour, "AWG": awg, "Сечение, мм2": section,
             "Наружный диаметр, мм": outer, "Жила: проволок × диаметр, мм": strands}
            for awg, section, outer, strands in (("30", "0,05", "0,8", "11×0,08"), ("28", "0,08", "1,2", "16×0,08"))
            for colour in ("красный", "чёрный")]
PARLAN = {"Марка": "ParLan Patch U/UTP Cat5e PVC 4х2х0,60", "AWG": "24", "Наружный диаметр, мм": "5,6"}
ROWS = [PVVS_4, PVVS_2, *SILICONE, PARLAN]


def _index(rows=ROWS) -> WireMarks:
    return WireMarks([(row["Марка"].lower(), row["Марка"]) for row in rows])


@pytest.mark.parametrize(("card", "reference"), [
    ("ПВВС 4x0,35мм", "ПВВС 4×0,35"),  # Latin x, unit «мм»
    ("ПВВС 4х0,35 мм²", "ПВВС 4×0,35"),  # Cyrillic х, «мм²»
    ("пввс 4X0.35мм2", "ПВВС 4×0,35"),  # case, decimal dot, «мм2»
    ("ParLan Patch U/UTP Cat5e PVC 4x2x0,60", "ParLan Patch U/UTP Cat5e PVC 4х2х0,60"),
    ("Силиконовый 30AWG", "Силиконовый провод 30AWG"),  # the listed type synonym
    ("Силикон 30 AWG", "Силиконовый провод 30AWG"),
])
def test_one_normalisation_on_both_sides(card, reference):
    assert mark_key(card) == mark_key(reference)


@pytest.mark.parametrize(("left", "right"), [
    ("ПВВС 4×0,35", "ПВВС 2×0,35"),
    ("Силиконовый провод 30AWG", "Силиконовый провод 28AWG"),
    ("ParLan Patch U/UTP Cat5e 4x2x0,60", "ParLan Patch U/UTP Cat5e PVC 4х2х0,60"),
])
def test_different_marks_stay_different(left, right):
    assert mark_key(left) != mark_key(right)


def test_the_synonym_is_only_the_type_word_before_an_awg():
    # «Силикон» without an AWG right after it is not rewritten (a tube, a sealant): no fuzzy match.
    assert mark_words("Силиконовая трубка 6мм") == ("силиконовая", "трубка", "6")
    assert mark_words("Силикон 22 AWG") == ("силиконовый", "провод", "22", "awg")
    # The multiplication sign between letters is a letter: «ПуГВ х» stays.
    assert mark_words("ПуГВ х ПВВС") == ("пугв", "х", "пввс")


@pytest.mark.parametrize(("label", "parts"), [
    ("ПВВС 4x0,35мм, черный", ("ПВВС 4x0,35мм", "черный")),
    ("UL1061 28AWG Жёлто-зелёный", ("UL1061 28AWG", "Жёлто-зелёный")),
    ("НВ4 0,2 бело-синий", ("НВ4 0,2", "бело-синий")),
    ("ПВВС 2x0,35 кр", ("ПВВС 2x0,35 кр", "")),  # short aliases abbreviate core colours, not wire names
    ("красный", ("красный", "")),  # nothing left before it — not split
    ("КСПВГ 4x0,08", ("КСПВГ 4x0,08", "")),
])
def test_the_colour_at_the_end_of_a_name_is_split_off(label, parts):
    assert split_colour(label) == parts


def test_the_lookup_finds_the_row_and_never_a_neighbour():
    index = _index()
    assert index.find("ПВВС 4x0,35мм, черный").key == "пввс 4×0,35"
    assert index.find("ПВВС 4x0,35мм, черный").colour == "черный"
    assert index.find("ПВВС 2x0,35").key == "пввс 2×0,35"
    assert index.find("Силиконовый 30AWG черный").key == "силиконовый провод 30awg"
    assert index.find("Силикон 28 AWG красный").key == "силиконовый провод 28awg"
    # No row «Силиконовый провод 22AWG» in the base: a data gap, nothing found and nothing similar.
    assert index.find("Силиконовый 22AWG черный").key == ""
    assert index.find("Силиконовый 22AWG черный").similar == ()


def test_a_mark_with_extra_words_is_similar_not_a_match():
    found = _index().find("ParLan Patch U/UTP Cat5e 4x2x0,60")
    assert found.key == "" and found.similar == ("ParLan Patch U/UTP Cat5e PVC 4х2х0,60",)
    # One word of the name is not enough to call a row similar.
    assert _index().find("ПВВС").similar == ()


def test_two_rows_of_one_normalised_name_are_not_a_match():
    index = WireMarks([("пввс 4×0,35", "ПВВС 4×0,35"), ("пввс 4x0.35", "ПВВС 4x0.35")])
    found = index.find("ПВВС 4х0,35")
    assert found.key == "" and found.similar == ("ПВВС 4x0.35", "ПВВС 4×0,35")


GAUGES = [WireGauge.create(awg="30", section_mm2="0.05", conductor_d_mm="0.26"),
          WireGauge.create(awg="28", section_mm2="0.08", conductor_d_mm="0.32"),
          WireGauge.create(awg="22", section_mm2="0.35", conductor_d_mm="0.64")]


def _wire(name: str, art: str = "") -> dict:
    return enrich_wire_diameters(_diameter_config({"name": name, "art": art, "qty": 1, "length": 100}), [], GAUGES, ROWS)


def test_a_silicone_wire_of_the_card_gets_its_diameters_from_the_reference_row():
    config = _wire("Силиконовый 30AWG черный")
    fields = build_etk(config, CARDS)["operations"][0]["fields"]["wires"][0]
    assert (fields["outerDiameter"], fields["conductorDiameter"]) == (0.8, 0.26)
    assert "refSimilar" not in config["wires"][0]
    # 28 AWG is a different row with its own Ø.
    assert _wire("Силикон 28AWG красный")["wires"][0]["outerDiameter"] == 1.2


def test_an_empty_reference_cell_stays_a_gap():
    # ПВВС 4×0,35 is found (its core Ø by its AWG), but its «Наружный диаметр» is empty: no outer Ø invented.
    wire = _wire("ПВВС 4x0,35мм, черный")["wires"][0]
    assert wire["conductorDiameter"] == 0.64 and "outerDiameter" not in wire


def test_a_similar_mark_warns_and_gives_no_values():
    config = _wire("ParLan Patch U/UTP Cat5e 4x2x0,60")
    assert "outerDiameter" not in config["wires"][0]
    assert config["wires"][0]["refSimilar"] == ["ParLan Patch U/UTP Cat5e PVC 4х2х0,60"]
    etk = build_etk(config, CARDS)
    assert etk["warnings"].count(
        "Провод «ParLan Patch U/UTP Cat5e 4x2x0,60» не найден в БД; похожая строка: «ParLan Patch U/UTP Cat5e PVC "
        "4х2х0,60» — проверьте название в составе") == 1
    # Refresh: the name fixed in the card — the key and the warning go.
    fixed = _diameter_config({"name": "ParLan Patch U/UTP Cat5e PVC 4x2x0,60", "art": "", "qty": 1, "length": 100})
    fixed["wires"][0]["refSimilar"] = ["stale"]
    again = enrich_wire_diameters(fixed, [], GAUGES, ROWS)
    assert "refSimilar" not in again["wires"][0] and again["wires"][0]["outerDiameter"] == 5.6
    assert not any("не найден в БД" in text for text in build_etk(again, CARDS)["warnings"])


def test_the_old_lookup_wins_where_it_found_the_wire():
    # «UL1007 24AWG красный»-style leading words and an exact mark keep their row; the normalised lookup only fills gaps.
    rows = [{"Марка": "ПВВС 4x0,35", "Наружный диаметр, мм": "4,1"}, {**PVVS_4, "Наружный диаметр, мм": "9"}]
    config = enrich_wire_diameters(_diameter_config({"name": "ПВВС 4x0,35 черный", "art": "", "qty": 1}), [], GAUGES, rows)
    assert config["wires"][0]["outerDiameter"] == 4.1


def test_row_section_the_awg_of_the_row_else_exactly_its_section_in_the_sizes_table():
    # The row's AWG cell (some were filled by an agent — not a maker value): «по справочнику»; the name's own: plain.
    assert row_wire_section(PVVS_4).label == "0,35 мм² (22 AWG по справочнику)"
    assert row_wire_section({"AWG": "22"}).label == "22 AWG по справочнику"
    assert wire_section("Провод 22AWG").label == "22 AWG"
    derived = row_wire_section(PVVS_2, {"0.35": 22})
    assert (derived.awg, derived.label) == (22, "0,35 мм² (22 AWG по сечению)")
    # Between the table's rows: the section alone, never the nearest AWG.
    between = row_wire_section({"Сечение, мм2": "0,3"}, {"0.35": 22, "0.2": 24})
    assert (between.awg, between.label) == (0, "0,3 мм²")
    assert row_wire_section({"Марка": "X"}).label == ""


def test_a_section_only_wire_gets_the_terminal_norm_by_the_derived_awg_and_the_card_says_so():
    config = enrich_terminal_norms(_one_side_cut("SYM-001T-P0.6", "ПВВС 2x0,35"), SYM_RECORDS, {"0.35": 22},
                                   wire_rows=ROWS)
    etk = build_etk(config, CARDS, operation_library_commit="x")
    [entry] = etk["operations"][0]["fields"]["crimpEnds"]
    assert (entry["section"], entry["crimpHeight"], entry["pullForce"]) == (
        "0,35 мм² (22 AWG по сечению)", "0,90 - 1,00", "34,3")
    # The station / СТО / print read the size by tokens: the label still gives the AWG and the section.
    assert "0,35 мм²" in entry["section"] and "22 AWG" in entry["section"]
    assert not {"crimpHeightNote", "pullForceNote"} & set(entry)
    assert not any("нет нормы терминала" in text for text in etk["warnings"])
    # Before (no rows): the name gives no section — no section, no height, no pull-off on the card.
    plain = build_etk(enrich_terminal_norms(_one_side_cut("SYM-001T-P0.6", "ПВВС 2x0,35"), SYM_RECORDS, {"0.35": 22}),
                      CARDS, operation_library_commit="x")
    [entry] = plain["operations"][0]["fields"]["crimpEnds"]
    assert (entry["section"], entry["crimpHeight"], entry["pullForce"]) == ("", "", "")
    # A section between the sizes table's rows: no AWG guessed — the maker's AWG table gives no norm.
    unmapped = enrich_terminal_norms(_one_side_cut("SYM-001T-P0.6", "ПВВС 2x0,35"), SYM_RECORDS, {"0.5": 20},
                                     wire_rows=ROWS)
    assert unmapped["ops"][0]["terminalNorm"]["bySection"][0]["section"] == "0,35 мм²"


def test_a_wire_name_with_its_own_section_keeps_it_over_the_row():
    rows = [{"Марка": "НВ4 0,5", "AWG": "18"}]
    config = enrich_terminal_norms(_one_side_cut("SYM-001T-P0.6", "НВ4 0,5"), SYM_RECORDS, wire_rows=rows)
    assert config["ops"][0]["terminalNorm"]["bySection"][0]["section"] == "0,5 мм² (20 AWG)"


def test_a_row_awg_wire_takes_its_norm_and_the_label_says_where_the_awg_came_from():
    config = enrich_terminal_norms(_one_side_cut("SYM-001T-P0.6", "ПВВС 4x0,35мм, черный"), SYM_RECORDS, {"0.35": 22},
                                   wire_rows=ROWS)
    row = config["ops"][0]["terminalNorm"]["bySection"][0]
    assert (row["section"], row["crimpHeight"]) == ("0,35 мм² (22 AWG по справочнику)", "0,90 - 1,00")


def test_a_folded_core_keeps_where_its_awg_came_from_and_never_takes_a_nearest_awg():
    """Review #1452: «ПВВС 2x0,35» folded is 0,7 мм² — no table row, so the section alone (not «18 AWG»); a 0,3 мм²
    row folds to 0,6 мм² — the section alone, not 20 AWG; a doubled section ON the table — its AWG, «по сечению»."""
    derived = row_wire_section(PVVS_2, {"0.35": 22})
    assert fold_wire_section(derived, {"0.35": 22, "0.75": 18}).label == "0,7 мм²"
    between = row_wire_section({"Сечение, мм2": "0,3"}, {"0.35": 22})
    assert fold_wire_section(between, {"0.5": 20, "0.75": 18}) == WireSection(0, between.mm2 * 2, source="section")
    on_table = fold_wire_section(row_wire_section({"Сечение, мм2": "0,25"}, {"0.25": 23}), {"0.5": 20})
    assert on_table.label == "0,5 мм² (20 AWG по сечению)"
    # A section of the wire's NAME folds as before (nearest AWG of the doubled section).
    assert fold_wire_section(wire_section("МГТФ 0,12 мм²")).label == "0,24 мм² (24 AWG)"
    # Through the norms: the folded core of «ПВВС 2x0,35» gets no 18 AWG norm.
    config = _one_side_cut("SYM-001T-P0.6", "ПВВС 2x0,35")
    config["ops"][0]["ep"]["fold"] = True
    folded = enrich_terminal_norms(config, SYM_RECORDS, {"0.35": 22, "0.75": 18}, wire_rows=ROWS)
    assert folded["ops"][0]["terminalNorm"]["bySection"][0]["section"] == "0,7 мм²"


def test_norms_take_only_an_exact_mark_never_a_shorter_one():
    rows = [{"Марка": "КСПВГ 4x0,20", "AWG": "24"}]
    config = enrich_terminal_norms(_one_side_cut("SYM-001T-P0.6", "КСПВГ 4x0,20 экран"), SYM_RECORDS, wire_rows=rows)
    assert config["ops"][0]["terminalNorm"]["bySection"] == []  # no section: the name gives none, no row is exact
    exact = enrich_terminal_norms(_one_side_cut("SYM-001T-P0.6", "КСПВГ 4х0,20"), SYM_RECORDS, wire_rows=rows)
    assert exact["ops"][0]["terminalNorm"]["bySection"][0]["section"] == "24 AWG по справочнику"


def test_a_typed_diameter_wins_and_a_different_base_value_is_a_quiet_warning():
    wire = {"name": "Силиконовый 30AWG черный", "art": "", "qty": 1, "length": 100, "outerDiameter": 0.9}
    config = enrich_wire_diameters(_diameter_config(wire), [], GAUGES, ROWS)
    out = config["wires"][0]
    assert out["outerDiameter"] == 0.9 and out["conductorDiameter"] == 0.26  # typed stays, the empty one is filled
    assert out["refValue"] == {"outerDiameter": 0.8}
    warnings = build_etk(config, CARDS)["warnings"]
    assert warnings.count("Ø провода «Силиконовый 30AWG черный» в карте 0,9 мм, в БД 0,8 мм — оставлено введённое в карте") == 1
    same = enrich_wire_diameters(_diameter_config({**wire, "outerDiameter": 0.8}), [], GAUGES, ROWS)["wires"][0]
    assert same["outerDiameter"] == 0.8 and "refValue" not in same


def test_a_finish_word_is_not_a_colour_of_a_row_without_it():
    rows = [{"Марка": "МС 16-13 0,35", "Цвет": "белый", "Наружный диаметр, мм": "1,1"}]
    config = enrich_wire_diameters(_diameter_config({"name": "МС 16-13 0,35 серебро", "art": "", "qty": 1}), [], GAUGES, rows)
    assert "outerDiameter" not in config["wires"][0] and config["wires"][0]["refSimilar"] == ["МС 16-13 0,35"]
    silver = [{**rows[0], "Цвет": "серебристый"}]
    found = enrich_wire_diameters(_diameter_config({"name": "МС 16-13 0,35 серебро", "art": "", "qty": 1}), [], GAUGES, silver)
    assert found["wires"][0]["outerDiameter"] == 1.1
    assert WireMarks.of_rows(rows).find("МС 16-13 0,35 серебро").similar == ("МС 16-13 0,35",)
    assert WireMarks.of_rows(silver).find("МС 16-13 0,35 серебро").key == "мс1613 0,35".replace(" ", "")


def test_similar_names_at_most_three_closest_marks():
    rows = [{"Марка": mark} for mark in ("ParLan Patch U/UTP Cat5e PVC 4х2х0,60", "ParLan Patch U/UTP Cat5e LSZH 4х2х0,60",
                                         "ParLan Patch U/UTP Cat5e PVC LSZH 4х2х0,60", "ParLan Patch U/UTP Cat5e PE 4х2х0,60",
                                         "ParLan Patch U/UTP Cat5e PVC нг 4х2х0,60")]
    assert WireMarks.of_rows(rows).find("ParLan Patch U/UTP Cat5e 4x2x0,60").similar == (
        "ParLan Patch U/UTP Cat5e LSZH 4х2х0,60", "ParLan Patch U/UTP Cat5e PE 4х2х0,60",
        "ParLan Patch U/UTP Cat5e PVC 4х2х0,60")


def test_the_wire_lookup_and_section_rules_count_in_the_builder_hash(monkeypatch):
    """Review #1452: a release that changes only the enrichment (`techcard_build`) or the reference rules it uses still
    changes the builder hash, so the stored cards are checked."""
    import colorsys

    from app.modules.references import technology, wire_marks
    from app.modules.techcards import etk_derive
    from app.shared import article_key
    from app.workflows import techcard_build

    assert {techcard_build, wire_marks, technology, article_key} <= set(etk_derive._FEEDING_MODULES)  # the last: under which key a terminal is found
    before = etk_derive.builder_hash()
    monkeypatch.setattr(etk_derive, "_FEEDING_MODULES", list(etk_derive._FEEDING_MODULES))
    etk_derive.register_builder_modules(colorsys)  # one more module's source in the hash: the hash changes
    assert etk_derive.builder_hash() != before
    monkeypatch.undo()
    etk_derive.builder_hash.cache_clear()
    assert etk_derive.builder_hash() == before


def _legacy_cuts(*lengths: int) -> dict:
    wire = {"name": "Силиконовый 30AWG черный", "art": "", "qty": 1, "length": 100}
    return {"assemblyName": "Жгут", "partQty": 10, "wires": [dict(wire)], "ops": [
        {"type": "cutWire", "templateId": "cut-wire-автомат-резка", "opNum": "CUT_WIRE", "tPrep": 60, "tOp": 2,
         "wires": [dict(wire, length=length)]} for length in lengths]}


def _filled(config: dict) -> dict:
    return enrich_wire_diameters(config, [], GAUGES, ROWS)


def test_a_wire_newly_found_in_the_base_keeps_the_legacy_positional_key_of_its_operation():
    """Rehearsal of #1452 on a prod copy: 12 issued cards with legacy positional keys («CUT_WIRE::1::») went to
    «позиционный ключ не подтверждает прежнюю операцию» because the recipe fingerprint carried the wire's new Ø. The Ø,
    the similar marks and the base's other Ø are reference data: the key still holds (one operation per fingerprint)."""
    from app.modules.techcards.project_cards import operation_aliases

    config = _legacy_cuts(100, 200)
    previous = build_etk(config, CARDS)
    assert [op["connector"] for op in previous["operations"]] == ["1", "2"]
    assert operation_aliases(previous, build_etk(_filled(config), CARDS)) == {}


def test_two_identical_legacy_operations_stay_a_conflict_after_a_diameter_fill():
    """Re-review #1452: a positional key needs a UNIQUE source — two identical cuts are a conflict on main and stay one
    when only the wire Ø was filled (the tolerance never hands the keys over by position)."""
    from app.modules.techcards.project_cards import TechcardValidationError, operation_aliases

    config = _legacy_cuts(100, 100)
    previous = build_etk(config, CARDS)
    with pytest.raises(TechcardValidationError, match="позиционный ключ"):
        operation_aliases(previous, build_etk(config, CARDS))  # as on main, without the fill
    with pytest.raises(TechcardValidationError, match="позиционный ключ"):
        operation_aliases(previous, build_etk(_filled(config), CARDS))


def _wire_name(config: dict) -> None:
    config["ops"][0]["wires"][0]["name"] = "Силиконовый 28AWG черный"  # another wire: section and Ø


def _wire_colour(config: dict) -> None:
    config["ops"][0]["wires"][0]["name"] = "Силиконовый 30AWG красный"


def _wire_quantity(config: dict) -> None:
    config["ops"][0]["wires"][0]["qty"] = 2


def _wire_length(config: dict) -> None:
    config["ops"][0]["wires"][0]["length"] = 150


def _terminal_norm(config: dict) -> None:
    config["ops"][0]["terminalNorm"] = {"crimpHeight": "0,70–0,80"}


def _pins(config: dict) -> None:
    config["ops"][0]["pins"] = ["2"]


@pytest.mark.parametrize("change", [_wire_name, _wire_colour, _wire_quantity, _wire_length, _terminal_norm, _pins])
def test_a_real_change_next_to_a_diameter_fill_is_still_a_conflict(change):
    from app.modules.techcards.project_cards import TechcardValidationError, operation_aliases

    config = _legacy_cuts(100, 200)
    config["ops"][0]["pins"] = ["1"]
    previous = build_etk(config, CARDS)
    changed = _filled(config)
    change(changed)
    with pytest.raises(TechcardValidationError, match="позиционный ключ"):
        operation_aliases(previous, build_etk(changed, CARDS))
