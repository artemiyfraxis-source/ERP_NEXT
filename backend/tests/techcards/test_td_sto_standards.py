"""Два стандарта типовых дефектов: СТО ФРАК-001-2026 (4.x) и СТО ФРАК-003-2026 (коаксиал, 5.x) — маршрутизация
операций по разделам, строки, ссылки и проверка кода рисунка стандарта."""

import pytest

from app.modules.techcards.std_figures import StdFigureError, check_code
from app.modules.techcards.td_sto import (
    STO_001, STO_003, outside_sto, section_designation, sto, sto_defects, sto_norms, sto_reference, sto_section,
    sto_section_defects, sto_row_codes,
)
from app.workflows.qc_plan_api import _sto_ref


@pytest.mark.parametrize("code, sections", [
    ("INS_housing_COAX", "5.6"), ("INS_housing_COAX_clamp", "5.6"), ("PRS_CAP_COAX", "5.6"),
    ("SDR_COAX_pin", "5.5"), ("SDR_COAX_pin_R", "5.5"), ("SDR_COAX_housing", "5.5"),
    ("PRS_MHF", "5.4"), ("PRS_MHF_LK", "5.4"), ("PRS_SLEEVE_coax", "5.3"),
    ("CUT_COAX_auto", "4.1, 5.1"), ("STRIP_COAX_hand", "4.2, 5.2"), ("STRIP_COAX_auto", "4.2, 5.2"),
    ("INS_SLEEVE_coax", "4.5, 5.7"), ("CUT_COAX+1strip", "4.1, 5.1, 4.2, 5.2"),
    # FAKRA / HFM / контакт коаксиала — коаксиальная работа: общий раздел 001 и раздел 003.
    ("PRS_FAKRA_ST_PIN", "4.3, 5.3"), ("PRS_FAKRA_RA_SHIELD", "4.3, 5.3"), ("PRS_HFM_SUPPORT", "4.3, 5.3"),
    ("PRS_PIN_coax", "4.3, 5.3"), ("STRIP_FAKRA_BH", "4.2, 5.2"), ("STRIP_HFM", "4.2, 5.2"),
    ("SDR_FAKRA_BH_PIN", "4.4, 5.5"), ("INS_FAKRA_ST_HOUSING", "5.6"), ("INS_HFM_CONTACT", "5.6"),
    ("INS_FAKRA_RA_PREP", "5.6"),
    # Не коаксиал — как было, в СТО-001.
    ("CUT_WIRE", "4.1"), ("PRS_TERMINAL_auto", "4.3"), ("INS_housing_GX", "4.7"), ("SDR_tin", "4.4.1"), ("INS_SLEEVE_x", "4.5"),
    ("INS_гермоввод", "4.9"),
])
def test_operations_are_routed_to_their_standard_sections(code, sections):
    assert sto_section(code)["section"] == sections


def test_mixed_operation_names_both_standards_and_pure_coax_names_only_003():
    mixed = sto_section("INS_SLEEVE_coax")
    assert [(item["designation"], item["section"]) for item in mixed["standards"]] == [(STO_001, "4.5"), (STO_003, "5.7")]
    assert mixed["designation"] == f"{STO_001}; {STO_003}"
    pure = sto_section("PRS_MHF")
    assert [item["designation"] for item in pure["standards"]] == [STO_003] and pure["title"] == "Разъёмы MHF (U.FL)"
    assert not outside_sto("PRS_MHF") and sto_section("OTK_auto") is None


def test_rows_and_sections_carry_their_standard_and_codes_never_collide():
    rows = sto_defects(["CUT_COAX_auto", "PRS_MHF"])
    assert {row["designation"] for row in rows} == {STO_001, STO_003}
    assert all(row["designation"] == section_designation(row["section"]) == section_designation(row["code"]) for row in rows)
    assert any(row["code"].startswith("4.1.") for row in rows) and any(row["code"].startswith("5.4.") for row in rows)
    assert len({row["code"] for row in rows}) == len(rows)
    assert {row["designation"] for row in sto_section_defects("5.8")} == {STO_003} and len(sto_section_defects("5.8")) == 2
    assert section_designation("4.4.2") == STO_001 and section_designation("5.8.1") == STO_003


def test_norms_merge_across_standards():
    docs = {norm["doc"] for norm in sto_norms("INS_SLEEVE_coax")}
    assert "ГОСТ 23586-96" in docs  # 003, 5.7
    assert sto_norms("PRS_MHF") and sto_norms("SDR_tin")


def test_reference_is_grouped_by_standard_with_the_sections_used():
    reference = sto_reference(["CUT_COAX_auto", "PRS_MHF", "PRS_TERMINAL_auto"])
    assert (reference["designation"], reference["revision"]) == (STO_001, "4")  # прежняя форма сохранена
    assert [(item["designation"], item["sections"]) for item in reference["standards"]] == [
        (STO_001, ["4.1", "4.3"]), (STO_003, ["5.1", "5.4"])]
    assert [item["designation"] for item in sto_reference()["standards"]] == [STO_001, STO_003]
    assert [(item["designation"], item["sections"]) for item in sto_reference(["PRS_MHF"])["standards"]] == [(STO_003, ["5.4"])]


def test_sto_returns_001_by_default_and_003_by_name():
    assert sto()["designation"] == STO_001 and sto("001")["designation"] == STO_001
    assert sto("003")["designation"] == STO_003 and sto(STO_003)["revision"] == "1"
    with pytest.raises(KeyError):
        sto("002")


def test_qc_plan_reference_names_the_right_standard_per_section():
    assert _sto_ref(["4.1", "5.5", "5.8"]) == f"{STO_001}, разд. 4.1; {STO_003}, разд. 5.5, 5.8"
    assert _sto_ref([]) == STO_001


def test_figure_code_accepts_both_standards_but_not_moved_or_retired_001_codes():
    assert check_code("4.3.14") == "4.3.14" and check_code("5.5.2") == "5.5.2"
    document = sto()
    for old in (*document["moved_codes"], *document["retired_codes"]):
        assert old not in sto_row_codes()
        with pytest.raises(StdFigureError):
            check_code(old)
