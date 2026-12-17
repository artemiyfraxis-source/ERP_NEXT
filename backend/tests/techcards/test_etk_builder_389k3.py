"""New operation shapes of the generator (389К.3, T2, 17.12.2026; contract — docs/architecture/techcards.md): identical
ends grouped «× N» (`epIds`, `units`, `groupEnds`), housing parts of a connector housing (`housingParts`), the thread
bandage (`lace`), potting with a compound (`pot`) and the screen braids gathered to solder cups (`shieldBundle`).

Every shape is gated on its new field: the same operation without it builds exactly as before. Synthetic data only —
the repo is public; the cards below are stand-ins with the wording the shop's templates use."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

import pytest

from app.modules.techcards.etk_builder import build_etk
from app.modules.techcards.operation_cards import OperationCardStep, OperationCardTemplate


THREE_WIRES = ("Ввести облуженную жилу в чашку контакта на полную глубину; в одной чашке — не более трёх проводов — по "
               "ГОСТ Р МЭК 61191-4-2019, п. 5.4.11.2; зазор от торца изоляции — по чертежу.")


def card(source: str, code: str, *steps: tuple[str, str]) -> OperationCardTemplate:
    return OperationCardTemplate(
        source_id=source, code=code, title=f"{code} | {source}", name=source, category="", designation="", revision="",
        safety="", defects="", raw_rows=(), tooling=(),
        steps=tuple(OperationCardStep(str(index), kind, text, "") for index, (kind, text) in enumerate(steps, start=1)))


CARDS = [
    card("sdr-db", "SDR_DB", ("Операция", "Закрепить разъём чашками вверх."), ("Операция", THREE_WIRES),
         ("Контроль", "Проверить заполнение чашек.")),
    card("sdr-pin", "SDR_PIN", ("Операция", "Припаять провод к штекеру."), ("Контроль", "Проверить пайку.")),
    card("ins-term", "INS_term", ("Операция", "Вставить контакты в колодку."), ("Контроль", "Проверить фиксацию.")),
    card("housing", "INS_housing", ("Операция", "Собрать корпус разъёма."), ("Контроль", "Проверить корпус.")),
    card("lace", "INS_LACE", ("Операция", "Наложить бандаж нитью: 2–5 петель, узел затянуть."),
         ("Контроль", "Концы нити не длиннее 1 мм.")),
    card("pot", "POT_COMPOUND", ("Операция", "Залить места компаундом."), ("Контроль", "Компаунд без пузырей.")),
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
    assert any("× 4" in text and "units 3" in text for text in wrong["warnings"])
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


def test_a_pot_issues_its_compound_and_counts_its_places():
    operation = build(solder(), pot())["operations"][1]
    assert operation["components"] == [{"art": "Компаунд К-1", "name": "Компаунд К-1", "norm": "0,15", "unit": "кг"}]
    assert operation["time"][0]["norm"] == "8"  # 40 s × 4 places × 3
    assert texts(operation)[0].startswith("Места заливки — 4. Компаунд — Компаунд К-1")
    assert operation["fields"]["pot"] == {"places": 4, "material": "Компаунд К-1"}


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
    assert "не более трёх проводов" not in step
    assert "оплётки экранов — на контакты 1, 20, 21: свить оплётки в вывод и паять в чашку" in step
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
