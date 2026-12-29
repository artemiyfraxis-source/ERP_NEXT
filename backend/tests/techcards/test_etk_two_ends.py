"""The result of an operation tells the end it worked on (29.12.2026): one rule for every card whose two ends are worked
on by separate operations; a card with one processed end keeps its names. All articles are invented."""

import re
from copy import deepcopy

import pytest

from app.modules.techcards.domain.route import pf_documents
from app.modules.techcards.etk_builder import build_etk


def _coax_config(ops, *, two=True, letters="АБ", **coax):
    config = {"mode": "coax", "partQty": 10, "assemblyName": "Кабель опытный", "assemblyIndex": "КБ1", "coax": {
        "cableArt": "ОК-1", "cableName": "ОК-1", "cableLength": 1055, "lengthBasis": "finished", "finishedLength": 1000,
        "lPlusA": 30, "lPlusB": 25, "tutArt": "ТУТ 4/2", "tutLength": 20,
        "sideA": {"article": "РП-1", "connName": "РП-1", "kind": "straight", "pinType": "обжим", "shield": "обжим"},
        **({"sideB": {"article": "РУ-2", "connName": "РУ-2", "kind": "angled", "pinType": "обжим", "shield": "обжим"}} if two else {}),
        **coax}, "ops": deepcopy(ops)}
    return {**config, "endLetters": letters} if letters else config


def _op(kind, side="", key="", **extra):
    return {"type": kind, "opKey": f"{key or kind}{side}", "templateId": "", "units": 1, "tOp": "5", **({"side": side} if side else {}), **extra}


CUT = _op("coaxCut", stripSides=["A", "B"])
LAST = _op("coaxConnColor", connColor={"color": "белый", "code": "WH"})


def _end(side, *, cap="coaxCapScrew"):
    """All operations of one end: sleeve, contact, metal body, sleeve crimp, cap, plastic housing."""
    return [_op("coaxPinCrimp", side), _op("coaxHousing", side, "coaxInsert"), _op("coaxShield", side), _op(cap, side),
            _op("coaxHousing", side, "coaxBody")]


SLEEVES = [_op("coaxInsSleeve", "A"), _op("coaxInsSleeve", "B")]


def _names(config):
    return [op["result"][0]["name"] for op in build_etk(config, [])["operations"]]


def _tells(name, letter):
    return re.search(rf"[Сс]торон[а-я]* (?:А и )?{letter}(?!\w)|\((?:А и )?{letter}\)|(?:: | и ){letter} — под", name)


@pytest.mark.parametrize("letters,second", [("АБ", "Б"), ("", "В")])
def test_every_operation_of_an_end_names_the_end_and_differs_from_its_input(letters, second):
    # The same operations on both ends (contact, body, sleeve, housing) and a different one (screwed / crimped cap).
    config = _coax_config([CUT, *SLEEVES, *_end("A"), *_end("B", cap="coaxCapCrimp"), LAST], letters=letters)
    document = build_etk(config, [])
    previous = ""
    for source, operation in zip(config["ops"], document["operations"]):
        name = operation["result"][0]["name"]
        if source.get("side"):
            assert _tells(name, second if source["side"] == "B" else "А"), name
            assert name != previous
            assert [row["name"] for row in operation["semis"]] == [previous]
        previous = name
    head = "Кабель ОК-1 1055 мм с корпусом РП-1 на стороне А; "
    sleeves = f"крышка разъёма завёрнута (А), втулка экрана обжата (А), втулка экрана надета, не обжата ({second})"
    names = [operation["result"][0]["name"] for operation in document["operations"]]
    assert names[8] == f"{head}центральный контакт обжат ({second}), {sleeves}"
    assert names[9] == f"{head}контакт в металлическом корпусе РУ-2 ({second}), {sleeves}"
    assert names[10] == (f"{head}контакт в металлическом корпусе РУ-2 ({second}), крышка разъёма завёрнута (А), "
                         f"втулки экрана обжаты (А и {second})")
    assert names[12] == (f"Кабель ОК-1 1055 мм с корпусами РП-1 (А) и РУ-2 ({second}); крышка разъёма обжата ({second}), "
                         f"крышка разъёма завёрнута (А), втулки экрана обжаты (А и {second})")
    assert names[-1] == "Кабель опытный"
    # The structured output says the same, one row per end.
    attrs = {row["label"]: row["value"] for row in document["operations"][8]["output"]["attrs"]}
    assert attrs["Сторона А: втулка экрана"] == "обжата"
    assert attrs[f"Сторона {second}: центральный контакт"] == "обжат" and attrs[f"Сторона {second}: втулка экрана"] == "надета, не обжата"
    assert document["operations"][8]["output"]["title"] == "Кабельная сборка с разъёмом А"  # a short noun: the ends are in the rows


def test_an_end_stripped_after_the_other_was_assembled():
    config = _coax_config([_op("coaxCut"), _op("coaxStrip", "A"), *_end("A"), _op("coaxInsSleeve", "B"), _op("coaxStrip", "B"),
                           *_end("B"), LAST])
    names = _names(config)
    assert names[7].endswith("втулка экрана обжата (А), втулка экрана надета, не обжата (Б)")
    assert "; конец разделан (Б), " in names[8]
    assert "; центральный контакт обжат (Б), " in names[9] and "конец разделан" not in names[9]


def test_contacts_of_both_ends_and_operations_of_both_ends_at_once():
    # The ordinary coax: the contacts one by one, the tubes and the sleeves of both ends in one operation (no side).
    config = _coax_config([CUT, _op("coaxPinCrimp", "A"), _op("coaxPinCrimp", "B"), _op("coaxInsSleeve", units=2),
                           _op("coaxHousing", "A"), _op("coaxHousing", "B"), _op("coaxShield", units=2),
                           _op("coaxCapScrew", units=2), LAST])
    head = "Кабель ОК-1 1055 мм с корпусами РП-1 (А) и РУ-2 (Б)"
    assert _names(config)[1:8] == [
        "Кабель ОК-1 1055 мм с обжатым центральным контактом на стороне А",
        "Кабель ОК-1 1055 мм с обжатыми центральными контактами (А и Б)",
        "Кабель ОК-1 1055 мм с обжатыми центральными контактами (А и Б); втулки экрана надеты, не обжаты",
        "Кабель ОК-1 1055 мм с корпусом РП-1 на стороне А; втулки экрана надеты, не обжаты",
        f"{head}; втулки экрана надеты, не обжаты",
        f"{head}; втулки экрана обжаты",
        f"{head}; крышка разъёма завёрнута, втулки экрана обжаты",  # one operation for both caps names no end
    ]


@pytest.mark.parametrize("side,letter,article", [("A", "А", "РП-1"), ("B", "Б", "РУ-2")])
def test_a_card_with_one_processed_end_keeps_its_names(side, letter, article):
    names = _names(_coax_config([_op("coaxCut", stripSides=[side]), _op("coaxInsSleeve", side), *_end(side), LAST]))
    cable = "Кабель ОК-1 1055 мм"
    housed = f"{cable} с корпусом {article} на стороне {letter}; "
    assert names == [  # as origin/main built them (a93aade0d)
        f"{cable}, конец {letter} разделан под {article}",
        f"{cable}, конец {letter} разделан под {article}; втулка экрана надета, не обжата",
        f"{cable} с обжатым центральным контактом на стороне {letter}; втулка экрана надета, не обжата",
        f"{housed}втулка экрана надета, не обжата",
        f"{housed}втулка экрана обжата",
        f"{housed}крышка разъёма завёрнута, втулка экрана обжата",
        f"{housed}крышка разъёма завёрнута, втулка экрана обжата",
        "Кабель опытный",
    ]


def _wire_config(sides, *, terminal_b="Т-2", scheme=False, **extra):
    wires = [{"art": "ПР-1", "name": "ПР-1", "color": "красный", "length": 200, "qty": 1}]
    terminals = {"A": "Т-1", "B": terminal_b}
    ops = [{"type": "cutWire", "opKey": "cut", "wires": wires, "tOp": "5"}]
    for side in sides:
        ops += [{"type": "prsTerm", "opKey": f"prs{side}", "side": side, "wires": wires, "tOp": "5", "ep": {
                    "label": f"Х{side}", "connName": f"К-{side}", "connArt": f"К-{side}", "termArt": terminals[side], "termName": terminals[side]}},
                {"type": "insTerm", "opKey": f"ins{side}", "side": side, "wires": wires, "tOp": "5",
                 "ep": {"label": f"Х{side}", "connName": f"К-{side}", "connArt": f"К-{side}", "termArt": terminals[side], "termName": terminals[side]}}]
    ops.append({"type": "insMark", "opKey": "mark", "marks": [], "tOp": "5"})
    config = {"partQty": 10, "assemblyName": "Жгут опытный", "assemblyIndex": "КБ2", "wires": wires, "ops": ops, "endLetters": "АБ", **extra}
    if scheme:
        config["route"] = {"source": "generated", "blocks": [
            {"key": "cut", "name": "Нарезанные провода", "ops": [1], "final": False, "kit": True},
            {"key": "end", "name": "", "ops": list(range(2, len(ops) + 1)), "final": True}],
            "edges": [{"from": "cut", "to": "end", "per_unit": 1, "item": ""}]}
    return config


@pytest.mark.parametrize("terminal_b", ["Т-1", "Т-2"])  # the same terminal on both ends; different ones
def test_wire_card_names_the_end_of_every_crimp_and_mount(terminal_b):
    document = build_etk(_wire_config("AB", terminal_b=terminal_b), [])
    names = [[row["name"] for row in op["result"]] for op in document["operations"]]
    assert names[1] == ["ПР-1 200мм, обжатый терминал Т-1 (сторона А)"] == [row["name"] for row in document["operations"][2]["semis"]]
    assert document["operations"][1]["time"][0]["name"] == names[1][0]
    assert names[2] == ["Сторона А собрана: провода вставлены в разъём К-A"]
    assert names[3] == [f"Сторона А собрана: провода вставлены в разъём К-A; обжаты терминалы {terminal_b} (сторона Б)"]
    assert names[4] == ["Сторона Б собрана: провода вставлены в разъём К-B"]


def test_wire_card_along_the_generated_scheme():
    names = [op["result"][0]["name"] for op in build_etk(_wire_config("AB", scheme=True), [])["operations"]]
    assert names[1:5] == ["Терминалы обжаты (сторона А)", "Контакты установлены в разъём (сторона А)",
                          "Терминалы обжаты (сторона Б)", "Контакты установлены в разъём (сторона Б)"]


@pytest.mark.parametrize("config,expected", [
    (_wire_config("A"), "ПР-1 200мм, обжатый терминал Т-1"),
    (_wire_config("A", scheme=True), "Терминалы обжаты"),
    (_wire_config("AB", scheme=True, bigAssembly=True), "Терминалы обжаты"),  # many ends, each block named by its label
])
def test_wire_cards_the_rule_leaves_alone(config, expected):
    assert build_etk(config, [])["operations"][1]["result"][0]["name"] == expected


# ── The connector set of an end stands on one operation: an explicit empty `parts` on the contact operation ──

SET = {"art": "РП-1", "name": "РП-1", "qty": 1}


def _taken(document, article="РП-1"):
    return [(op["type"], row["norm"]) for op in document["operations"] for row in op["components"] if row["art"] == article]


@pytest.mark.parametrize("kind", ["coaxPin", "coaxPinCrimp"])
def test_explicit_empty_parts_take_nothing_and_the_set_is_counted_once(kind):
    ops = [CUT, _op("coaxInsSleeve", "A", parts=[SET]), _op(kind, "A", parts=[]), _op(kind, "B"), LAST]
    document = build_etk(_coax_config(ops), [])
    assert document["operations"][2]["components"] == []
    assert _taken(document) == [("coaxInsSleeve", "10")]
    kit = [row for pf in pf_documents(document) for row in pf["components"] if row["art"] == "РП-1"]
    assert [row["norm"] for row in kit] == ["10"]
    assert _taken(document, "РУ-2") == [(kind, "10")]  # the other end has no key: its set stays on the contact
    assert build_etk(document["build_config"], [])["operations"] == document["operations"]


@pytest.mark.parametrize("kind", ["coaxPin", "coaxPinCrimp"])
@pytest.mark.parametrize("extra", [{}, {"parts": None}])
def test_without_the_list_the_contact_operation_takes_the_whole_connector_as_before(kind, extra):
    document = build_etk(_coax_config([CUT, _op("coaxInsSleeve", "A"), _op(kind, "A", **extra), _op(kind, "B", **extra), LAST]), [])
    assert [op["components"] for op in document["operations"]][1:4] == [
        [], [{"art": "РП-1", "name": "РП-1", "norm": "10", "unit": "Шт."}], [{"art": "РУ-2", "name": "РУ-2", "norm": "10", "unit": "Шт."}]]


# ── The middle label is measured from a named place ──

@pytest.mark.parametrize("coax,half", [({}, "500"), ({"lengthBasis": "cut"}, "527,5"), ({"lengthBasis": None}, "527,5")])
def test_middle_label_is_stated_from_connector_a(coax, half):
    from app.modules.techcards.etk_builder import _middle_mark_tolerance
    config = _coax_config([CUT], **coax)
    text = _middle_mark_tolerance([{"text": "ОП-1", "place": "middle"}], config)
    assert text.startswith(f"средняя — L/2 = {half} ±50 мм от торца разъёма А (")
    assert _middle_mark_tolerance([{"text": "ОП-1", "place": "A"}], config) == ""
    config["coax"].update(cableLength=None, finishedLength=None)
    assert _middle_mark_tolerance([{"text": "ОП-1", "place": "middle"}], config).startswith("средняя — середина кабеля ±50 мм")


def test_four_cables_one_end_in_the_common_housing_the_other_still_in_metal_bodies():
    hfm = {"article": "ЧК-4", "connName": "ЧК-4", "kind": "hfm", "pinType": "обжим", "shield": "обжим"}
    straight = {"article": "РП-1", "connName": "РП-1", "kind": "straight", "pinType": "обжим", "shield": "обжим"}
    ops = [CUT, *_end("B"), _op("coaxPinCrimp", "A"), _op("coaxHousing", "A", "coaxInsert"), _op("coaxShield", "A"),
           _op("coaxHousing", "A", "coaxBody"), LAST]
    names = _names(_coax_config(ops, cables=4, sideA=hfm, sideB=straight))
    assert "; центральный контакт обжат (А), " in names[6]
    assert "; контакты в металлических корпусах ЧК-4 (А), " in names[7]
    assert names[9].startswith("Четырёхканальная кабельная сборка HFM: корпус ЧК-4 на стороне А, ")
    assert "; корпус разъёма РП-1 установлен (Б), " in names[9]
