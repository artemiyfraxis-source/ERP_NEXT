"""«В архив»: сопоставление операций ЭТК с архивными карточками (archive_keep.py) на документах настоящей формы."""

from app.modules.techcards.archive_keep import code_key, kept_of_card


def test_code_key_ignores_case_the_name_tail_and_a_side_mark():
    assert code_key(" CUT_WIRE+1crimp ") == "cut_wire+1crimp"
    assert code_key("SDR_X | Пайка") == "sdr_x"
    assert code_key("SDR_PIN (А)") == code_key("SDR_PIN (B)") == code_key("sdr_pin") == "sdr_pin"
    assert code_key("CUT_COAX+2strip") == "cut_coax+2strip"  # a composite code keeps its «+» parts


def test_an_old_card_without_template_id_is_kept_by_its_code():
    kept = kept_of_card({"operations": [{"position": 1, "code": "Old_Op", "type": "heatTut", "card": {"steps": []}}]})
    assert kept == {"codes": ["old_op"], "ids": [], "undecided": False}


def test_a_former_side_template_id_also_names_the_template_it_was_merged_into():
    kept = kept_of_card({"operations": [{"code": "SDR_PIN", "template_id": "sdr-pin-a"}, {"code": "X", "template_id": "plain"}]})
    assert kept["ids"] == ["plain", "sdr-pin", "sdr-pin-a"] and kept["codes"] == ["sdr_pin", "x"]


def test_the_saved_generator_form_counts_too():
    inputs = {"ops": [{"type": "cutWire", "templateId": "t-cut", "opNum": "CUT_WIRE+2crimp"}]}
    document = {"operations": [], "build_config": {"ops": [{"templateId": "t-old", "opNum": "OLD_OP"}]}}
    kept = kept_of_card(document, inputs)
    assert kept["codes"] == ["cut_wire+2crimp", "old_op"] and kept["ids"] == ["t-cut", "t-old"]


def test_an_operation_that_cannot_be_matched_is_undecided_not_dropped():
    kept = kept_of_card({"operations": [{"position": 3, "title": "Операция без кода"}, {"code": "KNOWN"}]})
    assert kept["undecided"] is True and kept["codes"] == ["known"]
    assert kept_of_card(None) == {"codes": [], "ids": [], "undecided": False}
