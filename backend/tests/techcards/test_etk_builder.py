import json
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.modules.techcards.etk_builder import (
    CABLE_CUT_CARD_WARNING, _resolve_card, _result_name, _suffix, _term_count, _topology, build_etk,
)
from app.modules.techcards.operation_cards import OperationCardStep, OperationCardTemplate, parse_operation_library
from app.modules.techcards.project_cards import ProjectTechcard, TechcardValidationError, operation_key
from app.modules.references.technology import TerminalRecord
from app.workflows.techcard_build import enrich_terminal_norms


ROOT = Path(__file__).resolve().parents[2]
LIBRARY = json.loads((ROOT / "data" / "techcard-library.json").read_text(encoding="utf-8"))
FIXTURES = json.loads((Path(__file__).parent / "fixtures" / "current-etk.json").read_text(encoding="utf-8"))
CARDS = parse_operation_library(LIBRARY["templates"])
ERP_LIBRARY = json.loads((ROOT / "data" / "techcard-library-erp.json").read_text(encoding="utf-8"))


def test_welded_splice_tubes_have_their_own_sheet_suffixes():
    assert _suffix({"type": "insTut", "spliceWeld": True}) == "на сростки"
    assert _suffix({"type": "heatTut", "spliceWeld": True}) == "на сростках"
    assert _suffix({"type": "cutWireCrimp", "tin": True}) == "обжим + лужение"


def kit(name: str) -> dict:
    """A copy: tests edit the config they get, and FIXTURES is read once for the whole process."""
    return deepcopy(FIXTURES["files"][f"kit-{name}.json"]["payload"])


def build(name: str) -> dict:
    return build_etk(
        kit(name)["config"],
        CARDS,
    )


def terminal_records() -> tuple[TerminalRecord, ...]:
    return tuple(
        TerminalRecord(
            article=item["article"], step=item["step"], strip=item["strip"],
            l_plus=item["lPlus"], l_minus=item["lMinus"], applicator=item["applicator"],
            crimp_height=item["crimpHeight"], pull_force_min=item["pullForceMin"],
            pull_force_max=item["pullForceMax"], awg_from=item["awgFrom"],
            awg_to=item["awgTo"], mm2_from=item["mm2From"], mm2_to=item["mm2To"],
        )
        for item in FIXTURES["files"]["db.json"]["payload"]["terRecords"]
    )


def test_builds_all_current_supplymap_kits_with_cards_results_and_times():
    for name in ("720К.-КБ1", "720К.1.2-КБ1", "708К.2-КБ1", "708К.5-КБ1", "591К.5-КБ2", "729К.2-КБ1", "345К.2-КБ1"):
        document = build(name)
        expected = kit(name)["config"]["ops"]
        assert len(document["operations"]) == len(expected)
        assert all(item["result"] and item["time"] for item in document["operations"])
        missing = sum(item["card"] is None for item in document["operations"])
        # These kits come from configs saved before the pinout existed: «нет распиновки» (12.12) is the one more warning
        # they carry, and it is checked in test_etk_pinout_warning.
        assert len([text for text in document["warnings"] if "нет распиновки" not in text]) == missing
        # The splice of 708К.2 / 708К.5 hands on no countable quantity in its saved config: reported on the operation,
        # not defaulted (the document warnings stay equal to «Ручная сборка», which hands the batch on).
        unresolved = [item["code"] for item in document["operations"]
                      if any("количество результата не определено" in text for text in item.get("warnings", []))]
        assert unresolved == {"708К.2-КБ1": ["US_WELD"], "708К.5-КБ1": ["SDR_W_W"]}.get(name, [])
        assert document["output_version"] == 1


def test_720_etk_keeps_supplymap_codes_material_norms_times_and_final_product():
    document = build("720К.-КБ1")
    operations = document["operations"]
    assert [item["code"] for item in operations] == [
        "CUT_WIRE_auto", "PRS_TERMINAL_auto", "INS_terminal_1.00",
        "PRS_TERMINAL_auto", "INS_terminal_1.00",
    ]
    assert [item["norm"] for item in operations[0]["components"]] == ["175", "175"]
    assert operations[0]["fields"]["cutTolerance"] == "±3 мм"
    assert operations[0]["fields"]["lengthKd"] == "250мм"
    assert operations[2]["components"][0] == {
        "art": "Molex 39012140", "name": "Molex 39012140", "norm": "100", "unit": "Шт.",
    }
    assert operations[2]["time"][0]["norm"] == "233,33"
    assert operations[-1]["result_label"] == "Изделие"
    assert operations[-1]["result"][0]["name"] == kit("720К.-КБ1")["config"]["assemblyName"]


def test_720_etk_resolves_terminal_norms_from_current_supplymap_database():
    config = enrich_terminal_norms(kit("720К.-КБ1")["config"], terminal_records())
    document = build_etk(
        config, CARDS,
        technology_source={"schema_version": 14},
    )

    first_crimp, second_crimp = document["operations"][1], document["operations"][3]
    assert first_crimp["fields"]["applicator"] == "S10/M10/M19"
    assert first_crimp["fields"]["crimpHeight"] == "1,14 - 1,24"
    assert first_crimp["fields"]["pullForce"] == "156"
    assert all(item["found"] for item in first_crimp["fields"]["crimpBySection"])
    assert second_crimp["fields"]["applicator"] == "S10/M10/M19"
    assert document["source"]["technology_snapshot"] == {"schema_version": 14}
    assert not [warning for warning in document["warnings"] if "нормы терминала" in warning]


@pytest.mark.parametrize("exact_row", [False, True])
@pytest.mark.parametrize("article", ["SYM-001T-P0.6(N)", "JST SYM-001T-P0.6(N)"])
def test_jst_sym_reel_suffix_enriches_the_22_awg_etk_norm_without_changing_the_article(exact_row, article):
    base = TerminalRecord(
        article="SYM-001T-P0.6", applicator="S12", strip="3",
        awg_from="28", awg_to="22", crimp_height="24 AWG: 0,80–0,90; 22 AWG: 0,90–1,00",
        pull_force_min="24 AWG: 29,4; 22 AWG: 34,3",
    )
    records = [base]
    if exact_row:
        records.append(replace(base, article=article, crimp_height="22 AWG: 0,91–0,99"))
    config = {"ops": [{
        "type": "prsTerm", "opNum": "PRS_TERMINAL_auto", "side": "A",
        "ep": {"termArt": article, "termName": "Контакт SM"},
        "wires": [{"art": "UL1007 22 AWG", "qty": 1, "length": 100}],
    }]}
    original = deepcopy(config)
    enriched = enrich_terminal_norms(config, records)
    norm = enriched["ops"][0]["terminalNorm"]
    assert norm["crimpHeight"] == ("0,91–0,99" if exact_row else "0,90–1,00")
    assert norm["pullForce"] == "34,3"
    assert norm["bySection"][0]["found"] is True
    assert norm["bySection"][0]["strip"] == "3"
    assert enriched["ops"][0]["ep"]["termArt"] == article
    document = build_etk(enriched, CARDS)
    assert document["operations"][0]["fields"]["crimpHeight"] == norm["crimpHeight"]
    assert document["operations"][0]["fields"]["pullForce"] == "34,3"
    assert not [warning for warning in document["warnings"] if "нормы терминала" in warning]
    assert config == original
    assert enrich_terminal_norms(enriched, records) == enriched


def test_current_cut_and_crimp_fixture_includes_control_tolerances_and_materials():
    config = enrich_terminal_norms(kit("720К.1.2-КБ1")["config"], terminal_records())
    document = build_etk(config, CARDS)
    cut = document["operations"][0]

    assert [item["code"] for item in document["operations"]] == [
        "CUT_WIRE+1crimp", "INS_terminal_1.00", "PRS_TERMINAL_auto", "INS_terminal_1.00",
    ]
    assert cut["components"][-1] == {
        "art": "Molex 39000079", "name": "Molex 39000079", "norm": "1400", "unit": "Шт.",
    }
    assert all("обжатый терминал Molex 39000079" in item["name"] for item in cut["time"])
    assert cut["fields"]["strip"] == {"a": True, "b": False, "lenA": "3,00 - 3,50", "lenB": ""}
    assert len(cut["card"]["steps"]) == 12
    tolerances = {item["text"]: item["tolerance"] for item in cut["card"]["steps"]}
    assert next(value for text, value in tolerances.items() if "микрометром высоту опрессовки" in text) == f"{cut['fields']['crimpHeight']} мм"
    assert next(value for text, value in tolerances.items() if "Pull-test" in text).endswith(" Н")


def test_etk_surfaces_terminal_sections_missing_from_current_database():
    config = enrich_terminal_norms(kit("708К.5-КБ1")["config"], terminal_records())
    document = build_etk(config, CARDS)

    warnings = [warning for warning in document["warnings"] if "нормы терминала" in warning]
    assert any("16-02-0086" in warning for warning in warnings)
    assert any("T-DS1071-SC600" in warning for warning in warnings)
    resolved = next(
        operation for operation in document["operations"]
        if operation["components"] and operation["components"][0]["art"] == "Molex 43030-0001"
    )
    assert resolved["fields"]["applicator"] == "S8/M8"
    assert resolved["fields"]["crimpHeight"] == "0,91 - 1,09"


def test_build_resolves_a_former_side_template_by_code_and_tracks_pinout():
    config = kit("720К.-КБ1")["config"]
    config["ops"][2]["pins"] = ["1", "2"]
    assert config["ops"][2]["templateId"].endswith("-a")  # saved before 0192 merged the (A)/(B) templates
    document = build_etk(config, CARDS)
    operation = document["operations"][2]
    assert operation["template_id"] == "ins-terminal-1-00-монтаж-терминалов"
    assert operation["title"] == "INS_terminal_1.00 | Монтаж терминалов (А)"
    assert [item["pins"] for item in operation["fields"]["wires"]] == [[1], [2]]
    assert operation["fields"]["pinout"] is True


def test_connections_pair_both_ends_and_show_the_other_end_in_mounting_operations():
    config = deepcopy(kit("720К.-КБ1")["config"])
    plain = build_etk(config, CARDS)
    assert "connections" not in plain
    assert not any("links" in item["fields"] for item in plain["operations"])

    mounts = [index for index, op in enumerate(config["ops"]) if op.get("type") == "insTerm"]
    assert len(mounts) == 2
    config["ops"][mounts[0]]["epKey"], config["ops"][mounts[1]]["epKey"] = "А1", "В1"
    config["connections"] = [
        {"wire": "черный", "from": {"end": "А1", "conn": "XHP-2", "pin": 1}, "to": {"end": "В1", "conn": "XHP-2", "pin": "3"}},
        {"wire": "черный", "from": {"end": "А1", "pin": 2}, "to": {"end": "", "pin": 1}},
        "мусор",
    ]
    document = build_etk(config, CARDS)
    assert document["connections"] == [{
        "wire": "черный",
        "from": {"end": "А1", "conn": "XHP-2", "label": "", "pin": 1},
        "to": {"end": "В1", "conn": "XHP-2", "label": "", "pin": 3},
    }]
    side_a, side_b = (document["operations"][index]["fields"]["links"] for index in mounts)
    assert side_a == [{"pin": 1, "wire": "черный", "dir": "to", "peer": {"end": "В1", "conn": "XHP-2", "label": "", "pin": 3}}]
    assert side_b == [{"pin": 3, "wire": "черный", "dir": "from", "peer": {"end": "А1", "conn": "XHP-2", "label": "", "pin": 1}}]


def test_harness_links_the_source_connector_named_by_its_bom_name_not_a_phantom_node():
    ends = {"connArt": "SHR-06V-S-B", "connName": "Корпус SH 6"}
    config = {"ops": [
        {"type": "insTerm", "side": "A", "ep": ends, "wires": [{"art": "черный", "qty": 6}], "wireSources": [""]},
        {"type": "insTerm", "side": "B", "ep": ends, "wires": [{"art": "черный", "qty": 6}], "wireSources": ["Корпус SH 6"]},
    ]}
    topology = _topology(config)
    assert [node["id"] for node in topology["nodes"]] == ["SHR-06V-S-B", "SHR-06V-S-B (В)"]
    assert [(edge["from"], edge["to"], edge["count"]) for edge in topology["edges"]] == [("SHR-06V-S-B", "SHR-06V-S-B (В)", 6)]


def test_project_document_accepts_repeated_code_when_connectors_are_distinct():
    now = datetime.now(timezone.utc)
    card = ProjectTechcard.create(
        project="720К.", item_index="КБ1", product_name="Жгут",
        source_calculation="", deadline=None, now=now,
    )
    rebuilt = card.rebuild(build("720К.-КБ1"), now)
    assert rebuilt.document is not None
    assert len(rebuilt.document["operations"]) == 5


def test_missing_template_is_visible_in_the_built_project_snapshot():
    config = kit("720К.-КБ1")["config"]
    config["ops"][0].update(templateId="missing", opNum="NO_SUCH_CODE")
    document = build_etk(config, CARDS)
    assert document["operations"][0]["card"] is None
    assert "нет карточки" in document["warnings"][0]

    card = ProjectTechcard.create(
        project="P", item_index="I", product_name="N",
        source_calculation="", deadline=None, now=datetime.now(timezone.utc),
    ).rebuild(document, datetime.now(timezone.utc))
    assert card.document["warnings"] == document["warnings"]


def test_cut_and_crimp_operation_tracks_terminal_material_strip_and_applicator():
    config = {
        "assemblyName": "Жгут", "partQty": 100,
        "wires": [{"name": "Провод", "art": "ПВ3", "qty": 2, "length": 250}],
        "ops": [{
            "type": "cutWireCrimp", "templateId": "cut-wire-1crimp-автомат-резка-опрессовка",
            "opNum": "CUT_WIRE+1crimp", "side": "A", "tPrep": 60, "tOp": 2,
            "wires": [{"name": "Провод", "art": "ПВ3", "qty": 2, "length": 250}],
            "strip": {"a": True, "lenA": "3,5", "b": False, "lenB": ""},
            "ep": {"connArt": "XHP-2", "termArt": "SXH-001T-P0.6", "termName": "Терминал"},
            "terminalNorm": {"applicator": "A16"},
        }, {"type": "insTerm", "opNum": "INS_terminal", "side": "A", "ep": {"connArt": "XHP-2"}}],
    }
    operation = build_etk(config, CARDS)["operations"][0]

    assert operation["components"][-1] == {"art": "SXH-001T-P0.6", "name": "Терминал", "norm": "200", "unit": "Шт."}
    assert operation["fields"]["strip"]["lenA"] == "3,5"
    assert operation["fields"]["applicator"] == "A16"
    # SUPPLYMAP etkResult_: резка с обжимом отдаёт каждый провод отдельной строкой, количество = провода × партия.
    assert operation["result"] == [{"name": "ПВ3 250мм, обжатый терминал SXH-001T-P0.6", "norm": "200", "unit": "Шт."}]
    assert operation["time"] == [{"name": "ПВ3 250мм, обжатый терминал SXH-001T-P0.6", "norm": "6,67"}]
    # Комбинированная карта несёт и дефекты опрессовки, а не только резки и зачистки.
    defects = operation["card"]["defects"]
    assert "Подрезка жил:" in defects
    assert "Опрессовка — нарушение геометрии зоны обжатия жилы:" in defects
    assert "Несоответствие высоты опрессовки или усилия на разрыв:" in defects


def _both_sides_config(term_b: str) -> dict:
    """Generator «Обе стороны»: one CUT_WIRE+2crimp op with `ep` (А) and `epB` (В), no prsTerm — mountings follow."""
    wire = {"name": "Провод НВ4 0,2", "art": "НВ4 0,2", "qty": 4, "length": 160}
    return {
        "assemblyName": "Кабель USB", "partQty": 100, "wires": [dict(wire)],
        "ops": [{
            "type": "cutWireCrimp", "templateId": "cut-wire-2crimp-автомат-резка-опрессовка",
            "opNum": "CUT_WIRE+2crimp", "side": "A", "tPrep": 3600, "tOp": 4.8, "wires": [dict(wire)],
            "strip": {"a": True, "lenA": "2", "b": True, "lenB": "2"},
            "ep": {"connArt": "I-DS1071-SCB02X5", "termArt": "SXH-001T-P0.6N", "termName": "Контакт XH"},
            "epB": {"connArt": "I-DS1071-SCB02X5", "termArt": term_b, "termName": "Контакт"},
        }, *({"type": "insTerm", "opNum": "INS_terminal_2,54-6,3", "side": side, "wires": [dict(wire)], "wireSources": [""],
              "ep": {"connArt": "I-DS1071-SCB02X5", "termArt": "SXH-001T-P0.6N" if side == "A" else term_b}} for side in ("A", "B"))],
    }


def test_a_former_side_template_id_resolves_by_the_operation_code_and_the_side_is_in_the_title():
    """0192 merged the (A)/(B) templates into one per code: a saved config still naming a side's id gets the one
    template of its `opNum`, the ETK carries the merged id, and the side comes from the operation («(А)» / «(В)»)."""
    config = _both_sides_config("SXH-001T-P0.6N")
    config["ops"][1]["templateId"] = "ins-terminal-2-54-6-3-монтаж-терминалов-a"
    config["ops"][2]["templateId"] = "ins-terminal-2-54-6-3-монтаж-терминалов-b"
    legacy = build_etk(config, CARDS)
    config["ops"][1]["templateId"] = config["ops"][2]["templateId"] = "ins-terminal-2-54-6-3-монтаж-терминалов"
    current = build_etk(config, CARDS)

    mounts = [item for item in legacy["operations"] if item["type"] == "insTerm"]
    assert [(item["template_id"], item["title"]) for item in mounts] == [
        ("ins-terminal-2-54-6-3-монтаж-терминалов", "INS_terminal_2,54-6,3 | Монтаж терминалов (А)"),
        ("ins-terminal-2-54-6-3-монтаж-терминалов", "INS_terminal_2,54-6,3 | Монтаж терминалов (В)"),
    ]
    # Only the missing time norms of this hand-made config are reported (no tOp on the mountings).
    assert all(item["card"] for item in mounts) and [text for text in legacy["warnings"] if "нет распиновки" not in text] == [
        "Операция 2 (INS_terminal_2,54-6,3): не задана норма времени", "Операция 3 (INS_terminal_2,54-6,3): не задана норма времени"]
    assert legacy["operations"] == current["operations"]
    # an unknown id whose code has no template stays unresolved, as before
    config["ops"][1].update(templateId="gone-a", opNum="NO_SUCH_CODE")
    assert build_etk(config, CARDS)["operations"][1]["card"] is None


def test_cut_crimping_both_sides_carries_both_terminals_once_and_no_manual_crimp():
    records = (
        TerminalRecord(article="SXH-001T-P0.6N", applicator="S5/M5/A2", crimp_height="0,60 - 0,75", awg_from="28", awg_to="22"),
        TerminalRecord(article="SPH-002T-P0.5S", applicator="S7/A7", crimp_height="0,48 - 0,52", awg_from="28", awg_to="24"),
    )
    same = build_etk(enrich_terminal_norms(_both_sides_config("SXH-001T-P0.6N"), records), CARDS, operation_library_commit="x")
    cut = same["operations"][0]
    assert (cut["code"], cut["connector"]) == ("CUT_WIRE+2crimp", "обжим А и В")
    # Терминал обеих сторон один: строка комплектующих одна, на каждый конец — 4 провода × 2 конца × 100 = 800.
    assert [row for row in cut["components"] if row["unit"] == "Шт."] == [
        {"art": "SXH-001T-P0.6N", "name": "Контакт XH", "norm": "800", "unit": "Шт."}]
    assert cut["result"] == [{"name": "НВ4 0,2 160мм, обжатый терминал SXH-001T-P0.6N с двух сторон", "norm": "400", "unit": "Шт."}]
    assert cut["fields"]["applicator"] == "A2"
    assert cut["fields"]["strip"] == {"a": True, "b": True, "lenA": "2", "lenB": "2"}
    # Ручной опрессовки нет, монтаж в разъёмы терминалов не списывает: всего терминалов в ЭТК — 800, без двойного счёта.
    assert [operation["type"] for operation in same["operations"]] == ["cutWireCrimp", "insTerm", "insTerm"]
    terminals = sum(float(row["norm"].replace(",", ".")) for operation in same["operations"]
                    for row in operation["components"] if row["art"].startswith("SXH"))
    assert terminals == 800

    mixed = build_etk(enrich_terminal_norms(_both_sides_config("SPH-002T-P0.5S"), records), CARDS, operation_library_commit="x")
    cut = mixed["operations"][0]
    assert [(row["art"], row["norm"]) for row in cut["components"] if row["unit"] == "Шт."] == [
        ("SXH-001T-P0.6N", "400"), ("SPH-002T-P0.5S", "400")]
    assert cut["result"][0]["name"] == "НВ4 0,2 160мм, обжатый терминал SXH-001T-P0.6N (А) / SPH-002T-P0.5S (В)"
    # Два аппликатора на станке, высота обжима — по сторонам.
    assert cut["fields"]["applicator"] == "A2/A7"
    assert cut["fields"]["crimpHeight"] == "0,60 - 0,75 (А) / 0,48 - 0,52 (В)"
    assert _result_name(_both_sides_config("SPH-002T-P0.5S")["ops"][0], {}, "") == (
        "Провода нарезаны: НВ4 0,2 — 4 шт по 160 мм; обжаты терминалы SXH-001T-P0.6N (сторона А) и SPH-002T-P0.5S (сторона В)")


def test_cut_crimping_two_contacts_names_each_ends_crimp_spec_and_missing_norms():
    """Owner 12.10: the fitter must see which contact is end A / B and whose applicator, height and pull force it is."""
    records = (TerminalRecord(
        article="SXH-001T-P0.6N", applicator="S5/M5/A2", crimp_height="0,60 - 0,75", pull_force_min="9,8",
        pull_force_max="39,2", strip="2,5", awg_from="28", awg_to="22",
    ),)
    config = _both_sides_config("T-DS1071-SC600")
    config["ops"][0]["strip"] = {"a": True, "lenA": "", "b": True, "lenB": "3,5"}
    for wire in (config["wires"][0], config["ops"][0]["wires"][0]):
        wire.update(art="НВ4 0,2 белый")
    config["ops"][0]["wires"].append({**config["ops"][0]["wires"][0], "art": "НВ4 0,2 зелёный"})
    cut = build_etk(enrich_terminal_norms(config, records), CARDS, operation_library_commit="x")["operations"][0]

    assert cut["fields"]["crimpEnds"] == [
        {"ends": ["A"], "art": "SXH-001T-P0.6N", "name": "Контакт XH", "wire": "НВ4 0,2", "section": "24 AWG",
         "applicator": "A2", "crimpHeight": "0,60 - 0,75", "pullForce": "9,8 - 39,2", "strip": "2,5"},
        {"ends": ["B"], "art": "T-DS1071-SC600", "name": "Контакт", "wire": "НВ4 0,2", "section": "24 AWG",
         "applicator": "", "crimpHeight": "", "pullForce": "", "strip": "3,5"},
    ]
    # Шапка старого вида (шаг ход операции, допуски) — без «?»: нет нормы — «не задано».
    assert cut["fields"]["crimpHeight"] == "0,60 - 0,75 (А) / не задано (В)"

    same = build_etk(enrich_terminal_norms(_both_sides_config("SXH-001T-P0.6N"), records), CARDS, operation_library_commit="x")
    assert [(item["ends"], item["art"], item["strip"]) for item in same["operations"][0]["fields"]["crimpEnds"]] == [
        (["A", "B"], "SXH-001T-P0.6N", "2")]
    # Без снимка БД.ТЕР норм нет — и строк спецификации нет (выданные ЭТК показываются как были).
    plain = build_etk(_both_sides_config("SXH-001T-P0.6N"), CARDS, operation_library_commit="x")
    assert "crimpEnds" not in plain["operations"][0]["fields"]


def _one_side_cut(term: str, wire_art: str) -> dict:
    config = _both_sides_config(term)
    config["ops"][0].pop("epB")
    config["ops"][0].update(opNum="CUT_WIRE+1crimp", templateId="cut-wire-1crimp-автомат-резка-опрессовка")
    config["ops"][0]["ep"]["termArt"] = term
    for wire in (config["wires"][0], config["ops"][0]["wires"][0]):
        wire.update(art=wire_art, name=f"Провод {wire_art}")
    return config


SYM_RECORDS = (
    TerminalRecord(article="SYM-001T-P0.6", maker="JST", applicator="S11/M11/A7", awg_from="28", awg_to="22",
                   crimp_height="28 AWG: 0,76 - 0,80\n22 AWG: 0,90 - 1,00", pull_force_min="28 AWG: 9,8\n22 AWG: 34,3"),
    TerminalRecord(article="J-1", maker="JST", awg_from="20", awg_to="20", crimp_height="20 AWG: 1,0",
                   pull_force_min="20 AWG: 63,7"),
)
CALCULATED_HEIGHT = "расчётная: вне диапазона производителя, от 22 AWG +10 % — подтвердить на пробных образцах"


def test_wire_thicker_than_the_maker_table_gets_a_calculated_norm_said_in_the_card_and_the_warning():
    """Owner 10.12.2026 (713К.4 КБ1): 0,5 мм² on SYM-001T-P0.6 whose table ends at 22 AWG — the nearest section +10 %,
    pull-off as other JST contacts carry for 20 AWG; the card says it is calculated, the warning no longer says «не задано»."""
    etk = build_etk(enrich_terminal_norms(_one_side_cut("SYM-001T-P0.6", "НВ4 0,5"), SYM_RECORDS), CARDS,
                    operation_library_commit="x")
    cut = etk["operations"][0]
    assert cut["fields"]["crimpEnds"] == [
        {"ends": ["A"], "art": "SYM-001T-P0.6", "name": "Контакт XH", "wire": "НВ4 0,5", "section": "0,5 мм² (20 AWG)",
         "applicator": "A7", "crimpHeight": "0,99–1,10", "pullForce": "63,7", "strip": "2",
         "crimpHeightNote": CALCULATED_HEIGHT, "pullForceNote": "по сечению, как у других контактов JST"}]
    tolerances = {step["text"].split(":")[0]: step["tolerance"] for step in cut["card"]["steps"]}
    assert tolerances["ИНСТРУМЕНТАЛЬНЫЙ КОНТРОЛЬ ГЕОМЕТРИИ"] == f"0,99–1,10 мм ({CALCULATED_HEIGHT})"
    assert tolerances["КОНТРОЛЬ МЕХАНИЧЕСКОЙ ПРОЧНОСТИ"] == "63,7 Н (по сечению, как у других контактов JST)"
    assert etk["warnings"][0] == (
        "Операция 1 (CUT_WIRE+1crimp): норма терминала SYM-001T-P0.6 для 0,5 мм² (20 AWG) расчётная, вне диапазона "
        "производителя — высота обжима от 22 AWG +10 %, отрыв по сечению, как у других контактов JST; "
        "подтвердить на пробных образцах")
    assert not any("не задано" in text or "нет нормы терминала" in text for text in etk["warnings"])


def test_calculated_height_is_named_in_a_height_step_with_its_own_tolerance():
    """A production card (713К.4, rehearsal #1382) says «Высота обжима жилы — по ДИ контакта» with a fixed tolerance:
    the calculated height goes into that step's text once; a card without a calculated section keeps its text."""
    step = OperationCardStep("14", "Контроль", "Высота обжима жилы — по ДИ контакта.", "по ДИ")
    cards = [replace(card, steps=(step, replace(step, number="15"))) if card.source_id == "cut-wire-1crimp-автомат-резка-опрессовка"
             else card for card in CARDS]
    etk = build_etk(enrich_terminal_norms(_one_side_cut("SYM-001T-P0.6", "НВ4 0,5"), SYM_RECORDS), cards,
                    operation_library_commit="x")
    steps = etk["operations"][0]["card"]["steps"]
    # The sheet spells «ДИ» out (etk_wording, 12.12).
    assert [(item["text"], item["tolerance"]) for item in steps] == [
        (f"Высота обжима жилы — по документации изготовителя контакта. 0,5 мм² (20 AWG): 0,99–1,10 мм — {CALCULATED_HEIGHT}.",
         "по документации изготовителя"),
        ("Высота обжима жилы — по документации изготовителя контакта.", "по документации изготовителя")]
    plain = build_etk(enrich_terminal_norms(_one_side_cut("SYM-001T-P0.6", "НВ4 0,05"), SYM_RECORDS), cards,
                      operation_library_commit="x")
    assert plain["operations"][0]["card"]["steps"][0]["text"] == "Высота обжима жилы — по документации изготовителя контакта."


def test_a_workshop_map_that_puts_the_wire_on_a_table_row_gives_the_makers_norm_not_a_calculated_one():
    """Review #1382: the section is resolved once (workshop ГОСТ → AWG map first); 0,5 мм² mapped to 22 AWG is on the
    table — the maker's 0,90 - 1,00, no note, no «расчётная» warning. Without the map it is 20 AWG — calculated."""
    config = _one_side_cut("SYM-001T-P0.6", "НВ4 0,5")
    mapped = build_etk(enrich_terminal_norms(config, SYM_RECORDS, {"0.5": 22}), CARDS, operation_library_commit="x")
    [entry] = mapped["operations"][0]["fields"]["crimpEnds"]
    assert (entry["section"], entry["crimpHeight"], entry["pullForce"]) == ("0,5 мм² (22 AWG)", "0,90 - 1,00", "34,3")
    assert not {"crimpHeightNote", "pullForceNote"} & set(entry)
    assert not any("расчётная" in text or "нет нормы терминала" in text for text in mapped["warnings"])
    plain = build_etk(enrich_terminal_norms(config, SYM_RECORDS), CARDS, operation_library_commit="x")
    [entry] = plain["operations"][0]["fields"]["crimpEnds"]
    assert (entry["section"], entry["crimpHeight"], entry["crimpHeightNote"]) == ("0,5 мм² (20 AWG)", "0,99–1,10", CALCULATED_HEIGHT)


def test_wire_thinner_than_the_maker_table_keeps_the_missing_norm_warning():
    """No owner rule for a thinner wire: «нет нормы терминала …» and an empty height, as before; no calculated keys."""
    etk = build_etk(enrich_terminal_norms(_one_side_cut("SYM-001T-P0.6", "НВ4 0,05"), SYM_RECORDS), CARDS,
                    operation_library_commit="x")
    cut = etk["operations"][0]
    [entry] = cut["fields"]["crimpEnds"]
    assert (entry["section"], entry["crimpHeight"]) == ("30 AWG", "")
    assert not {"crimpHeightNote", "pullForceNote"} & set(entry)
    assert etk["warnings"][0] == "Операция 1 (CUT_WIRE+1crimp): нет нормы терминала SYM-001T-P0.6 для 30 AWG"


def test_one_side_cut_crimp_ignores_side_b_norms_and_keeps_its_etk():
    """An op without `epB` (old configs, «Сторона А/В») builds exactly as before even if a stray `terminalNormB` sits on it."""
    config = _both_sides_config("SXH-001T-P0.6N")
    config["ops"][0].pop("epB")
    config["ops"][0]["opNum"] = "CUT_WIRE+1crimp"
    config["ops"][0]["templateId"] = "cut-wire-1crimp-автомат-резка-опрессовка"
    before = build_etk(deepcopy(config), CARDS, operation_library_commit="x")
    config["ops"][0]["terminalNormB"] = {"applicator": "A9", "crimpHeight": "1"}
    assert build_etk(config, CARDS, operation_library_commit="x")["operations"] == before["operations"]
    cut = before["operations"][0]
    assert cut["connector"] == "обжим"
    assert [row["norm"] for row in cut["components"] if row["unit"] == "Шт."] == ["400"]
    assert cut["result"][0]["name"] == "НВ4 0,2 160мм, обжатый терминал SXH-001T-P0.6N (сторона А)"  # side В is mounted apart


def test_drawing_cut_length_with_end_allowances_reaches_the_etk_unchanged():
    """Owner 06.10: the TECHMAP-GRAPHER end corrections are the contact allowance. The generator passes the export's
    cut_mm as the wire length (measure mode «длина реза», no L+/L− on top), and the ETK cuts exactly that."""
    from app.modules.techcards.grapher_import import read_export
    from . import grapher_fixture as fx

    wire_view = read_export(json.dumps(fx.snapshot()).encode(), "snapshot.json")["harnesses"][0]["wires"][0]
    assert (wire_view["length_mm"], wire_view["correction_from_mm"], wire_view["correction_to_mm"]) == (300, 8, 4)
    wire = {"name": "ПВАМ 0,35", "art": "ПВАМ 0,35", "qty": 1, "length": wire_view["cut_mm"]}
    config = {"assemblyName": "Жгут", "partQty": 1, "wires": [wire],
              "ops": [{"type": "cutWire", "opNum": "CUT_WIRE_auto", "wires": [wire]}]}
    operation = build_etk(config, CARDS)["operations"][0]
    assert operation["result"][0]["name"].startswith("ПВАМ 0,35 312мм")


def test_splice_topology_and_strip_cable_do_not_advance_main_chain():
    config = {
        "assemblyName": "Жгут", "partQty": 1,
        "wires": [{"name": "Провод", "art": "ПВ3", "qty": 2, "length": 300}],
        "ops": [
            {"type": "cutWire", "opNum": "CUT_WIRE_auto", "wires": [{"name": "Провод", "art": "ПВ3", "qty": 2, "length": 300}]},
            {"type": "stripCable", "opNum": "STRIP_WIRE", "tutCount": 2},
            {"type": "splice", "opNum": "US_WELD", "units": 1},
            {"type": "insTerm", "opNum": "INS_terminal_2.00", "side": "A", "ep": {"connArt": "XHP-2"}, "wires": [{"name": "Провод", "art": "ПВ3", "qty": 2, "length": 300}], "wireSources": [""]},
            {"type": "insTerm", "opNum": "INS_terminal_2.00", "side": "B", "ep": {"connArt": "PHR-2"}, "wires": [{"name": "Провод", "art": "ПВ3", "qty": 2, "length": 300}], "wireSources": [""]},
        ],
    }
    document = build_etk(config, CARDS)

    assert document["operations"][1]["result"][0]["name"].endswith("; концы разделаны")
    assert any(node.get("kind") == "splice" for node in document["topology"]["nodes"])
    assert sum(edge["count"] for edge in document["topology"]["edges"]) == 4


def test_issue_rejects_cut_operations_without_wire_length():
    config = {"wires": [{"art": "ПВ3", "length": 0}], "ops": [{"type": "cutWire", "opNum": "CUT_WIRE"}]}
    now = datetime.now(timezone.utc)
    document = build_etk(config, CARDS)
    card = ProjectTechcard.create(
        project="P", item_index="КБ1", product_name="Жгут",
        source_calculation="", deadline=None, now=now,
    ).rebuild(document, now)
    with pytest.raises(TechcardValidationError, match="Не указана длина резки"):
        card.issue(now)


def test_folded_wire_resolves_crimp_norm_for_doubled_section():
    records = (TerminalRecord(
        article="TEST-24", applicator="A-24", crimp_height="0,80 - 0,90",
        awg_from="24", awg_to="24",
    ),)

    def norm(fold: bool) -> dict:
        config = {"ops": [{
            "type": "prsTerm",
            "ep": {"termArt": "TEST-24", "fold": fold},
            "wires": [{"art": "МГТФ 0,12 мм²"}],
        }]}
        return enrich_terminal_norms(config, records)["ops"][0]["terminalNorm"]

    folded = norm(True)
    assert folded["bySection"][0]["section"] == "0,24 мм² (24 AWG)"
    assert folded["bySection"][0]["found"] is True
    assert folded["crimpHeight"] == "0,80 - 0,90"
    plain = norm(False)
    assert plain["bySection"][0]["section"] == "0,12 мм² (26 AWG)"
    assert plain["bySection"][0]["found"] is False


def test_workshop_gost_awg_map_picks_crimp_row_but_1mm2_crimp_override_wins():
    records = (
        TerminalRecord(article="TEST-22", crimp_height="0,84 - 0,89", awg_from="22", awg_to="22"),
        TerminalRecord(article="TEST-18", crimp_height="1,10 - 1,20", awg_from="18", awg_to="18"),
    )

    def section(article: str, wire: str, gost_awg: dict[str, int] | None) -> dict:
        config = {"ops": [{"type": "prsTerm", "ep": {"termArt": article}, "wires": [{"art": wire}]}]}
        return enrich_terminal_norms(config, records, gost_awg)["ops"][0]["terminalNorm"]["bySection"][0]

    assert section("TEST-22", "ПВАМ 0,5", None)["found"] is False
    mapped = section("TEST-22", "ПВАМ 0,5", {"0.5": 22})
    assert mapped["section"] == "0,5 мм² (22 AWG)"
    assert mapped["crimpHeight"] == "0,84 - 0,89"
    overridden = section("TEST-18", "ПВ-3 1,0 мм²", {"1": 17})
    assert overridden["section"] == "1 мм² (18 AWG)"
    assert overridden["found"] is True


def test_coax_strip_carries_side_dimensions_for_the_sketch():
    # SUPPLYMAP TcBuild.gs etkFields_ f.coax — the data etkDrawCoax_ draws the strip steps from.
    config = {"mode": "coax", "coax": {
        "cableArt": "RG-174", "sideA": {"article": "SMA-M", "l1": "3", "l2": "5", "l3": "9", "d1": "0,5"},
        "sideB": {"article": "BNC-F", "l1": "4"},
    }, "ops": [{"type": "coaxStrip", "side": "A"}, {"type": "coaxStrip", "side": "B"}]}
    operations = build_etk(config, CARDS)["operations"]

    assert operations[0]["fields"]["coax"] == {
        "cable": "RG-174", "connector": "SMA-M", "d1": "0,5", "d2": "", "d3": "",
        "l1": "3", "l2": "5", "l3": "9", "lPlus": "", "lMinus": "",
    }
    assert operations[1]["fields"]["coax"]["connector"] == "BNC-F"


def _coax_cut_strip(machine: dict | None, strip_sides: list[str], code: str = "CUT_COAX+2strip") -> dict:
    card = next(card for card in CARDS if card.code == code)
    op = {"type": "coaxCut", "opKey": "coaxCutStrip", "templateId": card.source_id, "stripSides": strip_sides}
    if machine:
        op["machine"] = machine
    config = {"mode": "coax", "partQty": 1, "coax": {
        "cableArt": "RG-316", "sideA": {"article": "MMCX-male", "l1": "1,8", "l2": "4,5", "l3": "10"},
        "sideB": {"article": "N-male", "l1": "3", "l2": "6", "l3": "9"},
    }, "ops": [op]}
    return build_etk(config, CARDS)["operations"][0]


def _equipment(operation: dict) -> list[tuple[str, str, str]]:
    return [(tool["number"], tool["name"].split(" | ")[0], tool["inventory_number"])
            for tool in operation["card"]["tooling"] if tool["section"] == "Оборудование"]


SMALL = {"model": "BZW-886+Q2", "inventory": "ОБ.094", "name": "Станок резки провода с роторной зачисткой мал."}
BIG = {"model": "BZW-50X", "inventory": "ОБ.095", "name": "Станок резки провода с роторной зачисткой больш."}


def test_coax_cut_with_stripping_keeps_only_the_chosen_rotary_machine():
    # Owner 14.10: the card lists both rotary machines; the ETK names the one the technologist chose.
    assert [model for _, model, _ in _equipment(_coax_cut_strip(None, ["A", "B"]))] == ["BZW-886+Q2", "BZW-50X"]
    assert _equipment(_coax_cut_strip(SMALL, ["A", "B"])) == [("1", "BZW-886+Q2", "ОБ.094")]
    assert _equipment(_coax_cut_strip(BIG, ["A"], "CUT_COAX+1strip")) == [("1", "BZW-50X", "ОБ.095")]


def test_a_cable_cut_on_the_rotor_keeps_the_machine_chosen_by_cable_dia():
    # 08.12: any cable cut with stripping on CUT_COAX+…strip (LAN Cat5e, 663К.2) — the generator picks the machine by Ø.
    card = next(card for card in CARDS if card.code == "CUT_COAX+2strip")

    def cut(machine: dict | None) -> dict:
        op = {"type": "cutWireStrip", "opKey": "cutWire", "templateId": card.source_id, "wireIdxs": [0],
              "strip": {"a": True, "lenA": "30", "b": True, "lenB": "30"}, **({"machine": machine} if machine else {})}
        config = {"partQty": 1, "wires": [{"name": "ParLan U/UTP Cat5e 4x2x0,60", "qty": 1, "length": 1000}], "ops": [op]}
        return build_etk(config, CARDS)["operations"][0]

    assert [model for _, model, _ in _equipment(cut(None))] == ["BZW-886+Q2", "BZW-50X"]  # Ø unknown — both stay
    assert _equipment(cut(BIG)) == [("1", "BZW-50X", "ОБ.095")]
    assert cut(SMALL)["fields"]["machine"] == SMALL


def test_coax_cut_with_stripping_carries_both_ends_for_the_sketch():
    both = _coax_cut_strip(SMALL, ["A", "B"])
    assert both["fields"]["coax"]["connector"] == "MMCX-male" and both["fields"]["coax"]["l3"] == "10"
    assert both["fields"]["coaxB"]["connector"] == "N-male" and both["fields"]["coaxB"]["l3"] == "9"
    assert both["semis"] == []
    one = _coax_cut_strip(SMALL, ["A"], "CUT_COAX+1strip")
    assert "coaxB" not in one["fields"]


def test_machine_tooling_puts_the_chosen_machine_in_place_of_a_card_that_lacks_it():
    from app.modules.techcards.etk_builder import _machine_tooling

    def row(section: str, number: str, name: str, inventory: str = "") -> dict:
        return {"section": section, "number": number, "name": name, "inventory_number": inventory, "program": "-",
                "parameters": "", "norm": "", "unit": ""}

    tooling = [row("Инструмент", "1", "Линейка"), row("Оборудование", "1", "BZW-50X | Станок резки провода с роторной зачисткой больш.", "ОБ.095"),
               row("Оборудование", "2", "Термофен")]
    result = _machine_tooling(tooling, SMALL)
    assert [(tool["section"], tool["number"], tool["name"], tool["inventory_number"]) for tool in result] == [
        ("Инструмент", "1", "Линейка", ""),
        ("Оборудование", "1", "BZW-886+Q2 | Станок резки провода с роторной зачисткой мал.", "ОБ.094"),
        ("Оборудование", "2", "Термофен", ""),
    ]
    no_rotary = _machine_tooling([row("Инструмент", "1", "Линейка")], BIG)
    assert [tool["name"] for tool in no_rotary] == ["Линейка", "BZW-50X | Станок резки провода с роторной зачисткой больш."]


def test_720_result_and_input_carry_quantities_like_supplymap_etk_result():
    """SUPPLYMAP etkResult_/etkSemis_: сторона B опрессовки отдаёт одну заготовку на изделие, её норма = партия."""
    config = kit("720К.-КБ1")["config"]
    batch = str(config["partQty"])
    operations = build("720К.-КБ1")["operations"]
    side_b = operations[3]
    assert side_b["code"] == "PRS_TERMINAL_auto" and side_b["side"] == "B"
    assert [row["norm"] for row in side_b["result"]] == [batch]
    assert [row["norm"] for row in operations[4]["semis"]] == [batch]
    assert all(row["norm"] for item in operations for row in item["result"] + item["semis"])
    # Время одной строкой — время операции на партию, без повтора наименования в интерфейсе.
    assert side_b["time"][0]["name"] == side_b["result"][0]["name"]


def test_combined_marking_and_coax_cards_add_their_transition_defects():
    from app.modules.techcards.etk_builder import _combined_defects

    by_code = {}
    for card in CARDS:
        by_code.setdefault(card.code, card)
    marking = _combined_defects("CUT_WIRE+1strip+1mark", by_code["CUT_WIRE+1strip+1mark"].defects, by_code)
    assert marking.endswith("Маркировка:\nпропуск/неверная маркировка; нечитаемый текст; смещение; прожог ТУТ-бирки.")
    coax = _combined_defects("CUT_COAX+1strip", by_code["CUT_COAX+1strip"].defects, by_code)
    assert "Разделка коаксиала — " in coax
    plain = by_code["CUT_WIRE_auto"].defects
    assert _combined_defects("CUT_WIRE_auto", plain, by_code) == plain.rstrip()


def test_combined_card_states_the_sto_criteria_line_once_at_the_end():
    from app.modules.techcards.etk_builder import _combined_defects

    tail = "Критерии, метод контроля и действие — по СТО ФРАК-001-2026, ред. 3; при расхождении приоритет у КД и ДИ изготовителя."
    by_code = {card.code: card for card in CARDS}
    cut = "ТИПОВЫЕ ДЕФЕКТЫ — по СТО ФРАК-001-2026, ред. 3, разд. 4.1 «Резка»:\n1. Критические — не допускаются:\n4.1.1 Длина вне допуска.\n" + tail
    crimp = "ТИПОВЫЕ ДЕФЕКТЫ — по СТО ФРАК-001-2026, ред. 3, разд. 4.3:\n1. Критические — не допускаются:\n4.3.1 Матрица не та.\n" + tail
    by_code["PRS_TERMINAL_auto"] = replace(by_code["PRS_TERMINAL_auto"], defects=crimp)
    combined = _combined_defects("CUT_WIRE+1crimp", cut, by_code)
    assert combined.count("Критерии, метод контроля") == 1
    assert combined.endswith(tail)
    assert "Опрессовка — критические — не допускаются:\n4.3.1 Матрица не та." in combined


def test_cut_crimp_and_tin_uses_the_erp_template_with_tin_defects_and_the_machine_applicator():
    cards = CARDS + parse_operation_library(ERP_LIBRARY["templates"])
    wire = {"name": "Силиконовый 28AWG черный", "art": "ПВ28", "qty": 2, "length": 100}
    config = {
        "assemblyName": "Кабельная сборка", "partQty": 50, "wires": [wire],
        "ops": [{
            "type": "cutWireCrimp", "templateId": "cut-wire-1crimp-tin-автомат-резка-опрессовка-лужение",
            "opNum": "CUT_WIRE+1crimp+tin", "side": "A", "tin": True, "tPrep": 60, "tOp": 4, "wires": [wire],
            "strip": {"a": True, "lenA": "1,2", "b": True, "lenB": "3"},
            "ep": {"connArt": "SHR-02V-S-B", "termArt": "SSH-003T-P0.2-H", "termName": "Терминал"},
            "terminalNorm": {"applicator": "S9/M1/A19"},
        }, {"type": "insTerm", "opNum": "INS_terminal", "side": "A", "ep": {"connArt": "SHR-02V-S-B"}}],
    }
    operation = build_etk(config, cards)["operations"][0]

    assert operation["card"]["name"] == "Автомат резка + опрессовка + лужение"
    assert operation["result"][0]["name"] == "ПВ28 100мм, обжатый терминал SSH-003T-P0.2-H, другой конец облужен"
    assert operation["time"][0]["name"] == operation["result"][0]["name"]
    # Станку нужен аппликатор автомата, а не ручные S9/M1 из того же списка БД.ТЕР.
    machine = [tool for tool in operation["card"]["tooling"] if tool["section"] == "Оборудование"]
    assert [(tool["inventory_number"], tool["program"]) for tool in machine] == [("ОБ.098", "A19")]
    assert operation["fields"]["applicator"] == "A19"
    defects = operation["card"]["defects"]
    assert "Подрезка жил:" in defects
    assert "Опрессовка — " in defects
    assert "Лужение — " in defects
    assert operation["fields"]["strip"] == {"a": True, "b": True, "lenA": "1,2", "lenB": "3"}
    assert operation["fields"]["cutTolerance"] == "±3 мм"


def _crimp_tin_config(op_strip: dict, **config: object) -> dict:
    wire = {"name": "Силиконовый 28AWG черный", "art": "ПВ28", "qty": 2, "length": 104}
    return {
        "assemblyName": "Кабельная сборка", "partQty": 50, "wires": [wire], **config,
        "ops": [{
            "type": "cutWireCrimp", "opNum": "CUT_WIRE+1crimp+tin", "side": "A", "tin": True, "wires": [wire],
            "strip": op_strip, "ep": {"connArt": "SHR-02V-S-B", "termArt": "SSH-003T-P0.2-H"},
        }],
    }


def test_jacketed_cable_strip_carries_the_core_strip_for_the_cut_and_the_connector_strip():
    # Владелец 15.10: «разделка есть, но жилы не зачищаются» — у кабеля в оболочке оболочка (lenA/lenB) и жилы (coreA/coreB).
    wire = {"name": "UL2575 26AWG", "art": "UL2575 26AWG", "qty": 1, "length": 400}
    rotor = {"a": True, "lenA": "20", "b": True, "lenB": "20", "coreA": "3.5", "coreB": ""}
    by_hand = {"a": True, "lenA": "20", "b": False, "lenB": "", "coreA": "3.5"}
    config = {"assemblyName": "Кабель", "partQty": 50, "wires": [wire], "ops": [
        {"type": "cutWireStrip", "opNum": "CUT_COAX+2strip", "wires": [wire], "strip": rotor},
        {"type": "stripCable", "opNum": "STRIP_CABLE", "side": "A", "tutCount": 1, "strip": by_hand},
        {"type": "cutWireStrip", "opNum": "CUT_WIRE+2strip", "wires": [wire], "strip": {"a": True, "lenA": "5", "b": True, "lenB": "5"}},
    ]}
    ops = build_etk(config, CARDS, operation_library_commit="x")["operations"]
    assert ops[0]["fields"]["strip"] == {"a": True, "b": True, "lenA": "20", "lenB": "20", "coreA": "3.5", "coreB": ""}
    assert ops[1]["fields"]["strip"] == {"a": True, "b": False, "lenA": "20", "lenB": "", "coreA": "3.5"}
    # Одиночный провод — без жил, как раньше.
    assert ops[2]["fields"]["strip"] == {"a": True, "b": True, "lenA": "5", "lenB": "5"}


def test_coax_strip_carries_the_braid_length_of_each_end():
    # Генератор G4 (17.12): коаксиал под пайку на роторе — оболочка, оплётка и диэлектрик; пустое — не задано.
    wire = {"name": "РК 50-2-11", "art": "РК 50-2-11", "qty": 6, "length": 500}
    strip = {"a": True, "lenA": "15", "b": True, "lenB": "", "braidA": "8", "coreA": "3", "braidB": "", "coreB": "3"}
    config = {"assemblyName": "Кабель", "partQty": 2, "wires": [wire], "ops": [
        {"type": "cutWireStrip", "opNum": "CUT_COAX+2strip", "wires": [wire], "strip": strip}]}
    ops = build_etk(config, CARDS, operation_library_commit="x")["operations"]
    assert ops[0]["fields"]["strip"] == strip


def test_usb_core_strip_of_776k_kb2_reaches_the_etk_per_end():
    # 776К. КБ2 (владелец 26.10): зачистка жил USB-кабеля под пайку 3–4 мм — своя операция у каждого конца, длина в её поле strip.
    wire = {"name": "CCCU-4G", "art": "CCCU-4G", "qty": 1, "length": 100}
    config = {"assemblyName": "Кабельная сборка USB-AM to MicroUSB-m 100mm", "partQty": 10, "wires": [wire], "ops": [
        {"type": "cutWireStrip", "opNum": "CUT_COAX+2strip", "wires": [wire], "strip": {"a": True, "lenA": "15", "b": True, "lenB": "10"}},
        {"type": "stripCable", "opNum": "STRIP_CABLE_usb_2.0", "side": "A", "tutCount": 4,
         "strip": {"a": True, "lenA": "", "b": False, "lenB": "", "coreA": "3–4"}},
        {"type": "stripCable", "opNum": "STRIP_CABLE_usb_2.0", "side": "B", "tutCount": 4,
         "strip": {"a": False, "lenA": "", "b": True, "lenB": "", "coreB": "3–4"}},
    ]}
    ops = build_etk(config, CARDS, operation_library_commit="x")["operations"]
    assert ops[0]["fields"]["strip"] == {"a": True, "b": True, "lenA": "15", "lenB": "10"}
    assert ops[1]["fields"]["strip"] == {"a": True, "b": False, "lenA": "", "lenB": "", "coreA": "3–4"}
    assert ops[2]["fields"]["strip"] == {"a": False, "b": True, "lenA": "", "lenB": "", "coreB": "3–4"}


def test_shield_choice_of_a_multicore_cable_reaches_its_twist_operation():
    # 10.12.2026 (713К.4, B05): экран многожильного кабеля — изолировать, на корпус или на контакт; выбор в распиновке
    # генератора, строка «Экран» в параметрах операции. Без выбора (старые карты) — поля нет.
    wire = {"name": "LiYCY 4x0,5", "art": "LiYCY 4x0,5", "qty": 1, "length": 300, "cores": 4,
            "coreColors": ["белый", "коричневый", "зелёный", "белый/синий"]}
    config = {"assemblyName": "Кабель", "partQty": 20, "wires": [wire], "ops": [
        {"type": "cutWireStrip", "opNum": "CUT_COAX+2strip", "wires": [wire], "strip": {"a": True, "lenA": "20", "b": True, "lenB": "20"}},
        {"type": "stripCable", "opNum": "STRIP_CABLE_sheld", "side": "A", "tutCount": 1, "shieldNote": " скрутить в вывод, на корпус "},
        {"type": "stripCable", "opNum": "STRIP_CABLE_sheld", "side": "B", "tutCount": 1},
    ]}
    ops = build_etk(config, CARDS, operation_library_commit="x")["operations"]
    assert ops[1]["fields"]["shield"] == {"note": "скрутить в вывод, на корпус"}
    assert "shield" not in ops[2]["fields"]
    assert "shield" not in ops[0]["fields"]


def test_multicore_rotor_cut_without_its_card_is_said_in_the_document():
    # Review of #1369 (713К.4 B06): the generator asks for CUT_CABLE+2strip (`cardWant`); the library has none, the coax
    # card stands in — a build warning in the ETK (sheet and print), not only a note in the generator's PF scheme.
    wire = {"name": "LiYCY 4x0,5", "art": "LiYCY 4x0,5", "qty": 1, "length": 300, "cores": 4}
    cut = {"type": "cutWireStrip", "opNum": "CUT_COAX+2strip", "wires": [wire], "strip": {"a": True, "lenA": "20", "b": True, "lenB": "20"}}
    config = {"assemblyName": "Кабель", "partQty": 20, "wires": [wire], "ops": [{**cut, "cardWant": "CUT_CABLE+2strip"}]}
    warnings = build_etk(config, CARDS, operation_library_commit="x")["warnings"]
    assert "Кабель 1: карты резки многожильного кабеля с разделкой нет — в ЭТК показана карта резки коаксиального кабеля" in warnings
    assert sum("многожильного" in item for item in warnings) == 1
    # a card built before 10.12 (no `cardWant`) — the same document as before
    assert not any("многожильного" in item for item in build_etk({**config, "ops": [cut]}, CARDS, operation_library_commit="x")["warnings"])


def _cable_warnings(config: dict) -> list[str]:
    return [item for item in build_etk(config, CARDS, operation_library_commit="x")["warnings"] if "многожильного" in item]


def test_multicore_rotor_cut_warning_without_cores_and_with_a_card_picked_by_hand():
    # Review of #1369, round 2: one rule with the generator's «Проверка». RJ configs carry no `cores` — the warning stays;
    # a card the technologist picked by hand that is not a coax card — no «показана карта резки коаксиального кабеля».
    lan = {"name": "FTP 4x2x0,5", "art": "FTP 4x2x0,5", "qty": 1, "length": 300}
    cut = {"type": "cutWireStrip", "opNum": "CUT_COAX+2strip", "wires": [lan], "cardWant": "CUT_CABLE+2strip",
           "strip": {"a": True, "lenA": "20", "b": True, "lenB": "20"}}
    config = {"assemblyName": "Кабель", "partQty": 20, "wires": [lan], "ops": [cut]}
    assert _cable_warnings(config) == [f"Кабель 1: {CABLE_CUT_CARD_WARNING}"]
    by_hand = {**config, "ops": [{**cut, "opNum": "CUT_WIRE+2strip"}]}
    assert _cable_warnings(by_hand) == []


def test_shield_to_the_case_is_a_row_of_the_connection_table():
    # Review of #1369 (B05): «экран → корпус А1» — the fitter sees it in the connection table; the row has the case end
    # only (no contact number is made up). Cards without `caseLinks` (all built before 10.12) keep their table.
    wire = {"name": "LiYCY 4x0,5", "art": "LiYCY 4x0,5", "qty": 1, "length": 300, "cores": 4}
    end = lambda key, pin: {"end": key, "conn": "XHP-4", "label": "", "pin": pin}  # noqa: E731
    config = {"assemblyName": "Кабель", "partQty": 20, "wires": [wire], "ops": [
        {"type": "cutWireStrip", "opNum": "CUT_COAX+2strip", "wires": [wire], "strip": {"a": True, "lenA": "20", "b": True, "lenB": "20"}}],
        "connections": [{"wire": "LiYCY 4x0,5 · белый", "from": end("А1", 1), "to": end("В1", 1), "wirePos": 0, "unit": 0}]}
    before = build_etk(config, CARDS, operation_library_commit="x")["connections"]
    assert before == [{"wire": "LiYCY 4x0,5 · белый", "from": end("А1", 1), "to": end("В1", 1)}]
    cased = {**config, "caseLinks": [{"wire": "LiYCY 4x0,5 · экран", "wirePos": 0, "unit": 4, "to": {"end": "А1", "conn": "XHP-4", "label": ""}},
                                     {"wire": "", "to": {"end": " "}}]}
    rows = build_etk(cased, CARDS, operation_library_commit="x")["connections"]
    assert rows == [*before, {"wire": "LiYCY 4x0,5 · экран", "shield": True, "to": {"end": "А1", "conn": "XHP-4", "label": "", "case": True}}]


def test_tinned_free_end_of_the_cut_crimp_takes_the_tin_strip_length():
    # 719К.2 КБ1: лужёный конец В без своей длины у операции («B ?») — длина зачистки под лужение из конфигурации.
    def strip_of(config: dict) -> dict:
        return build_etk(config, CARDS, operation_library_commit="x")["operations"][0]["fields"]["strip"]

    empty_b = {"a": True, "lenA": "1,2", "b": True, "lenB": ""}
    assert strip_of(_crimp_tin_config(empty_b, strip={"a": True, "lenA": "1,2", "b": True, "lenB": "3"}))["lenB"] == "3"
    assert strip_of(_crimp_tin_config(empty_b, tin={"enabled": True, "stripLen": "2,5"}))["lenB"] == "2,5"
    # Конец В лудится всегда — он зачищен, даже если генератор не отметил зачистку.
    no_b = {"a": True, "lenA": "1,2", "b": False, "lenB": ""}
    assert strip_of(_crimp_tin_config(no_b, tin={"stripLen": "3"})) == {"a": True, "b": True, "lenA": "1,2", "lenB": "3"}
    # Своя длина операции главнее; без лужения ничего не подставляется.
    assert strip_of(_crimp_tin_config({**empty_b, "lenB": "4"}, tin={"stripLen": "3"}))["lenB"] == "4"
    plain = _crimp_tin_config(empty_b, tin={"stripLen": "3"})
    plain["ops"][0].pop("tin")
    assert strip_of(plain)["lenB"] == ""
    assert strip_of(_crimp_tin_config(empty_b))["lenB"] == ""


@pytest.mark.parametrize(("length", "tolerance"), [
    (104, "±3 мм"), (428, "±3 мм"), (429, "±4 мм"), (500, "±4 мм"), (501, "±5 мм"), (714, "±5 мм"), (715, "±6 мм"), (1300, "±10 мм"), (2000, "±14 мм"), (0, ""),
])
def test_cut_length_tolerance_is_at_least_3_mm_up_to_500_mm_and_5_mm_above_else_0_7_percent(length: int, tolerance: str):
    config = _crimp_tin_config({"a": True, "lenA": "1,2", "b": True, "lenB": "3"})
    config["ops"][0]["wires"][0]["length"] = length
    assert build_etk(config, CARDS, operation_library_commit="x")["operations"][0]["fields"]["cutTolerance"] == tolerance


def test_cut_length_tolerance_entered_by_hand_stays_as_entered():
    config = _crimp_tin_config({"a": True, "lenA": "1,2", "b": True, "lenB": "3"})
    config["ops"][0]["cutTolerance"] = "(+/-)1мм"
    assert build_etk(config, CARDS, operation_library_commit="x")["operations"][0]["fields"]["cutTolerance"] == "(+/-)1мм"


def _mixed_cut_config(lengths: list[int]) -> dict:
    colors = ["красный", "красный", "черный", "черный"]
    wires = [{"name": f"НВ4 0,2 {colors[index % 4]}", "art": f"НВ4 0,2 {colors[index % 4]}", "qty": 1, "length": length}
             for index, length in enumerate(lengths)]
    return {
        "assemblyName": "713К.4 КБ1", "partQty": 500, "wires": wires,
        "ops": [{
            "type": "cutWireCrimp", "opNum": "CUT_WIRE+1crimp", "side": "B", "tPrep": 600, "tOp": 6, "wires": wires,
            "strip": {"a": True, "lenA": "5", "b": True, "lenB": "2,5"},
            "ep": {"connArt": "DS1071", "termArt": "T-DS1071-SC600", "termName": "Терминал"},
        }],
    }


def test_cut_batch_of_mixed_lengths_keeps_every_length_with_its_count():
    # Владелец 17.10, 713К.4 X5/X6: «тут один чёрный 200 мм» — партия 180, 180, 180, 200, а ЭТК показывала одну длину.
    operation = build_etk(_mixed_cut_config([180, 180, 180, 200]), CARDS, operation_library_commit="x")["operations"][0]
    fields = operation["fields"]
    assert fields["lengthKd"] == "180 мм ×3, 200 мм ×1"
    assert fields["cutTolerance"] == "±3 мм"
    assert [wire["length"] for wire in fields["wires"]] == [180, 180, 180, 200]
    # Провод в метрах и время — по длине каждого провода, не по первой.
    meters = {row["art"]: row["norm"] for row in operation["components"] if row["unit"] == "М."}
    assert meters == {"НВ4 0,2 красный": "180", "НВ4 0,2 черный": "190"}
    assert "НВ4 0,2 черный 200мм" in operation["result"][-1]["name"]
    assert len(operation["time"]) == 4


def test_cut_batch_of_mixed_lengths_gives_each_length_its_tolerance_when_they_differ():
    fields = build_etk(_mixed_cut_config([180, 600, 180, 200]), CARDS, operation_library_commit="x")["operations"][0]["fields"]
    assert fields["lengthKd"] == "180 мм ×2, 200 мм ×1, 600 мм ×1"
    assert fields["cutTolerance"] == "180, 200 мм ±3 мм; 600 мм ±5 мм"
    # Одна длина — как раньше.
    single = build_etk(_mixed_cut_config([180, 180]), CARDS, operation_library_commit="x")["operations"][0]["fields"]
    assert (single["lengthKd"], single["cutTolerance"]) == ("180мм", "±3 мм")


def test_cut_cards_list_the_measuring_tools_their_steps_use():
    config = {
        "assemblyName": "Жгут", "partQty": 10,
        "wires": [{"name": "Провод", "art": "ПВ3", "qty": 1, "length": 250}],
        "ops": [{
            "type": "cutWireCrimp", "templateId": "cut-wire-1crimp-автомат-резка-опрессовка",
            "opNum": "CUT_WIRE+1crimp", "side": "A", "tPrep": 60, "tOp": 2,
            "wires": [{"name": "Провод", "art": "ПВ3", "qty": 1, "length": 250}],
            "strip": {"a": True, "lenA": "3,5", "b": False, "lenB": ""},
            "ep": {"connArt": "XHP-2", "termArt": "SXH-001T-P0.6", "termName": "Терминал"},
            "terminalNorm": {"applicator": "A16"},
        }, {"type": "insTerm", "opNum": "INS_terminal", "side": "A", "ep": {"connArt": "XHP-2"}}],
    }
    tooling = build_etk(config, CARDS)["operations"][0]["card"]["tooling"]
    tools = [tool["name"] for tool in tooling if tool["section"] == "Инструмент"]
    assert "Штангенциркуль ШЦ-I (ГОСТ 166-89)" in tools
    assert any("микрометр" in name for name in tools)
    assert any("разрывная" in name for name in tools)
    numbers = [tool["number"] for tool in tooling if tool["section"] == "Инструмент"]
    assert numbers == [str(index) for index in range(1, len(numbers) + 1)]


def _mark_op(document: dict) -> dict:
    return next(item for item in document["operations"] if item["type"] == "insMark")


def test_bare_marking_toggle_keeps_the_old_etk_composition_tags_without_a_mark_list():
    op = _mark_op(build("708К.2-КБ1"))
    assert op["components"] == [
        {"art": "Маркировка проводов у разъёмов", "name": "Маркировка проводов у разъёмов", "norm": "760", "unit": "Шт."},
        {"art": "Маркировка отводов", "name": "Маркировка отводов", "norm": "114", "unit": "Шт."},
        {"art": "Децимальный номер изделия", "name": "Децимальный номер изделия", "norm": "38", "unit": "Шт."},
    ]
    assert "marks" not in op["fields"]
    # 20 с на метку × (20 + 3 + 1) метки × 38 шт = 304 мин (подготовка 120 с в норму не входит с ETK 4).
    assert [row["norm"] for row in op["time"]] == ["304"]


def test_marks_by_kd_list_every_mark_group_materials_and_scale_the_norm_by_their_count():
    config = deepcopy(kit("708К.2-КБ1")["config"])
    mark = next(item for item in config["ops"] if item["type"] == "insMark")
    tag = "Бирка маркировочная TMS-SCE-1/4-2.0-4 жёлтая"
    mark["marks"] = [
        {"art": tag, "name": tag, "qty": 1, "target": "Разъём X1 (174047-2)", "text": "X1", "place": "у разъёма", "placeKind": "conn", "placeMm": ""},
        {"art": tag, "name": tag, "qty": 1, "target": "Разъём X2", "text": "X2", "place": "у разъёма", "placeKind": "conn", "placeMm": ""},
        {"art": "Маркировка отводов", "name": "Маркировка отводов", "qty": 2, "target": "Провод W1", "text": "708К.4КБ1",
         "place": "50 мм от конца", "placeKind": "dist", "placeMm": "50"},
        {"art": "", "name": "", "qty": 1, "target": "Жгут целиком", "text": "КБ1 №1", "place": "на оплётке", "placeKind": "free", "placeMm": ""},
    ]
    op = _mark_op(build_etk(config, CARDS))
    assert op["fields"]["marks"] == [
        {"target": "Разъём X1 (174047-2)", "text": "X1", "material": tag, "place": "у разъёма", "qty": "1", "batch": "38"},
        {"target": "Разъём X2", "text": "X2", "material": tag, "place": "у разъёма", "qty": "1", "batch": "38"},
        {"target": "Провод W1", "text": "708К.4КБ1", "material": "Маркировка отводов", "place": "50 мм от конца", "qty": "2", "batch": "76"},
        {"target": "Жгут целиком", "text": "КБ1 №1", "material": "", "place": "на оплётке", "qty": "1", "batch": "38"},
    ]
    # Материал складывается по артикулу на партию; метка без материала строки не даёт.
    assert op["components"] == [
        {"art": tag, "name": tag, "norm": "76", "unit": "Шт."},
        {"art": "Маркировка отводов", "name": "Маркировка отводов", "norm": "76", "unit": "Шт."},
    ]
    # Норма БД.ОП на штуку × 5 меток на изделие × 38 шт: 20 × 5 × 38 / 60 = 63,33 мин (без подготовки).
    assert [row["norm"] for row in op["time"]] == ["63,33"]
    assert op["result"][0]["name"].endswith(", маркировка нанесена")
    assert op["card"]["steps"]


def test_product_mark_with_a_tab_goes_to_the_etk_in_russian_and_feeds_the_materials():
    config = deepcopy(kit("708К.2-КБ1")["config"])
    mark = next(item for item in config["ops"] if item["type"] == "insMark")
    mark["marks"] = [
        {"art": "Термотрубка", "name": "Термотрубка", "qty": 1, "target": "Разъём X1", "text": "X1", "place": "у разъёма", "placeKind": "conn", "placeMm": ""},
        {"art": "Хлястик", "name": "Хлястик", "qty": 1, "target": "Изделие КБ1", "text": "КБ1", "place": "на изделии", "placeKind": "item", "placeMm": ""},
    ]
    op = _mark_op(build_etk(config, CARDS))
    assert [(m["target"], m["material"], m["place"]) for m in op["fields"]["marks"]] == [
        ("Разъём X1", "Термотрубка", "у разъёма"), ("Изделие КБ1", "Хлястик", "на изделии"),
    ]
    assert {c["art"] for c in op["components"]} == {"Термотрубка", "Хлястик"}

def test_wires_text_uses_full_word_with_russian_plural():
    from app.modules.techcards.etk_builder import _wires_text

    assert [_wires_text(n) for n in (1, 2, 4, 5, 11, 12, 21, 22, 25, 111)] == [
        "1 провод", "2 провода", "4 провода", "5 проводов", "11 проводов", "12 проводов",
        "21 провод", "22 провода", "25 проводов", "111 проводов"]


def test_input_of_every_operation_is_the_previous_result_word_for_word():
    """Резка → опрессовка А → монтаж А → опрессовка В → монтаж В: «Вход» n-й операции — «Результат» (n−1)-й, то же
    наименование и то же количество; ЭТК и печать берут обе строки из одних полей документа."""
    from tests.techcards.test_etk_golden import CARDS, LIBRARY, _kit

    document = build_etk(_kit("720К.-КБ1"), CARDS)
    operations = document["operations"]
    assert len(operations) == 5
    for before, after in zip(operations, operations[1:]):
        assert [(row["name"], row["norm"]) for row in after["semis"]] == [(row["name"], row["norm"]) for row in before["result"]]
    assert operations[2]["result"][0]["name"] == "Сторона А собрана: провода вставлены в разъём Molex 39012140"


def test_terminal_norm_counts_one_terminal_per_double_crimped_contact():
    """Генератор 14.10: два провода в одном контакте (`doublePins`) — один терминал на двоих; весь разъём двойным обжимом —
    как раньше, по `perTerm`."""
    wires = [{"name": f"НВ4 0,2 {color}", "qty": 1} for color in ("красный", "черный", "белый", "зеленый")]
    op = {"type": "prsTerm", "wires": wires, "ep": {"double": False}}
    assert _term_count(op, {}) == 4
    assert _term_count({**op, "ep": {"double": False, "doublePins": [3]}}, {}) == 3
    assert _term_count({**op, "ep": {"double": False, "doublePins": [1, 3]}}, {}) == 2
    assert _term_count({**op, "ep": {"double": False, "doublePins": [3, 3, "x", True, 0]}}, {}) == 3
    assert _term_count({**op, "ep": {"double": True, "perTerm": 2, "doublePins": [3]}}, {}) == 2


def test_generator_form_snapshot_in_build_config_does_not_change_the_etk():
    # `gen_state` (снимок формы генератора, 14.10) читает только форма; ЭТК от него не меняется.
    config = next(item["payload"]["config"] for key, item in FIXTURES["files"].items() if key.startswith("kit-"))
    plain = build_etk(config, CARDS)
    snapped = build_etk({**config, "gen_state": {"v": 1, "kit": [], "S": {"wires": [], "endpoints": []}}}, CARDS)
    assert {k: v for k, v in snapped.items() if k != "build_config"} == {k: v for k, v in plain.items() if k != "build_config"}
    assert snapped["build_config"]["gen_state"]["v"] == 1


def _diameter_config(wire: dict) -> dict:
    return {
        "assemblyName": "Жгут", "partQty": 10, "wires": [dict(wire)],
        "ops": [{"type": "cutWire", "templateId": "cut-wire-автомат-резка", "opNum": "CUT_WIRE", "side": "A",
                 "tPrep": 60, "tOp": 2, "wires": [dict(wire)]}],
    }


def test_wire_diameters_from_the_wire_record_reach_the_etk_and_a_wire_without_one_has_none():
    from app.modules.references.cable_structure import HookupWire, WireGauge
    from app.workflows.techcard_build import enrich_wire_diameters

    gauge = WireGauge.create(awg="24", section_mm2="0.2", conductor_d_mm="0.61")
    bare = WireGauge.create(awg="22", section_mm2="0.35")
    hookups = [HookupWire.create(mark="МГТФ-0,2", series="МГТФ", gauge_id=gauge.id, outer_d_mm="1.2"),
               HookupWire.create(mark="ПВ3 0,35", series="ПВ3", gauge_id=bare.id)]
    prov = [{"Марка": "ПВ3 0,35", "Наружный диаметр, мм": "1,9"}]

    def built(art: str) -> dict:
        config = enrich_wire_diameters(_diameter_config({"name": "Провод", "art": art, "qty": 1, "length": 100}),
                                       hookups, [gauge, bare], prov)
        return build_etk(config, CARDS)["operations"][0]["fields"]["wires"][0]

    both = built("мгтф 0,2")
    assert (both["outerDiameter"], both["conductorDiameter"]) == (1.2, 0.61)
    # The record has no conductor Ø: the outer one comes from the БД.ПРОВ cell, the conductor one is absent.
    outer_only = built("ПВ3-0,35")
    assert outer_only["outerDiameter"] == 1.9 and "conductorDiameter" not in outer_only
    # No record at all: nothing is invented.
    none = built("НЕТ-В-БАЗЕ")
    assert "outerDiameter" not in none and "conductorDiameter" not in none


def test_wire_diameters_of_a_bom_name_with_a_colour_a_series_wire_and_a_multicore_cable():
    from app.modules.references.cable_structure import HookupWire, WireGauge
    from app.workflows.techcard_build import enrich_wire_diameters

    g24 = WireGauge.create(awg="24", section_mm2="0.2", conductor_d_mm="0.51")
    g28 = WireGauge.create(awg="28", section_mm2="0.08", conductor_d_mm="0.32")
    g035 = WireGauge.create(awg="22", section_mm2="0.35", conductor_d_mm="0.64")
    hookups = [HookupWire.create(mark="UL1007 24AWG", series="UL1007", gauge_id=g24.id, outer_d_mm="1.4"),
               HookupWire.create(mark="ПВАМ 0,35 белый", series="ПВАМ", gauge_id=g035.id, outer_d_mm="1.4")]
    prov = [{"Марка": "UL2464 4x28AWG", "Наружный диаметр, мм": "4,2", "AWG": "28"},
            {"Марка": "КСПВГ 4x0,08", "Наружный диаметр, мм": "3,1", "Сечение, мм2": "0,08"}]

    def found(art: str, name: str = "") -> tuple:
        wire = {"name": name or art, "art": art, "qty": 1, "length": 100}
        out = enrich_wire_diameters(_diameter_config(wire), hookups, [g24, g28, g035], prov)["wires"][0]
        return out.get("outerDiameter"), out.get("conductorDiameter")

    # BOM name with a colour after the mark: the longest leading words that are a mark.
    assert found("UL1007 24AWG красный") == (1.4, 0.51)
    # A series wire without its own record: series + size as the generator reads «Ø изоляции по маркам».
    assert found("Провод ПВАМ 0,35 красный") == (1.4, 0.64)
    assert found("ПВАМ-0,35") == (1.4, 0.64)
    # A multicore cable of БД.ПРОВ: its outer Ø, the core Ø by its AWG or its section.
    assert found("UL2464 4x28AWG") == (4.2, 0.32)
    assert found("КСПВГ 4x0,08 серый") == (3.1, 0.32)
    # One word that only starts like a mark is not that mark; a size the series lacks gives nothing.
    assert found("UL1007") == (None, None)
    assert found("UL1007 18AWG") == (None, None)


def test_wire_diameters_reach_the_etk_without_a_technology_snapshot():
    from app.workflows.techcard_build import with_technology

    class Rows:
        def __init__(self, items=()):
            self.items = list(items)

        def metadata(self):
            return None

        def list(self, **_kwargs):
            return self.items

    from app.modules.references.cable_structure import HookupWire, WireGauge
    gauge = WireGauge.create(awg="24", section_mm2="0.2", conductor_d_mm="0.51")

    class Cables:
        def gauges(self):
            return [gauge]

        def hookups(self):
            return [HookupWire.create(mark="UL1007 24AWG", series="UL1007", gauge_id=gauge.id, outer_d_mm="1.4")]

    class Uow:
        tech_operations = Rows()
        cable_structure = Cables()

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    config, stamp = with_technology(_diameter_config({"name": "UL1007 24AWG", "art": "UL1007 24AWG", "qty": 1, "length": 100}), Uow)
    assert stamp is None
    assert (config["wires"][0]["outerDiameter"], config["ops"][0]["wires"][0]["conductorDiameter"]) == (1.4, 0.51)


def test_shrinks_of_tubes_on_both_sides_get_their_own_words_and_distinct_etk_keys():
    # 545К.9 КБ1 (15.10): a jacketed cable with «Термоусадка на место разделки» on A and B and a sleeve over a connector
    # on both sides — a config without `side` on the shrinks gave four «HEAT_TYT_short — на пайке» and the build was
    # refused («Операции ЭТК должны иметь уникальные код и сторону»).
    wire = {"name": "UL2527 28AWG", "art": "UL2527 28AWG", "qty": 1, "length": 400, "cores": 4}
    tube = {"tutArt": "ТУТ 6/3мм", "tutName": "ТУТ 6/3мм", "tPrep": 0, "tOp": 5}
    ops = [
        {"type": "cutWireStrip", "opKey": "cutWire", "templateId": "cut-coax-2strip-резка-с-разделкой", "tPrep": 0, "tOp": 5,
         "wires": [dict(wire)], "strip": {"a": True, "b": True, "lenA": "20", "lenB": "20"}},
        {"type": "cutTut", "opKey": "cutShr1", "templateId": "cut-tut-short-резка", "tutCount": 2, **tube},
        {"type": "cutTut", "opKey": "cutJs1", "templateId": "cut-tut-short-резка", "tutCount": 2, **tube},
        {"type": "cutTut", "opKey": "cutShr2", "templateId": "cut-tut-short-резка", "tutCount": 1, **tube},
        {"type": "heatTut", "opKey": "heatShrA1", "templateId": "heat-tyt-short-усадка", "tutCount": 1, **tube},
        {"type": "heatTut", "opKey": "heatJsA", "templateId": "heat-tyt-short-усадка", "tutCount": 1, **tube},
        {"type": "heatTut", "opKey": "heatShrB1", "templateId": "heat-tyt-short-усадка", "tutCount": 1, **tube},
        {"type": "heatTut", "opKey": "heatJsB", "side": "B", "templateId": "heat-tyt-short-усадка", "tutCount": 1, **tube},
    ]
    built = build_etk({"assemblyName": "Кабель", "partQty": 10, "wires": [dict(wire)], "ops": ops}, CARDS)["operations"]
    keys = [operation_key(item) for item in built]
    assert len(set(keys)) == len(keys)
    assert [item["connector"] for item in built[1:]] == [
        "ТУТ 6/3мм поверх разъёма", "ТУТ 6/3мм на место разделки", "ТУТ 6/3мм поверх разъёма",
        "поверх разъёма А1", "на месте разделки А", "поверх разъёма В1", "на месте разделки В",
    ]
    assert built[-1]["side"] == "B"


def _linear_record(kind: str = "Погонный", roll: str = "3") -> dict:
    """Строка БД.ОП CUT_WIRE+1crimp, как на листе: узлы станка 3 / 0,2 / 5, «Время операции» 4 с."""
    return {"opNumber": "CUT_WIRE+1crimp", "Номер": "CUT_WIRE+1crimp", "Время Операции": "4,00", "Тип операции": kind,
            "Скорость проката, сек/м": roll, "Скорость работы инструмента": "0,2", "Кол-во операций инструмента": "5",
            "Время ручных работ для взятия полуфабриката": "7"}


def _linear_time(record: dict, length: int = 100) -> str:
    from app.workflows.techcard_build import enrich_linear_timing

    wire = {"name": "Провод", "art": "ПВ3", "qty": 1, "length": length}
    config = {
        "assemblyName": "Жгут", "partQty": 600, "wires": [dict(wire)],
        "ops": [{"type": "cutWireCrimp", "templateId": "cut-wire-1crimp-автомат-резка-опрессовка", "opNum": "CUT_WIRE+1crimp",
                 "side": "A", "tPrep": 0, "tOp": 4, "wires": [dict(wire)],
                 "ep": {"connArt": "XHP-2", "termArt": "SXH-001T-P0.6", "termName": "Терминал"}}],
    }
    config = enrich_linear_timing(config, [record])
    return build_etk(config, CARDS, operation_library_commit="x")["operations"][0]["time"][0]["norm"]


def test_linear_operation_time_comes_from_machine_nodes_for_the_wire_length():
    from decimal import Decimal
    from app.modules.techcards.etk_builder import linear_seconds

    # L = 0,1 м: 0,1 / 3 + 0,2 × 5 = 1,0333 с на штуку.
    seconds = linear_seconds({"rollSpeed": "3", "toolSeconds": "0,2", "toolOps": "5"}, Decimal("0.1"))
    assert seconds is not None and round(seconds, 4) == Decimal("1.0333")
    # Партия 600: 1,0333 × 600 / 60 = 10,33 мин вместо 4 с × 600 = 40 мин по «Время операции».
    record = {key: value for key, value in _linear_record().items() if not key.startswith("Время ручных")}
    assert _linear_time(record) == "10,33"
    assert _linear_time(record, length=1000) == "13,33"


def test_linear_operation_time_is_the_longer_of_the_machine_and_the_hands_as_the_cyclogram_counts():
    from decimal import Decimal
    from app.modules.techcards.etk_builder import linear_seconds

    # Циклограмма (владелец 18.10): руки 4 + 2 + 1 = 7 с дольше машины 1,0333 с — берутся руки; на 10 м машина 4,33 с.
    timing = {"rollSpeed": "3", "toolSeconds": "0,2", "toolOps": "5", "takeSeconds": "4", "manualSeconds": "2", "putSeconds": "1"}
    assert linear_seconds(timing, Decimal("0.1")) == Decimal(7)
    assert round(linear_seconds({**timing, "takeSeconds": "1", "manualSeconds": "", "putSeconds": "1"}, Decimal("10")), 4) == Decimal("4.3333")
    # Взять ПФ 7 с из записи БД.ОП: 7 × 600 / 60 = 70 мин на партию.
    assert _linear_time(_linear_record()) == "70"


def test_linear_operation_without_roll_speed_and_static_operation_keep_the_operation_norm():
    assert _linear_time(_linear_record(roll="0")) == "40"
    assert _linear_time(_linear_record(roll="")) == "40"
    assert _linear_time(_linear_record(kind="Статичный")) == "40"
    assert _linear_time(_linear_record(kind="Переменный")) == "40"


def test_linear_timing_is_dropped_when_the_record_lost_its_node_speeds():
    from app.workflows.techcard_build import enrich_linear_timing

    config = {"ops": [{"type": "cutWire", "opNum": "CUT_WIRE+1crimp", "linearTiming": {"rollSpeed": "3"}}, {"type": "twist"}]}
    assert "linearTiming" not in enrich_linear_timing(config, [_linear_record(kind="Статичный")])["ops"][0]
    timed = enrich_linear_timing(config, [_linear_record()])["ops"]
    assert timed[0]["linearTiming"] == {"rollSpeed": "3", "toolSeconds": "0,2", "toolOps": "5", "takeSeconds": "7"}
    assert "linearTiming" not in timed[1]


@pytest.mark.parametrize("stored", ["", "-", "—"])
def test_test_cut_step_gets_the_cut_tolerance_when_saved_template_stores_dash(stored):
    # Сохранённый шаблон хранит пустой допуск как «-» (normalize_record_edit) — допуск реза всё равно подставляется.
    card = OperationCardTemplate(
        source_id="t", code="CUT_WIRE_auto", title="", name="Резка", category="", designation="", revision="",
        safety="", defects="", steps=(OperationCardStep("1", "Контроль", "Выполнить тестовый рез и измерить длину", stored),),
        tooling=(), raw_rows=(),
    )
    resolved = _resolve_card(card, {}, {"cutTolerance": "±3 мм"})
    assert resolved["steps"][0]["tolerance"] == "±3 мм"
    explicit = OperationCardTemplate(**{**card.__dict__, "steps": (OperationCardStep("1", "Контроль", "тестовый рез", "±1 мм"),)})
    assert _resolve_card(explicit, {}, {"cutTolerance": "±3 мм"})["steps"][0]["tolerance"] == "±1 мм"
    assert _resolve_card(card, {}, {})["steps"][0]["tolerance"] == ""


# ── ETK audit 23.11, slice 1: separate physical outputs, achieved state and unknown timing ──

FRESH = json.loads((ROOT.parent / "frontend/src/__fixtures__/fakra1116Configs.json").read_text(encoding="utf-8"))
ALL_CARDS = {card.code: card for card in [*CARDS, *parse_operation_library(ERP_LIBRARY["templates"])]}


def _fresh_cards(config: dict) -> list[OperationCardTemplate]:
    return [replace(ALL_CARDS.get(op["templateId"], ALL_CARDS["CUT_TUT_short"]), source_id=op["templateId"], code=op["templateId"])
            for op in config["ops"]]


def _fakra(cables: int | None = None) -> dict:
    config = deepcopy(FRESH[0]["config"])
    if cables:
        config["coax"]["cables"] = cables
    return build_etk(config, _fresh_cards(config))


def _op(document: dict, key: str) -> dict:
    return next(op for op in document["operations"] if op.get("opKey") == key)


def _attrs(row: dict) -> dict[str, str]:
    return {item["label"]: item["value"] for item in row["attrs"]}


def _hfm_config(**op_times) -> dict:
    """An HFM side А of four cables (708К КБ7 shape, built by hand from the generator recipe): 60 individual cables
    of 15 assemblies get their contacts in metal bodies, then go 4 → 1 into the QUAD housing."""
    ops = [
        {"type": "coaxCut", "opKey": "coaxFakraCutStrip", "templateId": "CUT_WIRE_auto", "units": 4, "stripSides": ["A"]},
        {"type": "coaxSupportCrimp", "side": "A", "opKey": "coaxSupportCrimpA", "templateId": "PRS_HFM_SUPPORT", "units": 4},
        {"type": "coaxPinCrimp", "side": "A", "opKey": "coaxPinCrimpA", "templateId": "PRS_HFM_PIN", "units": 4},
        {"type": "coaxHousing", "side": "A", "opKey": "coaxInsertA", "templateId": "INS_HFM_CONTACT", "units": 4},
        {"type": "coaxShield", "side": "A", "opKey": "coaxShieldA", "templateId": "PRS_HFM_SHIELD", "units": 4},
        {"type": "coaxHousing", "side": "A", "opKey": "coaxBodyA", "templateId": "INS_HFM_HOUSING"},
        {"type": "coaxHeat", "opKey": "coaxHeat", "templateId": "HEAT_TYT_short", "units": 3},
    ]
    for op in ops:
        op["tOp"] = op_times.get(op["opKey"], "6")
    return {"mode": "coax", "partQty": 15, "assemblyName": "Кабельная сборка 122666/AA", "coax": {
        "cableArt": "RTK 031", "cableLength": 1250, "cables": 4,
        "sideA": {"article": "HFM-Female Z", "connName": "HFM-Female (тип Z)", "kind": "hfm", "channels": 4},
        "sideB": {"article": "HFM-Female Z", "connName": "HFM-Female (тип Z)", "kind": "hfm", "channels": 4},
    }, "ops": ops}


def test_hfm_quad_assembly_has_its_own_identity_and_keeps_sixty_to_fifteen():
    config = _hfm_config()
    document = build_etk(config, _fresh_cards(config))
    insert, shield, body = (_op(document, key) for key in ("coaxInsertA", "coaxShieldA", "coaxBodyA"))
    assert insert["result"][0]["norm"] == shield["result"][0]["norm"] == "60"
    assert body["semis"][0]["norm"] == "60" and body["result"][0]["norm"] == "15"
    # Individual cables with contacts in metal bodies are not the four-channel assembly.
    assert "с контактом в металлическом корпусе" in insert["result"][0]["name"]
    assert insert["output"]["title"] == "Коаксиальная заготовка с контактом в корпусе, сторона А"
    assert body["result"][0]["name"].startswith("Четырёхканальная кабельная сборка HFM: корпус")
    assert body["output"]["title"] == "Четырёхканальная кабельная сборка HFM"
    assert _attrs(body["output"])["Каналов в сборке"] == "4"
    assert _attrs(body["output"])["Сторона А: корпус"] == "контакты в корпусе QUAD"
    assert body["semis"][0]["name"] == shield["result"][0]["name"]  # the input row keeps the legacy name


def test_fakra_sides_and_cap_state_are_separate_attributes_not_a_name_chain():
    document = _fakra()
    side_a = _op(document, "coaxSealCapA")
    row = side_a["output"]
    assert ";" in side_a["result"][0]["name"]  # the legacy name stays for old readers
    assert "title" not in side_a["result"][0]
    assert row["title"] == "Кабельная сборка с разъёмом А"
    attrs = _attrs(row)
    assert attrs["Кабель"] and attrs["Длина заготовки, мм"] == _format_length(FRESH[0]["config"])
    assert attrs["Сторона А: разъём"].startswith("FAKRA") and attrs["Сторона А: корпус"] == "установлен"
    assert attrs["Сторона А: крышка"] == "завёрнута"
    assert "Сторона В: разъём" not in attrs
    side_b = _op(document, "coaxBodyB")["output"]
    assert side_b["title"] == "Кабельная сборка с разъёмами А и В"
    assert _attrs(side_b)["Сторона В: крышка"] == "обжата"
    final = document["operations"][-1]
    assert final["output"]["title"] == final["result"][0]["name"] == FRESH[0]["config"]["assemblyName"]
    for operation in document["operations"]:
        for item in [*operation["result"], operation.get("output") or {}]:
            if "title" in item:
                assert ";" not in item["title"] and all(";" not in attr["value"] for attr in item["attrs"])


def _format_length(config: dict) -> str:
    length = config["coax"]["cableLength"]
    return str(int(length)) if float(length).is_integer() else str(length).replace(".", ",")


@pytest.mark.parametrize("cables,ends,middle", [(None, "30", "15"), (4, "120", "60")])
def test_protective_tube_cut_is_one_result_row_per_length(cables, ends, middle):
    cut = _op(_fakra(cables), "coaxProtectCut")
    assert [(row["norm"], _attrs(row)["Длина отрезка, мм"], _attrs(row)["Назначение"]) for row in cut["result"]] == [
        (ends, "35", "концевые"), (middle, "55", "центральные")]
    assert all(row["title"] == "Отрезок защитной трубки" for row in cut["result"])
    per_item = [_attrs(row)["На изделие, шт."] for row in cut["result"]]
    assert per_item == (["2", "1"] if cables is None else ["8", "4"])


def test_wire_tube_cut_rows_carry_length_and_per_item_apart_from_batch():
    built = build_etk({"partQty": 60, "assemblyName": "Жгут", "wires": [{"name": "Провод", "qty": 1, "length": 750}], "ops": [
        {"type": "cutTut", "opKey": "cutTut", "tutArt": "ТУТ 6/3мм, черная", "tutCount": 3,
         "tutSegs": [{"len": "40", "count": 1}, {"len": "25", "count": 2}], "tOp": "3"},
    ]}, CARDS)
    [cut] = built["operations"]
    assert [(row["name"], row["norm"]) for row in cut["result"]] == [("ТУТ 6/3мм, черная — 40 мм", "60"), ("ТУТ 6/3мм, черная — 25 мм", "120")]
    assert [_attrs(row)["На изделие, шт."] for row in cut["result"]] == ["1", "2"]
    # The chain (and route) name of the cut stays as it was.
    tube = {"type": "cutTut", "tutArt": "ТУТ 6/3мм, черная", "tutSegs": [{"len": "40", "count": 1}, {"len": "25", "count": 2}]}
    assert _result_name(tube, {}, "", [tube]) ==         "Трубка ТУТ 6/3мм, черная нарезана: 1 шт по 40 мм; 2 шт по 25 мм"


MARKS = [{"text": "XS1", "target": "X1", "name": "Хлястик", "qty": 2}, {"text": "XS2", "target": "X2", "name": "Хлястик", "qty": 2}]


def _flag_config() -> dict:
    return {"partQty": 14, "assemblyName": "Жгут подключения", "wires": [{"name": "ПВАМ 0,35 красный", "qty": 1, "length": 230}], "ops": [
        {"type": "cutWire", "opKey": "cutWire", "tOp": "5"},
        {"type": "insMark", "opKey": "printMarks", "markPhase": "print", "marks": MARKS, "tOp": "3"},
        {"type": "insMark", "opKey": "insMark", "markPhase": "install", "marks": MARKS, "tOp": "3"},
    ]}


def test_flag_printing_hands_over_loose_printed_marks_not_marked_wires():
    cut, printed, installed = build_etk(_flag_config(), CARDS)["operations"]
    assert [(row["name"], row["norm"]) for row in printed["result"]] == [("«XS1»", "28"), ("«XS2»", "28")]
    assert all(row["title"] == "Напечатанная метка" for row in printed["result"])
    assert _attrs(printed["result"][0]) == {"Надпись": "XS1", "Материал": "Хлястик", "Назначение": "X1", "На изделие, шт.": "2"}
    assert not any("маркировка нанесена" in row["name"] for row in printed["result"])
    # Printing takes no wires; installation takes the cut wires and exactly the printed marks — same rows, same batch.
    assert printed["semis"] == []
    assert installed["semis"][0]["name"].startswith("Провода нарезаны")
    assert [(row["name"], row["norm"], row["unit"]) for row in installed["semis"][1:]] == [
        (row["name"], row["norm"], row["unit"]) for row in printed["result"]] == [("«XS1»", "28", "Шт."), ("«XS2»", "28", "Шт.")]
    assert [row["norm"] for row in installed["time"]] == ["2,8"]  # 3 s × (2 + 2) marks × 14 / 60
    assert installed["output"]["title"] == "Жгут подключения"
    assert _attrs(installed["output"]) == {"Состояние": "маркировка нанесена"}


def test_marking_installation_with_a_printer_card_is_a_visible_conflict():
    config = _flag_config()
    config["ops"][2]["templateId"] = "PRINT_MARK_TUBE"
    cards = [*CARDS, replace(ALL_CARDS["PRINT_MARK_TUBE"], source_id="PRINT_MARK_TUBE")]
    document = build_etk(config, cards)
    installed = document["operations"][2]
    assert installed["code"] == "PRINT_MARK_TUBE"
    assert any("шаблон печати PRINT_MARK_TUBE выбран для монтажа меток" in text for text in installed["warnings"])
    assert any(text.startswith("Операция 3 (PRINT_MARK_TUBE): шаблон печати") for text in document["warnings"])
    # The printing phase with the printer card is consistent.
    assert "warnings" not in document["operations"][1] or not any("шаблон печати" in text for text in document["operations"][1]["warnings"])


def test_side_operation_without_wires_reports_unresolved_input_instead_of_zero_wires():
    built = build_etk({"partQty": 10, "assemblyName": "Кабель", "wires": [{"name": "Провод", "qty": 1, "length": 100}], "ops": [
        {"type": "prsTerm", "opKey": "prsA", "side": "A", "wires": [], "tOp": "4",
         "ep": {"termArt": "SSHL-002T-P0.2", "connArt": "SHR-02V"}},
        {"type": "insTerm", "opKey": "insA", "side": "A", "wires": [], "tOp": "4",
         "ep": {"termArt": "SSHL-002T-P0.2", "connArt": "SHR-02V"}},
    ]}, CARDS)
    crimp, mount = built["operations"]
    assert "0 проводов" not in mount["semis"][0]["name"]
    assert mount["semis"][0]["name"] == "Сторона А: обжаты терминалы SSHL-002T-P0.2" and mount["semis"][0]["norm"] == ""
    assert [row["norm"] for row in crimp["result"]] == [""]  # unknown stays unknown; the final product keeps its batch
    assert any("не заданы провода" in text for text in crimp["warnings"])
    assert any("не заданы провода" in text for text in mount["warnings"])
    # No card here: the operation is named by its type, never «Операция 2 ()».
    assert [text for text in built["warnings"] if "не заданы провода" in text] == [
        "Операция 1 (prsTerm): не заданы провода — количество результата не определено; укажите провода стороны в генераторе",
        "Операция 2 (insTerm): не заданы провода — количество результата не определено; укажите провода стороны в генераторе"]


def test_operation_with_its_wires_has_no_input_warning():
    built = build_etk({"partQty": 10, "assemblyName": "Кабель", "wires": [{"name": "Провод", "qty": 1, "length": 100}], "ops": [
        {"type": "cutWire", "opKey": "cutWire", "tOp": "4"},
        {"type": "prsTerm", "opKey": "prsA", "side": "A", "tOp": "4", "ep": {"termArt": "SSHL-002T-P0.2"}},
    ]}, CARDS)
    assert all("warnings" not in op for op in built["operations"])


@pytest.mark.parametrize("seconds,norm", [(None, ""), ("", ""), ("abc", ""), ("0", "0"), ("6", "6")])
def test_coax_and_wire_times_keep_a_missing_norm_unknown(seconds, norm):
    config = _hfm_config(coaxInsertA=seconds)
    document = build_etk(config, _fresh_cards(config))
    insert = _op(document, "coaxInsertA")
    assert insert["time"][0]["norm"] == norm  # 6 s × 4 cables × 15 / 60 = 6 min
    assert any("Операция 4 (INS_HFM_CONTACT): не задана норма времени" in text for text in document["warnings"]) == (norm == "")
    assert _op(document, "coaxShieldA")["time"][0]["norm"] == "6"


@pytest.mark.parametrize("seconds,norm", [(None, ""), ("", ""), ("0", "0"), ("12", "2")])
def test_wire_cut_without_a_norm_is_unknown_not_one_minute_per_wire(seconds, norm):
    built = build_etk({"partQty": 10, "assemblyName": "Кабель", "wires": [{"name": "Провод", "qty": 1, "length": 100}], "ops": [
        {"type": "cutWire", "opKey": "cutWire", "tOp": seconds}]}, CARDS)
    assert built["operations"][0]["time"][0]["norm"] == norm


def test_line_timing_still_counts_without_an_operation_norm():
    built = build_etk({"partQty": 10, "assemblyName": "Кабель", "wires": [{"name": "Провод", "qty": 1, "length": 1000}], "ops": [
        {"type": "cutWire", "opKey": "cutWire", "linearTiming": {"rollSpeed": "1", "takeSeconds": "0"}}]}, CARDS)
    assert built["operations"][0]["time"][0]["norm"] == "0,17"  # 1 m at 1 m/s × 10 pieces = 10 s


def test_a_two_length_harness_tube_cut_hands_its_own_rows_to_the_operation_that_puts_them_on():
    built = build_etk({"partQty": 5, "assemblyName": "Кабель", "wires": [{"name": "Провод", "qty": 1, "length": 500}], "ops": [
        {"type": "cutWire", "opKey": "cutWire", "tOp": "4"},
        {"type": "cutTut", "opKey": "cutTut", "tutArt": "ТУТ 6/3мм, черная", "tutCount": 3,
         "tutSegs": [{"len": "40", "count": 1}, {"len": "25", "count": 2}], "tOp": "3"},
        {"type": "insTut", "opKey": "insTut", "tutCount": 3, "tOp": "3"},
    ]}, CARDS)
    cut, put_on = built["operations"][1:]
    expected = [{"name": "ТУТ 6/3мм, черная — 40 мм", "norm": "5", "unit": "Шт."}, {"name": "ТУТ 6/3мм, черная — 25 мм", "norm": "10", "unit": "Шт."}]
    assert [{key: row[key] for key in ("name", "norm", "unit")} for row in cut["result"]] == expected
    assert put_on["semis"][1:] == expected  # input rows == the previous output rows, 15 pieces on both sides


def test_flag_printing_aside_keeps_the_wire_set_quantity_of_the_following_marker_tube_ops():
    """Prod dry-run 26.11 (Orange Pi harness, 708К.5 КБ1 shape): with the flag print out of the chain the marker-tube
    print took the cut wires with no quantity and putting the marker tubes on took wires × batch (14 → 280). Both take
    one wire set per harness, as before (14); the tubes come in as the cut's own rows (28 ТТК + 560 marker pieces)."""
    wires = [{"idx": 0, "name": "ПВАМ 0,35 красный", "qty": 1, "length": 230}, {"idx": 1, "name": "ПВАМ 0,35 черный", "qty": 1, "length": 90}]
    built = build_etk({"partQty": 14, "assemblyName": "Жгут подключения", "wires": wires, "ops": [
        {"type": "cutWireStrip", "opKey": "cutWire", "tOp": "5"},
        {"type": "cutTut", "opKey": "cutTubes", "tutArt": "ТТК 3/1мм, черная", "tutCount": 2, "tutSegs": [{"len": "20", "count": 2}], "tOp": "1"},
        {"type": "insMark", "opKey": "printMarks", "markPhase": "print", "marks": MARKS, "tOp": "4"},
        {"type": "cutTut", "opKey": "cutWireMark", "tutArt": "ТУТ 2/1 белая", "tutCount": 40, "tutSegs": [{"len": "15", "count": 40}],
         "markTube": True, "wireMarks": True, "markTexts": ["X1 to X2", "X2 to X1"], "tOp": "4"},
        {"type": "insTut", "opKey": "onWireMark", "tutCount": 40, "markTube": True, "wireMarks": True, "tOp": "3"},
        {"type": "heatTut", "opKey": "heatWireMark", "tutCount": 40, "markTube": True, "wireMarks": True, "tOp": "9"},
    ]}, CARDS)
    cut, tubes, printed, mark_print, mark_on, mark_heat = built["operations"]
    plain = lambda rows: [(row["name"], row["norm"]) for row in rows]  # noqa: E731
    wire_set = "Провода нарезаны: ПВАМ 0,35 красный — 1 шт по 230 мм; ПВАМ 0,35 черный — 1 шт по 90 мм"
    assert printed["semis"] == []
    assert plain(mark_print["semis"]) == [(wire_set, "14")]
    # The tube inputs are exactly what the two cuts handed over (28 ТТК pieces, 560 printed marker pieces).
    assert plain(mark_on["semis"]) == [(wire_set, "14"), *plain(tubes["result"]), *plain(mark_print["result"])]
    assert [norm for _, norm in plain(mark_on["semis"])] == ["14", "28", "560"]
    assert plain(mark_heat["semis"]) == [("Провода нарезаны: ПВАМ 0,35 красный — 1 шт по 230 мм; ПВАМ 0,35 черный — 1 шт по 90 мм; маркировка надета", "14")]


def test_two_tubes_put_on_one_cable_hand_on_the_cables_not_the_tubes():
    """Обход 08.12 (techcards1:TC-05, 621К.2): две ТУТ на один кабель, партия 25 — «Монтаж» трубок отдавал «50 шт»
    (трубок × партия), а пайка брала 25 того же полуфабриката. Дальше идут кабели с трубками — сколько кабелей пришло."""
    built = build_etk({"partQty": 25, "assemblyName": "Кабель", "wires": [{"name": "Кабель", "qty": 1, "length": 1250}], "ops": [
        {"type": "cutWireStrip", "opKey": "cutWire", "tOp": "4"},
        {"type": "cutTut", "opKey": "cutTut", "tutArt": "ТУТ 10/5мм, черная", "tutCount": 2, "tutSegs": [{"len": "30", "count": 2}], "tOp": "2"},
        {"type": "insTut", "opKey": "insTut", "tutCount": 2, "tOp": "3"},
        {"type": "heatTut", "opKey": "heatTut", "tutCount": 2, "tOp": "5"},
    ]}, CARDS)
    tubes, put_on, heat = built["operations"][1:]
    assert [row["norm"] for row in tubes["result"]] == ["50"]  # the tube pieces themselves: 2 per cable
    assert put_on["semis"][0]["norm"] == "25" and put_on["semis"][1]["norm"] == "50"
    assert [row["norm"] for row in put_on["result"]] == ["25"]  # was 50: tubes × batch
    assert [row["norm"] for row in heat["result"]] == ["25"]


def test_kit_left_out_of_the_operations_is_a_document_warning():
    """«Создать без них» (#1278) кладёт пропущенные позиции состава в build_config — ЭТК показывает их предупреждением."""
    config = {"partQty": 5, "assemblyName": "Кабель", "wires": [{"name": "Провод", "qty": 1, "length": 100}],
              "ops": [{"type": "cutWire", "opKey": "cutWire", "tOp": "4"}],
              "kitNotInOperations": ["SXH-001T-P0.6 × 8 — контакт", " "]}
    assert "Состав КБ не вошёл ни в одну операцию: SXH-001T-P0.6 × 8 — контакт" in build_etk(config, CARDS)["warnings"]
    clean = build_etk({**config, "kitNotInOperations": []}, CARDS)
    assert not [text for text in clean["warnings"] if text.startswith("Состав КБ не вошёл")]
