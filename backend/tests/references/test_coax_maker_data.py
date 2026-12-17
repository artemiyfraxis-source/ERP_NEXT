"""Данные изготовителей коаксиальных кабелей и разъёмов (03.12.2026, сверка #1086): ступенчатый «КСВ» читается по
худшей полосе, у разъёма — вносимые потери изготовителя, затухание max не смешивается с номинальным, ячейки
исправляются по документу изготовителя со старым значением в журнале."""

from datetime import datetime, timezone
import math

import pytest

from app.modules.references.application import apply_reference_corrections
from app.modules.references.cable_structure import card_from_seed, cards_from_seed
from app.modules.references.coax_corrections import correction_changes, correction_entries
from app.modules.references.coax_vswr import (
    CONNECTOR_LOSS_K, EXTRAPOLATION_LIMIT, assembly_loss_norm, table_covers, attenuation_curve, connector_loss_db, insertion_loss_norm,
    insertion_loss_spec, parse_vswr, vswr_norm,
)
from app.modules.references.coax_vswr_bands import seed_changes, seed_entries
from app.modules.references.domain import TechOperationTab
from app.modules.references.load_cables import BANDS_FILE, CORRECTIONS_FILE, DEFAULT_FILE, read_seed
from app.modules.references.load_cables import corrections_summary
from app.modules.references.load_mirror import ACTOR, BUNDLED_MIRROR, load_mirror
from tests.references.test_load_mirror import sessions, uow  # noqa: F401  (fixtures)

NOW = datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc)


def test_a_stepped_vswr_cell_reads_as_its_worst_band_not_its_first():
    assert parse_vswr("≤1,07 (0–1 ГГц); ≤1,09 (0–3 ГГц); ≤1,22 (0–6 ГГц)") == 1.22
    assert parse_vswr("≤1,12 (0–3 ГГц); ≤1,22 (3–6 ГГц); ≤1,43 (6–12 ГГц); ≤1,67 (12–15 ГГц)") == 1.67
    assert parse_vswr("≤1,51 до 18 ГГц (1,15 + 0,02·f; ориентир — Радиолаб, серия SMA)") == 1.51
    assert parse_vswr("≤1,3 (прямой; ориентир — Радиолаб, серия N, 0–11 ГГц)") == 1.3
    assert parse_vswr("КСВН не более 1,2") == 1.2
    assert parse_vswr("1.35") == 1.35 and parse_vswr("0,5") is None and parse_vswr("") is None


def test_frequencies_and_losses_in_a_vswr_cell_are_not_a_vswr():
    """Review #1124: «КСВН ≤1,25 при f ≤ 6 ГГц» gave 6,0 — a number followed by a unit is a frequency or a loss, and a
    connector VSWR is never ≥ 3."""
    assert parse_vswr("КСВН ≤1,25 при f ≤ 6 ГГц") == 1.25
    assert parse_vswr("КСВН ≤ 1,3 до 18 ГГц, вносимые потери ≤ 0,1 дБ") == 1.3
    assert parse_vswr("VSWR < 1.35 (DC - 6 GHz); RL ≥ 20 dB") == 1.35
    assert parse_vswr("f ≤ 6") is None and parse_vswr("6 ГГц") is None and parse_vswr("≤ 3,5") is None
    assert parse_vswr("12,4") is None  # a frequency cell pasted into «КСВ»


def test_insertion_loss_spec_formula_and_steps():
    rosenberger = insertion_loss_spec('{"sqrt_k": 0.1, "to_ghz": 6}')
    assert rosenberger == {"sqrt_k": 0.1, "to_ghz": 6.0}
    assert connector_loss_db(rosenberger, 4) == pytest.approx(0.2)
    assert connector_loss_db(rosenberger, 7) is None  # not rated above 6 GHz
    point = insertion_loss_spec({"steps": [{"to_ghz": 1, "db": 0.1}]})
    assert point == {"steps": [{"to_ghz": 1.0, "db": 0.1}]}
    assert connector_loss_db(point, 0.5) == 0.1 and connector_loss_db(point, 2) is None
    assert insertion_loss_spec("не JSON") is None and insertion_loss_spec({"sqrt_k": 0.1}) is None
    assert connector_loss_db(None, 1) is None


def test_the_loss_norm_takes_each_connectors_own_loss_where_rated_else_the_default():
    default = insertion_loss_norm(1.0, 1.0, 4000)
    assert default["connectorDb"] == pytest.approx(2 * CONNECTOR_LOSS_K * 2, abs=1e-3)
    amphenol = {"sqrt_k": 0.06, "to_ghz": 12.4}
    mixed = insertion_loss_norm(1.0, 1.0, 4000, connector_specs=[amphenol, None])
    assert mixed["connectorDb"] == pytest.approx(0.06 * 2 + 0.1 * 2, abs=1e-3)
    beyond = insertion_loss_norm(1.0, 1.0, 4000, connector_specs=[{"steps": [{"to_ghz": 1, "db": 0.1}]}, amphenol])
    assert beyond["connectorDb"] == pytest.approx(0.1 * 2 + 0.06 * 2, abs=1e-3)  # 1 GHz step does not rate 4 GHz
    assert beyond["lossMaxDb"] == 1.4


def test_the_vswr_norm_carries_the_connectors_loss_and_the_loss_norm_reads_it():
    rows = [{"Артикул": "59K13O-1M4A4", "Провод": "RTK 031", "КСВ": "1,2", "Частота до, ГГц": "6",
             "Вносимые потери": '{"sqrt_k": 0.1, "to_ghz": 6}'},
            {"Артикул": "901-9610-3", "Провод": "LMR-100", "КСВ": "1,3", "Частота до, ГГц": "12,4"}]
    card = card_from_seed({"name": "XYZ", "attenuation": [{"freq_mhz": 1000, "value": "0,5", "unit": "dB/m"},
                                                          {"freq_mhz": 6000, "value": "1,4", "unit": "dB/m"}]}, 0)
    norm = vswr_norm([("A", "59k13o-1m4a4"), ("B", "901-9610-3")], rows, card, "XYZ", 1000)
    assert norm["ends"][0]["insertionLoss"] == {"sqrt_k": 0.1, "to_ghz": 6.0}
    assert "insertionLoss" not in norm["ends"][1]
    loss = assembly_loss_norm(norm, 6000)
    assert loss["connectorDb"] == pytest.approx(0.1 * math.sqrt(6) * 2, abs=1e-3)


def test_nominal_and_max_tables_stay_apart():
    card = card_from_seed({"name": "RG-316", "attenuation": [
        {"freq_mhz": 100, "value": "0,25", "unit": "dB/m", "kind": "nominal"},
        {"freq_mhz": 1000, "value": "0,86", "unit": "dB/m", "kind": "nominal"},
        {"freq_mhz": 50, "value": "7,5", "unit": "dB/100ft", "kind": "max"},
        {"freq_mhz": 3000, "value": "58", "unit": "dB/100ft", "kind": "max"}]}, 0)
    assert [freq for freq, _loss in attenuation_curve(card.attenuation)] == [100.0, 1000.0]
    assert [freq for freq, _loss in attenuation_curve(card.attenuation, worst=True)] == [50.0, 3000.0]


def test_the_committed_cards_carry_mil_maxima_and_the_new_type_cards():
    cards = {card.name: card for card in cards_from_seed(read_seed(DEFAULT_FILE))}
    rg316 = attenuation_curve(cards["RG-316"].attenuation, worst=True)
    assert rg316[-1] == (3000.0, pytest.approx(58 / 30.48, abs=1e-4))  # MIL-DTL-17/113D: 58 dB/100 ft at 3 GHz
    assert {point.kind for point in cards["RTK 031"].attenuation} == {"nominal"}
    assert attenuation_curve(cards["RTK 031"].attenuation)[-1] == (3000.0, 0.881)
    assert cards["LMR-100"].params["velocity_pct"] == 66 and len(cards["LMR-100"].attenuation) == 11
    # a return loss only where a maker's document gives it (MIL SRL stays a note — owner's decision)
    with_rl = {name for name, card in cards.items() if card.params.get("return_loss_db") is not None}
    assert with_rl == {"RG-58 C/U", "RG-58 A/U Baltic Signal BS1872", "5D-FB CCA PVC Baltic Signal BS1896",
                       "8D-FB CCA PVC Baltic Signal BS1919", "RG-316 Baltic Signal BS3036",
                       "RG-174 Baltic Signal BS5501"}
    assert "structural_return_loss" in cards["RG-316"].param_notes


def test_the_bands_seed_fills_an_empty_loss_cell_and_keeps_another():
    entries = seed_entries({"connectors": [{"article": "59K13O-1M4A4", "bands": [{"to_ghz": 6, "vswr": 1.22}],
                                            "source": "Rosenberger", "insertion_loss": {"sqrt_k": 0.1, "to_ghz": 6},
                                            "insertion_loss_source": "Rosenberger IL"}]})
    bands = '[{"to_ghz": 6, "vswr": 1.22}]'
    changes, problem = seed_changes({"Артикул": "59K13O-1M4A4", "КСВН по полосам": bands,
                                     "КСВН по полосам, источник": "x"}, entries)
    assert problem == "" and changes == {"Вносимые потери": '{"sqrt_k": 0.1, "to_ghz": 6.0}',
                                         "Вносимые потери, источник": "Rosenberger IL"}
    same, problem = seed_changes({"Артикул": "59K13O-1M4A4", "КСВН по полосам": bands, "КСВН по полосам, источник": "x",
                                  **changes}, entries)
    assert same == {} and problem == ""
    kept, problem = seed_changes({"Артикул": "59K13O-1M4A4", "КСВН по полосам": bands, "КСВН по полосам, источник": "x",
                                  "Вносимые потери": '{"sqrt_k": 0.2, "to_ghz": 6}'}, entries)
    assert kept == {} and "Вносимые потери" in problem and "оставлено" in problem
    with pytest.raises(ValueError, match="вносимые потери не читаются"):
        seed_entries({"connectors": [{"article": "X", "bands": [{"to_ghz": 6, "vswr": 1.2}], "source": "s",
                                      "insertion_loss": {"k": 1}, "insertion_loss_source": "s"}]})
    with pytest.raises(ValueError, match="нет источника"):
        seed_entries({"connectors": [{"article": "X", "bands": [{"to_ghz": 6, "vswr": 1.2}], "source": "s",
                                      "insertion_loss": {"sqrt_k": 0.1, "to_ghz": 6}}]})


def test_the_committed_bands_file_gives_the_makers_losses_and_the_amphenol_sma_series():
    entries = {entry["article"]: entry for entry in seed_entries(read_seed(BANDS_FILE))}
    assert insertion_loss_spec(entries["59K13O-1M4A4"]["loss"]["text"]) == {"sqrt_k": 0.1, "to_ghz": 6.0}
    assert insertion_loss_spec(entries["901-9610-3"]["loss"]["text"]) == {"sqrt_k": 0.06, "to_ghz": 12.4}
    steps = read_seed(BANDS_FILE)["connectors"][-1]["bands"]
    assert all(step["vswr"] == round(1.15 + 0.02 * step["to_ghz"], 3) for step in steps)  # Amphenol 1.15 + .02 f
    assert steps[-1] == {"to_ghz": 12.4, "vswr": 1.398}


def test_a_correction_overwrites_only_the_old_value_and_journals_it():
    entries = correction_entries({"corrections": [
        {"base": "coax", "match": {"Артикул": "N-111L"}, "field": "Частота до, ГГц", "old": "8", "new": "11",
         "source": "страница изготовителя"}]})
    changes, kept = correction_changes({"Артикул": "n-111l", "Частота до, ГГц": "8", "Источник данных": "ГСМ"},
                                       entries, "coax", "03.12.2026")
    assert kept == [] and changes == {"Частота до, ГГц": "11",
                                      "Источник данных": "ГСМ; 03.12.2026: Частота до, ГГц «8» → «11» — страница изготовителя"}
    assert correction_changes({"Артикул": "N-111L", "Частота до, ГГц": "11"}, entries, "coax", "x") == ({}, [])
    assert correction_changes({"Артикул": "N-111L", "Частота до, ГГц": "8,0"}, entries, "coax", "x")[0]["Частота до, ГГц"] == "11"
    other, kept = correction_changes({"Артикул": "N-111L", "Частота до, ГГц": "9"}, entries, "coax", "x")
    assert other == {} and "оставлено" in kept[0]
    assert correction_changes({"Артикул": "N-111L", "Частота до, ГГц": "8"}, entries, "cab_coax", "x") == ({}, [])


@pytest.mark.parametrize("item, message", [
    ({"base": "x", "match": {"Артикул": "A"}, "field": "f", "old": "1", "new": "2", "source": "s"}, "база"),
    ({"base": "coax", "match": {}, "field": "f", "old": "1", "new": "2", "source": "s"}, "match"),
    ({"base": "coax", "match": {"Артикул": "A"}, "field": "f", "old": "1", "new": "1,0", "source": "s"}, "равно"),
    ({"base": "coax", "match": {"Артикул": "A"}, "field": "f", "old": "1", "new": "2", "source": ""}, "источника"),
])
def test_a_bad_correction_is_refused(item, message):
    with pytest.raises(ValueError, match=message):
        correction_entries({"corrections": [item]})


def test_the_committed_corrections_file_is_valid():
    entries = correction_entries(read_seed(CORRECTIONS_FILE))
    assert {(entry["base"], entry["field"]) for entry in entries} == {("coax", "Частота до, ГГц"),
                                                                      ("cab_coax", "Частота до, ГГц")}
    assert all("http" in entry["source"] for entry in entries)


def test_corrections_are_written_once_and_a_mirror_reload_keeps_them(uow):  # noqa: F811
    load_mirror(BUNDLED_MIRROR, uow, dry_run=False, now=NOW)
    document = {"corrections": [
        {"base": "coax", "match": {"Артикул": "BNC-C58P"}, "field": "Частота до, ГГц", "old": "", "new": "4",
         "source": "RUICHI BNC"},
        {"base": "cab_coax", "match": {"Марка": "RG316"}, "field": "Частота до, ГГц", "old": "", "new": "6",
         "source": "Baltic Signal BS3036"},
        {"base": "cab_coax", "match": {"Марка": "RG316"}, "field": "Наружный диаметр, мм", "old": "9", "new": "2,5",
         "source": "x"},
        {"base": "coax", "match": {"Артикул": "НЕТ-ТАКОГО"}, "field": "КСВ", "old": "", "new": "1,2", "source": "x"},
    ]}
    dry = apply_reference_corrections(document, ACTOR, NOW, uow, dry_run=True)
    first = apply_reference_corrections(document, ACTOR, NOW, uow)
    again = apply_reference_corrections(document, ACTOR, NOW, uow)
    assert dry["written"] == first["written"] and len(first["written"]) == 2
    assert len(first["kept"]) == 1 and "Наружный диаметр" in first["kept"][0]
    assert first["missing"] == ["НЕТ-ТАКОГО — КСВ «» → «1,2»"] and again["written"] == []
    load_mirror(BUNDLED_MIRROR, uow, dry_run=False, now=NOW)
    with uow:
        rg316 = next(record for record in uow.tech_operations.list(tab=TechOperationTab.CAB_COAX, query="RG316", limit=50)
                     if record.fields.get("Марка") == "RG316")
    assert rg316.edited_in_erp and rg316.fields["Частота до, ГГц"] == "6"
    assert "03.12.2026: Частота до, ГГц «» → «6» — Baltic Signal BS3036" in rg316.fields["Источник данных"]


def test_above_the_last_step_the_connector_keeps_the_worse_of_its_steps_and_its_single_vswr():
    """Review #1124: N-111L — steps to 8 ГГц (АМЭЛ analog ≤1,53), «Частота до» 11 by its own page; a band up to 11 ГГц
    must not fall back to a looser single «КСВ» above the steps."""
    rows = [{"Артикул": "N-111L", "КСВ": "≤1,3", "Частота до, ГГц": "11",
             "КСВН по полосам": '[{"to_ghz": 8, "vswr": 1.53}]'},
            {"Артикул": "N-231L", "КСВ": "≤1,6", "Частота до, ГГц": "11",
             "КСВН по полосам": '[{"to_ghz": 8, "vswr": 1.53}]'}]
    norm = vswr_norm([("A", "N-111L"), ("B", "N-231L")], rows, None, "", 500)
    assert norm["bandMhz"] == [1.0, 11000.0]
    assert [end["vswr"] for end in norm["ends"]] == [1.53, 1.6]
    assert all("vswrBand" not in end for end in norm["ends"])
    inside = vswr_norm([("A", "N-111L"), ("B", "N-231L")], [{**row, "Частота до, ГГц": "8"} for row in rows], None, "", 500)
    assert [end["vswr"] for end in inside["ends"]] == [1.53, 1.53]


def test_a_cable_name_matches_by_the_generators_cable_key():
    """Review #1124: the corrections file says «RG-316», the mirror and prod rows say «RG316»."""
    entries = correction_entries({"corrections": [
        {"base": "cab_coax", "match": {"Марка": "RG-316"}, "field": "Частота до, ГГц", "old": "3", "new": "6",
         "source": "BS3036"}]})
    for spelling in ("RG316", "rg 316", "RG-316"):
        assert correction_changes({"Марка": spelling, "Частота до, ГГц": "3"}, entries, "cab_coax", "x")[0]
    assert correction_changes({"Марка": "RG316-D", "Частота до, ГГц": "3"}, entries, "cab_coax", "x") == ({}, [])


def test_a_correction_the_owner_took_back_is_not_written_again():
    entries = correction_entries({"corrections": [
        {"base": "coax", "match": {"Артикул": "N-111L"}, "field": "Частота до, ГГц", "old": "8", "new": "11",
         "source": "страница изготовителя"}]})
    first, _kept = correction_changes({"Артикул": "N-111L", "Частота до, ГГц": "8"}, entries, "coax", "03.12.2026")
    reverted = {"Артикул": "N-111L", **first, "Частота до, ГГц": "8"}  # the owner put 8 back, the journal stays
    assert correction_changes(reverted, entries, "coax", "04.12.2026") == ({}, [])


# The bundled mirror (28.09.2026) spells the cables «RG316», «RG402»… and has no «Частота до» yet: every correction finds
# its row by the cable key; only N-231L came to БД.КОАКС later (12.10, gsm-repiteri).
MIRROR_FOUND = {"N-111L", "SMA-C58P", "TNC-C58J", "RG-316", "5D-FB", "8D-FB", "RG-58 C/U", "RG-402", "RG-405", "RG-142",
                "RG-174"}


def test_the_committed_corrections_find_their_rows_in_the_bundled_mirror(uow):  # noqa: F811
    load_mirror(BUNDLED_MIRROR, uow, dry_run=False, now=NOW)
    report = apply_reference_corrections(read_seed(CORRECTIONS_FILE), ACTOR, NOW, uow, dry_run=True)
    found = {item["label"].split(" — ")[0] for item in report["entries"]
             if any(item[key] for key in ("written", "already", "differs", "reverted"))}
    assert found == MIRROR_FOUND
    text = corrections_summary(report, "проверка")
    assert text.startswith("Исправления по документам изготовителей (проверка): исправлений в файле 12")
    assert "Коаксиальные кабели, RG-316 — Частота до, ГГц «3» → «6»:" in text


def test_a_band_far_above_the_cable_table_gives_no_norm_not_a_number():
    """Review #1124: 708К. КБ3–10 — HFM AMK11D (steps to 15 ГГц) on RTK 031, whose maker (Caleb) publishes the loss to
    3 ГГц only: the old rule gave ≤ 3,00 over 1–15000 МГц. Beyond 2 × the table the norm is «не определена»."""
    rtk = card_from_seed({"name": "RTK 031", "attenuation": [
        {"freq_mhz": 800, "value": 437, "unit": "dB/km"}, {"freq_mhz": 3000, "value": 881, "unit": "dB/km"}]}, 0)
    hfm = '[{"to_ghz": 3, "vswr": 1.12}, {"to_ghz": 6, "vswr": 1.22}, {"to_ghz": 12, "vswr": 1.43}, {"to_ghz": 15, "vswr": 1.67}]'
    rows = [{"Артикул": "AMK11D-1M4Z5-Z", "КСВ": "≤1,67", "Частота до, ГГц": "15", "КСВН по полосам": hfm,
             "Вносимые потери": '{"sqrt_k": 0.1, "to_ghz": 15}'}]
    ends = [("A", "AMK11D-1M4Z5-Z"), ("B", "AMK11D-1M4Z5-Z")]
    far = vswr_norm(ends, rows, rtk, "RTK 031", 1250)
    assert far["status"] == "undefined" and far["vswrMax"] is None and far["bandMhz"] == [1.0, 15000.0]
    assert "опубликовано до 3000 МГц" in far["reason"] and "15000" in far["reason"]
    assert far["cable"]["lossDbM"] is None and far["s21Db"] is None
    loss = assembly_loss_norm(far)
    assert loss["status"] == "undefined" and "опубликовано до 3000 МГц" in loss["reason"]
    # the FAKRA assemblies of the same cable, band 6 ГГц = 2 × 3 ГГц, keep a norm
    near = vswr_norm(ends, [{**rows[0], "Частота до, ГГц": "6"}], rtk, "RTK 031", 1250)
    assert near["status"] == "ok" and near["bandMhz"] == [1.0, 6000.0] and assembly_loss_norm(near)["status"] == "ok"
    assert EXTRAPOLATION_LIMIT == 2.0 and table_covers(((3000.0, 0.88),), 6000) and not table_covers(((3000.0, 0.88),), 6001)
    assert table_covers((), 15000) and table_covers(((3000.0, 0.88),), None)
