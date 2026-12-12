"""Метки по КД на нашей маркировочной трубке (генератор, владелец 07.12): строка «Термотрубка TP80E (авто Ø)» печатается на
Supvan TP80E ОБ.057 (карта PRINT_MARK, opKey `cutKdMark`, флаг `kdPrint`); трубка — расходник принтера своего Ø, в метрах,
не позиция состава; надписи, Ø и длины — в таблице меток и результате; ПФ печати — «labels» при группировке задания."""

from __future__ import annotations

from copy import deepcopy

from app.modules.production.cutting import pf_kind, printed
from app.modules.techcards.etk_builder import _takes_tut
from tests.techcards.test_etk_crimp_batches import CONFIG, build, op_by_key
from tests.techcards.test_etk_wire_marks import wire_mark_config


T32, T6 = "Трубка термоусаживаемая маркировочная Ø 3,2 мм", "Трубка термоусаживаемая маркировочная Ø 6 мм"
SERIAL = "FRX.713К.4.КБ1.{№:3}"
MARKS = [
    {"art": T32, "name": T32, "qty": 1, "target": "Провод НВ4 0,2 белый", "text": "SA2.OUT", "place": "20 мм от конца",
     "placeKind": "dist", "placeMm": "20", "lengthMm": 15},
    {"art": T6, "name": T6, "qty": 1, "target": "Разъём 5 (SMR-02V-B)", "text": "02.201", "place": "у разъёма", "placeKind": "conn",
     "placeMm": "", "lengthMm": 15},
    {"art": T6, "name": T6, "qty": 1, "target": "Изделие КБ1", "text": SERIAL, "place": "на изделии", "placeKind": "item",
     "placeMm": "", "lengthMm": 30},
]
PARTS = [{"art": T32, "name": T32, "count": 1, "len": "15"}, {"art": T6, "name": T6, "count": 1, "len": "15"},
         {"art": T6, "name": T6, "count": 1, "len": "30"}]


def kd_config() -> dict:
    """713К.4 КБ1 с печатью меток по КД на TP80E вместо резки трубок состава (тот же ПФ схемы)."""
    config = deepcopy(CONFIG)
    cut = next(op for op in config["ops"] if op["opKey"] == "cutMark")
    cut.update(opKey="cutKdMark", kdPrint=True, marks=deepcopy(MARKS), markTexts=[mark["text"] for mark in MARKS],
               templateId="print-mark-печать-маркировки-на-трубке-и-ленте", opNum="PRINT_MARK", tutArt="", tutName="", tutCount=3,
               tutSegs=[{"len": "15", "count": 2}, {"len": "30", "count": 1}], tutParts=deepcopy(PARTS),
               shrinkMaterials=[{"art": T32, "name": T32}, {"art": T6, "name": T6}])
    return config


def test_kd_marks_print_on_tp80e_with_the_consumable_in_metres():
    document = build(kd_config())
    cut = op_by_key(document, "cutKdMark")
    assert (cut["code"], cut["connector"]) == ("PRINT_MARK", "маркировка по чертежу")
    assert [(tool["name"], tool["inventory_number"]) for tool in cut["card"]["tooling"] if tool["section"] == "Оборудование"] == [
        ("TP80E | Принтер кабельных маркеров и термоусаживаемых трубок", "ОБ.057")]
    # Партия 500: Ø 3,2 — 15 мм × 500 = 7,5 м; Ø 6 — (15 + 30) мм × 500 = 22,5 м, одной строкой.
    assert cut["components"] == [{"art": T32, "name": T32, "norm": "7,5", "unit": "М."}, {"art": T6, "name": T6, "norm": "22,5", "unit": "М."}]
    assert [row["name"] for row in cut["result"]] == [
        f"«SA2.OUT» — {T32}, 15 мм", f"«02.201» — {T6}, 15 мм", f"«{SERIAL}» — {T6}, 30 мм"]
    assert [(mark["text"], mark["material"], mark["length"], mark["batch"]) for mark in cut["fields"]["marks"]] == [
        ("SA2.OUT", T32, "15", "500"), ("02.201", T6, "15", "500"), (SERIAL, T6, "30", "500")]
    steps = [step["text"] for step in cut["card"]["steps"]]
    assert steps[0] == f"Маркировка на трубке: «SA2.OUT» — {T32}, 15 мм; «02.201» — {T6}, 15 мм; «{SERIAL}» — {T6}, 30 мм"
    assert [step["number"] for step in cut["card"]["steps"]] == [str(i) for i in range(1, len(steps) + 1)]


def test_kd_print_is_a_printing_pf_and_its_tubes_are_put_on_by_the_marking():
    document = build(kd_config())
    raw = document["build_config"]["ops"]
    index = [op.get("opKey") for op in raw].index("cutKdMark")
    cut = document["operations"][index]
    assert printed(raw[index], cut["code"]) is True
    assert pf_kind([(cut["type"], printed(raw[index], cut["code"]))]) == "labels"
    assert _takes_tut("onMark", "cutKdMark") and _takes_tut("onMark", "cutMark") and not _takes_tut("onMark", "cutMarkX")
    assert op_by_key(document, "onMarkA1")["components"] == []


def test_only_kd_print_folds_pieces_of_one_tube_wire_marks_keep_a_row_per_piece():
    config = wire_mark_config()
    cut = next(op for op in config["ops"] if op["opKey"] == "cutMark")
    cut["tutParts"] = [{"art": "ТУТ 4/2мм", "name": "ТУТ 4/2мм", "count": 2, "len": "15"},
                       {"art": "ТУТ 4/2мм", "name": "ТУТ 4/2мм", "count": 2, "len": "20"}]
    assert op_by_key(build(config), "cutMark")["components"] == [
        {"art": "ТУТ 4/2мм", "name": "ТУТ 4/2мм", "norm": "15", "unit": "М."}, {"art": "ТУТ 4/2мм", "name": "ТУТ 4/2мм", "norm": "20", "unit": "М."}]


def test_kd_print_connector_is_shown_as_drawing_but_keeps_the_stored_key():
    from app.modules.techcards.project_cards import operation_key
    cut = op_by_key(build(kd_config()), "cutKdMark")
    assert cut["connector"] == "маркировка по чертежу"
    # Generator operations are keyed by their meaning key; one without it keeps the key spelled before the rename.
    assert cut["operation_key"] == "PRINT_MARK::op:cutKdMark::"
    old = {"code": "PRINT_MARK", "connector": "маркировка по КД", "side": ""}
    assert operation_key(old) == operation_key({**old, "connector": "маркировка по чертежу"}) == "PRINT_MARK::маркировка по КД::"


def test_mark_place_never_says_kd():
    config = kd_config()
    cut = next(op for op in config["ops"] if op["opKey"] == "cutKdMark")
    cut["marks"][0]["place"] = "от конца, мм по КД"
    cut["marks"][1]["place"] = "по КД"
    fields = op_by_key(build(config), "cutKdMark")["fields"]
    assert [mark["place"] for mark in fields["marks"]][:2] == ["от конца, мм по чертежу", "по чертежу"]
    assert "КД" not in str(fields["marks"])


def test_built_document_of_the_kd_fixture_has_no_kd_word():
    import json
    import re
    document = build(kd_config())
    sheet = json.dumps({key: value for key, value in document.items() if key != "build_config"}, ensure_ascii=False)
    assert not re.search(r"(?<![А-Яа-яЁё])КД(?![А-Яа-яЁё])", sheet)
