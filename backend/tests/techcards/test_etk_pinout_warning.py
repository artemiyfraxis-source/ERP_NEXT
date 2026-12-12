"""12.12.2026: an insert operation whose wires carry no cavity numbers is told in the document warnings
(project 663К.2: two cards were issued with «Распиновки нет в карте»)."""
from app.modules.techcards.etk_builder import build_etk

SIGNAL = {"name": "ПВАМ 0,35 белый", "art": "ПВАМ 0,35 белый", "qty": 1, "length": 300}
SIGNAL_2 = {"name": "ПВАМ 0,35 чёрный", "art": "ПВАМ 0,35 чёрный", "qty": 1, "length": 300}
POWER = {"name": "ПВАМ 1,5 красный", "art": "ПВАМ 1,5 красный", "qty": 1, "length": 300}
POWER_2 = {"name": "ПВАМ 1,5 чёрный", "art": "ПВАМ 1,5 чёрный", "qty": 1, "length": 300}


def pinout_warnings(wires: list[dict], pins: list[str] | None = None, *, code: str = "INS_terminal_2.00",
                    generated: bool = True, art: str = "SMP-02V-BC") -> list[str]:
    op = {"type": "insTerm", "opNum": code, "side": "B", "ep": {"connArt": art, "label": "FAN"},
          "label": f"Монтаж в разъём X5 «FAN» — {art}", "wires": wires}
    if generated:
        op["wireSources"] = [""] * len(wires)
    if pins is not None:
        op["pins"] = pins
    config = {"assemblyName": "Жгут", "partQty": 1, "wires": wires, "ops": [op]}
    return [text for text in build_etk(config, [])["warnings"] if "нет распиновки" in text]


def test_no_pins_at_all_warns_naming_the_connector_as_the_card_does():
    (warning,) = pinout_warnings([SIGNAL, SIGNAL_2])
    assert "нет распиновки — Монтаж в разъём X5 «FAN» — SMP-02V-BC: провода без номеров гнёзд (2 из 2)" in warning
    assert warning.startswith("Операция 1 (INS_terminal_2.00)")


def test_empty_pin_strings_are_no_pins():
    assert len(pinout_warnings([SIGNAL, SIGNAL_2], ["", ""])) == 1


def test_partial_pins_warn_for_the_wires_without():
    (warning,) = pinout_warnings([SIGNAL, SIGNAL_2], ["1", ""])
    assert "(1 из 2)" in warning


def test_full_pins_are_silent():
    assert pinout_warnings([SIGNAL, SIGNAL_2], ["1", "2"]) == []
    assert pinout_warnings([SIGNAL], ["1, 2"]) == []


def test_a_single_piece_has_its_cavity_implied():
    assert pinout_warnings([SIGNAL]) == []


def test_one_multicore_cable_row_counts_its_cores_like_the_form():
    # The form counts units = cables × cores (`endUnits_`): one 4-core cable row without pins is four cavities.
    cable = {"name": "LiYCY 4x0,5", "art": "LiYCY 4x0,5", "qty": 1, "cores": 4, "length": 300}
    (warning,) = pinout_warnings([cable], [""])
    assert "(1 из 1)" in warning
    assert pinout_warnings([cable], ["1, 2, 3, 4"]) == []
    assert pinout_warnings([{**cable, "cores": 1}], [""]) == []


def test_a_power_pair_is_told_apart_by_colour_not_cavity_numbers():
    assert pinout_warnings([POWER, POWER_2], art="Molex 39012141") == []
    # One thick and one thin wire is not a power pair.
    assert len(pinout_warnings([POWER, SIGNAL])) == 1


def test_three_thick_wires_are_not_a_power_pair():
    assert len(pinout_warnings([POWER, POWER_2, {**POWER, "name": "ПВАМ 1,5 синий"}])) == 1


def test_an_operation_the_generator_did_not_write_is_silent():
    assert pinout_warnings([SIGNAL, SIGNAL_2], generated=False) == []


def test_an_rj_plug_is_silent():
    assert pinout_warnings([SIGNAL, SIGNAL_2], code="INS_RJ_cat5") == []


def test_an_awg_wire_named_by_section_in_mm2_is_judged_by_that_section_not_the_awg_number():
    thin = {"name": "Провод в силиконе 30 AWG 0,055 мм² 2500 м (красный)", "qty": 1}
    thin_2 = {"name": "Провод в силиконе 30 AWG 0,055 мм² 2500 м (черный)", "qty": 1}
    assert len(pinout_warnings([thin, thin_2], art="GHR-04V-S")) == 1
