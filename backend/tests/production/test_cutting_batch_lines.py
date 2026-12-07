"""Сводное задание (owner 07.12.2026): lines of one PF from its own ETK operations, refusals and the work order."""

from copy import deepcopy
from decimal import Decimal

from app.modules.production.cutting import BATCH_RECIPE_VERSION, CUT, LABELS, TUBES, cutting_recipes, digest
from app.modules.production.cutting_batch import (MIXED, combined_recipe, item_order, order_lines, pf_lines,
                                                  units_ready)
from app.modules.production.launchable import launch_operations, launch_route
from app.modules.production.plan import normalize_project_number
from tests.production.test_cutting_groups import document as coax_document, recipes as coax_recipes

STRIP = {"a": True, "b": True, "lenA": "6", "lenB": "6"}
WIRES = [{"art": "НВ4 0,75 белый", "name": "Провод НВ4 0,75 белый", "length": 220, "qty": 2},
         {"art": "НВ4 0,75 желтый", "name": "Провод НВ4 0,75 желтый", "length": 180, "qty": 1}]
MARKS = [{"art": "Ø3,2", "name": "Трубка маркировочная Ø3,2", "qty": 1, "text": "SA2.OUT", "place": "у разъёма",
          "lengthMm": 15},
         {"art": "Ø6", "name": "Трубка маркировочная Ø6", "qty": 1, "text": "FRX.663К.2.КБ1.{№}", "place": "на изделии",
          "lengthMm": 35}]
TUBES_PARTS = [{"art": "ТУТ 6/3", "name": "Трубка ТУТ 6/3", "count": 2, "len": "30"},
               {"art": "ТУТ 10/5", "name": "Трубка ТУТ 10/5", "count": 1, "len": "40"}]


def _tool(inventory, name):
    return {"section": "Оборудование", "inventory_number": inventory, "name": name}


def harness(wires=None, *, machine="ОБ.019", cuts=None, strip=None, marks=None, tubes=None, blocks=None, lead=0):
    """A wire harness ETK split by PF (generator since 20.11): cuts, КД marks printed on TP80E, tubes, assembly.
    `cuts` — wire lists of several cut operations (each routed); `lead` — extra assembly ops before the cuts (shifts the
    ETK positions of this КБ)."""
    strip = deepcopy(STRIP if strip is None else strip)
    raw, ops = [], []

    def add(item, tool, fields=None):
        raw.append(item)
        ops.append({"type": item["type"], "code": item["opNumber"], "template_id": item["templateId"],
                    "position": len(raw), "fields": fields or {},
                    "card": {"steps": [{"text": "Выполнить по ЭТК"}], "tooling": [tool] if tool else []}})
        return len(raw)

    for _ in range(lead):
        add({"type": "insTerm", "opNumber": "PREP", "templateId": "prep", "tOp": 1}, _tool("ОБ.1", "Стол"))
    cut_positions = []
    for routed in (cuts if cuts is not None else [None]):
        item = {"type": "cutWireStrip", "opNumber": "CUT_WIRE+2strip", "templateId": "cut", "strip": strip, "tOp": 10}
        if routed is not None:
            item["wires"] = deepcopy(routed)
        cut_positions.append(add(item, _tool(machine, "Резка и зачистка"), {"strip": deepcopy(strip)}))
    label_positions = []
    if marks is not False:
        label_positions.append(add({"type": "cutTut", "opNumber": "PRINT_MARK", "templateId": "print",
                                    "opKey": "cutKdMark", "kdPrint": True, "markTube": True,
                                    "marks": deepcopy(MARKS if marks is None else marks), "tOp": 5},
                                   _tool("ОБ.057", "TP80E | Принтер")))
    tube_positions = []
    if tubes is not False:
        tube_positions.append(add({"type": "cutTut", "opNumber": "CUT_TUT", "templateId": "tube",
                                   "tutParts": deepcopy(TUBES_PARTS if tubes is None else tubes), "tOp": 5},
                                  _tool("ОБ.030", "Нож для трубок")))
    final = add({"type": "insTerm", "opNumber": "ASM", "templateId": "asm", "tOp": 30}, _tool("ОБ.1", "Стол"))
    prep = list(range(1, lead + 1))
    if blocks is None:
        blocks = [{"key": "cut", "ops": cut_positions, "name": "Нарезанные провода"}]
        if label_positions:
            blocks.append({"key": "labels", "ops": label_positions, "name": "Напечатанная маркировка"})
        if tube_positions:
            blocks.append({"key": "tubes", "ops": tube_positions, "name": "Нарезанные трубки"})
        blocks.append({"key": "assembly", "ops": prep + [final], "name": "Сборка", "final": True})
    edges = [{"from": block["key"], "to": "assembly", "per_unit": 1} for block in blocks if block["key"] != "assembly"]
    return {"operations": ops, "kit": {"part_quantity": "4", "project": "663К.2"}, "build_config": {
        "ops": raw, "wires": deepcopy(WIRES if wires is None else wires), "projectNo": "663К.2"},
        "route": {"source": "manual", "blocks": blocks, "edges": edges}}


def operations(doc, quantity=4):
    return launch_operations(launch_route(doc).steps, quantity)


def lines_of(doc, kind):
    ops = operations(doc)
    for pf in ops:
        found = pf_lines(doc, ops, pf)
        if found[0] == kind:
            return found
    raise AssertionError(f"нет ПФ {kind}")


def test_multi_wire_pf_gives_one_line_per_wire_with_its_own_length_strip_and_count():
    kind, machine, lines, refusal = lines_of(harness(), CUT)
    assert refusal == "" and kind == CUT
    assert machine == {"key": "ОБ.019", "label": "Резка и зачистка ОБ.019"}
    assert [(line["key"], line["art"], line["length_mm"], line["qty"], line["per_unit"]) for line in lines] == [
        ("1:1", "НВ4 0,75 белый", "220", "2", "2"), ("1:2", "НВ4 0,75 желтый", "180", "1", "1")]
    assert lines[0]["strip_a"] == {"length_mm": "6", "mode": ""} and lines[0]["strip_b"] == {"length_mm": "6", "mode": ""}
    # The generator writes no full/partial mode for wires: neither a refusal nor a warning on every line (owner 07.12).
    assert not any("режим зачистки" in warning for warning in lines[0]["warnings"])
    assert lines[0]["setup_text"] == "Заправьте НВ4 0,75 белый · зачистка А 6 мм / Б 6 мм"


def test_several_cut_operations_give_line_groups_from_their_routed_wires():
    doc = harness(cuts=[WIRES[:1], WIRES[1:]])
    kind, _machine, lines, refusal = lines_of(doc, CUT)
    assert refusal == ""
    assert [(line["key"], line["art"]) for line in lines] == [("1:1", "НВ4 0,75 белый"), ("2:1", "НВ4 0,75 желтый")]


def test_unrouted_wires_of_several_cut_operations_are_refused_never_copied():
    doc = harness(cuts=[None, WIRES[1:]])
    _kind, _machine, lines, refusal = lines_of_any(doc)
    assert lines == [] and refusal == "провода операции №1 не разведены"
    recipes, refused = cutting_recipes("663К.2", "ЦАР", doc, operations(doc))
    assert "провода операции №1 не разведены" in [reason for _pf, reason in refused]
    assert all(item.kind != CUT for item in recipes)


def lines_of_any(doc):
    ops = operations(doc)
    return pf_lines(doc, ops, min(ops, key=lambda op: op.position))


def test_mixed_pf_is_refused_by_the_combined_path_while_the_708k_coax_pf_keeps_its_v1_recipe():
    doc = harness()
    doc["route"]["blocks"] = [{"key": "cut", "ops": [1, 2, 3], "name": "Заготовки"},
                              {"key": "assembly", "ops": [4], "name": "Сборка", "final": True}]
    doc["route"]["edges"] = [{"from": "cut", "to": "assembly", "per_unit": 1}]
    assert lines_of_any(doc)[3] == MIXED
    recipes, refused = cutting_recipes("663К.2", "ЦАР", doc, operations(doc))
    assert recipes == [] and [reason for _pf, reason in refused] == [MIXED]
    old = coax_recipes(coax_document())
    assert [(item.kind, item.snapshot["version"]) for item in old] == [(CUT, 1)]


def test_tube_material_and_length_come_from_the_operation_itself():
    _kind, machine, lines, refusal = lines_of(harness(), TUBES)
    assert refusal == "" and machine["key"] == "ОБ.030"
    assert [(line["art"], line["length_mm"], line["qty"]) for line in lines] == [("ТУТ 6/3", "30", "2"),
                                                                              ("ТУТ 10/5", "40", "1")]
    doc = harness(tubes=[])
    tube = doc["build_config"]["ops"][2]
    tube.update(tutArt="ТУТ 8/4", tutSegs=[{"len": "25", "count": 3}])
    _kind, _machine, lines, _refusal = lines_of(doc, TUBES)
    assert [(line["art"], line["length_mm"], line["qty"]) for line in lines] == [("ТУТ 8/4", "25", "3")]


def test_label_lines_carry_text_material_place_and_length():
    _kind, machine, lines, refusal = lines_of(harness(), LABELS)
    assert refusal == "" and machine["key"] == "ОБ.057"
    assert [(line["text"], line["art"], line["place"], line["length_mm"]) for line in lines] == [
        ("SA2.OUT", "Ø3,2", "у разъёма", "15"), ("FRX.663К.2.КБ1.{№}", "Ø6", "на изделии", "35")]


def test_missing_length_and_material_warn_but_keep_the_line():
    wires = [{"art": "", "name": "", "length": "", "qty": 1}]
    _kind, _machine, lines, refusal = lines_of(harness(wires), CUT)
    assert refusal == "" and len(lines) == 1
    assert {"нет в ЭТК: длина", "нет в ЭТК: провод"} <= set(lines[0]["warnings"])


def test_cut_operations_naming_different_machines_are_refused():
    doc = harness(cuts=[WIRES[:1], WIRES[1:]])
    doc["operations"][1]["card"]["tooling"] = [_tool("ОБ.095", "Другой станок")]
    assert lines_of_any(doc)[3].startswith("Операции ПФ на разных станках")


def test_identity_is_kind_project_site_machine_and_the_stored_recipe_is_exactly_it():
    doc = harness()
    ops = operations(doc)
    cut = min(ops, key=lambda op: op.position)
    recipe, why = combined_recipe("663К.2", "ЦАР", doc, ops, cut)
    assert recipe is not None, why
    assert recipe.snapshot == {"version": BATCH_RECIPE_VERSION, "kind": CUT, "project": normalize_project_number("663К.2"),
                               "site": "ЦАР", "machine": "ОБ.019"}
    assert recipe.key == digest(recipe.snapshot)
    other = harness([{"art": "ParLan Cat5e", "name": "ParLan Cat5e", "length": 460, "qty": 1}])
    same, _ = first_recipe(other)
    assert same.key == recipe.key and same.row["lines"] != recipe.row["lines"]
    elsewhere, _ = first_recipe(harness(machine="ОБ.095"))
    assert elsewhere.key != recipe.key
    # Rename invariant (workflows/rename_project.py): the key recomputed from the renamed stored recipe is the key the
    # renamed project would get.
    renamed, _ = combined_recipe("664К.2", "ЦАР", doc, ops, cut)
    assert digest({**recipe.snapshot, "project": normalize_project_number("664К.2")}) == renamed.key
    assert recipe.row["pieces_per_assembly"] == "3" and recipe.row["cut_length_mm"] == "220"


def first_recipe(doc):
    ops = operations(doc)
    return combined_recipe("663К.2", "ЦАР", doc, ops, min(ops, key=lambda op: op.position))


def test_order_wire_strip_then_length_descending_and_setup_changes():
    def line(item, art, length, strip="6", kind=CUT):
        side = {"length_mm": strip, "mode": ""}
        found = {"kind": kind, "item": item, "task_number": f"ПЗ-{item}", "project": "663К.2", "art": art, "name": art,
                 "length_mm": length, "strip_a": side, "strip_b": side, "marking": "", "place": "", "text": ""}
        from app.modules.production.cutting_batch import line_setup
        found["setup_key"] = digest(line_setup(found))[:16]
        return found

    ordered = order_lines([line("КБ10", "НВ4 белый", "220"), line("КБ2", "НВ4 белый", "220"),
                           line("КБ4", "НВ4 белый", "400"), line("КБ1", "НВ4 белый", "220", strip="3"),
                           line("КБ3", "Cat5e", "170")])
    assert [(row["item"], row["setup_change"]) for row in ordered] == [
        ("КБ3", True), ("КБ1", True), ("КБ4", True), ("КБ2", False), ("КБ10", False)]
    assert item_order("КБ2") < item_order("КБ10")


def test_units_ready_is_the_minimum_over_lines():
    lines = [{"key": "1:1", "per_unit": "2"}, {"key": "1:2", "per_unit": "1"}]
    assert units_ready(lines, {"1:1": Decimal(5), "1:2": Decimal(4)}) == 2
    assert units_ready(lines, {"1:1": Decimal(8)}) == 0
    assert units_ready([], {}) == 0


def coax_with_plain_tube(split=False):
    """708К-like ETK whose tube cut is a plain `cutTut` next to the coax cut (one «Заготовки» PF, or split by PF)."""
    from tests.production.test_cutting_groups import split_document

    doc = split_document() if split else coax_document()
    for op in (doc["operations"][2], doc["build_config"]["ops"][2]):
        op["type"] = "cutTut"
    doc["build_config"]["ops"][2].update(tutArt="ТУТ 4/2", tutSegs=[{"len": "60", "count": 3}])
    return doc


def test_a_pf_with_a_coax_cut_stays_on_the_strict_path_whatever_else_it_holds():
    found = coax_recipes(coax_with_plain_tube())
    assert [(item.kind, item.snapshot["version"]) for item in found] == [(CUT, 1)]


def test_every_pf_of_a_coax_etk_the_strict_recipe_accepts_stays_strict():
    found = coax_recipes(coax_with_plain_tube(split=True))
    assert sorted((item.kind, item.snapshot["version"]) for item in found) == [(CUT, 1), (LABELS, 2), (TUBES, 2)]
