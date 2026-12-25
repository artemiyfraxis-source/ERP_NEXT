"""Сводное задание (owner 07.12.2026): one cutting group per kind of preparation work, project, site and machine.

Pure module, no unit of work. A member stays a whole PF; it carries its own LINES — one cut piece type of that PF:
a wire (cut), a tube (tubes) or a mark (labels) — read only from the PF's own ETK operations. Group identity
(recipe version 3) is `{version, kind, project, site, machine}`; per-wire settings live in the lines, never in the key.
The ETK is not fully debugged yet: a missing strip mode, length or material never refuses a line — the line carries an
«нет в ЭТК: …» warning (owner: nothing is cut by hand, the operator sees what to check). What would multiply quantities
(unrouted wires of several cut operations) or mix kinds refuses the PF instead.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from decimal import ROUND_FLOOR, Decimal, InvalidOperation
import re

from .cutting import (BATCH_RECIPE_VERSION, CABLE_CUTS, CUT, LABELS, SUPPORTED, TUBES, CuttingRecipe, _own_ops,
                      digest, machine_strip, number, printed)
from .domain import ProductionOperation, unit_factors
from .plan import normalize_project_number

# Every operation that cuts wires from `build_config.wires` (a crimping cut too): with several of them, an op without its
# own routed list would take the whole list.
ALL_WIRE_CUTS = frozenset({"cutWire", "cutWireStrip", "cutWireCrimp"})
MIXED = ("ПФ смешивает резку/печать/трубки — перевыпустите ЭТК по ПФ (pf_split_existing --regenerate) и "
         "пересоберите задания (cutting_group_existing --restructure)")
_RU = {"a": "А", "b": "Б"}


def _mapping(value: object) -> Mapping:
    return value if isinstance(value, Mapping) else {}


def _text(value: object) -> str:
    return " ".join(str(value if value is not None else "").split())


def _plain(value: Decimal | None) -> str | None:
    return format(value.normalize(), "f") if value is not None else None


def _amount(value: object) -> Decimal | None:
    """A positive count/length: «4», «4,0», «15 мм» → Decimal; anything else → None."""
    raw = _text(value).replace(",", ".").removesuffix("мм").strip()
    try:
        result = Decimal(raw)
    except InvalidOperation:
        return None
    return result if result.is_finite() and result > 0 else None


def side_key(side: Mapping | None) -> tuple[str, str, str]:
    """Setup identity of one strip side (lifted from the cutting queue): (value, mode, diameters); no side — empty."""
    return ("", "", "") if side is None else (side["value"], side["mode"], side["diameters"])


def setup_identity(wire: str, side_a: Mapping | None, side_b: Mapping | None, marking: str) -> tuple:
    """What the operator re-threads/re-sets on the machine (owner 20.11 queue, 07.12 batch): wire → strip A → strip B →
    laser marking. Rows with an equal identity follow each other without a setup change."""
    return (wire.casefold(), side_key(side_a), side_key(side_b), marking)


def item_order(item: str) -> tuple:
    """КБ number sorts numerically: «КБ2» < «КБ10» (text and number parts alternate, so tuples always compare)."""
    return tuple(int(part) if index % 2 else part.casefold() for index, part in enumerate(re.split(r"(\d+)", item or "")))


def machine_rows(uow) -> Callable[[Mapping], bool] | None:
    """The resource resolver's reading of an «Оборудование» row (False — «обеспечивающее» equipment: compressor,
    chiller…), or None when the unit of work has no resolver (every row then counts as a machine)."""
    resources = getattr(uow, "resources", None)
    resolver = getattr(resources, "resolver", None) if resources is not None else None
    return getattr(resolver, "is_machine_row", None)


def _machine(op: Mapping, machine_row: Callable[[Mapping], bool] | None = None) -> tuple[str, str] | None:
    """(identity, label) of the first «Оборудование» row of the operation's card that is a machine — supporting rows are
    skipped as the resource resolver skips them (`machine_rows`): the model id, else the inventory number (display names
    never split a group); None — the card names no machine."""
    for tool in _mapping(op.get("card")).get("tooling") or []:
        tool = _mapping(tool)
        if tool.get("section") != "Оборудование":
            continue
        if machine_row is not None and not machine_row(tool):
            continue
        model = _text(tool.get("equipment_model_id"))
        inventory = "".join(_text(tool.get("inventory_number")).split()).upper()
        identity = model or inventory
        if not identity:
            continue
        name = _text(tool.get("name"))
        label = name if not inventory or inventory.casefold() in name.casefold() else f"{name} {inventory}".strip()
        return identity, label or identity
    return None


def _op_kind(op: Mapping, raw: Mapping) -> str:
    kind = op.get("type")
    if kind in CABLE_CUTS:
        return CUT
    return LABELS if printed(raw, op.get("code")) else TUBES


def _strip_side(strip: Mapping, side: str, warnings: list[str]) -> dict | None:
    """One strip side of a wire cut: None — that end is not stripped. Lenient: the queue's own reading and warnings,
    except the missing full/partial mode — the generator never writes it for wires, so on a combined group it flagged
    every line (owner 07.12, 663К.2: 58 of 58); the strip length is what the operator sets."""
    from .cutting_queue import _wire_side

    own: list[str] = []
    found = _wire_side(strip, side, own)
    warnings.extend(item for item in own if "режим зачистки" not in item)
    if found is None:
        return None
    return {"length_mm": _plain(_amount(machine_strip(strip.get("len" + side.upper())))), "mode": found["mode"]}


def _marking(op: Mapping, raw: Mapping) -> str:
    laser = raw.get("laserMark") if isinstance(raw.get("laserMark"), Mapping) else _mapping(op.get("fields")).get("laserMark")
    return ("full" if _mapping(laser).get("mode") == "full" else "ends") if isinstance(laser, Mapping) else ""


def _cut_items(op: Mapping, raw: Mapping, config: Mapping, position: int, several: bool) -> list[dict]:
    kind = op.get("type")
    fields = _mapping(op.get("fields"))
    if kind == "coaxCut":
        coax = _mapping(config.get("coax"))
        warnings: list[str] = []
        length = _amount(coax.get("cableLength"))
        if length is None:
            warnings.append("нет в ЭТК: длина")
        art, name = _text(coax.get("cableArt")), _text(coax.get("cableName"))
        if not art and not name:
            warnings.append("нет в ЭТК: кабель")
        sides = raw.get("stripSides") if isinstance(raw.get("stripSides"), list) else []
        return [{"art": art, "name": name, "length": length, "qty": _amount(raw.get("units")),
                 "strip_a": {"length_mm": None, "mode": ""} if "A" in sides else None,
                 "strip_b": {"length_mm": None, "mode": ""} if "B" in sides else None,
                 "marking": "", "text": "", "place": "", "warnings": warnings}]
    routed = raw.get("wires")
    if not isinstance(routed, list):
        if several:
            # Never copy the global list onto every cut: it would multiply every wire by the number of cuts.
            raise ValueError(f"провода операции №{position} не разведены")
        routed = config.get("wires")
    wires = [_mapping(item) for item in routed or [] if isinstance(item, Mapping)]
    if not wires:
        raise ValueError(f"в операции №{position} нет проводов")
    strip = _mapping(fields.get("strip") or raw.get("strip") or (config.get("strip") if kind == "cutWire" else None))
    marking = _marking(op, raw)
    items = []
    for wire in wires:
        warnings: list[str] = []
        if strip:
            side_a, side_b = _strip_side(strip, "a", warnings), _strip_side(strip, "b", warnings)
        else:
            warnings.append("нет в ЭТК: зачистка")
            side_a = side_b = None
        length = _amount(wire.get("length"))
        if length is None:
            warnings.append("нет в ЭТК: длина")
        art, name = _text(wire.get("art")), _text(wire.get("name"))
        if not art and not name:
            warnings.append("нет в ЭТК: провод")
        items.append({"art": art, "name": name, "length": length,
                      "qty": _amount(wire.get("qty", 1)), "strip_a": side_a, "strip_b": side_b, "marking": marking,
                      "text": "", "place": "", "warnings": warnings})
    return items


def _tube_items(op: Mapping, raw: Mapping, config: Mapping) -> list[dict]:
    """Tube pieces of the operation: its own kit tubes (`tutParts`), its own tube and segments (`tutArt`, `tutSegs`),
    then the coax tube (`coax.tutArt` / `tutLength`, the generalised `row_tubes` fallback)."""
    coax = _mapping(config.get("coax"))
    parts = [_mapping(item) for item in raw.get("tutParts") or [] if isinstance(item, Mapping)]
    if parts and not _text(raw.get("tutArt")):
        return [_piece(_text(part.get("art") or part.get("name")), _text(part.get("name")), part.get("len"),
                       part.get("count")) for part in parts]
    coax_tube = op.get("type") == "coaxCutTut"
    art = _text(raw.get("tutArt") or (coax.get("tutArt") if coax_tube else ""))
    name = _text(raw.get("tutName") or (coax.get("tutName") if coax_tube else ""))
    segments = [_mapping(item) for item in raw.get("tutSegs") or [] if isinstance(item, Mapping) and item.get("len")]
    if segments:
        return [_piece(art or name, name, item.get("len"), item.get("count")) for item in segments]
    if coax_tube:
        return [_piece(art or name, name, coax.get("tutLength"), raw.get("units", raw.get("tutCount")))]
    return [_piece(art or name, name, None, raw.get("tutCount", raw.get("units")))]


def _piece(art: str, name: str, length: object, count: object) -> dict:
    warnings = []
    if not art and not name:
        warnings.append("нет в ЭТК: материал трубки")
    value = _amount(length)
    if value is None:
        warnings.append("нет в ЭТК: длина трубки")
    return {"art": art, "name": name, "length": value, "qty": _amount(count), "strip_a": None, "strip_b": None,
            "marking": "", "text": "", "place": "", "warnings": warnings}


def _label_items(op: Mapping, raw: Mapping) -> list[dict]:
    """One line per mark (text, material, place, copies): `marks` of the op (КД marks of `cutKdMark` included), else
    its `markTexts` on its own tube."""
    material = _text(raw.get("tutName") or raw.get("tutArt"))
    if not material and raw.get("markMaterial") == "tape":
        parts = raw.get("parts") or []
        material = next((_text(_mapping(part).get("art") or _mapping(part).get("name")) for part in parts
                         if isinstance(part, Mapping)), "") or next(
            (_text(_mapping(tool).get("name")) for tool in _mapping(op.get("card")).get("tooling") or []
             if _mapping(tool).get("section") == "Расходники" and _text(_mapping(tool).get("name"))), "")
    marks = [_mapping(item) for item in raw.get("marks") or [] if isinstance(item, Mapping)]
    items = []
    for mark in marks:
        warnings = []
        text = _text(mark.get("text") or mark.get("target"))
        if not text:
            warnings.append("нет в ЭТК: надпись")
        art = _text(mark.get("art") or mark.get("name")) or material
        name = _text(mark.get("name") or mark.get("art")) or material
        if not art:
            warnings.append("нет в ЭТК: материал")
        items.append({"art": art, "name": name, "length": _amount(mark.get("lengthMm")),
                      "qty": _amount(mark.get("qty", mark.get("copies", 1))), "strip_a": None, "strip_b": None,
                      "marking": "", "text": text, "place": _text(mark.get("place")), "warnings": warnings})
    if not items:
        texts = [_text(text) for text in raw.get("markTexts") or [] if _text(text)]
        for text in texts or [""]:
            items.append({"art": material, "name": material, "length": None, "qty": Decimal(1), "strip_a": None,
                          "strip_b": None, "marking": "", "text": text, "place": "",
                          "warnings": [] if text else ["нет в ЭТК: надписи"]})
    return items


def pf_lines(document: Mapping | None, operations: Sequence[ProductionOperation], pf: ProductionOperation, *,
             machine_row: Callable[[Mapping], bool] | None = None) -> tuple[str | None, dict | None, list[dict], str]:
    """(kind, machine {key, label} | None, lines, refusal) of one input-less preparation PF from its own ETK operations.
    A refusal ("" when none) means the PF cannot be a member of a combined group."""
    try:
        document = _mapping(document)
        if not document:
            return None, None, [], "Нет выданного снимка ЭТК"
        if pf.inputs or not pf.etk_ops or not pf.stage_key:
            return None, None, [], "Нет начального ПФ резки без входов"
        own = _own_ops(document, pf)
        if not own or any(op.get("type") not in SUPPORTED or op.get("type") != raw.get("type") for op, raw in own):
            return None, None, [], "ПФ содержит операции помимо резки и подготовки"
        kinds = {_op_kind(op, raw) for op, raw in own}
        if len(kinds) != 1:
            return None, None, [], MIXED
        kind = kinds.pop()
        config = _mapping(document.get("build_config"))
        several = sum(1 for raw in config.get("ops") or [] if _mapping(raw).get("type") in ALL_WIRE_CUTS) > 1
        factor = Decimal(unit_factors(operations)[pf.id])
        machines: dict[str, str] = {}
        lines = []
        for (op, raw), position in zip(own, pf.etk_positions):
            machine = _machine(op, machine_row)
            if machine is not None:
                machines.setdefault(*machine)
            if kind == CUT:
                items = _cut_items(op, raw, config, position, several)
            elif kind == LABELS:
                items = _label_items(op, raw)
            else:
                items = _tube_items(op, raw, config)
            for index, item in enumerate(items, 1):
                warnings = list(item["warnings"]) + ([] if machine else ["нет в ЭТК: станок"])
                qty = item["qty"]
                if qty is None:
                    warnings.append("нет в ЭТК: количество")
                    qty = Decimal(1)
                line = {"key": f"{position}:{index}", "kind": kind, "etk_position": position,
                        "art": item["art"], "name": item["name"], "length_mm": _plain(item["length"]),
                        "strip_a": item["strip_a"], "strip_b": item["strip_b"], "marking": item["marking"],
                        "text": item["text"], "place": item["place"], "qty": number(qty),
                        "per_unit": format((qty / factor).normalize(), "f"), "warnings": list(dict.fromkeys(warnings))}
                line["setup_key"] = digest(line_setup(line))[:16]
                line["setup_text"] = setup_text(line)
                lines.append(line)
        if len(machines) > 1:
            return None, None, [], "Операции ПФ на разных станках: " + ", ".join(machines.values())
        if not lines:
            return None, None, [], "В ЭТК ПФ нет строк резки"
        machine = next(({"key": key, "label": label} for key, label in machines.items()), None)
        return kind, machine, lines, ""
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, InvalidOperation) as error:
        return None, None, [], str(error) or "Недостаточно параметров резки"


def _material(line: Mapping) -> str:
    return _text(line.get("art") or line.get("name"))


def _side(side: Mapping | None) -> dict | None:
    if side is None:
        return None
    length = side.get("length_mm")
    return {"value": "" if length is None else _plain(Decimal(str(length))), "mode": side.get("mode") or "",
            "diameters": ""}


def line_setup(line: Mapping) -> tuple:
    """Setup identity of a line: cut — wire, strip A/B, laser marking; tubes and labels — the material threaded."""
    if line.get("kind") == CUT:
        return (CUT, *setup_identity(_material(line), _side(line.get("strip_a")), _side(line.get("strip_b")),
                                     line.get("marking") or ""))
    return (line.get("kind") or "", _material(line).casefold())


def _shown(value: object) -> str:
    return _plain(Decimal(str(value))).replace(".", ",") if value not in (None, "") else "—"


def setup_text(line: Mapping) -> str:
    """«Заправьте <провод> · зачистка А 20 мм / Б 20 мм» — the separator before the first line of a new setup."""
    material = _material(line) or ("провод (нет в ЭТК)" if line.get("kind") == CUT else "материал (нет в ЭТК)")
    parts = [f"Заправьте {material}"]
    if line.get("kind") == CUT:
        sides = [f"{_RU[side]} {_shown(line[f'strip_{side}'].get('length_mm'))} мм"
                 for side in ("a", "b") if line.get(f"strip_{side}") is not None]
        parts.append("зачистка " + " / ".join(sides) if sides else "без зачистки")
        if line.get("marking"):
            parts.append("лазер по всей длине" if line["marking"] == "full" else "лазер по краям")
    return " · ".join(parts)


def _length(line: Mapping) -> tuple[bool, Decimal]:
    value = line.get("length_mm")
    if value in (None, ""):
        return True, Decimal(0)
    return False, -Decimal(str(value))


def order_key(line: Mapping) -> tuple:
    """Owner-approved order (paper sheet 07.12): cut — wire → strip A → strip B → marking → length DESC → project → КБ →
    task; tubes — material → length DESC → КБ; labels — material → КБ → place."""
    setup = line_setup(line)
    item = item_order(str(line.get("item") or ""))
    task = str(line.get("task_number") or "")
    if line.get("kind") == CUT:
        return (setup, line.get("setup_key") or "", _length(line), str(line.get("project") or ""), item, task)
    if line.get("kind") == TUBES:
        return (setup, _length(line), item, task)
    return (setup, item, str(line.get("place") or ""), task)


def order_lines(lines: Sequence[Mapping]) -> list[dict]:
    """Lines in work order with `setup_change` set on the first line of every new setup."""
    ordered = [dict(line) for line in sorted(lines, key=order_key)]
    previous = None
    for line in ordered:
        line["setup_change"] = line.get("setup_key") != previous
        previous = line.get("setup_key")
    return ordered


def units_ready(lines: Sequence[Mapping], done: Mapping[str, Decimal]) -> Decimal:
    """Whole PF units the line progress covers: min over lines of ⌊done ÷ per_unit⌋ (no lines — none)."""
    if not lines:
        return Decimal(0)
    return min((Decimal(done.get(line["key"], 0)) / Decimal(line["per_unit"])).to_integral_value(rounding=ROUND_FLOOR)
               for line in lines)


def good_allowed(lines: Sequence[Mapping], done: Mapping[str, Decimal], target: Decimal, posted: Decimal) -> Decimal | None:
    """Good PF units a КБ-window hand-in of a combined group may add (walk 09.12: «Брак…» handed in 10 good with 3 of 14
    cuts ticked): only the sets the ticked lines cover beyond what the КБ already handed in (good + defects). None — a
    member without lines, where the window is the only hand-in."""
    if not lines:
        return None
    return max(Decimal(0), min(units_ready(lines, done), target) - posted)


def combined_recipe(project: str, site: str, document: Mapping | None, operations: Sequence[ProductionOperation],
                    pf: ProductionOperation, *, machine_row: Callable[[Mapping], bool] | None = None,
                    ) -> tuple[CuttingRecipe | None, str]:
    """The version-3 recipe of one PF: key = digest of `{version, kind, project, site, machine}` (the stored group recipe
    is exactly that identity — renaming the project recomputes the key from it); the member row carries the lines."""
    kind, machine, lines, refusal = pf_lines(document, operations, pf, machine_row=machine_row)
    if refusal:
        return None, refusal
    identity = {"version": BATCH_RECIPE_VERSION, "kind": kind, "project": normalize_project_number(project),
                "site": site, "machine": machine["key"] if machine else ""}
    first = next((line["length_mm"] for line in lines if line["length_mm"]), None)
    row = {"lines": lines, "line_recipe_key": digest(lines), "cut_length_mm": first, "labels": [],
           "cables_per_assembly": "1", "machine": machine,
           "pieces_per_assembly": number(sum(Decimal(line["qty"]) for line in lines)),
           "pf_per_assembly": number(unit_factors(operations)[pf.id]),
           "etk_codes": [item.code for item in pf.etk_ops]}
    return CuttingRecipe(pf.id, digest(identity), identity, row, (), kind), ""
