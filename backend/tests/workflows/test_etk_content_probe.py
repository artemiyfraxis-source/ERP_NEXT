"""app/workflows/etk_content_probe.py: every detector on a synthetic hit and on a synthetic clean card, and the command."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
from typing import Any

import pytest

from app.workflows import etk_content_probe as probe

SCRIPT = Path(probe.__file__)


# ── Synthetic documents ──

def step(text: str = "Выполнить переход.", tolerance: str = "", number: int = 1, kind: str = "Операция") -> dict[str, Any]:
    return {"number": str(number), "kind": kind, "text": text, "tolerance": tolerance}


def op(position: int = 1, type: str = "other", code: str = "OP_X", *, steps: list | None = None,
       tooling: list | None = None, safety: str = "", **extra: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "position": position, "type": type, "code": code, "fields": {}, "components": [], "semis": [], "result": [],
        "side": "", "connector": "", "connector_article": "", "title": "", "times": {"operation_seconds": "5"},
        "card": {"steps": [step()] if steps is None else steps, "tooling": tooling or [], "safety": safety},
    }
    body.update(extra)
    return body


def wire(art: str = "Провод А", **extra: Any) -> dict[str, Any]:
    return {"art": art, "name": art, "qty": 1, "length": 100, **extra}


def card(ops: list, *, config: dict | None = None, name: str = "Изделие", item: str = "КБ1", project: str = "П-1",
         **document: Any) -> dict[str, Any]:
    """`config.ops` — the recipe rows; absent ones are left empty, aligned by position."""
    config = dict(config or {})
    config.setdefault("ops", [{} for _ in ops])
    return {"project": project, "item": item, "served": {"product_name": name, "document": {
        "operations": ops, "build_config": config, "warnings": [], **document}}}


def one(operation: dict[str, Any], recipe: dict[str, Any] | None = None, **kwargs: Any) -> list[dict[str, Any]]:
    """A card of one operation."""
    config = dict(kwargs.pop("config", {}))
    config["ops"] = [recipe or {}]
    return [card([operation], config=config, **kwargs)]


def crimp(**values: Any) -> dict[str, Any]:
    end = {"ends": ["A"], "art": "Контакт К", "section": "0,2 мм²", "applicator": "S1", "crimpHeight": "0,4",
           "pullForce": "20", "strip": "3", "wire": "Провод А"}
    end.update(values)
    return end


def warn(position: int, text: str) -> list[str]:
    return [f"Операция {position} (OP_X): {text}"]


def text_of(code: str, text: str, **kwargs: Any) -> list[dict[str, Any]]:
    return one(op(code=code, steps=[step(text)], **kwargs))


def tool(name: str, inventory: str = "", program: str = "", section: str = "Инструмент") -> dict[str, str]:
    return {"name": name, "inventory_number": inventory, "program": program, "section": section}


def blocks(*ops_of_blocks: list[int], edges: list | None = None, titles: list[str] | None = None) -> dict[str, Any]:
    return {"blocks": [{"key": f"b{i}", "ops": list(ops), "name": (titles or [])[i] if titles else f"ПФ {i}"}
                       for i, ops in enumerate(ops_of_blocks)], "edges": edges or []}


Cards = list[dict[str, Any]]


def cases() -> dict[str, tuple[Cards, Cards]]:
    """detector id → (cards with exactly this defect, the same cards without it)."""
    out: dict[str, tuple[Cards, Cards]] = {}
    lug = {"wires": [wire("Наконечник Н"), wire("Провод А")]}
    out["lug-among-wires"] = (
        one(op(connector_article="Наконечник Н", fields={"wires": [wire("Наконечник Н")]}), config=lug),
        one(op(connector_article="Наконечник Н", fields={"wires": [wire("Провод А")]}), config={"wires": [wire()]}))
    cut = lambda **w: one(op(type="cutWireStrip", code="CUT_WIRE+2strip", fields={"wires": [wire("Кабель К")]}),
                          config={"wires": [wire("Кабель К", **w)]})
    out["multicore-as-one-wire"] = (
        cut() + [card([], config={"wires": [wire("Кабель К", cores=4)]}, item="КБ2")],
        cut(cores=4) + [card([], config={"wires": [wire("Кабель К", cores=4)]}, item="КБ2")])

    def cups(second_joint_tubes: bool) -> Cards:
        ops = [op(1, "insTut", "INS_TUT"), op(2, "solderConn", "SDR_X"), op(3, "heatTut", "HEAT_X"),
               op(4, "solderConn", "SDR_X")]
        recipe = [{"opKey": "insTut", "tutCount": 2 if second_joint_tubes else 4},
                  {"type": "solderConn", "wires": [wire(qty=2)]}, {"opKey": "heatTutA"},
                  {"type": "solderConn", "wires": [wire(qty=2)]}]
        return [card(ops, config={"tab": "complex", "ops": recipe})]
    out["cup-tubes-first-connector"] = (cups(False), cups(True))

    def cup_length(length: int) -> Cards:
        ops = [op(1, "cutWireStrip", "CUT_COAX+2strip"), op(2, "cutTut", "CUT_TUT"), op(3, "insTut", "INS_TUT")]
        recipe = [{"type": "cutWireStrip", "strip": {"lenA": "20", "lenB": "20"}},
                  {"tutParts": [{"count": 4, "len": length}]}, {"opKey": "insTut", "tutCount": 4}]
        return [card(ops, config={"ops": recipe})]
    out["cup-tube-longer-than-core"] = (cup_length(83), cup_length(20))

    over = lambda n, warnings: one(op(type="insTerm", housing={"n": 2}), {"wires": [wire(qty=n)]}, warnings=warnings)
    out["conductors-over-contacts"] = (over(6, []), over(6, warn(1, "контактов меньше проводов")))

    solder = lambda pins, warnings=(), code="SDR_X": one(
        op(type="solderConn", code=code, fields={"wires": [wire(pins=pins)]}), warnings=list(warnings))
    out["solder-no-pinout"] = (solder([]), solder([], code="SDR_W_W"))
    many = lambda pins: one(op(type="insTerm"), {"wires": [wire(qty=3)], "pins": pins})
    out["no-pinout-3plus-silent"] = (many([]), many([[1, 2, 3]]))
    out["no-pinout-warned"] = (
        one(op(type="insTerm"), {"wires": [wire(qty=3)]}, warnings=warn(1, "нет распиновки")),
        one(op(type="insTerm"), {"wires": [wire(qty=3)]}))

    pair = lambda text: one(op(type="solderConn", code="SDR_X", steps=[step(text)], fields={
        "wires": [wire("Провод красный"), wire("Провод чёрный")]}))
    out["redblack-no-sign"] = (pair("Припаять провода по таблице, припой 1+2."),
                               pair("Красный провод припаять к «+», чёрный — к «−»."))

    named = lambda shown: one(op(type="solderConn", connector_article="Разъём Р", side="A",
                                 fields={"wires": [wire(pins=shown)]}),
                              config={"pinout": {"ends": [{"end": "А1", "conn": "Разъём Р",
                                                           "wires": [wire(pins="V"), wire(pins="GND")]}]}})
    out["contact-names-lost"] = (named([]), named([1]))

    out["forbidden-step"] = (text_of("OP_X", "До инструкции операцию не выполнять."), text_of("OP_X", "Выполнить."))
    out["tool-not-in-shop"] = (one(op(tooling=[tool("Матрица — в цеху нет")])), one(op(tooling=[tool("Матрица")])))
    out["special-op-not-set"] = (text_of("PRS_FAKRA_X", "Усилие — не задано."), text_of("PRS_FAKRA_X", "Усилие 5 Н."))
    out["fixed-150-beside-range"] = (text_of("HEAT_FAKRA_X", "Усадить при 150 °C."),
                                     text_of("HEAT_FAKRA_X", "Усадить при 115…140 °C."))

    def bulkhead(cut_art: str) -> Cards:
        ops = [op(1, "cutTut", "CUT_TUT", components=[{"art": cut_art}]),
               op(2, "coaxHeat", "HEAT_FAKRA_BH_X", fields={"shrinkMaterials": [{"article": "ТТК 6/2"}]})]
        return [card(ops)]
    out["bulkhead-tube-never-cut"] = (bulkhead("ТУТ 4/2"), bulkhead("ТТК 6/2"))

    double = lambda section: one(op(code="PRS_HKX", fields={"crimpEnds": [crimp(wire="Провод 1,5 чёрный", section=section)]}),
                                 {"ep": {"double": True}})
    out["double-joint-one-wire"] = (double("1,5 мм² (16 AWG)"), double("3 мм²"))

    missing = lambda art, text: one(op(), {"ep": {"termArt": art}}, warnings=warn(1, text))
    out["norm-missing"] = (missing("Контакт К", "нет нормы терминала Контакт К"), missing("Контакт К", "другое"))
    out["norm-missing-comma"] = (missing("Наконечник 2,5", "нет нормы терминала"),
                                 missing("Наконечник 2.5", "нет нормы терминала"))
    unknown = lambda section: one(op(fields={"crimpEnds": [crimp(section=section)]}))
    out["unknown-size-silent"] = (unknown(""), unknown("0,2 мм²"))

    def one_crimp(end: str, text: str, strip: dict[str, bool] | None = None) -> Cards:
        fields = {"crimpEnds": [crimp(ends=[end])], "strip": strip or {"a": True, "b": True}}
        return one(op(type="cutWireCrimp", code="CUT_WIRE+1crimp", fields=fields, steps=[step(text)]),
                   {"strip": strip or {"a": True, "b": True}})
    out["crimp-b-text-about-a"] = (one_crimp("B", "Проверить узел опрессовки стороны А."),
                                   one_crimp("B", "Проверить узел опрессовки стороны В."))
    out["unworked-end-asked"] = (
        one(op(code="CUT_WIRE+1strip", steps=[step("Зачистка стороны А — нет в карте.")]), {"strip": {"b": True}}),
        one(op(code="CUT_WIRE+1strip", steps=[step("Зачистка стороны В — 5 мм.")]), {"strip": {"b": True}}))
    out["unworked-end-asked-crimp"] = (
        one_crimp("A", "Зачистка стороны В — нет в карте.", {"a": True, "b": False}),
        one_crimp("A", "Сторону В не зачищать.", {"a": True, "b": False}))

    press = lambda applicator, program="": one(op(code="PRS_TERMINAL_auto", fields={"applicator": applicator},
                                                  tooling=[tool("Станок", program=program, section="Оборудование")]))
    out["applicator-kinds-mixed"] = (press("S4/M4/A4"), press("S4/S5"))
    out["automat-without-s"] = (press("M4"), press("S4"))
    out["applicator-no-data"] = (press("S4", "⚠ НЕТ ДАННЫХ"), press("S4", "S4"))

    def stripped(cut_wire: str) -> Cards:
        ops = [op(1, "cutWireStrip", "CUT_WIRE+2strip", fields={"strip": {"a": True}, "wires": [wire(cut_wire)]}),
               op(2, "prsTerm", "PRS_TERMINAL_auto", side="A", fields={"applicator": "S1", "wires": [wire()]})]
        return [card(ops)]
    out["stripped-end-on-automat"] = (stripped("Провод А"), stripped("Провод Б"))

    typed = lambda length: one(op(type="cutWireCrimp", code="CUT_WIRE+2crimp", fields={
        "strip": {"lenA": length, "lenB": "2"}, "crimpBySection": [{"strip": "3.2"}]}))
    out["typed-strip-over-base"] = (typed("3,5"), typed("3,2"))

    mark = lambda text, code="HEAT_TYT_short": one(op(type="heatTut", code=code, connector="маркировка «1»",
                                                      steps=[step(text)]))
    out["mark-tube-on-joint"] = (mark("Надвинуть на зону соединения."), mark("Не сдвигать бирку с места."))
    out["mark-or-jacket-tube-on-joint"] = (mark("Надвинуть на зону соединения."), mark("Не сдвигать бирку с места."))

    tested = lambda text: text_of("OP_X", text)
    out["no-electrical-test"] = (tested("Собрать жгут."), tested("Прозвонить тестером."))

    def inserts(text: str) -> Cards:
        ops = [op(i, "insTerm", "INS_terminal_X", side=side, connector_article=f"Корпус {side}", steps=[step(text)],
                  fields={"wires": [wire(qty=2, pins=[1, 2])]}) for i, side in enumerate(("A", "B"), 1)]
        return [card(ops)]
    out["identical-wires-no-ringout"] = (inserts("Вставить контакты."), inserts("Прозвонить каждый провод."))
    out["same-name-wires-no-test"] = (inserts("Вставить контакты."), inserts("Прозвонить каждый провод."))

    def order(first_block: list[int], second_block: list[int]) -> Cards:
        return [card([op(1), op(2), op(3)], route=blocks(first_block, second_block, edges=[{"from": "b0", "to": "b1"}]))]
    out["pf-order"] = (order([1, 3], [2]), order([1], [2, 3]))

    pin = lambda code: one(op(type="coaxPinCrimp", code=code))
    out["pin-crimp-shield-card"] = (pin("PRS_SLEEVE_coax"), pin("PRS_PIN_coax"))
    out["coax-pin-tool-not-given"] = (pin("PRS_PIN_coax"), pin("PRS_X"))
    cap = lambda code: one(op(type="coaxCapScrew", code=code))
    out["screwed-cap-plug-card"] = (cap("INS_CAP"), cap("INS_CAP_SCREW"))

    seal = lambda first, second: [card([op(1, first, components=[{"art": "Г"}]), op(2, second, components=[{"art": "Г"}])],
                                       config={"ops": [{"type": first}, {"type": second}]})]
    out["seal-before-solder"] = (seal("seal", "solderConn"), seal("solderConn", "seal"))
    out["sealant-not-in-kit"] = (one(op(type="seal")), one(op(type="seal", components=[{"art": "Герметик"}])))

    coax = lambda control: [card([], config={"coax": {} if control is None else {"vswrControl": control}})]
    out["vswr-undecided"] = (coax(None), coax({"mode": "all"}))
    out["vswr-off-no-reason"] = (coax({"mode": "none"}), coax({"mode": "none", "reason": "решение"}))

    out["no-wires"] = (one(op(), warnings=warn(1, "не заданы провода")), one(op()))
    used = lambda art: one(op(components=[{"art": art}]), config={"wires": [wire("Шлейф Ш")]})
    out["bought-wire-never-issued"] = (used("Другое"), used("Шлейф Ш"))
    gauge = lambda awg: [card([], name="Сборка 28AWG 100 мм", config={"wires": [wire(f"Провод {awg}AWG")]})]
    out["name-gauge-differs"] = (gauge(30), gauge(28))

    strip_op = lambda code, text, type="stripCable", label="": one(op(type=type, code=code, steps=[step(text)]),
                                                                  {"label": label})
    gap = "Задать длину зачистки (нет в карте)."
    out["strip-step-gap"] = (strip_op("STRIP_WIRE", gap), strip_op("STRIP_WIRE", "Задать длину зачистки 3 мм."))
    out["core-strip-dropped"] = (strip_op("STRIP_WIRE", gap), strip_op("STRIP_WIRE", "Задать длину зачистки 3 мм."))
    jacket = "Снять оболочку на длину (нет в карте)."
    out["usb-jacket-again"] = (strip_op("STRIP_CABLE_usb_2.0", jacket), strip_op("STRIP_CABLE_usb_2.0", "Жилы 3 мм."))
    out["label-number-lost"] = (strip_op("STRIP_WIRE", gap, label="Зачистка (3 мм)"),
                                strip_op("STRIP_WIRE", gap, label="Зачистка жил"))

    silent = lambda strip, warnings=(): one(op(fields={"crimpEnds": [crimp(strip=strip)]}), warnings=list(warnings))
    out["contact-no-strip-silent"] = (silent(""), silent("", warn(1, "нет длины зачистки")))
    out["norm-gap-silent"] = (silent(""), silent("3"))

    shrink = lambda status, text: one(op(type="heatTut", code="HEAT_X", steps=[step(text)], fields={
        "shrinkRequirements": [{"status": status}]}))
    out["shrink-temp-not-in-step"] = (shrink("resolved", "Усадить по документации."),
                                      shrink("resolved", "Усадить при 90 … 120 °C."))
    out["shrink-unresolved"] = (shrink("missing", "Усадить."), shrink("resolved", "Усадить."))

    tube = lambda code, article: one(op(type="heatTut", code=code, fields={"shrinkMaterials": [{"article": article}]}))
    out["glue-card-plain-tube"] = (tube("HEAT_TTK_short", "ТУТ 4/2"), tube("HEAT_TTK_short", "ТТК 4/2"))
    out["plain-card-glue-tube"] = (tube("HEAT_TYT_short", "ТТК 4/2"), tube("HEAT_TYT_short", "ТУТ 4/2"))

    def put_on(joint_first: bool) -> Cards:
        joint, tut = op(1 if joint_first else 2, "solderConn"), op(
            2 if joint_first else 1, "insTut", "INS_TUT", steps=[step("Надеть до пайки и монтажа разъёма.")])
        return [card(sorted([joint, tut], key=lambda o: o["position"]), route=blocks([1, 2]))]
    out["before-solder-after-joint"] = (put_on(True), put_on(False))

    splice = lambda text: [card([op(1, "splice", "SDR_W_W", steps=[step(text)]), op(2, "heatTut", "HEAT_X")])]
    out["splice-card-does-tube-work"] = (splice("ТУТ усадить термовоздушной станцией."), splice("Спаять концы."))
    qty = lambda text: one(op(code="INS_TUT", steps=[step(text)]), config={"partQty": 50})
    out["batch-qty-in-tube-step"] = (qty("Надеть ТУТ — 50 шт."), qty("Надеть ТУТ — 1 шт. на изделие."))

    screen = lambda text, name="НВ4 0,2 белый": one(op(steps=[step(text)], fields={"wires": [wire(name)]}))
    out["screen-steps-unscreened"] = (screen("Расплести экран."), screen("Расплести экран.", "Кабель экранированный"))

    def braid(text: str, material: str = "Оплётка", cut_before: bool = True, terminals: bool = False) -> Cards:
        ops = [op(1, code="CUT_NEYLON" if cut_before else "OP_X"),
               op(2, code="INS_terminal_X" if terminals else "OP_X"), op(3, code="INS_BRAID", steps=[step(text)])]
        return [card(ops, config={"ops": [{}, {}, {"wrapName": material}]})]
    out["precut-braid-cut-again"] = (braid("Отрезать оплётку 200 мм."), braid("Взять нарезанный отрезок 200 мм."))
    out["glass-sleeve-melted"] = (braid("Оплавить торцы.", "Трубка стеклянная"), braid("Оплавить торцы.", "Оплётка"))
    out["braid-terminals-check-early"] = (braid("Проверить: терминалы смонтированы."),
                                          braid("Проверить: терминалы смонтированы.", terminals=True))

    out["cable-on-coax-card"] = (one(op(type="cutWireStrip", code="CUT_COAX+1strip")),
                                 one(op(type="cutWireStrip", code="CUT_CABLE+1strip")))

    crimping = lambda text="", tolerance="", **fields: one(op(code="CUT_WIRE+2crimp", steps=[step(text, tolerance)],
                                                              fields=fields))
    out["crimp-height-known-maker"] = (
        crimping("Настроить высоту обжима по документации изготовителя контакта.", crimpHeight="0,4"),
        crimping("Настроить высоту обжима 0,4 мм.", crimpHeight="0,4"))
    rows = [{"applicator": "S1", "strip": "3"}]
    out["applicator-known-maker"] = (
        crimping("Установить аппликатор по документации изготовителя.", crimpBySection=rows),
        crimping("Установить аппликатор S1.", crimpBySection=rows))
    out["strip-known-maker"] = (
        crimping("Задать зачистку по документации изготовителя.", crimpBySection=rows),
        crimping("Задать зачистку 3 мм.", crimpBySection=rows))
    out["insulation-height-demanded"] = (crimping("Проверить высоту обжима жилы и изоляции."),
                                         crimping("Проверить высоту обжима жилы."))
    out["bare-newton"] = (crimping("Проверить отрыв.", "Н"), crimping("Проверить отрыв.", "≥ 20 Н"))

    def coax_cut(sizes: dict, text: str = "Задать ступени.", tolerance: str = "") -> Cards:
        return one(op(type="coaxCut", code="CUT_COAX+2strip", fields={"coax": sizes},
                      steps=[step(text, tolerance, kind="Контроль")]))
    sizes = {"l1": "5", "l2": "10", "l3": "2"}
    out["coax-size-to-drawing"] = (coax_cut({"l1": "5", "l2": "10"}), coax_cut(sizes))
    out["coax-check-no-numbers"] = (coax_cut(sizes, "Проверить длины ступеней."),
                                    coax_cut(sizes, "Проверить длины ступеней.", "L1 5 ±0,2"))
    out["coax-check-no-tolerance"] = (coax_cut(sizes, "Проверить ступени."),
                                      coax_cut(sizes, "Проверить ступени.", "±0,2 мм"))
    out["contact-depth-see-base"] = (
        one(op(steps=[step("Проверить глубину.", "значение — в БД.КОАКС")])),
        one(op(steps=[step("Проверить глубину.", "1,5 ±0,2 мм")])))

    quantity = lambda norm: one(op(semis=[{"name": "Провода", "norm": norm}]))
    out["blank-quantity"] = (quantity(""), quantity("10"))
    output = lambda norm: one(op(type="stripCable", code="STRIP_WIRE", result=[{"name": "Провода", "norm": norm}]),
                              config={"partQty": 100})
    out["output-by-cores"] = (output("400"), output("100"))
    out["strip-output-not-batch"] = (output("90"), output("100"))
    taken = lambda norm: one(op(semis=[{"name": "Кабель К — 1 шт по 500 мм", "norm": norm}]),
                             config={"partQty": 50, "wires": [wire("Кабель К", cores=4)]})
    out["input-by-cores"] = (taken("200"), taken("50"))
    timed = lambda code, total: one(op(type="insTerm", code=code, time=[{"name": "t", "norm": total}]), {"tOp": "30"},
                                    config={"partQty": 50})
    out["rj45-time-by-cores"] = (timed("INS_RJ_cat5", "200"), timed("INS_RJ_cat5", "25"))
    out["usb-time-by-cores"] = (timed("SDR_USB_A_2.0", "100"), timed("SDR_USB_A_2.0", "25"))

    out["tin-no-length"] = (one(op(type="tin")), one(op(type="tin", fields={"strip": "5"})))
    out["splice-no-wires"] = (one(op(type="splice")), one(op(type="splice", fields={"spliceSets": [{"n": 2}]})))
    marking = lambda fields: one(op(code="INS_TUT", connector="маркировка «1»", fields=fields))
    out["mark-tube-no-place"] = (marking({}), marking({"markPlaces": [{"mm": 50}]}))
    housing = lambda code: one(op(code=code), {"opKey": "onHousingA1"})
    out["housing-parts-tube-card"] = (housing("INS_TUT"), housing("INS_HOUSING_PARTS"))

    def handover(second_input: str, source: str | None = None) -> Cards:
        row = {"name": second_input, **({"source": source} if source else {})}
        return [card([op(1, result=[{"name": "Провода нарезаны"}]), op(2, semis=[row])])]
    out["handover-name-unknown"] = (handover("Провода"), handover("Провода нарезаны"))

    def stale(second_input: str) -> Cards:
        return [card([op(1, semis=[{"name": "Кабель"}], result=[{"name": "Кабель разделан"}]),
                      op(2, semis=[{"name": second_input}])])]
    out["stale-input"] = (stale("Кабель"), stale("Кабель разделан"))
    put = lambda rows: one(op(type="insTut", code="INS_TUT", components=rows))
    out["put-on-tube-not-in-inputs"] = (put([]), put([{"art": "ТУТ 4/2мм"}]))

    def nodes(second: str) -> Cards:
        ops = [op(1, "insTerm", side="A", connector_article="Корпус"), op(2, "insTerm", side="A", connector_article=second)]
        return [card(ops, topology={"nodes": [{"id": "n"}]})]
    out["scheme-nodes-merged"] = (nodes("Корпус"), nodes("Другой корпус"))
    per_one = lambda name: one(op(result=[{"name": name}]))
    out["per-one-wire-name"] = (per_one("Обжато на 1 провод"), per_one("Обжато 4 жилы"))
    titled = lambda type: [card([op(1, type)], route=blocks([1], titles=["Провода со сростками"]))]
    out["splice-title-without-splice"] = (titled("other"), titled("splice"))

    paint = lambda text, art="Маркер М": one(op(code="MARK_CONN_PAINT", steps=[step(text)],
                                                fields={"connColor": {"art": art}}))
    out["colour-mark-place-self"] = (paint("Место меток брать из ЭТК."), paint("Метка у хвостовика."))
    out["colour-mark-no-article"] = (paint("Метка.", ""), paint("Метка."))
    out["no-time-norm"] = (one(op(times={"operation_seconds": ""})), one(op()))

    ref = lambda kind: one(op(steps=[step("Зачистить.", number=5, kind=kind),
                                     step("Ждать положительного результата перехода 5.", number=7)]))
    out["step-ref-not-a-check"] = (ref("Операция"), ref("Контроль"))
    out["provenance-on-sheet"] = (one(op(steps=[step(tolerance="±1 мм (принято технологом по умолчанию 01.01.2026)")])),
                                  one(op(steps=[step(tolerance="±1 мм")])))

    def micrometer(third: str) -> Cards:
        return [card([op(i, tooling=[tool("Микрометр", number)]) for i, number in enumerate(("СИ.1", "СИ.1", third), 1)])]
    out["tool-two-inventory-numbers"] = (micrometer("ОБ.9"), micrometer("СИ.1"))
    out["quantity-n-left"] = (text_of("OP_X", "Нарезать в количестве — количество N."), text_of("OP_X", "Нарезать 5 шт."))
    tube_cut = lambda tolerance: one(op(type="coaxCutTut", code="CUT_TUT_short", steps=[step("Отрезать.", tolerance)]))
    out["coax-tube-cut-no-tolerance"] = (tube_cut(""), tube_cut("±1 мм"))
    markers = lambda names: one(op(code="INS_MARK_AUTO", tooling=[tool(n, section="Оборудование") for n in names]))
    out["two-marking-machines"] = (markers(["Станок для печати", "Маркиратор флажковый"]),
                                   markers(["Станок для печати", "Лента для маркиратора"]))
    kit = {"gen_state": {"kit": [{"key": "ттк|ТТК 6/2"}, {"key": "маркировка|маркировка"}]}}
    out["kit-row-unused"] = (one(op(), config=kit), one(op(components=[{"art": "ТТК 6/2"}]), config=kit))
    ties = lambda rows: one(op(code="INS_стяжки", components=rows, result=[{"name": "Лента намотана"}]))
    out["ties-named-tape"] = (ties([]), ties([{"art": "Стяжка"}]))
    out["lug-high-voltage-text"] = (text_of("SDR_НК", "Не повредить изоляцию высоковольтного кабеля."),
                                    text_of("SDR_НК", "Не повредить изоляцию провода."))
    safety = lambda text: one(op(code="CTRL_VSWR_coax", safety=text))
    out["vswr-safety-about-dies"] = (safety("Замену матриц проводить обесточенно."), safety("Не касаться порта."))

    def sleeve(first: str) -> Cards:
        return [card([op(1, first), op(2, code="INS_SLEEVE_coax", steps=[step("Надеть гильзу вслед за ТУТ.")])])]
    out["sleeve-after-missing-tube"] = (sleeve("other"), sleeve("coaxInsTut"))
    out["twist-fix-no-material"] = (text_of("TWIST", "Зафиксировать повив (лента)."), text_of("TWIST", "Свить."))

    def rj(length: str) -> Cards:
        return [card([op(1, "cutWireStrip", fields={"strip": {"lenA": length}}),
                      op(2, "insTerm", "INS_RJ_cat5", steps=[step("Оболочка снята по операции резки (40 мм).")])])]
    out["rj45-jacket-40mm"] = (rj("20"), rj("40"))
    usb = lambda art: one(op(code="SDR_USB_A_2.0", connector_article=art, steps=[step("Закрепить разъём USB-A 2.0.")]))
    out["usb-a-title-on-micro"] = (usb("Штекер micro М"), usb("Штекер USB-A"))
    serial = lambda name: one(op(connector=name))
    out["serial-placeholder-name"] = (serial("XS{№}"), serial("XS1"))
    out["no-gen-rules"] = ([card([])], [card([], config={"genRules": 6})])
    accepted = lambda reason: [card([], accepted_warnings=[{"key": "k", "reason": reason}])]
    out["warning-accepted-dash"] = (accepted("-"), accepted("согласовано"))
    decimals = lambda text: one(op(code="CUT_WIRE+2strip", steps=[step(text)]))
    out["decimal-point-and-comma"] = (decimals("Отрезать L 200.5 мм, зачистить 2,5 мм."),
                                      decimals("Отрезать L 200,5 мм, зачистить 2,5 мм."))

    def after_contacts(contacts_first: bool) -> Cards:
        keys = ["coaxPinA", "coaxPinB", "coaxInsTut"] if contacts_first else ["coaxInsTut", "coaxPinA", "coaxPinB"]
        ops = [op(i, "coaxInsTut" if key == "coaxInsTut" else "coaxPin") for i, key in enumerate(keys, 1)]
        return [card(ops, config={"ops": [{"opKey": key} for key in keys]})]
    out["coax-tube-after-both-contacts"] = (after_contacts(True), after_contacts(False))
    pieces = lambda unit: one(op(type="cutTut", components=[{"art": "ТУТ", "unit": unit}]))
    out["cut-tube-in-pieces"] = (pieces("Шт."), pieces("М."))
    return out


CASES = cases()


def branch_cases() -> dict[str, tuple[str, Cards, Cards]]:
    """The other branches of the detectors that have more than one: name → (id, hit, clean)."""
    def press(*before: dict[str, Any]) -> Cards:
        machine = op(len(before) + 1, "prsTerm", "PRS_TERMINAL_auto", side="A", opKey="prsTermA1",
                     fields={"applicator": "S1", "wires": [wire()]})
        return [card([*before, machine])]

    cores = lambda key: op(1, "stripCable", "STRIP_X", opKey=key)
    strip_wire, between = op(1, "stripCable", "STRIP_WIRE"), op(2)

    def put_on(input_name: str) -> Cards:
        return one(op(code="INS_TUT", steps=[step("Надеть до пайки и монтажа разъёма.")],
                      semis=[{"name": input_name, "norm": "5"}]))

    def coax_tube(contacts: int) -> Cards:
        ops = [op(i, "coaxPinCrimp" if i <= contacts else "other") for i in (1, 2)]
        ops.append(op(3, "coaxInsTut", "INS_TUT", steps=[step("Надеть до пайки и монтажа разъёма.")]))
        return [card(ops, route=blocks([1], [2], [3]))]

    double = lambda section, name="UL1007 20 AWG": one(op(code="PRS_HKX", fields={"crimpEnds": [crimp(wire=name, section=section)]}), {"ep": {"double": True}})  # noqa: E731

    return {
        # «2×20 AWG» is the size of the two wires together (26.12.2026), though the name of one of them has it
        "two wires by their gauge": ("double-joint-one-wire", double("20 AWG"), double("2×20 AWG")),
        "two unlike wires": ("double-joint-one-wire", double("20 AWG"), double("22 AWG + 20 AWG")),
        "who meets whom is not said": ("double-joint-one-wire", double("20 AWG"), double("22 AWG, 20 AWG вместе")),
        "two wires by their section": ("double-joint-one-wire", double("1,5 мм² (16 AWG)", "НВ4 1,5"), double("2×1,5 мм² (16 AWG)", "НВ4 1,5")),
        "own strip operation": ("stripped-end-on-automat", press(cores("stripCoresA1")), press(cores("stripCoresB1"))),
        "STRIP_WIRE just before": ("stripped-end-on-automat", press(strip_wire), press(strip_wire, between)),
        "input already soldered": ("before-solder-after-joint", put_on("Кабель с припаянным разъёмом"),
                                   put_on("Кабель нарезан")),
        "coax tube after both contacts": ("before-solder-after-joint", coax_tube(2), coax_tube(1)),
    }


BRANCHES = branch_cases()


def write_dump(path: Path, cards: Cards) -> Path:
    path.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in cards), encoding="utf-8")
    return path


def hits(tmp_path: Path, cards: Cards, ident: str) -> dict[str, int]:
    return probe.counts(probe.run(probe.read_dump(write_dump(tmp_path / "dump.jsonl", cards)))[ident])


# ── Detectors ──

def test_every_detector_has_a_hit_and_a_clean_case():
    ids = [item.id for item in probe.DETECTORS]
    assert len(ids) == len(set(ids))
    assert set(CASES) == set(ids)


def test_every_finding_of_the_plan_has_a_detector():
    numbered = {int(item.finding) for item in probe.DETECTORS if item.finding.isdigit()}
    assert numbered == set(range(1, 45))


@pytest.mark.parametrize("ident", sorted(CASES))
def test_detector(tmp_path, ident):
    bad, clean = CASES[ident]
    assert hits(tmp_path, bad, ident)["cards"] >= 1, "синтетический дефект не найден"
    assert hits(tmp_path, clean, ident) == {"cards": 0, "hits": 0}


@pytest.mark.parametrize("name", sorted(BRANCHES))
def test_detector_branch(tmp_path, name):
    ident, bad, clean = BRANCHES[name]
    assert hits(tmp_path, bad, ident) == {"cards": 1, "hits": 1}
    assert hits(tmp_path, clean, ident) == {"cards": 0, "hits": 0}


def test_applicator_letters_are_read_in_both_alphabets(tmp_path):
    press = lambda applicator: one(op(code="PRS_TERMINAL_auto", fields={"applicator": applicator}))
    assert hits(tmp_path, press("\u04214"), "automat-without-s")["hits"] == 0  # Cyrillic «С4»
    assert hits(tmp_path, press("\u04104"), "automat-without-s")["hits"] == 1  # Cyrillic «А4»
    assert hits(tmp_path, press("A4/\u04105"), "applicator-kinds-mixed")["hits"] == 0  # one kind, two alphabets
    assert hits(tmp_path, press("A4/\u041c5"), "applicator-kinds-mixed")["hits"] == 1


def test_old_shapes_do_not_break_any_detector(tmp_path):
    """A document of an old card: no recipe, no fields, no card, no route."""
    bare = {"project": "П-1", "item": "КБ1", "served": {"document": {"operations": [{}, {"card": None, "fields": None}]}}}
    found = probe.run(probe.read_dump(write_dump(tmp_path / "dump.jsonl", [bare])))
    assert {key for key, value in found.items() if value} == {"no-electrical-test", "no-gen-rules", "no-time-norm"}


# ── The command ──

SECRET = "Секретный-текст-карточки"


def _dump(tmp_path: Path, name: str = "dump.jsonl", broken: bool = False, reverse: bool = False) -> Path:
    cards = [card([op(1, type="tin", steps=[step(SECRET)])], item="КБ2"),
             card([op(1, type="tin" if broken else "other", steps=[step(SECRET)])], item="КБ1")]
    return write_dump(tmp_path / name, cards[::-1] if reverse else cards)


def test_output_holds_counts_only_and_does_not_depend_on_the_order(tmp_path, capsys):
    assert probe.main(["--served", str(_dump(tmp_path)), "--cards"]) == 0
    first = capsys.readouterr().out
    assert probe.main(["--served", str(_dump(tmp_path, "other.jsonl", reverse=True)), "--cards"]) == 0
    assert capsys.readouterr().out == first
    assert SECRET not in first and "карточек 2, операций 2" in first
    line = next(row for row in first.splitlines() if " tin-no-length " in row)
    assert line.split()[:4] == ["38", "tin-no-length", "1", "1"] and line.endswith("F-R")


def test_only_selects_findings(tmp_path, capsys):
    assert probe.main(["--served", str(_dump(tmp_path)), "--only", "38,C"]) == 0
    rows = capsys.readouterr().out.splitlines()[2:]
    assert rows and all(row.split()[0] == "38" or row.startswith("C·") for row in rows)


def test_list_prints_identifiers_only(tmp_path, capsys):
    dump = str(_dump(tmp_path))
    assert probe.main(["--served", dump, "--list", "F-R"]) == 0
    assert capsys.readouterr().out == "П-1 / КБ2\n"
    assert probe.main(["--served", dump, "--list", "tin-no-length", "--cards"]) == 0
    assert capsys.readouterr().out == "П-1 / КБ2 · 1\n"


def test_list_refuses_an_unknown_or_shared_id(tmp_path, capsys):
    dump = str(_dump(tmp_path))
    assert probe.main(["--served", dump, "--list", "нет-такого"]) == 2
    assert probe.main(["--served", dump, "--list", "c29 F14"]) == 2  # one alias of several detectors
    assert capsys.readouterr().out == ""


def test_baseline_is_written_then_compared_and_growth_fails(tmp_path, capsys):
    base = tmp_path / "base.json"
    dump = str(_dump(tmp_path))
    assert probe.main(["--served", dump, "--baseline", str(base)]) == 0
    written = base.read_bytes()
    assert json.loads(written)["detectors"]["tin-no-length"] == {"cards": 1, "hits": 1}
    assert b"\r" not in written and SECRET.encode() not in written
    assert probe.main(["--served", dump, "--baseline", str(base)]) == 0
    capsys.readouterr()
    assert probe.main(["--served", str(_dump(tmp_path, "bad.jsonl", broken=True)), "--baseline", str(base)]) == 1
    out = capsys.readouterr().out
    assert "стало больше: " in out and "tin-no-length" in out.splitlines()[-1]
    assert base.read_bytes() == written  # never overwritten


def _tins(path: Path, *fields: dict[str, Any]) -> str:
    cards = [card([op(1, type="tin", fields=value)], item=f"КБ{number}") for number, value in enumerate(fields, 1)]
    return str(write_dump(path, cards))


def test_a_repaired_card_passes_against_the_baseline(tmp_path, capsys):
    base = str(tmp_path / "base.json")
    assert probe.main(["--served", _tins(tmp_path / "a.jsonl", {}, {}), "--baseline", base]) == 0
    capsys.readouterr()
    assert probe.main(["--served", _tins(tmp_path / "b.jsonl", {}, {"strip": "5"}), "--baseline", base]) == 0
    line = next(row for row in capsys.readouterr().out.splitlines() if " tin-no-length " in row)
    assert "-1 / -1" in line


def test_a_dump_of_another_size_is_not_compared(tmp_path, capsys):
    base = str(tmp_path / "base.json")
    assert probe.main(["--served", _tins(tmp_path / "a.jsonl", {}, {}), "--baseline", base]) == 0
    capsys.readouterr()
    assert probe.main(["--served", _tins(tmp_path / "cut.jsonl", {}), "--baseline", base]) == 2
    out = capsys.readouterr()
    assert out.out == "" and "базовый файл снят на 2" in out.err


def test_growth_outside_only_still_fails(tmp_path, capsys):
    base = str(tmp_path / "base.json")
    assert probe.main(["--served", _tins(tmp_path / "a.jsonl", {"strip": "5"}), "--baseline", base]) == 0
    capsys.readouterr()
    assert probe.main(["--served", _tins(tmp_path / "b.jsonl", {}), "--baseline", base, "--only", "44"]) == 1
    out = capsys.readouterr().out
    assert out.splitlines()[-1] == "стало больше: tin-no-length"
    assert not any(" tin-no-length " in row for row in out.splitlines())


def test_growth_of_a_reference_counter_does_not_fail(tmp_path, capsys):
    """The fix adds the missing warning: «warned» (finding «—») grows, the silent defect goes."""
    base = str(tmp_path / "base.json")

    def dump(name: str, warnings: list[str]) -> str:
        return str(write_dump(tmp_path / name, one(op(type="insTerm"), {"wires": [wire(qty=3)]}, warnings=warnings)))

    assert probe.main(["--served", dump("a.jsonl", []), "--baseline", base]) == 0
    capsys.readouterr()
    assert probe.main(["--served", dump("b.jsonl", warn(1, "нет распиновки")), "--baseline", base]) == 0
    out = capsys.readouterr().out
    assert "+1 / +1" in next(row for row in out.splitlines() if " no-pinout-warned " in row)
    assert "стало больше" not in out


@pytest.mark.parametrize("value", ["99", "3,нет", "D"])
def test_unknown_only_exits_2(tmp_path, capsys, value):
    assert probe.main(["--served", str(_dump(tmp_path)), "--only", value]) == 2
    out = capsys.readouterr()
    assert out.out == "" and "нет находки" in out.err


@pytest.mark.parametrize("body", [
    "", "не json\n", '{"project": "П-1"}\n', '{"served": {"document": {"rows": []}}}\n',
], ids=["empty", "not-json", "no-served", "no-operations"])
def test_not_a_served_dump_exits_2(tmp_path, capsys, body):
    path = tmp_path / "x.jsonl"
    path.write_text(body, encoding="utf-8")
    assert probe.main(["--served", str(path)]) == 2
    assert "ошибка:" in capsys.readouterr().err


@pytest.mark.parametrize("body", ["[]", '{"detectors": {}}'], ids=["not-an-object", "no-card-count"])
def test_broken_baseline_exits_2(tmp_path, body):
    base = tmp_path / "base.json"
    base.write_text(body, encoding="utf-8")
    assert probe.main(["--served", str(_dump(tmp_path)), "--baseline", str(base)]) == 2


def test_runs_as_a_lone_isolated_script(tmp_path):
    """`python -I <file>`: standard library only, nothing from `app.*`, UTF-8 without -X."""
    done = subprocess.run([sys.executable, "-I", str(SCRIPT), "--served", str(_dump(tmp_path)), "--list", "F-R"],
                          capture_output=True, timeout=60, cwd=tmp_path)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    assert done.stdout.decode("utf-8").splitlines() == ["П-1 / КБ2"]
    source = SCRIPT.read_text(encoding="utf-8")
    assert "from app" not in source and "import app" not in source and "sqlalchemy" not in source
