"""New operation shapes of the generator (389К.3, T2, 17.12.2026; contract — docs/architecture/techcards.md): identical
ends grouped «× N» (`epIds`, `units`, `groupEnds`), housing parts of a connector housing (`housingParts`), the thread
bandage (`lace`), potting with a compound (`pot`) and the screen braids gathered to solder cups (`shieldBundle`).

Every shape is gated on its new field: the same operation without it builds exactly as before. Synthetic data only —
the repo is public; the cards below are stand-ins with the wording the shop's templates use."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

import pytest

from app.modules.techcards import etk_builder
from app.modules.techcards.etk_builder import build_etk
from app.modules.techcards.operation_cards import OperationCardStep, OperationCardTemplate


DEFECT_4_4_2_12 = "4.4.2.12 Провод не на полную глубину чашки, более трёх проводов — Значительный."
THREE_WIRES = ("Ввести облуженную жилу в чашку контакта на полную глубину; в одной чашке — не более трёх проводов — по "
               "ГОСТ Р МЭК 61191-4-2019, п. 5.4.11.2; зазор от торца изоляции — по чертежу.")


def card(source: str, code: str, *steps: tuple[str, str], defects: str = "") -> OperationCardTemplate:
    return OperationCardTemplate(
        source_id=source, code=code, title=f"{code} | {source}", name=source, category="", designation="", revision="",
        safety="", defects=defects, raw_rows=(), tooling=(),
        steps=tuple(OperationCardStep(str(index), kind, text, "") for index, (kind, text) in enumerate(steps, start=1)))


CARDS = [
    card("sdr-db", "SDR_DB", ("Операция", "Закрепить разъём чашками вверх."), ("Операция", THREE_WIRES),
         ("Контроль", "Проверить заполнение чашек."), defects=DEFECT_4_4_2_12),
    card("sdr-db-reworded", "SDR_DB", ("Операция", "Ввести жилу в чашку; не более 3 проводов в чашке."),
         ("Контроль", "Проверить заполнение чашек.")),
    card("prs", "PRS_TERMINAL_hand", ("Операция", "Обжать терминалы."), ("Контроль", "Проверить высоту обжима.")),
    card("sdr-pin", "SDR_PIN", ("Операция", "Припаять провод к штекеру."), ("Контроль", "Проверить пайку.")),
    card("ins-term", "INS_term", ("Операция", "Вставить контакты в колодку."), ("Контроль", "Проверить фиксацию.")),
    card("housing", "INS_housing", ("Операция", "Собрать корпус разъёма."), ("Контроль", "Проверить корпус.")),
    card("lace", "INS_LACE", ("Операция", "Наложить бандаж нитью: 2–5 петель, узел затянуть."),
         ("Контроль", "Концы нити не длиннее 1 мм.")),
    card("pot", "POT_COMPOUND", ("Операция", "Залить места компаундом."), ("Контроль", "Компаунд без пузырей.")),
    card("ins-tut", "INS_TUT", ("Операция", "Надеть нарезанные термоусаживаемые трубки из комплекта операции по КД."),
         ("Контроль", "Контролировать трубки: количество, типоразмер и цвет — по КД."), defects="Трубка не та: другой типоразмер."),
]

WIRE = "МГТФ 0,2"


def solder(**extra: Any) -> dict[str, Any]:
    return {"type": "solderConn", "opKey": "solderConnA1", "templateId": "sdr-pin", "opNum": "SDR_PIN", "tOp": "10",
            "side": "A", "label": "Пайка штекера X1",
            "ep": {"connArt": "ШТ-4", "connName": "Штекер 4 мм", "termArt": "", "termName": "", "label": "X1"},
            "wires": [{"name": WIRE, "art": WIRE, "qty": 1, "length": 500}], "wireSources": [""], **extra}


def config(*ops: dict[str, Any], part_qty: int = 3) -> dict[str, Any]:
    return {"tab": "complex", "bigAssembly": True, "assemblyIndex": "Т.1", "assemblyName": "Жгут тестовый",
            "partQty": part_qty, "wires": [{"name": WIRE, "art": WIRE, "qty": 4, "length": 500}], "ops": list(ops)}


def build(*ops: dict[str, Any], part_qty: int = 3) -> dict[str, Any]:
    return build_etk(config(*ops, part_qty=part_qty), CARDS)


def grouped(**extra: Any) -> dict[str, Any]:
    ends = [{"epId": f"A{index}", "label": f"X{index}", "wire": WIRE, "pin": "1"} for index in range(1, 5)]
    return solder(**{"epIds": [end["epId"] for end in ends], "units": 4, "groupEnds": ends, "label": "Пайка штекеров X1…X4 × 4",
                     "wires": [{"name": WIRE, "art": WIRE, "qty": 4, "length": 500}], **extra})


def texts(operation: dict[str, Any]) -> list[str]:
    return [step["text"] for step in operation["card"]["steps"]]


# ── «× N»: identical ends of one ПФ ──

def test_a_grouped_solder_op_kits_n_connectors_times_the_run_and_carries_the_ends_table():
    operation = build(grouped())["operations"][0]
    assert operation["components"] == [{"art": "ШТ-4", "name": "Штекер 4 мм", "norm": "12", "unit": "Шт."}]
    assert operation["fields"]["groupEnds"] == [{"label": f"X{index}", "wire": WIRE, "pin": "1"} for index in range(1, 5)]
    assert operation["time"][0]["norm"] == "2"  # 10 s × 4 wires × 3 = 2 min: the wires of all ends
    assert operation["result"] == [{"name": "Жгут тестовый", "norm": "3", "unit": "Шт."}]  # one ПФ per product


def test_a_grouped_insert_op_kits_n_housings():
    op = grouped(type="insTerm", templateId="ins-term", opNum="INS_term", opKey="insTermA1")
    assert build(op)["operations"][0]["components"][0]["norm"] == "12"


def test_without_ep_ids_the_connector_is_one_per_product_as_before():
    plain = build(solder())["operations"][0]
    assert plain["components"][0]["norm"] == "3"
    assert "groupEnds" not in plain["fields"]
    # `units` alone (no `epIds`) changes nothing for a connector operation.
    assert build(solder(units=4))["operations"][0] == plain


def test_a_grouped_op_says_what_does_not_add_up():
    no_table = deepcopy(grouped())
    del no_table["groupEnds"]
    warnings = build(no_table)["warnings"]
    assert any("× 4" in text and "таблиц" in text for text in warnings)
    wrong = build(grouped(units=3))
    assert any("× 4" in text and "указано 3" in text for text in wrong["warnings"])
    assert not [text for text in wrong["warnings"] if "units" in text]
    assert wrong["operations"][0]["components"][0]["norm"] == "12"  # N = the ends, not `units`
    few = build(grouped(wires=[{"name": WIRE, "art": WIRE, "qty": 2, "length": 500}]))
    assert any("проводов 2" in text for text in few["warnings"])
    assert not [text for text in build(grouped())["warnings"] if "× 4" in text]


def test_a_single_ep_id_is_not_a_group():
    assert "groupEnds" not in build(solder(epIds=["A1"]))["operations"][0]["fields"]


# ── Housing parts ──

def housing(**extra: Any) -> dict[str, Any]:
    return {"type": "insHousing", "opKey": "housingA1", "templateId": "housing", "opNum": "INS_housing", "tOp": "60",
            "units": 1, "side": "A", "label": "Монтаж корпуса X1",
            "ep": {"connArt": "DB-25", "connName": "DB-25", "label": "X1"},
            "wires": [{"name": WIRE, "art": WIRE, "qty": 4, "length": 500}], "wireSources": [""], **extra}


def test_housing_parts_become_material_rows_per_housing_times_the_run():
    parts = [{"art": "КОЖ-25", "name": "Кожух DB-25", "qty": 1, "unit": "шт"},
             {"art": "ТВ-40 Ø30", "name": "Трубка ТВ-40 Ø30", "qty": "0,25", "unit": "м"}]
    operation = build(housing(housingParts=parts))["operations"][0]
    assert operation["components"] == [
        {"art": "КОЖ-25", "name": "Кожух DB-25", "norm": "3", "unit": "Шт."},
        {"art": "ТВ-40 Ø30", "name": "Трубка ТВ-40 Ø30", "norm": "0,75", "unit": "М."},
    ]
    two = build(housing(housingParts=parts[:1], units=2))["operations"][0]
    assert two["components"][0]["norm"] == "6"
    assert two["time"][0]["norm"] == "6"  # 60 s × 2 housings × 3


def test_a_housing_without_parts_issues_nothing_as_before():
    assert build(housing())["operations"][0]["components"] == []
    assert build(housing(housingParts=[]))["operations"][0] == build(housing())["operations"][0]


def test_a_housing_part_without_article_or_quantity_is_said_not_issued():
    document = build(housing(housingParts=[{"art": "", "name": "", "qty": 1}, {"art": "КОЖ-25", "qty": 0}]))
    assert document["operations"][0]["components"] == []
    assert any("корпус" in text.casefold() and "КОЖ-25" in text for text in document["warnings"])


# ── Thread bandage and potting ──

THREAD = {"art": "Нитки 10", "name": "Нитки капроновые", "qty": "2,5", "unit": "м"}
COMPOUND = {"art": "Компаунд К-1", "name": "Компаунд К-1", "qty": "0,05", "unit": "кг"}


def lace(**extra: Any) -> dict[str, Any]:
    return {"type": "lace", "opKey": "lace1", "templateId": "lace", "opNum": "INS_LACE", "tOp": "20",
            "label": "Нитяной бандаж", "places": 2, "end": "оба конца трубки ТВ-40 Ø15", "distanceMm": 20,
            "material": dict(THREAD), **extra}


def pot(**extra: Any) -> dict[str, Any]:
    return {"type": "pot", "opKey": "pot1", "templateId": "pot", "opNum": "POT_COMPOUND", "tOp": "40",
            "label": "Заливка компаундом", "places": 4, "material": dict(COMPOUND), **extra}


def test_a_lace_issues_its_thread_counts_its_places_and_names_them_first():
    operation = build(solder(), lace())["operations"][1]
    assert operation["components"] == [{"art": "Нитки 10", "name": "Нитки капроновые", "norm": "7,5", "unit": "М."}]
    assert operation["time"][0]["norm"] == "2"  # 20 s × 2 places × 3
    assert operation["fields"]["lace"] == {"places": 2, "end": "оба конца трубки ТВ-40 Ø15", "distanceMm": "20",
                                           "material": "Нитки капроновые"}
    first = texts(operation)[0]
    assert first.startswith("Места бандажа — 2: оба конца трубки ТВ-40 Ø15; от торца — 20 мм")
    assert "Нитки капроновые" in first
    assert operation["result"][0]["norm"] == "3"
    assert not build(solder(), lace())["warnings"]


def test_a_lace_without_a_cover_tube_says_nothing_about_one():
    operation = build(solder(), lace())["operations"][1]
    assert "cover" not in operation["fields"]["lace"]
    assert not any("ТУТ" in text or "Усадить" in text for text in texts(operation))
    assert not any("термовоздушн" in tool["name"] for tool in operation["card"]["tooling"])


def test_a_lace_cover_tube_is_put_on_slid_over_and_checked_by_the_field():
    operation = build(solder(), lace(cover={"art": "ТУТ 18/6", "name": "ТУТ 18/6 черная", "lengthMm": "50"}))["operations"][1]
    assert operation["fields"]["lace"]["cover"] == {"name": "ТУТ 18/6 черная", "lengthMm": "50"}
    steps = operation["card"]["steps"]
    said = [step["text"] for step in steps]
    assert said[0].startswith("Места бандажа — 2")
    assert said[1] == "Надеть на жгут отрезки ТУТ 18/6 черная L 50 мм — 2 шт, по одному на место бандажа, и отодвинуть их от мест бандажа."
    slide = next(index for index, text in enumerate(said) if text.startswith("Надвинуть отрезок ТУТ 18/6 черная на каждый бандаж"))
    first_check = next(index for index, step in enumerate(steps) if step["kind"] == "Контроль")
    # Order: tube on, bandage, tube over the bandage, shrink — then the checks.
    assert slide == first_check - 2 and said[slide + 1].startswith("Усадить отрезки термовоздушной станцией")
    assert steps[-1]["kind"] == "Контроль" and steps[-1]["tolerance"] == "по чертежу"
    assert steps[-1]["text"].startswith("Проверить на каждом бандаже отрезок ТУТ 18/6 черная L 50 мм: бандаж под ним посередине, трубка усажена")
    assert [tool["name"] for tool in operation["card"]["tooling"] if tool["section"] == "Оборудование"] == [
        "Станция паяльная термовоздушная (фен) — для усадки ТУТ поверх бандажа"]
    assert [step["number"] for step in steps] == [str(n) for n in range(1, len(steps) + 1)]
    # The thread stays the only kit row: the tube pieces come from the tube cut.
    assert [row["art"] for row in operation["components"]] == ["Нитки 10"]


def test_the_cover_pieces_are_an_input_of_the_bandage_not_of_the_first_op_of_the_block():
    cut = {"type": "cutTut", "opKey": "cutTubes", "templateId": "housing", "opNum": "CUT_TUT_short", "tOp": "1",
           "label": "Резка трубок", "tutParts": [{"art": "ТУТ 18/6 черная", "name": "ТУТ 18/6 черная", "count": 2, "len": "50"},
                                                 {"art": "ТТК 8/2", "name": "ТТК 8/2", "count": 1, "len": "20"}]}
    first = solder(opKey="solderConnA1")
    bandage = lace(cover={"art": "ТУТ 18/6 черная", "name": "ТУТ 18/6 черная", "lengthMm": "50"})
    cfg = config(cut, first, bandage)
    cfg["route"] = {"source": "generated",
                    "blocks": [{"key": "pf-tubes", "name": "Резка трубок", "ops": [1], "kit": True, "final": False},
                               {"key": "pf-final", "name": "Жгут тестовый", "ops": [2, 3], "final": True}],
                    "edges": [{"from": "pf-tubes", "to": "pf-final", "per_unit": 1, "item": "ТУТ 18/6 — 2 шт; ТТК 8/2 — 1 шт"}]}
    operations = build_etk(cfg, CARDS)["operations"]
    assert [row["name"] for row in operations[1]["semis"]] == ["ТТК 8/2 — 1 шт"]
    taken = [row["name"] for row in operations[2]["semis"]]
    assert "ТУТ 18/6 — 2 шт" in taken and "ТТК 8/2 — 1 шт" not in taken
    # Without a cover the same scheme gives everything to the first op, as before.
    bare = config(cut, first, lace())
    bare["route"] = cfg["route"]
    plain = build_etk(bare, CARDS)["operations"]
    assert [row["name"] for row in plain[1]["semis"]] == ["ТУТ 18/6 — 2 шт", "ТТК 8/2 — 1 шт"]


def _branch_scheme(bandage: dict[str, Any], tubes_item: str) -> list[dict[str, Any]]:
    """Kit «Резка трубок» + branch ПФ → product (trunk op, bandage): the inputs of each op."""
    cut = {"type": "cutTut", "opKey": "cutTubes", "templateId": "housing", "opNum": "CUT_TUT_short", "tOp": "1",
           "label": "Резка трубок", "tutParts": [{"art": "ТУТ 18/6 черная", "name": "ТУТ 18/6 черная", "count": 3, "len": "50"}]}
    branch = solder(opKey="solderConnA1", label="Пайка X1")
    first = solder(opKey="solderConnB1", side="B", label="Пайка X2")
    cfg = config(cut, branch, first, bandage)
    cfg["route"] = {"source": "generated",
                    "blocks": [{"key": "pf-tubes", "name": "Резка трубок", "ops": [1], "kit": True, "final": False},
                               {"key": "pf-A1", "name": "Ветвь X1, сторона А", "ops": [2], "final": False},
                               {"key": "pf-final", "name": "Жгут тестовый", "ops": [3, 4], "final": True}],
                    "edges": [{"from": "pf-tubes", "to": "pf-final", "per_unit": 1, "item": tubes_item},
                              {"from": "pf-A1", "to": "pf-final", "per_unit": 1, "item": "Ветвь X1, сторона А"}]}
    return build_etk(cfg, CARDS)["operations"]


def test_a_cover_keeps_the_branch_input_of_the_first_op_and_splits_a_shared_tube():
    cover = {"art": "ТУТ 18/6 черная", "name": "ТУТ 18/6 черная", "lengthMm": "50"}
    operations = _branch_scheme(lace(cover=cover), "ТУТ 18/6 — 3 шт")
    first, bandage = [[row["name"] for row in op["semis"]] for op in operations[2:4]]
    # The assembled branch stays an input of the product's first op; of 3 pieces of the same tube 2 (places) go to the
    # bandage, 1 stays where it is used.
    assert "Ветвь X1, сторона А" in first and "ТУТ 18/6 — 1 шт" in first
    assert "ТУТ 18/6 — 2 шт" in bandage and "Ветвь X1, сторона А" not in bandage
    plain = _branch_scheme(lace(), "ТУТ 18/6 — 3 шт")
    assert [row["name"] for row in plain[2]["semis"]] == ["ТУТ 18/6 — 3 шт", "Ветвь X1, сторона А"]


def test_a_cover_without_length_says_by_the_drawing():
    operation = build(solder(), lace(cover={"name": "ТУТ 18/6"}))["operations"][1]
    assert operation["fields"]["lace"]["cover"] == {"name": "ТУТ 18/6", "lengthMm": ""}
    assert any("ТУТ 18/6 (длина — по чертежу) — 2 шт" in text for text in texts(operation))


def test_a_pot_issues_its_compound_and_counts_its_places():
    operation = build(solder(), pot())["operations"][1]
    assert operation["components"] == [{"art": "Компаунд К-1", "name": "Компаунд К-1", "norm": "0,15", "unit": "кг"}]
    assert operation["time"][0]["norm"] == "8"  # 40 s × 4 places × 3
    assert texts(operation)[0].startswith("Места заливки — 4. Компаунд — Компаунд К-1")
    assert operation["fields"]["pot"] == {"places": 4, "material": "Компаунд К-1"}


def test_a_compound_row_without_a_grade_is_not_named_twice_and_is_said():
    bare = {"art": "Компаунд", "name": "Компаунд", "qty": "1", "unit": "шт"}
    built = build(pot(material=bare))
    operation = built["operations"][0]
    assert texts(operation)[0] == "Места заливки — 4. Компаунд — марка — по чертежу, не задана."
    assert operation["fields"]["pot"]["material"] == ""
    assert operation["components"][0]["art"] == "Компаунд"  # the kit row is still issued
    assert any("не задана марка компаунда («Компаунд»)" in text for text in built["warnings"])
    assert not [text for text in build(pot())["warnings"] if "марка компаунда" in text]


def test_a_pot_lists_its_potted_ends_and_says_when_they_do_not_match_the_places():
    ends = [{"epId": f"A{index}", "label": f"X{index}", "wire": WIRE, "pin": "1"} for index in range(1, 5)]
    built = build(pot(groupEnds=ends))
    assert built["operations"][0]["fields"]["groupEnds"] == [{"label": f"X{index}", "wire": WIRE, "pin": "1"} for index in range(1, 5)]
    assert not [text for text in built["warnings"] if "залитых концов" in text]
    assert any("мест 3, а залитых концов в таблице 4" in text for text in build(pot(places=3, groupEnds=ends))["warnings"])
    # Без таблицы — как прежде: ни строки, ни предупреждения.
    plain = build(pot())
    assert "groupEnds" not in plain["operations"][0]["fields"]
    assert not [text for text in plain["warnings"] if "залитых" in text]


@pytest.mark.parametrize("make", [lace, pot])
def test_a_lace_or_pot_without_material_or_places_is_said(make):
    warnings = build(make(material={}))["warnings"]
    assert any("из состава" in text for text in warnings)
    assert build(make(material={}))["operations"][0]["components"] == []
    assert any("мест" in text for text in build(make(places=0))["warnings"])


def test_lace_and_pot_hand_on_short_scheme_steps():
    from app.modules.techcards.etk_builder import _scheme_step
    assert _scheme_step(lace(), config()) == "Бандаж наложен"
    assert _scheme_step(pot(), config()) == "Место залито компаундом"


# ── Screen braids to solder cups ──

def braids(method: str) -> dict[str, Any]:
    return solder(templateId="sdr-db", opNum="SDR_DB", shieldBundle={"contacts": [1, 20, 21], "method": method})


def test_the_drawing_method_replaces_the_three_wires_clause():
    operation = build(braids("свить оплётки в вывод и паять в чашку"))["operations"][0]
    step = texts(operation)[1]
    assert ("в одной чашке — не более трёх проводов, кроме контактов 1, 20, 21 (оплётки экранов: свить оплётки в вывод и "
            "паять в чашку) — по ГОСТ Р МЭК 61191-4-2019, п. 5.4.11.2;") in step
    assert operation["card"]["defects"].startswith(DEFECT_4_4_2_12)
    assert operation["card"]["defects"].endswith("Контакты 1, 20, 21 (оплётки экранов): число проводов в чашке — по чертежу, "
                                                 "не дефект 4.4.2.12.")
    assert step.endswith("зазор от торца изоляции — по чертежу.")
    assert operation["fields"]["shieldBundle"] == {"contacts": "1, 20, 21", "method": "свить оплётки в вывод и паять в чашку"}
    assert not build(braids("свить оплётки в вывод и паять в чашку"))["warnings"]


@pytest.mark.parametrize("method", ["", "  ", "не задано"])
def test_no_method_blocks_issue(method):
    document = build(braids(method))
    assert any("способ" in text and "1, 20, 21" in text for text in document["warnings"])
    assert "не задано" in texts(document["operations"][0])[1]


def test_a_card_without_the_clause_gets_the_line_before_its_checks():
    op = solder(shieldBundle={"contacts": "5", "method": "перемычкой"})
    steps = texts(build(op)["operations"][0])
    assert steps[1] == "Оплётки экранов — на контакты 5: перемычкой."
    assert steps[2] == "Проверить пайку."


def test_without_shield_bundle_the_clause_stays():
    assert "не более трёх проводов" in texts(build(solder(templateId="sdr-db", opNum="SDR_DB"))["operations"][0])[1]


def test_a_reworded_limit_gets_the_line_and_a_warning():
    op = solder(templateId="sdr-db-reworded", opNum="SDR_DB", shieldBundle={"contacts": [1], "method": "перемычкой"})
    document = build(op)
    assert texts(document["operations"][0])[1] == "Оплётки экранов — на контакты 1: перемычкой."
    assert any("своими словами" in text for text in document["warnings"])
    assert not build(solder(templateId="sdr-db-reworded", opNum="SDR_DB"))["warnings"]


def test_without_shield_bundle_the_defects_stay():
    assert build(solder(templateId="sdr-db", opNum="SDR_DB"))["operations"][0]["card"]["defects"] == DEFECT_4_4_2_12


# ── Terminals of a grouped crimp: counted per end ──

def crimp(rows: list[tuple[str, str]], ep: dict[str, Any] | None = None, **extra: Any) -> dict[str, Any]:
    """`rows` — (end id, contact) per wire end of the group."""
    ids = list(dict.fromkeys(end for end, _ in rows))
    return {"type": "prsTerm", "opKey": "prsA1", "templateId": "prs", "opNum": "PRS_TERMINAL_hand", "tOp": "6", "side": "A",
            "label": "Обжим терминалов", "epIds": ids, "units": len(ids),
            "groupEnds": [{"epId": end, "label": f"X{end}", "wire": WIRE, "pin": pin} for end, pin in rows],
            "ep": {"termArt": "ТЕР-1", "termName": "Терминал 1", "label": "X1", **(ep or {})},
            "wires": [{"name": WIRE, "art": WIRE, "qty": len(rows), "length": 500}], "wireSources": [""], **extra}


def terminals(op: dict[str, Any]) -> str:
    return build(op, part_qty=2)["operations"][0]["components"][0]["norm"]


def test_double_cavities_are_counted_per_end():
    # «× 3», 3 wires per end, two of them in cavity 1: 2 terminals per end → 6 per product, 12 for a run of 2.
    rows = [(end, pin) for end in ("A1", "A2", "A3") for pin in ("1", "1", "2")]
    assert terminals(crimp(rows, {"doublePins": [1]})) == "12"


def test_wires_per_terminal_are_counted_per_end():
    # perTerm 2, 3 wires per end: 2 terminals per end → 6 per product (not ceil(9 / 2) = 5).
    rows = [(end, pin) for end in ("A1", "A2", "A3") for pin in ("1", "2", "3")]
    assert terminals(crimp(rows, {"double": True, "perTerm": 2})) == "12"


def test_ends_of_different_size_are_counted_each_by_its_own_rows():
    rows = [("A1", "1"), ("A1", "1"), ("A1", "2"), ("A2", "1")]  # A1: cavity 1 doubled → 2; A2: 1
    assert terminals(crimp(rows, {"doublePins": [1]})) == "6"


def test_a_grouped_crimp_without_table_splits_even_wires_and_refuses_odd_ones():
    even = crimp([(end, "1") for end in ("A1", "A1", "A2", "A2")], {"double": True, "perTerm": 2}, groupEnds=[])
    assert terminals(even) == "4"
    odd = crimp([("A1", "1"), ("A1", "1"), ("A2", "1")], {"double": True, "perTerm": 2}, groupEnds=[])
    assert any("не делятся по концам" in text for text in build(odd)["warnings"])


def test_a_crimp_without_ep_ids_counts_as_before():
    plain = crimp([("A1", "1"), ("A1", "1"), ("A1", "2")], {"doublePins": [1]}, epIds=[], groupEnds=[])
    assert terminals(plain) == "4"  # 3 wires − 1 doubled cavity = 2 per product


def test_the_ends_table_must_match_the_ends():
    op = grouped()
    op["groupEnds"][0]["epId"] = "B9"
    op["groupEnds"][1]["pin"] = ""
    warnings = build(op)["warnings"]
    assert any("нет строк у A1" in text and "лишние B9" in text for text in warnings)
    assert any("без обозначения, провода или контакта — 1" in text for text in warnings)


def test_a_grouped_housing_counts_its_ends():
    ends = [{"epId": f"A{index}", "label": f"X{index}", "wire": WIRE, "pin": "1"} for index in (1, 2)]
    op = housing(epIds=["A1", "A2"], units=2, groupEnds=ends, housingParts=[{"art": "КОЖ-25", "name": "Кожух", "qty": 1, "unit": "шт"}])
    operation = build(op)["operations"][0]
    assert operation["components"][0]["norm"] == "6"
    assert operation["time"][0]["norm"] == "6"
    assert operation["fields"]["groupEnds"] == [{"label": "X1", "wire": WIRE, "pin": "1"}, {"label": "X2", "wire": WIRE, "pin": "1"}]


def test_a_material_without_unit_is_said_and_never_becomes_pieces():
    document = build(pot(material={**COMPOUND, "unit": ""}))
    assert document["operations"][0]["components"][0]["unit"] == ""
    assert any("нет единицы" in text and "Компаунд К-1" in text for text in document["warnings"])


def test_the_sealing_op_hands_on_an_entry_sealed_not_a_housing_assembled():
    from app.modules.techcards.etk_builder import _scheme_step
    seal = {"type": "insHousing", "opKey": "sealTubeA1", "templateId": "housing", "opNum": "INS_SEAL_TUBE", "tOp": "25",
            "label": "Уплотнение входа X1", "units": 1, "housingParts": [{"art": "ТВ-40 30", "name": "ТВ-40 30", "qty": 0.25, "unit": "м"}]}
    assert _scheme_step(seal, config()) == "Вход уплотнён"
    assert _scheme_step({**seal, "opNum": "INS_housing_2RM"}, config()) == "Корпус собран"


# ── «Надеть детали корпуса» (генератор, правила 3): текст о деталях, не о трубках ──

def housing_on(**extra: Any) -> dict[str, Any]:
    return {"type": "insTut", "opKey": "insSleeves", "templateId": "ins-tut", "opNum": "INS_TUT", "harness": True, "tutCount": 0,
            "label": "Надеть детали корпуса", "housingOn": [{"art": "Патрубок П-16", "end": "X1", "side": "A"},
                                                          {"art": "Патрубок П-16", "end": "X2", "side": "B"}], **extra}


def test_housing_parts_put_on_speak_of_the_parts_not_of_tubes():
    document = build(housing_on())
    operation = document["operations"][0]
    steps = texts(operation)
    assert steps[0] == "Надеть на кабель до пайки детали корпуса из комплекта операции: Патрубок П-16 — 1 шт. на конец X1; Патрубок П-16 — 1 шт. на конец X2."
    assert "ориентация по чертежу разъёма" in steps[1]
    assert "за зону разделки и пайки" in steps[2]
    assert operation["card"]["steps"][-1]["kind"] == "Контроль"
    assert steps[-1] == "Детали корпуса надеты все (2 шт.), каждая на свой конец, обращена к разъёму, вне зоны пайки"
    assert not any("трубк" in text.lower() for text in steps)
    assert "shrinkRequirements" not in operation["fields"]
    assert operation["card"]["defects"].startswith("Деталь корпуса не надета до пайки")


def test_housing_parts_with_tubes_keep_the_tube_steps_and_add_the_parts():
    steps = texts(build(housing_on(tutCount=2, tutArt="ТУТ 6/3"))["operations"][0])
    assert any("трубки" in text for text in steps)
    assert any(text.startswith("Надеть на кабель до пайки детали корпуса") for text in steps)


def test_tube_put_on_without_parts_is_unchanged():
    operation = build(housing_on(housingOn=None, tutCount=2, tutArt="ТУТ 6/3"))["operations"][0]
    assert not any("детали корпуса" in text for text in texts(operation))


# ── Разъёмный кожух и оплётки на контактах: строки карты сборки корпуса и пайки ──

HOOD_CARD = card("housing-db", "INS_housing_DB/DH/СНП",
                 ("Контроль", "Проверить, что детали кожуха (кожух, кабельный зажим, втулка) надеты на кабель до заделки контактов."),
                 ("Операция", "Подключить экран кабеля к зажиму кожуха по чертежу."),
                 ("Операция", "Собрать кожух: уложить провода без перекручивания и защемления."),
                 ("Контроль", "Проверить собранный соединитель: экран подключён, кожух собран, винты затянуты."),
                 defects="1. Критические — не допускаются:\n4.7.2 Детали кожуха не надеты до заделки; 4.7.12 Экран не подключён.")
SOLDER_CARD = card("sdr-db-put", "SDR_DB", ("Операция", "Надеть на кабель до пайки отрезки ТУТ на провода и детали кожуха, надеваемые на кабель."))


def hood(**extra: Any) -> dict[str, Any]:
    return {"type": "insHousing", "opKey": "housingA1", "templateId": "housing-db", "opNum": "INS_housing_DB/DH/СНП", "side": "A",
            "units": 1, "label": "Сборка корпуса после пайки X1", "wires": [{"name": WIRE, "art": WIRE, "qty": 1, "length": 500}], **extra}


def test_a_split_hood_is_closed_around_the_soldered_connector_and_braids_stay_on_their_contacts():
    operation = build_etk(config(hood(hoodSplit=True, braidContacts="1, 20")), [HOOD_CARD])["operations"][0]
    steps = texts(operation)
    assert steps[0].startswith("Кожух разъёмный (две половины): до пайки на кабель не надевается")
    assert steps[1] == "Экран к зажиму кожуха не подключать: оплётки экранов — на контактах 1, 20 (операция пайки)."
    assert steps[2].startswith("Сложить половины кожуха вокруг распаянного разъёма: ")
    assert "оплётки экранов — на контактах 1, 20" in steps[3]
    assert "4.7.2" not in operation["card"]["defects"] and "4.7.12" in operation["card"]["defects"]
    solder_op = solder(templateId="sdr-db-put", opNum="SDR_DB", hoodSplit=True)
    assert texts(build_etk(config(solder_op), [SOLDER_CARD])["operations"][0])[0] == \
        "Надеть на кабель до пайки отрезки ТУТ на провода; кожух разъёмный — его половины ставят после пайки."


def test_a_hood_without_the_new_fields_keeps_the_card_text():
    operation = build_etk(config(hood()), [HOOD_CARD])["operations"][0]
    assert texts(operation) == [step.text for step in HOOD_CARD.steps]


# ── Листы G5 (18.12.2026, правила генератора 5): другой конец «× N», фаза меток, бандаж без числа, кожух без экрана ──

def test_the_other_end_of_a_wire_is_on_the_sheet_only_when_the_generator_names_it():
    ends = [{"epId": f"B{index}", "label": f"X{index}", "wire": WIRE, "pin": "1", "other": f"X7:{index}"} for index in range(1, 5)]
    named = build(grouped(groupEnds=ends))["operations"][0]
    assert named["fields"]["groupEnds"] == [{"label": f"X{index}", "wire": WIRE, "pin": "1", "other": f"X7:{index}"} for index in range(1, 5)]
    assert "other" not in build(grouped())["operations"][0]["fields"]["groupEnds"][0]  # прежняя карта: три поля, как были


def test_the_mark_phase_is_on_the_sheet_only_for_rules_5():
    marks = [{"text": "X1", "target": "X1", "name": "Хлястик", "qty": 1}]
    mark = {"type": "insMark", "opKey": "printMarks", "markPhase": "print", "marks": marks, "tOp": "3"}
    old = build_etk(config(mark), CARDS)["operations"][0]
    new = build_etk({**config(mark), "genRules": 5}, CARDS)["operations"][0]
    assert "markPhase" not in old["fields"]
    assert new["fields"]["markPhase"] == "print"


def test_a_lace_without_distance_says_it_is_not_in_the_card_when_the_generator_says_so():
    operation = build(solder(), lace(distanceMm="", laceNoDistance=True))["operations"][1]
    assert operation["fields"]["lace"]["distanceMm"] == "" and operation["fields"]["lace"]["distanceText"] == "нет в карте"
    assert "расстояние от торца — нет в карте" in texts(operation)[0]
    plain = build(solder(), lace(distanceMm=""))["operations"][1]
    assert "distanceText" not in plain["fields"]["lace"] and "расстояние" not in texts(plain)[0]


def test_a_plain_wire_hood_says_nothing_of_a_screen_or_a_sheath():
    card_ = card("housing-plain", "INS_housing_DB/DH/СНП",
                 ("Операция", "Подключить экран кабеля к зажиму кожуха по чертежу."),
                 ("Операция", "Собрать кожух: уложить провода без перекручивания и защемления, установить кабельный зажим (разгрузку натяжения) на оболочку кабеля."),
                 ("Контроль", "Проверить собранный соединитель: экран подключён, кожух собран, винты затянуты, кабель закреплён зажимом за оболочку."))
    operation = build_etk(config(hood(templateId="housing-plain", hoodSplit=True, hoodPlain=True)), [card_])["operations"][0]
    steps = texts(operation)
    assert len(steps) == 2 and [step["number"] for step in operation["card"]["steps"]] == ["1", "2"]
    joined = " ".join(steps)
    assert "экран" not in joined.lower() and "оболочк" not in joined.replace("оболочки у проводов нет", "")
    assert "на пучок проводов" in steps[0] and "пучок закреплён зажимом" in steps[1]
    kept = build_etk(config(hood(templateId="housing-plain", hoodSplit=True)), [card_])["operations"][0]
    assert "экран" in " ".join(texts(kept)).lower()  # без hoodPlain — как было


def test_an_undecidable_other_end_is_a_warning_never_a_guess():
    document = build(grouped(otherUnclear=2))
    assert any("«× 4»" in warning and "у 2 проводов другой конец не определён" in warning for warning in document["warnings"])
    assert not any("другой конец" in warning for warning in build(grouped())["warnings"])
    potted = build(pot(groupEnds=[{"epId": "A1", "label": "X1", "wire": WIRE, "pin": "1", "other": ""}], places=1, otherUnclear=1))
    assert any("другой конец не определён" in warning for warning in potted["warnings"])


def trunk_tube(**extra: Any) -> dict[str, Any]:
    return {"type": "insWrap", "opKey": "trunk", "templateId": "ins-tut", "opNum": "INS_TUT", "tOp": "30", "wrapKind": "tube", "wrapCut": True,
            "wrapArt": "ТВ-40 12мм", "wrapName": "ТВ-40 12мм", "wrapLen": "1400", "label": "Надеть трубку ПВХ на ствол", **extra}


def test_the_trunk_tube_names_its_end_offsets_when_the_generator_sends_them():
    operation = build(trunk_tube(trunkGap={"A": "400", "B": "200"}))["operations"][0]
    assert operation["fields"]["trunkGap"] == {"A": "400", "B": "200"}
    joined = " ".join(texts(operation))
    assert "торец со стороны А — на 400 мм от разъёмов стороны А; торец со стороны В — на 200 мм от разъёмов стороны В" in joined
    one = build(trunk_tube(trunkGap={"A": "400", "B": ""}))["operations"][0]
    assert "торец со стороны В — расстояние нет в карте" in " ".join(texts(one))
    plain = build(trunk_tube())["operations"][0]
    assert "trunkGap" not in plain["fields"] and "по чертежу" in " ".join(texts(plain)) and "торец" not in " ".join(texts(plain))


def test_a_zero_offset_is_a_value_flush_with_the_connectors_not_a_gap_in_the_card():
    """L07 (21.12.2026, 389К.3 КБ3): «0» typed for one end — the tube starts flush with the connectors; only an empty value is
    «нет в карте». Only for a config of the new wording (`etkWording` 1, sent by the generator host from now on): every card
    built before keeps its words, so the automatic refresh of issued cards changes nothing."""
    def built(gap: dict[str, str], wording: bool = True) -> dict[str, Any]:
        return build_etk({**config(trunk_tube(trunkGap=gap)), **({"etkWording": 1} if wording else {})}, CARDS)["operations"][0]

    flush = built({"A": "0", "B": "200"})
    joined = " ".join(texts(flush))
    assert "торец со стороны А — вплотную к разъёмам стороны А; торец со стороны В — на 200 мм от разъёмов стороны В" in joined
    assert "нет в карте" not in joined
    assert flush["fields"]["trunkGap"] == {"A": "0", "B": "200"}
    empty = built({"A": "", "B": "200"})
    assert "торец со стороны А — расстояние нет в карте" in " ".join(texts(empty)) and empty["fields"]["trunkGap"] == {"B": "200"}
    zeros = built({"A": "0", "B": "0,0"})
    assert "trunkGap" not in zeros["fields"] and "торец" not in " ".join(texts(zeros))
    # Built before (no `etkWording`): the same words as on main — a zero is «нет в карте».
    old = built({"A": "0", "B": "200"}, wording=False)
    assert "торец со стороны А — расстояние нет в карте" in " ".join(texts(old)) and old["fields"]["trunkGap"] == {"B": "200"}
    assert build_etk(config(trunk_tube(trunkGap={"A": "0", "B": "200"})), CARDS) == \
        etk_builder._build_etk(config(trunk_tube(trunkGap={"A": "0", "B": "200"})), CARDS)
    stored = build_etk({**config(trunk_tube(trunkGap={"A": "0", "B": "200"})), "etkWording": 1}, CARDS)["build_config"]
    assert "etkWording" not in stored


def test_a_cut_sheet_names_both_times_by_meaning_only_for_rules_5():
    cut = {"type": "cutWire", "opKey": "cutWire", "templateId": "sdr-pin", "opNum": "SDR_PIN", "tOp": "6.5", "tPrep": "600", "tMachine": "6.5"}
    old = build_etk(config(cut), CARDS)["operations"][0]["times"]
    new = build_etk({**config(cut), "genRules": 5}, CARDS)["operations"][0]["times"]
    assert "each_label" not in old and "batch_label" not in old
    assert new["each_label"] == "на отрез" and new["batch_label"] == "на партию (по скорости станка)"
    assert "each_label" not in build_etk({**config(solder()), "genRules": 5}, CARDS)["operations"][0]["times"]  # не резка


LONG_CARD = card("ins-tut-long", "INS_TUT_long",
                 ("Операция", "Проверить отрезок трубки: длина — по КД, торцы без заусенцев и острых кромок, срез ровный."),
                 ("Операция", "Собрать провода в ровный жгут без перекрещивания."),
                 ("Операция", "Надеть трубку на жгут со свободного конца без перекрута и растяжения трубки."),
                 ("Операция", "Установить трубку на расстоянии от разъёма или от метки по чертежу, измерить рулеткой."),
                 ("Контроль", "Контролировать: положение и длина трубки — по КД; трубка без надрывов, проколов, складок и перекрута."))


def long_tube(**extra: Any) -> dict[str, Any]:
    return trunk_tube(templateId="ins-tut-long", opNum="INS_TUT_long", linearTiming={"rollSpeed": "0.05", "toolSeconds": "5", "toolOps": "1"}, **extra)


def test_a_long_tube_keeps_the_cards_five_steps_and_the_offsets_do_not_contradict_the_card():
    gap = {"A": "400", "B": "200"}
    operation = build_etk({**config(long_tube(trunkGap=gap)), "genRules": 5}, [LONG_CARD])["operations"][0]
    steps = texts(operation)
    assert len(steps) == 5 and steps[0].startswith("Проверить отрезок трубки: длина 1400 мм,")
    assert steps[3] == "Установить трубку: торец со стороны А — на 400 мм от разъёмов стороны А; торец со стороны В — на 200 мм от разъёмов стороны В, измерить рулеткой."
    assert "положение: торец со стороны А — на 400 мм" in steps[4] and "по КД" not in steps[4]
    assert "по чертежу" not in steps[3]
    # Без отступов слово карты остаётся целиком; до правил 5 — прежние шаги рукава.
    plain = texts(build_etk({**config(long_tube()), "genRules": 5}, [LONG_CARD])["operations"][0])
    assert plain[3].endswith("по чертежу, измерить рулеткой.") and len(plain) == 5
    assert texts(build_etk(config(long_tube()), [LONG_CARD])["operations"][0]) != plain  # до правил 5 — прежние шаги рукава


def test_a_long_tube_header_time_is_per_metre_only_for_rules_5():
    new = build_etk({**config(long_tube()), "genRules": 5}, [LONG_CARD])["operations"][0]["times"]
    old = build_etk(config(long_tube()), [LONG_CARD])["operations"][0]["times"]
    assert float(new["operation_seconds"]) == 33.0 and old["operation_seconds"] == "30"


def test_a_corrugated_tube_never_takes_the_long_tube_path():
    corrugated = long_tube(wrapKind="corrugated", wrapArt="Гофра 16", wrapName="Гофра 16", wrapCut=False)
    got = texts(build_etk({**config(corrugated), "genRules": 5}, [LONG_CARD])["operations"][0])
    old = texts(build_etk(config(corrugated), [LONG_CARD])["operations"][0])
    assert got == old  # свои шаги гофры, а не шаги карты длинной трубки
    assert got[0].startswith("Отрезать гофру")  # шаг реза гофры — свой, шаги карты — как были (длина «по чертежу» не подставлена)
    assert any(step.startswith("Проверить отрезок трубки: длина — по чертежу") for step in got)


def test_an_old_rules_branch_tube_keeps_the_steps_of_main_to_the_letter():
    """Issued cards (no `genRules`, PVC tube on a branch, card INS_TUT): the steps of the sleeve operation are exactly what `main` builds —
    the offsets and the rules-5 wording are not behind a side door."""
    branch = {"type": "insWrap", "opKey": "braidA1", "templateId": "ins-tut", "opNum": "INS_TUT", "tOp": "3", "side": "A", "wrapKind": "tube",
              "wrapCut": True, "wrapArt": "ТВ-40 6мм", "wrapName": "ТВ-40 6мм", "wrapLen": "1400", "branch": "X1", "label": "Надеть трубку ПВХ X1"}
    steps = [(step["kind"], step["text"], step["tolerance"]) for step in build(branch)["operations"][0]["card"]["steps"]]
    assert steps == [
        ("Операция", "Надеть отрезок трубки ПВХ ТВ-40 6мм, L 1400 мм на жгут со свободного конца, до монтажа второго конца, без перекрута и натяжения проводов.", ""),
        ("Операция", "Расположить трубку на жгуте по чертежу: положение и длину участка — рулеткой.", "±10 мм"),
        ("Операция", "Трубку не нагревать: трубка ПВХ не термоусаживаемая, торцы не обрабатываются.", ""),
        ("Контроль", "Контролировать: длина трубки L 1400 мм — рулеткой; положение на жгуте — по чертежу; трубка без надрывов, проколов и заломов; изоляция проводов не повреждена.", "±10 мм"),
    ]
    # Отступов нет и правила 5 — то же слово «по чертежу» без лишнего двоеточия.
    new = build_etk({**config(branch), "genRules": 5}, CARDS)["operations"][0]["card"]["steps"]
    assert new[1]["text"] == "Расположить трубку на жгуте по чертежу: положение и длину участка — рулеткой."
