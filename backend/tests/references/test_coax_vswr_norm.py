"""Норма КСВН коаксиальной сборки по комплектующим (владелец 22.10.2026): КСВ разъёмов из БД.КОАКС, затухание и рабочая
частота кабеля из «Коаксиальных кабелей», никогда не общая «≤1,3»."""

import pytest

from app.modules.references.cable_structure import card_from_seed
from app.modules.references.coax_vswr import (
    CustomerNormError, above_table, assembly_loss_norm, attenuation_curve, cable_card, cable_family_card, cable_max_ghz,
    cable_standard, connector_cells, customer_norm, insertion_loss_norm, loss_db_m, measured_loss_norm, parse_vswr, vswr_at,
    table_covers, vswr_bands, vswr_norm, with_customer_norm,
)


def _row(article: str, vswr: str = "", max_ghz: str = "", wire: str = "RG-316") -> dict:
    return {"coaxArticle": article, "coaxWire": wire, "КСВ": vswr, "Частота до, ГГц": max_ghz}


def _card(name: str = "RG-316", max_ghz: object = 3, points: tuple = ((100, "0,2"), (1000, "0,6325"))):
    return card_from_seed({"name": name, "max_operating_ghz": max_ghz,
                           "attenuation": [{"freq_mhz": freq, "value": value, "unit": "dB/m"} for freq, value in points]}, 0)


ENDS = [("A", "SMA-C174P"), ("B", "SMA-C316F")]


@pytest.mark.parametrize(("text", "value"), [
    ("≤1,43", 1.43), ("<2", 2.0), ("<2 (до 6 ГГц)", 2.0), ("1,3", 1.3), ("1.35", 1.35), (" ≤ 1,2 : 1", 1.2),
    ("", None), ("по запросу", None), ("0,9", None),
])
def test_vswr_cell_is_free_text_with_a_decimal_comma(text, value):
    assert parse_vswr(text) == value


@pytest.mark.parametrize(("text", "value"), [
    # a limit right after «f» is a frequency even without its unit (review #1124): «КСВН ≤1,25 при f ≤ 2» → 1,25, not 2
    ("КСВН ≤1,25 при f ≤ 2", 1.25), ("≤1,2 (f<2,5)", 1.2), ("КСВН ≤1,3 при F ≤ 1,8", 1.3),
    # several plain numbers by band: the worst in 1…3, not the first (the best) band
    ("1,07 (0–1 ГГц); 1,09 (0–3 ГГц); 1,22 (0–6 ГГц)", 1.22), ("1,15 / 1,25 / 1,35", 1.35),
    # the band written before the value: «0–6 ГГц: 1,25» — the 0 of the band is not the VSWR
    ("0–6 ГГц: 1,25", 1.25), ("0-12 ГГц: 1,3", 1.3),
    # review #1135: a count, a size or a condition next to the value is not the worst band
    ("1,25 (2 шт)", 1.25), ("1,2 (кабель 1,5 мм)", 1.2), ("1,25 при 2", 1.25), ("1,25 при F=2", 1.25),
    ("1,25 при f=2,5", 1.25), ("1,3 (4 слоя 2)", 1.3),
    # review #1135, round 2: a limit in a remark never beats the value outside it; more units and condition forms
    ("≤1,3 (кабель ≤ 2 м)", 1.3), ("1,3 (≤2)", 1.3), ("1,3 2 м", 1.3), ("≤1,3 при 25 °C", 1.3),
    ("1,3 при f до 2", 1.3), ("1,3 при частоте 2", 1.3), ("1,3 f≥2", 1.3), ("1,3 f<=2", 1.3), ("1,3 при f: 2", 1.3),
    ("1,3 f>2,4", 1.3), ("1,3 2.4G", 1.3), ("(≤1,25)", 1.25),
    # strings of the repo's connector data stay as they were
    ("≤1,398 до 12,4 ГГц (1,15 + 0,02·f; ориентир — Радиолаб, серия SMA)", 1.398), ("≤1,60", 1.6), ("1,35", 1.35),
])
def test_vswr_cell_band_and_frequency_forms(text, value):
    assert parse_vswr(text) == value


def test_two_connectors_1_35_on_a_short_cable_give_about_1_85():
    rows = [_row("SMA-C174P", "1,35", "6"), _row("SMA-C316F", "≤1,35", "6")]
    norm = vswr_norm(ENDS, rows, None, "RG-316", 150)
    assert norm["status"] == "ok" and norm["vswrMax"] == 1.85
    assert norm["bandMhz"] == [1.0, 6000.0] and norm["lengthM"] == 0.15
    assert norm["cable"] == {"name": "RG-316", "lossDbM": None} and norm["s21Db"] is None


def test_1_43_and_1_41_give_about_2_06_and_the_contract_keys():
    rows = [_row("SMA-C174P", "≤1,43", "6"), _row("SMA-C316F", "≤1,41", "18")]
    norm = vswr_norm(ENDS, rows, _card(max_ghz=2), "RG316", "285")  # band ≤ 2 × the table (review #1124)
    assert norm["status"] == "ok" and norm["vswrMax"] == 2.05 and norm["reason"] == ""
    assert set(norm) == {"status", "reason", "vswrMax", "bandMhz", "s21Db", "lengthM", "cable", "ends"}
    assert norm["ends"] == [
        {"side": "A", "article": "SMA-C174P", "vswrText": "≤1,43", "vswr": 1.43, "maxGhz": 6.0},
        {"side": "B", "article": "SMA-C316F", "vswrText": "≤1,41", "vswr": 1.41, "maxGhz": 18.0},
    ]
    assert norm["cable"]["name"] == "RG-316"


def test_missing_vswr_is_undefined_with_the_reason_never_a_default():
    rows = [_row("SMA-C174P", "", "6"), _row("SMA-C316F", "≤1,41", "6")]
    norm = vswr_norm(ENDS, rows, None, "RG-316", 285)
    assert norm["status"] == "undefined" and norm["vswrMax"] is None
    assert norm["reason"] == "у SMA-C174P нет КСВ в БД.КОАКС"
    both = vswr_norm(ENDS, [], None, "RG-316", 285)
    assert both["reason"] == "у SMA-C174P, SMA-C316F нет КСВ в БД.КОАКС" and both["bandMhz"] == [1.0, None]
    unreadable = vswr_norm(ENDS, [_row("SMA-C174P", "по запросу"), _row("SMA-C316F", "1,3")], None, "", 0)
    assert unreadable["status"] == "undefined" and "«по запросу»" in unreadable["reason"]


def test_interpolation_is_log_log_and_sqrt_beyond_one_point():
    curve = attenuation_curve(_card().attenuation)
    assert curve == ((100.0, 0.2), (1000.0, 0.6325))
    assert loss_db_m(curve, 400) == pytest.approx(0.4, rel=1e-3)
    assert loss_db_m(curve, 1) == pytest.approx(0.02, rel=1e-3)   # below the points — the slope of the first pair
    assert loss_db_m(curve, 4000) == pytest.approx(1.265, rel=1e-3)
    assert loss_db_m(((100.0, 0.2),), 400) == pytest.approx(0.4)
    assert loss_db_m((), 400) is None
    # Two kinds at one frequency (03.12.2026): the VSWR norm reads the nominal table, the loss norm the maximum one.
    two = card_from_seed({"name": "RG-316", "attenuation": [{"freq_mhz": 100, "nominal": "0,3", "max": "0,4", "unit": "dB/m"}]}, 0)
    assert len(two.attenuation) == 2 and attenuation_curve(two.attenuation) == ((100.0, 0.3),)
    assert attenuation_curve(two.attenuation, worst=True) == ((100.0, 0.4),)
    # One kind at one frequency from two sources — the smaller loss for the VSWR norm, the larger for the loss norm.
    sources = card_from_seed({"name": "RG-316", "attenuation": [
        {"freq_mhz": 100, "value": "0,3", "unit": "dB/m", "source": "a"},
        {"freq_mhz": 100, "value": "0,2", "unit": "dB/m", "source": "b"}]}, 0)
    assert attenuation_curve(sources.attenuation) == ((100.0, 0.2),)
    assert attenuation_curve(sources.attenuation, worst=True) == ((100.0, 0.3),)


def test_band_upper_edge_is_the_lowest_limit_and_s21_is_taken_there():
    rows = [_row("SMA-C174P", "1,3", "6"), _row("SMA-C316F", "1,3", "18")]
    norm = vswr_norm(ENDS, rows, _card(max_ghz=3, points=((100, "0,2"), (1000, "0,6325"), (3000, "1,0954"))), "RG-316", 1000)
    assert norm["bandMhz"] == [1.0, 3000.0]
    assert norm["cable"]["lossDbM"] == pytest.approx(0.2 * 30 ** 0.5, rel=1e-3)
    assert norm["s21Db"] == round(norm["cable"]["lossDbM"] * 1.0, 2)
    # Нет частот ни у разъёмов, ни у кабеля — верхняя граница не определена, норма есть.
    open_band = vswr_norm(ENDS, [_row("SMA-C174P", "1,3"), _row("SMA-C316F", "1,3")], _card(max_ghz=None), "RG-316", 1000)
    assert open_band["status"] == "ok" and open_band["bandMhz"] == [1.0, None] and open_band["s21Db"] is None
    assert "верхняя граница" in open_band["reason"]


def test_cable_loss_only_tightens_the_norm():
    rows = [_row("SMA-C174P", "1,5", "6"), _row("SMA-C316F", "1,5", "6")]
    lossy = _card(points=((1, "5"), (10, "15"), (3000, "300")))
    without = vswr_norm(ENDS, rows, None, "RG-316", 10_000)["vswrMax"]
    assert vswr_norm(ENDS, rows, lossy, "RG-316", 10_000)["vswrMax"] < without
    assert vswr_norm(ENDS, rows, lossy, "RG-316", 0)["vswrMax"] == without


def test_disagreeing_rows_give_the_worst_and_a_family_card_is_not_the_cable():
    rows = [_row("SMA-C174P", "1,2", "18", wire="RG-174"), _row("sma-c174p", "≤1,3", "6")]
    assert connector_cells(rows, "SMA-C174P") == ("≤1,3", 1.3, 6.0)
    assert connector_cells(rows, "N-111L") == ("", None, None)
    cards = [_card("RG-58")]
    assert cable_card(cards, "RG 58") is cards[0]
    assert cable_card(cards, "RG-58 A/U") is None


def test_the_cable_frequency_is_its_cell_in_the_cable_list_else_the_card():
    """Owner 25.10.2026: one «Частота до, ГГц» of the cable — the table shows it and the norm band reads the same."""
    rows = [_row("SMA-C174P", "1,3", "18"), _row("SMA-C316F", "1,3", "18")]
    wires = [{"Марка": "RG-316", "Частота до, ГГц": "2,5"}, {"Марка": "RG-58", "Частота до, ГГц": "1"}]
    assert cable_max_ghz(wires, _card(max_ghz=3), "RG316") == 2.5  # the cell beats the card
    assert cable_max_ghz([{"Марка": "RG-316", "Частота до, ГГц": ""}], _card(max_ghz=3), "RG-316") == 3.0
    assert cable_max_ghz([], None, "RG-316") is None  # no cell, no card: open, never the cut-off
    assert vswr_norm(ENDS, rows, _card(max_ghz=3), "RG-316", 1000, wires)["bandMhz"] == [1.0, 2500.0]
    assert vswr_norm(ENDS, rows, _card(max_ghz=3), "RG-316", 1000)["bandMhz"] == [1.0, 3000.0]


def test_the_passport_standard_is_the_cell_of_the_cable_row_or_nothing():
    wires = [{"Марка": "RG-316", "Стандарт": "MIL-DTL-17/113"}, {"Марка": "RG-58", "Стандарт": ""}]
    assert cable_standard(wires, "RG316") == "MIL-DTL-17/113"
    assert cable_standard(wires, "RG-58") == "" and cable_standard(wires, "RG-174") == ""


def _span_card(name: str, max_ghz: object, span_to: object) -> object:
    return card_from_seed({"name": name, "max_operating_ghz": max_ghz,
                           "vna_span": {"from_mhz": 10, "to_ghz": span_to} if span_to is not None else {},
                           "attenuation": [{"freq_mhz": 1, "value": "0,013", "unit": "dB/m"},
                                           {"freq_mhz": 1000, "value": "0,7", "unit": "dB/m"},
                                           {"freq_mhz": 3000, "value": "1,2", "unit": "dB/m"}]}, 0)


SMA_124 = [_row("SMA-C58P", "≤1,398", "12,4", wire="RG58")]
SMA_ENDS = [("A", "SMA-C58P"), ("B", "SMA-C58P")]


def test_rg58_with_sma_band_is_capped_at_the_cable_range_of_1_ghz():
    """Owner 01.12.2026: no rated frequency on the RG-58 card — the top of its range (1 GHz) bounds the band, not the
    SMA 12,4 GHz; the lower edge stays 1 МГц (СТО ФРАК-002 13.2), the norm stays the connectors'."""
    rg58 = _span_card("RG-58", None, 1.0)
    own = vswr_norm(SMA_ENDS, SMA_124, rg58, "RG-58", 510)
    assert own["bandMhz"] == [1.0, 1000.0] and own["status"] == "ok"
    family = vswr_norm(SMA_ENDS, SMA_124, None, "RG58C/U", 510, family=rg58)
    assert family["bandMhz"] == [1.0, 1000.0] and family["vswrMax"] == 2.0
    assert family["cable"]["lossDbM"] is None  # the family card bounds the band, its loss never loosens the norm
    assert cable_family_card([rg58], "RG58C/U") is rg58 and cable_family_card([rg58], "RG-58") is None
    # the own row's cell still decides first
    assert vswr_norm(SMA_ENDS, SMA_124, None, "RG58C/U", 510, [{"Марка": "RG-58 C/U", "Частота до, ГГц": "0,5"}],
                     family=rg58)["bandMhz"] == [1.0, 500.0]


def test_a_cable_without_a_range_keeps_the_connector_band():
    assert vswr_norm(SMA_ENDS, SMA_124, None, "RG58C/U", 510)["bandMhz"] == [1.0, 12400.0]
    bare = _span_card("XYZ-1", None, None)
    assert vswr_norm(SMA_ENDS, SMA_124, bare, "XYZ-1", 510)["bandMhz"] == [1.0, 12400.0]
    assert vswr_norm(SMA_ENDS, SMA_124, None, "XYZ-1 A", 510, family=bare)["bandMhz"] == [1.0, 12400.0]


def test_rg316_keeps_its_own_band_and_the_rating_comes_before_the_range():
    rows = [_row("SMA-C174P", "1,3", "18"), _row("SMA-C316F", "1,3", "18")]
    assert vswr_norm(ENDS, rows, _span_card("RG-316", 3, 3.0), "RG-316", 285)["bandMhz"] == [1.0, 3000.0]
    # RG-223: rated 12,4 GHz, the shop's range 3 GHz — the rating is the cable's «Частота до»
    assert vswr_norm(ENDS, rows, _span_card("RG-223", 12.4, 3.0), "RG-223", 285)["bandMhz"] == [1.0, 12400.0]
    # no rating (LMR-240): the top of the range
    assert cable_max_ghz([], _span_card("LMR-240", None, 6.0), "LMR-240") == 6.0


# --- Rule А (owner 01.12.2026): each connector's КСВН at the band top from its «КСВН по полосам» steps ------------------

C58P_BANDS = [{"to_ghz": 3, "vswr": "1,2"}, {"to_ghz": 6, "vswr": 1.3}, {"to_ghz": 12.4, "vswr": 1.4}]


def test_vswr_steps_are_read_from_a_list_or_its_json_and_sorted():
    assert vswr_bands(C58P_BANDS[::-1]) == ((3.0, 1.2), (6.0, 1.3), (12.4, 1.4))
    assert vswr_bands('[{"to_ghz": 3, "vswr": 1.2}]') == ((3.0, 1.2),)
    assert vswr_bands("не список") == () and vswr_bands(None) == () and vswr_bands([{"to_ghz": 3}]) == ()
    assert vswr_at(((3.0, 1.2), (6.0, 1.3)), 3.0) == (3.0, 1.2)
    assert vswr_at(((3.0, 1.2), (6.0, 1.3)), 4.0) == (6.0, 1.3)
    assert vswr_at(((3.0, 1.2), (6.0, 1.3)), 7.0) is None and vswr_at(((3.0, 1.2),), None) == (3.0, 1.2)
    assert vswr_at(((3.0, 1.3), (6.0, 1.2)), 4.0) == (6.0, 1.3)  # never better than the worst step inside the band


def test_the_connector_vswr_is_taken_at_the_band_top_from_its_steps():
    rows = [_row("SMA-C58P", "≤1,398", "12,4", wire="RG58") | {"КСВН по полосам": C58P_BANDS}]
    shop58 = _span_card("RG-58 C/U", 3, 3.0)
    norm = vswr_norm(SMA_ENDS, rows, shop58, "RG58C/U", 510)
    assert norm["bandMhz"] == [1.0, 3000.0]
    assert [(end["vswr"], end["vswrBand"]) for end in norm["ends"]] == [(1.2, {"toGhz": 3.0, "vswr": 1.2})] * 2
    gamma = (0.2 / 2.2) * (1 + 10 ** (-2 * 0.013 * 0.51 / 20))
    assert round((1 + gamma) / (1 - gamma), 2) == 1.44 and norm["vswrMax"] == 1.45
    # the same connector on the generic RG-58 (band to 1 GHz) takes the same first step; without a cable — 12,4 GHz → 1,4
    assert [end["vswr"] for end in vswr_norm(SMA_ENDS, rows, None, "XYZ", 510)["ends"]] == [1.4, 1.4]


def test_a_connector_without_steps_keeps_its_single_vswr():
    norm = vswr_norm(SMA_ENDS, SMA_124, _span_card("RG-58 C/U", 3, 3.0), "RG58C/U", 510)
    assert [end["vswr"] for end in norm["ends"]] == [1.398, 1.398] and all("vswrBand" not in end for end in norm["ends"])
    # steps that stop below the band top do not rate it: the single value stays
    short = [_row("SMA-C58P", "≤1,398", "12,4") | {"КСВН по полосам": [{"to_ghz": 1, "vswr": 1.1}]}]
    assert [end["vswr"] for end in vswr_norm(SMA_ENDS, short, _span_card("RG-58 C/U", 3, 3.0), "RG58C/U", 510)["ends"]] == [1.398, 1.398]


def test_a_customer_norm_overrides_the_component_norm():
    from app.modules.references.coax_vswr import customer_norm, with_customer_norm
    rows = [_row("SMA-C58P", "≤1,398", "12,4") | {"КСВН по полосам": C58P_BANDS}]
    components = vswr_norm(SMA_ENDS, rows, _span_card("RG-58 C/U", 3, 3.0), "RG58C/U", 510)
    norm = with_customer_norm(components, customer_norm({"vswrMax": "1,3", "fromMhz": 10, "toMhz": 2500, "basis": "КД 831К."}))
    assert (norm["source"], norm["vswrMax"], norm["bandMhz"]) == ("customer", 1.3, [10.0, 2500.0])
    assert norm["components"]["vswrMax"] == 1.45


@pytest.mark.parametrize(("raw", "shown"), [
    (1.44, 1.45), (1.42, 1.4), (1.96, 1.95), (1.425, 1.45), (1.45, 1.45), (1.99375, 2.0), (2.06, 2.05), (1.0, 1.0),
])
def test_a_computed_norm_is_rounded_to_the_nearest_0_05_half_up(raw, shown):
    """Owner 01.12.2026: a computed norm is never «1,44»; the customer / КД norm stays as written."""
    from app.modules.references.coax_vswr import norm_step
    assert norm_step(raw) == shown


def test_insertion_loss_norm_by_components_is_cable_plus_connectors_rounded_up_to_01():
    """BS1889 1,934 дБ/м на 6 ГГц × 1,0 м + 2 × 0,1·√6 (типовая обжимная SMA на RG-58, владелец 02.12.2026) = 2,424
    → «≤ 2,5 дБ»."""
    norm = insertion_loss_norm(1.934, 1.0, 6000, 2)
    assert norm["status"] == "ok" and norm["lossMaxDb"] == 2.5 and norm["source"] == "components"
    assert norm["cableDb"] == 1.934 and norm["connectorDb"] == pytest.approx(0.490, abs=1e-3)
    assert insertion_loss_norm(1.0, 2.0, 1000, 2)["lossMaxDb"] == 2.2   # 2,0 + 0,2 → 2,2 (ровно, не 2,3)
    assert insertion_loss_norm(1.0, 2.05, 1000, 2)["lossMaxDb"] == 2.3  # 2,05 + 0,2 → 2,3 (вверх)
    assert insertion_loss_norm(1.0, 1.9, 1000, 0)["lossMaxDb"] == 1.9   # ровно 1,9 — не 2,0
    customer = insertion_loss_norm(1.934, 1.0, 6000, 2, customer_db=3.0)
    assert customer["lossMaxDb"] == 3.0 and customer["source"] == "customer"
    missing = insertion_loss_norm(None, 1.0, 6000)
    assert missing["status"] == "undefined" and missing["lossMaxDb"] is None and "затухание кабеля" in missing["reason"]



def test_loss_above_the_makers_table_is_sqrt_f_plus_f_through_the_two_highest_points():
    """BS1889: the table stops at 3 GHz (105,2 дБ/100 м на 2,7 ГГц, 114 на 3 ГГц); 6 GHz — a·√f + b·f через них."""
    curve = ((150.0, 0.193), (2700.0, 1.052), (3000.0, 1.14))
    a = (1.052 * 3000 - 1.14 * 2700) / (2700 ** 0.5 * 3000 - 3000 ** 0.5 * 2700)
    b = (2700 ** 0.5 * 1.14 - 3000 ** 0.5 * 1.052) / (2700 ** 0.5 * 3000 - 3000 ** 0.5 * 2700)
    assert a > 0 and b > 0
    assert loss_db_m(curve, 6000) == pytest.approx(a * 6000 ** 0.5 + b * 6000) == pytest.approx(1.967, abs=1e-3)
    assert loss_db_m(curve, 3000) == pytest.approx(1.14)   # inside the table — the table
    # Points rising slower than √f — √f through the top one; faster than f — f through it.
    assert above_table(((1000.0, 1.0), (4000.0, 1.5)), 9000) == pytest.approx(1.5 * 1.5)
    assert above_table(((1000.0, 1.0), (2000.0, 2.5)), 4000) == pytest.approx(5.0)


def test_the_assembly_loss_norm_reads_the_norm_snapshot():
    """Кабель 1,967 дБ/м на 6 ГГц × 1,0 м + 2 × 0,1·√6 = 2,457 → «≤ 2,5 дБ»; норма заказчика главнее."""
    norm = {"status": "ok", "vswrMax": 1.45, "bandMhz": [10.0, 6000.0], "lengthM": 1.0,
            "cable": {"name": "RG-58 C/U", "lossDbM": 1.9672},
            "ends": [{"side": "A", "article": "SMA-C58P"}, {"side": "B", "article": "SMA-C58P"}]}
    found = assembly_loss_norm(norm)
    assert found["status"] == "ok" and found["lossMaxDb"] == 2.5 and found["topMhz"] == 6000.0
    customer = {**norm, "source": "customer", "customer": {"vswrMax": 1.3, "fromMhz": 10, "toMhz": 3000, "basis": "КД",
                                                         "lossMaxDb": 1.5},
                "components": {"status": "ok", "bandMhz": [10.0, 6000.0]}}
    assert assembly_loss_norm(customer)["lossMaxDb"] == 1.5
    assert assembly_loss_norm({"status": "ok", "bandMhz": [10, 6000]})["status"] == "undefined"



def test_the_loss_norm_reads_the_makers_maximum_at_the_top_of_the_measured_band():
    """Ревью #1081: норма затухания — по МАКСИМАЛЬНОМУ затуханию таблицы изготовителя (норма КСВН — по наименьшему) и на
    верхней частоте полосы, которую действительно мерили (у нормы заказчика — его полосы)."""
    seed = {"name": "RG-316", "max_operating_ghz": 6, "attenuation": [
        {"freq_mhz": 1000, "nominal": "0,5", "max": "0,6", "unit": "dB/m"},
        {"freq_mhz": 3000, "nominal": "0,9", "max": "1,1", "unit": "dB/m"}]}
    card = card_from_seed(seed, 0)
    assert attenuation_curve(card.attenuation) == ((1000.0, 0.5), (3000.0, 0.9))
    assert attenuation_curve(card.attenuation, worst=True) == ((1000.0, 0.6), (3000.0, 1.1))
    rows = [_row("SMA-C174P", "1,3", "6"), _row("SMA-C316F", "1,3", "6")]
    norm = vswr_norm(ENDS, rows, card, "RG-316", 1000)
    assert norm["cable"]["attenuationMax"] == [[1000.0, 0.6], [3000.0, 1.1]]
    # 3 ГГц: 1,1 дБ/м × 1 м + 2 × 0,1·√3 = 1,446 → 1,5 дБ; полоса 1 ГГц — 0,6 + 0,2 = 0,8 дБ.
    assert assembly_loss_norm({**norm, "bandMhz": [1.0, 3000.0]})["lossMaxDb"] == 1.5
    assert assembly_loss_norm(norm, 1000)["lossMaxDb"] == 0.8
    customer = with_customer_norm(norm, customer_norm({"vswrMax": 1.4, "fromMhz": 10, "toMhz": 1000, "basis": "КД 1"}))
    assert float(measured_loss_norm(customer)) == 0.8          # полоса заказчика — до 1 ГГц
    open_band = {**norm, "bandMhz": [1.0, None]}
    assert float(measured_loss_norm(open_band, 3000)) == 1.5   # без верха нормы — полоса замера


def test_the_customer_loss_norm_is_read_and_overrides():
    """Ревью #1081: «Затухание, не более, дБ» нормы заказчика (КД перекрывает) — необязательно, больше 0."""
    base = {"vswrMax": "1,4", "fromMhz": 10, "toMhz": 3000, "basis": "КД 1"}
    assert customer_norm({**base, "lossMaxDb": "1,5"})["lossMaxDb"] == 1.5
    assert "lossMaxDb" not in customer_norm(base)
    with pytest.raises(CustomerNormError, match="затухание"):
        customer_norm({**base, "lossMaxDb": "0"})
    rows = [_row("SMA-C174P", "1,3", "6"), _row("SMA-C316F", "1,3", "6")]
    norm = with_customer_norm(vswr_norm(ENDS, rows, _card(), "RG-316", 1000), customer_norm({**base, "lossMaxDb": "1,5"}))
    found = assembly_loss_norm(norm)
    assert found["lossMaxDb"] == 1.5 and found["source"] == "customer"


# --- Variant (б) (owner 02.12.2026) — only on a cable card with its return loss («на эти сборки»):
# N(f) = КСВН(Γ_A(f) + Γкаб + Γ_B(f)·10^(−2·A(f)·L/20)), the ETK prints min N(f). Without RL — the rule as before. ------

import json  # noqa: E402
import math  # noqa: E402
from pathlib import Path  # noqa: E402

from app.modules.references.coax_vswr import (  # noqa: E402
    CONNECTOR_LOSS_K, cable_reflection, connector_bands, norm_grid_mhz, norm_step, reflection, vswr_of, vswr_on,
)

DATA = Path(__file__).resolve().parents[2] / "data" / "cables"
SEED_CABLES = json.loads((DATA / "coax-cables.json").read_text(encoding="utf-8"))["cables"]
SEED_BANDS = json.loads((DATA / "coax-connector-vswr-bands.json").read_text(encoding="utf-8"))["connectors"]


def _rl_card(return_loss: object = 20, max_ghz: object = 6) -> object:
    return card_from_seed({"name": "XYZ-58", "max_operating_ghz": max_ghz, "params": {"return_loss_db": return_loss},
                           "attenuation": [{"freq_mhz": 100, "value": "0,15", "unit": "dB/m"},
                                           {"freq_mhz": 1000, "value": "0,5", "unit": "dB/m"},
                                           {"freq_mhz": 6000, "value": "1,4", "unit": "dB/m"}]}, 0)


def _old_norm(ends, rows, card, cable_name, length_mm, wire_rows=(), family=None):
    """The rule before 02.12.2026 (main at 33d849a4e), written out: each connector's КСВН at the band top (its step,
    else its «КСВ»), Γ_A + Γ_B·10^(−2·A(1 МГц)·L/20), to the nearest 0,05."""
    norm = vswr_norm(ends, rows, card, cable_name, length_mm, wire_rows, family)  # band and end values only
    if any(end["vswr"] is None for end in norm["ends"]):
        return None
    curve = attenuation_curve(card.attenuation) if card is not None else ()
    length = norm["lengthM"]
    loss = loss_db_m(curve, 1.0) if length else None
    through = 10 ** (-2 * loss * length / 20) if loss is not None and length else 1.0
    gammas = [reflection(end["vswr"]) for end in norm["ends"]]
    gamma = gammas[0] + sum(gammas[1:]) * through
    return None if gamma >= 1 else norm_step(vswr_of(gamma))


def test_the_cable_reflection_is_its_return_loss_or_nothing():
    assert cable_reflection(_rl_card(20)) == (20.0, pytest.approx(0.1))
    assert cable_reflection(_rl_card(None)) == (None, 0.0)
    assert cable_reflection(None) == (None, 0.0)


def test_with_rl_the_norm_is_the_smallest_n_of_f_with_the_cable_reflection():
    rows = [_row("SMA-C174P", "1,2", "18"), _row("SMA-C316F", "1,2", "18")]
    norm = vswr_norm(ENDS, rows, _rl_card(20), "XYZ-58", 1000)
    gamma_c = reflection(1.2)
    through = 10 ** (-2 * 1.4 * 1.0 / 20)  # A(6 ГГц) = 1,4 дБ/м — the band top, where N(f) is the smallest
    raw = vswr_of(gamma_c + 0.1 + gamma_c * through)
    assert norm["status"] == "ok" and norm["normAtMhz"] == 6000.0 and norm["vswrMax"] == norm_step(raw) == 1.7
    assert norm["cable"]["returnLossDb"] == 20.0


def test_without_rl_the_norm_is_the_rule_as_before():
    rows = [_row("SMA-C174P", "1,2", "18"), _row("SMA-C316F", "1,2", "18")]
    norm = vswr_norm(ENDS, rows, _rl_card(None), "XYZ-58", 1000)
    gamma_c = reflection(1.2)
    through = 10 ** (-2 * loss_db_m(attenuation_curve(_rl_card(None).attenuation), 1.0) * 1.0 / 20)
    assert norm["vswrMax"] == norm_step(vswr_of(gamma_c + gamma_c * through))
    assert "normAtMhz" not in norm and "returnLossDb" not in norm["cable"]


def test_with_rl_each_connector_counts_with_its_step_at_f():
    steps = ((3.0, 1.1), (6.0, 1.3))
    assert vswr_on(steps, 0.001) == 1.1 and vswr_on(steps, 3.0) == 1.1 and vswr_on(steps, 3.5) == 1.3
    assert vswr_on(steps, 7.0) is None
    assert 3000.0 in norm_grid_mhz(6000.0, (3.0, 12.0)) and 12000.0 not in norm_grid_mhz(6000.0, (3.0, 12.0))
    assert norm_grid_mhz(None, (3.0,)) == (1.0, 3000.0)
    rows = [_row("SMA-C58P", "", "18") | {"КСВН по полосам": [{"to_ghz": 3, "vswr": 1.1}, {"to_ghz": 6, "vswr": 1.3}]}]
    norm = vswr_norm(SMA_ENDS, rows, _rl_card(20), "XYZ-58", 500)
    curve = attenuation_curve(_rl_card(20).attenuation)
    at_3 = vswr_of(reflection(1.1) + 0.1
                   + reflection(1.1) * 10 ** (-2 * loss_db_m(curve, 3000) * 0.5 / 20))
    assert norm["normAtMhz"] == 3000.0 and norm["vswrMax"] == norm_step(at_3)


def test_831k_kb1_and_kb2_on_bs1889_with_sma_c58p():
    """Owner 02.12.2026: 831К. — RG-58 C/U Балтик Сигнал BS1889 (RL ≥ 20 дБ), SMA-C58P ≤1,2 (аналог АМЭЛ, до 12 ГГц),
    band 1…6000 МГц: N(6 ГГц) = 1,714 → ≤ 1,70 for КБ1 0,51 м and 1,661 → ≤ 1,65 for КБ2 1,01 м (proposal: 1,71 / 1,66)."""
    bs1889 = card_from_seed(next(item for item in SEED_CABLES if item.get("article") == "BS1889"), 0)
    c58p = next(item for item in SEED_BANDS if item["article"] == "SMA-C58P")
    rows = [_row("SMA-C58P", "", "", wire="RG58") | {"КСВН по полосам": c58p["bands"]}]
    for length, vswr in ((510, 1.70), (1010, 1.65)):
        norm = vswr_norm(SMA_ENDS, rows, bs1889, "RG58C/U", length)
        assert norm["bandMhz"] == [1.0, 6000.0] and norm["normAtMhz"] == 6000.0 and norm["vswrMax"] == vswr
        assert norm["cable"]["returnLossDb"] == 20.0 and norm["cable"]["article"] == "BS1889"


def test_only_cards_whose_maker_publishes_a_return_loss_carry_one():
    cards = [card_from_seed(item, index) for index, item in enumerate(SEED_CABLES)]
    with_rl = {card.article or card.name: cable_reflection(card)[0] for card in cards if cable_reflection(card)[0] is not None}
    # only the maker of the shop's cable (review #1124): RG-223's Prysmian return loss stays a note of the type card
    assert with_rl == dict.fromkeys(("BS1889", "BS1872", "BS1896", "BS1919", "BS3036", "BS5501"), 20.0)


def test_every_assembly_without_rl_keeps_the_old_norm():
    """Regression (owner 02.12.2026: variant (б) only «на эти сборки»): every reference cable card without RL, no card,
    with single-КСВ connectors and with every stepped connector of the seed (AMK11D, 59K13O, 59K25H, …), at several
    lengths and bands, gives exactly the old norm."""
    cards = [card_from_seed(item, index) for index, item in enumerate(SEED_CABLES)]
    plain = [card for card in cards if cable_reflection(card)[0] is None] + [None]
    connector_sets = [[_row("X", vswr, max_ghz)] for vswr in ("1,2", "1,35", "≤1,43") for max_ghz in ("", "3", "18")]
    connector_sets += [[_row("X", "", max_ghz) | {"КСВН по полосам": item["bands"]}]
                       for item in SEED_BANDS for max_ghz in ("", "6")]
    checked = 0
    for card in plain:
        for rows in connector_sets:
            for length in (150, 510, 1010, 3000):
                found = vswr_norm([("A", "X"), ("B", "X")], rows, card, card.name if card else "XYZ", length)
                curve = attenuation_curve(card.attenuation) if card is not None else ()
                if not table_covers(curve, found["bandMhz"][1]):
                    # review #1124: a band beyond 2 × the maker's table gives no norm, not an extrapolated number
                    assert found["status"] == "undefined" and "за таблицей изготовителя" in found["reason"]
                    continue
                expected = _old_norm([("A", "X"), ("B", "X")], rows, card, card.name if card else "XYZ", length)
                assert found["vswrMax"] == expected, (card.name if card else None, rows, length)
                assert "normAtMhz" not in found
                checked += 1
    assert checked > 1000 and connector_bands([], "X") == ()


def test_831k_loss_norms_with_the_typical_crimp_sma_default():
    """Owner 02.12.2026: a connector without its own loss figure counts 0,1·√f дБ. 831К. on BS1889 at 6 ГГц
    (a·√f + b·f above the passport table: 1,9672 дБ/м): КБ1 1,003 + 0,490 = 1,493 → ≤ 1,5 дБ; КБ2 1,987 + 0,490 = 2,477
    → ≤ 2,5 дБ."""
    assert CONNECTOR_LOSS_K == 0.1
    bs1889 = card_from_seed(next(item for item in SEED_CABLES if item.get("article") == "BS1889"), 0)
    c58p = next(item for item in SEED_BANDS if item["article"] == "SMA-C58P")
    rows = [_row("SMA-C58P", "", "", wire="RG58") | {"КСВН по полосам": c58p["bands"]}]
    for length, loss in ((510, 1.5), (1010, 2.5)):
        found = assembly_loss_norm(vswr_norm(SMA_ENDS, rows, bs1889, "RG58C/U", length))
        assert found["status"] == "ok" and found["lossMaxDb"] == loss and found["topMhz"] == 6000.0
        assert found["connectorDb"] == pytest.approx(2 * 0.1 * math.sqrt(6), abs=1e-3)


@pytest.mark.parametrize(("raw", "shown"), [(1.714, 1.70), (1.661, 1.65), (1.725, 1.75), (1.6749, 1.65)])
def test_the_variant_b_norm_rounds_to_the_nearest_0_05(raw, shown):
    assert norm_step(raw) == shown


def test_the_loss_norm_of_a_band_above_the_stand_is_taken_at_the_stand_top():
    """Ревью #1261: КБ до 26,5 ГГц меряется до 18 ГГц (03.12.2026) — затухание судится по норме на 18 ГГц, как в паспорте,
    а не по норме верха полосы нормы (на ~20 % мягче)."""
    from app.modules.references.coax_vswr import assembly_loss_norm, measured_loss_norm

    norm = {"bandMhz": [1, 26500], "lengthM": 1, "ends": [{}, {}],
            "cable": {"name": "RG-405", "attenuationMax": [[1000, 0.5], [18000, 2.0], [26500, 2.5]]}}
    at_norm_top, at_stand = measured_loss_norm(norm), measured_loss_norm(norm, top_mhz=18000)
    assert at_stand is not None and at_norm_top is not None and at_stand < at_norm_top
    assert float(at_stand) == assembly_loss_norm(norm, 18000)["lossMaxDb"]
