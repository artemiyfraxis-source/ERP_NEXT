"""«по КД» в шагах ЭТК (владелец 12.12.2026, lane TC-WORDS-T3): every number comes from the card; a value the card should
carry but lacks reads «нет в карте»; what only the drawing gives — «по чертежу»; the sheet's own tables — «этой карты».
The words «по КД» are never shown in a step. The tolerance column keeps a bare «по КД» (the sheet hides it).

A property run covers every repo template text; `ETK_WORDING_TEMPLATES` may point to a private dump of the production
templates (`GET /api/techcards/templates/{id}` per template) — absent, that part is skipped."""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
import json
import os
from pathlib import Path
import re
from typing import Any

import pytest

from app.modules.techcards.etk_wording import ABSENT, apply_card, kd_text, kd_tolerance, step_text, tolerance_text
from tests.techcards.test_etk_crimp_batches import CONFIG, build, op_by_key
from tests.techcards.test_etk_wording import _REFERENCE, _sources, _texts

KD = re.compile(r"(?<![\w-])КД(?![\w-])")
QUOTED = re.compile(r"«[^«»]*»")
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")

# What a rich operation carries (the builder's `_wording_values`).
RICH: dict[str, Any] = {
    "cut": "180 мм", "stripA": "5 мм", "stripB": "7 мм", "strip": "5 мм", "core": "8 мм", "wrap": "120 мм",
    "tubes": "ТУТ 6/3 — 2 шт. на изделие", "pinout": True, "marks": True, "housing": "XH-4", "contacts": "SYM-001T",
}

# old → (with the card's value, without it): real template sentences of the shop.
TEXTS = [
    ("Задать длину отрезка L, длину зачистки сторон А и В по КД, диаметр жилы и усилие прижима подающих роликов.",
     "Задать длину отрезка L 180 мм, длину зачистки стороны А — 5 мм, стороны В — 7 мм, диаметр жилы и усилие прижима "
     "подающих роликов.",
     f"Задать длину отрезка L ({ABSENT}), длину зачистки стороны А — {ABSENT}, стороны В — {ABSENT}, диаметр жилы и "
     "усилие прижима подающих роликов."),
    ("Задать длину отрезка L, длину зачистки стороны А (под контакт) и стороны В (под лужение) по КД, диаметр жилы.",
     "Задать длину отрезка L 180 мм, длину зачистки стороны А (под контакт) — 5 мм, стороны В (под лужение) — 7 мм, "
     "диаметр жилы.",
     f"Задать длину отрезка L ({ABSENT}), длину зачистки стороны А (под контакт) — {ABSENT}, стороны В (под лужение) — "
     f"{ABSENT}, диаметр жилы."),
    ("Задать длину отрезка L, длину зачистки стороны А по КД, диаметр жилы.",
     "Задать длину отрезка L 180 мм, длину зачистки стороны А — 5 мм, диаметр жилы.",
     f"Задать длину отрезка L ({ABSENT}), длину зачистки стороны А — {ABSENT}, диаметр жилы."),
    ("Задать длину отрезка L по КД, скорость подачи и скорость выгрузки.",
     "Задать длину отрезка L 180 мм, скорость подачи и скорость выгрузки.",
     f"Задать длину отрезка L ({ABSENT}), скорость подачи и скорость выгрузки."),
    ("Задать длину отрезка L по КД.", "Задать длину отрезка L 180 мм.", f"Задать длину отрезка L — {ABSENT}."),
    ("Подготовить мерное приспособление на длину L по КД.", "Подготовить мерное приспособление на длину L 180 мм.",
     f"Подготовить мерное приспособление на длину L — {ABSENT}."),
    ("Задать режим снятия изоляции по КД: полное снятие изоляции или частичное стягивание.",
     "Задать режим снятия изоляции под зачистку стороны А 5 мм, стороны В 7 мм по пробным образцам: полное снятие "
     "изоляции или частичное стягивание.",
     "Задать режим снятия изоляции по пробным образцам: полное снятие изоляции или частичное стягивание."),
    # The card model has no «режим» field: never «нет в карте».
    ("Задать полное снятие изоляции на стороне А; на стороне В — режим по КД: полное снятие или частичное стягивание.",
     "Задать полное снятие изоляции на стороне А; на стороне В — режим под зачистку стороны В 7 мм по пробным образцам: "
     "полное снятие или частичное стягивание.",
     "Задать полное снятие изоляции на стороне А; на стороне В — режим по пробным образцам: полное снятие или частичное "
     "стягивание."),
    ("Наладить автомат: задать длину зачистки и вид снятия — полное снятие изоляции или частичное стягивание — по КД "
     "(остаток снимают перед следующей операцией).",
     "Наладить автомат: задать длину зачистки 5 мм и вид снятия по пробным образцам: полное снятие изоляции или "
     "частичное стягивание (остаток снимают перед следующей операцией).",
     f"Наладить автомат: задать длину зачистки ({ABSENT}) и вид снятия по пробным образцам: полное снятие изоляции или "
     "частичное стягивание (остаток снимают перед следующей операцией)."),
    ("Ввести параметры: общую длину реза, длину зачистки по КД, диаметр жилы.",
     "Ввести параметры: общую длину реза, длину зачистки 5 мм, диаметр жилы.",
     f"Ввести параметры: общую длину реза, длину зачистки ({ABSENT}), диаметр жилы."),
    ("Снять внешнюю оболочку кабеля на длину по КД, не повредив экран.",
     "Снять внешнюю оболочку кабеля на длину 5 мм, не повредив экран.",
     f"Снять внешнюю оболочку кабеля на длину ({ABSENT}), не повредив экран."),
    ("Зачистить жилы на длину по КД, если зачистка жил задана в КД (под вилку 8P8C жилы не зачищают).",
     "Зачистить жилы на длину 8 мм (под вилку 8P8C жилы не зачищают).",
     f"Зачистить жилы, если их зачистка задана (длина — {ABSENT}) (под вилку 8P8C жилы не зачищают)."),
    ("Отрезать оплётку по длине участка по КД.", "Отрезать оплётку длиной 120 мм.",
     f"Отрезать оплётку по длине участка ({ABSENT})."),
    ("Контролировать трубки: количество, типоразмер, цвет и порядок — по КД; надрывов и проколов нет.",
     "Контролировать трубки: ТУТ 6/3 — 2 шт. на изделие; порядок — по чертежу; надрывов и проколов нет.",
     f"Контролировать трубки: количество, типоразмер и цвет — {ABSENT}; порядок — по чертежу; надрывов и проколов нет."),
    ("Надеть на кабель до пайки отрезки ТУТ на каждый провод — по КД.",
     "Надеть на кабель до пайки отрезки ТУТ (ТУТ 6/3 — 2 шт. на изделие) на каждый провод.",
     "Надеть на кабель до пайки отрезки ТУТ на каждый провод — если они есть в составе операции."),
    ("Надеть на кабель до пайки кожух (корпус) разъёма и отрезки ТУТ — по КД.",
     "Надеть на кабель до пайки кожух (корпус) разъёма и отрезки ТУТ (ТУТ 6/3 — 2 шт. на изделие).",
     "Надеть на кабель до пайки кожух (корпус) разъёма и отрезки ТУТ — если они есть в составе операции."),
    ("Установить контакт в канал корпуса по таблице присоединений КД — по оси канала до упора.",
     "Установить контакт в канал корпуса по таблице присоединений этой карты — по оси канала до упора.",
     "Установить контакт в канал корпуса по таблице присоединений этой карты — по оси канала до упора."),
    ("Проверить тестером цепей соответствие проводов контактам по КД и отсутствие замыканий.",
     "Проверить тестером цепей соответствие проводов контактам по таблице присоединений этой карты и отсутствие замыканий.",
     "Проверить тестером цепей соответствие проводов контактам по таблице присоединений этой карты и отсутствие замыканий."),
    ("Уложить облуженную жилу на площадку по КД (номер площадки, цвет провода).",
     "Уложить облуженную жилу на площадку по таблице присоединений этой карты (номер площадки, цвет провода).",
     "Уложить облуженную жилу на площадку по таблице присоединений этой карты (номер площадки, цвет провода)."),
    ("перемычек нет; распиновка — по КД.", "перемычек нет; распиновка — по таблице присоединений этой карты.",
     "перемычек нет; распиновка — по таблице присоединений этой карты."),
    ("полярность «+»/«−» — по КД.", "полярность «+»/«−» — по таблице присоединений этой карты.",
     "полярность «+»/«−» — по таблице присоединений этой карты."),
    ("Сверить обозначение корпуса (колодки) и контактов с КД и таблицей присоединений.",
     "Сверить обозначение корпуса (колодки) и контактов с комплектующими этой карты (корпус XH-4; контакты SYM-001T) и "
     "таблицей присоединений.",
     "Сверить обозначение корпуса (колодки) и контактов с чертежом и таблицей присоединений этой карты."),
    ("Включить принтер и ввести тексты маркировки по КД в порядке партии.",
     "Включить принтер и ввести тексты маркировки по меткам этой карты в порядке партии.",
     "Включить принтер и ввести тексты маркировки по чертежу в порядке партии."),
    ("Проверить пробные бирки: текст соответствует КД символ в символ.",
     "Проверить пробные бирки: текст соответствует этой карте символ в символ.",
     "Проверить пробные бирки: текст соответствует чертежу символ в символ."),
    ("Надвинуть ТУТ на зону соединения; нахлёст — по КД; при отсутствии в КД: трубка перекрывает оголённые жилы.",
     "Надвинуть ТУТ на зону соединения; нахлёст — по чертежу; если значения нет в карте: трубка перекрывает оголённые жилы.",
     "Надвинуть ТУТ на зону соединения; нахлёст — по чертежу; если значения нет в карте: трубка перекрывает оголённые жилы."),
    ("Подобрать провода для свивки согласно КД: 1) ПВАМ 0,35 белый + ПВАМ 0,35 красный.",
     "Подобрать провода для свивки: 1) ПВАМ 0,35 белый + ПВАМ 0,35 красный.",
     "Подобрать провода для свивки: 1) ПВАМ 0,35 белый + ПВАМ 0,35 красный."),
    ("Установить шаг свивки 20 мм; если шаг в КД не задан — по ГОСТ 23586-96, п. 5.2.",
     "Установить шаг свивки 20 мм; если шаг в карте не задан — по ГОСТ 23586-96, п. 5.2.",
     "Установить шаг свивки 20 мм; если шаг в карте не задан — по ГОСТ 23586-96, п. 5.2."),
]

# Only the drawing gives it (and the fallbacks «при отсутствии в КД»): the same with and without the card's values.
DRAWING = [
    ("Надвинуть ТТК на место по КД — торец оплётки.", "Надвинуть ТТК на место по чертежу — торец оплётки."),
    ("Проверить жгут: провода уложены согласно КД.", "Проверить жгут: провода уложены по чертежу."),
    ("зазор от торца изоляции до площадки — по КД, при отсутствии в КД — по ГОСТ 23587-96, п. 6.1.4.",
     "зазор от торца изоляции до площадки — по чертежу, если значения нет в карте — по ГОСТ 23587-96, п. 6.1.4."),
    ("Флюс безотмывочный: если КД допускает безотмывочный флюс, переход не выполнять.",
     "Флюс безотмывочный: если чертёж допускает безотмывочный флюс, переход не выполнять."),
    ("Развести пары, раскручивая каждую не более чем по КД.", "Развести пары, раскручивая каждую не более допустимого по чертежу."),
    ("пары не раскручены сверх КД, оболочка без смятия.", "пары не раскручены сверх допустимого по чертежу, оболочка без смятия."),
    ("Проверить соответствие обозначений надетых деталей КД.", "Проверить соответствие обозначений надетых деталей чертежу."),
    ("Надеть на кабель до пайки изолирующий чехол (если предусмотрен КД).",
     "Надеть на кабель до пайки изолирующий чехол (если предусмотрен чертежом)."),
    ("Сверить с КД назначение конца провода.", "Сверить с чертежом назначение конца провода."),
    ("Обработать общий экран по варианту КД:", "Обработать общий экран по варианту чертежа:"),
    ("Соединение без контакт-детали выполнять только при указании в КД;",
     "Соединение без контакт-детали выполнять только при указании на чертеже;"),
    ("При отсутствии усилия в КД и ТИ — двусторонний узел, каждая жила:", "Если усилия нет в карте — двусторонний узел, каждая жила:"),
    ("усилие — не ниже КД или ТИ.", "усилие — не ниже значения на чертеже или в ТИ."),
    ("при отсутствии размеров в КД — 50–70 мм от соединителя", "если размеров нет в карте — 50–70 мм от соединителя"),
    ("Сверить тексты и количество с ЭТК / КД;", "Сверить тексты и количество с этой картой;"),
    ("код/обозначение и место гравировки по ЭТК / КД;", "код/обозначение и место гравировки по этой карте;"),
    ("расстояние ≥ значения, указанного в ЭТК / КД.", "расстояние ≥ значения, указанного в этой карте."),
    ("Задать длины ступеней разделки по КД и документации изготовителя разъёма.",
     "Задать длины ступеней разделки по чертежу и документации изготовителя разъёма."),
    # A name in quotes is a name: the sheet's table «Метки по КД».
    ("Напечатать на флажковом маркираторе — по таблице «Метки по КД», 38 шт. на партию.",
     "Напечатать на флажковом маркираторе — по таблице «Метки по КД», 38 шт. на партию."),
]

TOLERANCES = [
    ("L зачистки — по КД", "L зачистки — 5 мм", "L зачистки — по КД"),
    ("нахлёст — по КД; при отсутствии в КД: трубка перекрывает оголённые жилы и хвостовик — ГОСТ 23592-96, п. 4.4.7",
     "нахлёст — по чертежу; если значения нет в карте: трубка перекрывает оголённые жилы и хвостовик — ГОСТ 23592-96, п. 4.4.7",
     "нахлёст — по чертежу; если значения нет в карте: трубка перекрывает оголённые жилы и хвостовик — ГОСТ 23592-96, п. 4.4.7"),
    # The card model has no overlap field: the drawing, never «нет в карте».
    ("нахлёст — по КД", "нахлёст — по чертежу", "нахлёст — по чертежу"),
    ("‹шаг›; допуск по КД, при отсутствии в КД — в пределах ГОСТ 23586-96, п. 5.2",
     "‹шаг›; допуск по КД, если значения нет в карте — в пределах ГОСТ 23586-96, п. 5.2",
     "‹шаг›; допуск по КД, если значения нет в карте — в пределах ГОСТ 23586-96, п. 5.2"),
    ("по КД", "по КД", "по КД"),  # the bare reference stays: the sheet hides it
]


@pytest.mark.parametrize(("old", "rich", "bare"), TEXTS)
def test_the_step_says_the_card_value_or_that_the_card_lacks_it(old: str, rich: str, bare: str):
    assert kd_text(old, RICH) == rich
    assert kd_text(old, {}) == bare
    assert kd_text(rich, RICH) == rich and kd_text(bare, {}) == bare  # idempotent


@pytest.mark.parametrize(("old", "new"), DRAWING)
def test_what_only_the_drawing_gives_is_by_the_drawing(old: str, new: str):
    assert kd_text(old, RICH) == new == kd_text(old, {})
    assert kd_text(new, RICH) == new


@pytest.mark.parametrize(("old", "rich", "bare"), TOLERANCES)
def test_a_tolerance_gets_the_card_value(old: str, rich: str, bare: str):
    assert kd_tolerance(old, RICH) == rich
    assert kd_tolerance(old, {}) == bare
    assert kd_tolerance(rich, RICH) == rich


def test_apply_card_takes_the_operation_values_and_puts_the_tubes_in_the_tut_step():
    card = {"steps": [
        {"number": "1", "kind": "Операция", "tolerance": "по КД",
         "text": "Надеть на провода (кабель, жгут) до пайки нарезанные термоусаживаемые трубки из входа «Полуфабрикат 2»: "
                 "типоразмер, цвет, количество и порядок — согласно КД."},
        {"number": "2", "kind": "Операция", "text": "Задать длину отрезка L по КД.", "tolerance": "по КД"}]}
    apply_card(card, {"type": "insTut", "harness": True}, {"tubes": "ТТК 12/4мм, черная — 2 шт. на изделие", "cut": "300 мм"})
    assert card["steps"][0]["text"] == ("Надеть на жгут до пайки нарезанные термоусаживаемые трубки из комплекта операции "
                                        "(ТТК 12/4мм, черная — 2 шт. на изделие); порядок — по чертежу.")
    assert card["steps"][1]["text"] == "Задать длину отрезка L 300 мм." and card["steps"][1]["tolerance"] == "по КД"
    bare = {"steps": [{"number": "1", "kind": "Операция", "text": "Задать длину отрезка L по КД.", "tolerance": "по КД"}]}
    assert apply_card(bare, {"type": "cutTut"})["steps"][0]["text"] == f"Задать длину отрезка L — {ABSENT}."


# ── Property: every template text of the repo (and the production dump, when given), with a rich operation ──

def _step_texts(document: Any) -> list[tuple[str, str]]:
    return [(key, text) for key, text in _texts(document) if key in ("text", "tolerance")]


def _check(texts: list[tuple[str, str]]) -> tuple[int, list[str]]:
    changed, left = 0, []
    for key, old in texts:
        if key == "text":
            new = kd_text(step_text(old), RICH)
            assert kd_text(new, RICH) == new, old
            if KD.search(QUOTED.sub("", new)):
                left.append(new)
        else:
            new = kd_tolerance(tolerance_text(old), RICH)
            assert kd_tolerance(new, RICH) == new, old
        base = tolerance_text(old) if key == "tolerance" else step_text(old)
        # Every number of the old text is still there (the card's values only add numbers); standards untouched.
        assert not Counter(NUMBER.findall(base)) - Counter(NUMBER.findall(new)), (old, new)
        assert Counter(_REFERENCE.findall(new)) == Counter(_REFERENCE.findall(base)), (old, new)
        changed += new != base
    return changed, left


def test_no_repo_template_step_says_po_kd():
    texts = [item for path in _sources() for item in _step_texts(json.loads(path.read_text(encoding="utf-8")))]
    changed, left = _check(texts)
    assert changed > 0 and left == []


def test_no_production_template_step_says_po_kd():
    dump = os.environ.get("ETK_WORDING_TEMPLATES", "")
    if not dump or not Path(dump).is_file():
        pytest.skip("no private dump of the production templates (ETK_WORDING_TEMPLATES)")
    data = json.loads(Path(dump).read_text(encoding="utf-8"))
    documents = [item.get("document") or {} for item in (data.get("details") or {}).values()] or [data]
    changed, left = _check([item for document in documents for item in _step_texts({"steps": document.get("steps")})])
    assert changed > 0 and left == []


# ── The builder ──

def test_a_built_card_takes_its_numbers_from_the_operation():
    document = build(deepcopy(CONFIG))
    texts = [step["text"] for operation in document["operations"] for step in (operation.get("card") or {}).get("steps") or []]
    assert texts and not [text for text in texts if KD.search(QUOTED.sub("", text))]
    tubes = op_by_key(document, "cutTubes")["card"]["steps"]
    check = next(step for step in tubes if step["kind"] == "Контроль" and "длину тестовых отрезков" in step["text"])
    assert check["tolerance"] == "15 мм, 20 мм, 25 мм; ±1 мм (принято технологом по умолчанию 04.12.2026)"
    on = op_by_key(document, "onTubesA1")["card"]["steps"]
    assert on[0]["text"].endswith("(ТТК 8/2мм, черная — 1 шт. на изделие); порядок — по чертежу.")
    braid = " ".join(step["text"] for step in op_by_key(document, "braidA1")["card"]["steps"])
    assert "Отрезать оплётку длиной 120 мм" in braid and "по длине участка" not in braid


# ── Coordinator 12.12: «нет в карте» once per operation, never for data the card carries elsewhere ──

def _card(*texts: str) -> dict[str, Any]:
    return {"steps": [{"number": str(i), "kind": "Операция", "text": text, "tolerance": ""} for i, text in enumerate(texts, 1)]}


def test_a_missing_value_is_said_once_per_operation():
    card = apply_card(_card("Задать длину отрезка L по КД, скорость подачи.", "Проверить длину: на длину L по КД.",
                            "Контролировать трубки: количество, типоразмер, цвет и порядок — по КД; надрывов нет.",
                            "Контролировать трубки: количество, типоразмер, цвет и порядок — по КД."), {"type": "cutTut"}, {})
    texts = [step["text"] for step in card["steps"]]
    assert texts[0] == f"Задать длину отрезка L ({ABSENT}), скорость подачи."
    assert texts[1] == "Проверить длину: на длину L."
    assert texts[2] == f"Контролировать трубки: количество, типоразмер и цвет — {ABSENT}; порядок — по чертежу; надрывов нет."
    assert texts[3] == "Контролировать трубки: количество, типоразмер и цвет — как надеты; порядок — по чертежу."
    assert sum(text.count(ABSENT) for text in texts) == 2


def test_a_pinout_reference_never_says_the_gap_in_the_step():
    """A housing op whose connector's pins sit on another op (or in the config's connection table): the step names this
    card's table; a missing pinout is said once by the sheet and the build warning."""
    card = apply_card(_card("Проверить распиновку по таблице присоединений КД.", "полярность — по КД.",
                            "Проверить соответствие проводов контактам по КД."), {"type": "insTerm"}, {"pinout": False})
    assert all("по таблице присоединений этой карты" in step["text"] and ABSENT not in step["text"] for step in card["steps"])


def _built(config_ops: list[dict[str, Any]], semis: list[dict[str, str]], text: str, op_type: str = "insTut") -> str:
    from app.modules.techcards.etk_builder import _tubes_on_numbers, _wording_values
    operations = [{"position": index, "type": item["type"], "card": _card()} for index, item in enumerate(config_ops, 1)]
    op = {"type": op_type}
    operation = {"position": len(operations) + 1, "type": op_type, "card": _card(text)}
    apply_card(operation["card"], op, _wording_values(op, {}, semis))
    operations.append(operation)
    _tubes_on_numbers(operations)
    return operation["card"]["steps"][0]["text"]


def test_insTut_takes_its_tubes_from_the_pf_input_rows():
    text = _built([], [{"name": "ТУТ 6/3мм, черная — 40 мм", "norm": "2", "unit": "Шт."}],
                  "Надеть на провода (кабель, жгут) нарезанные термоусаживаемые трубки из входа «Полуфабрикат 2»: типоразмер, "
                  "цвет, количество и порядок — согласно КД.")
    assert text == ("Надеть на провода нарезанные термоусаживаемые трубки из комплекта операции (ТУТ 6/3мм, черная — 40 мм — "
                    "2 шт.); порядок — по чертежу.")


def test_a_solder_op_after_a_put_on_op_names_that_operation():
    text = _built([{"type": "cutWire"}, {"type": "insTut"}],
                  [{"name": "Провод 12AWG красный 165мм; трубка надета на провода", "norm": "1", "unit": "Шт."}],
                  "Надеть на кабель до пайки отрезки ТУТ на каждый провод — по КД.", "solderConn")
    assert text == "Надеть на кабель до пайки отрезки ТУТ (надеты на провода в операции 02) на каждый провод."
    alone = _built([{"type": "cutWire"}], [{"name": "Провод 12AWG красный 165мм", "norm": "1", "unit": "Шт."}],
                   "Надеть на кабель до пайки отрезки ТУТ на каждый провод — по КД.", "solderConn")
    assert alone == "Надеть на кабель до пайки отрезки ТУТ на каждый провод — если они есть в составе операции."


def test_a_state_row_of_the_incoming_item_is_not_a_tube_piece():
    template = "Надеть на кабель до пайки отрезки ТУТ на каждый провод — по КД."
    text = _built([{"type": "cutWire"}], [{"name": "Сторона А собрана: провода припаяны к разъёму, ТУТ усажена", "norm": "1", "unit": "Шт."}],
                  template, "solderConn")
    assert "Сторона А собрана" not in text and text.endswith("— если они есть в составе операции.")
    on = _built([{"type": "cutWire"}, {"type": "insTut"}], [{"name": "Термоусадка надета, надета оплётка", "norm": "1", "unit": "Шт."}],
                template, "solderConn")
    assert "Термоусадка надета" not in on and "(надеты на провода в операции 02)" in on


def test_a_comma_condition_after_the_tube_is_said_once():
    template = "Надеть на кабель до пайки отрезок ТУТ (ТТК), если предусмотрен КД — по КД."
    alone = _built([{"type": "cutWire"}], [{"name": "Провод 12AWG красный 165мм", "norm": "1", "unit": "Шт."}], template, "solderConn")
    assert "если предусмотрен" not in alone and "— если он есть в составе операции" in alone


def test_one_tube_piece_agrees_in_number_and_carries_one_condition_only():
    template = "Надеть на кабель до пайки кожух разъёма и отрезок ТУТ (если предусмотрен КД) — по КД."
    on = _built([{"type": "cutWire"}, {"type": "insTut"}],
                [{"name": "Провод 12AWG красный 165мм; трубка надета на провода", "norm": "1", "unit": "Шт."}], template, "solderConn")
    assert "отрезок ТУТ (надет на провод в операции 02)" in on and "если предусмотрен" not in on
    alone = _built([{"type": "cutWire"}], [{"name": "Провод 12AWG красный 165мм", "norm": "1", "unit": "Шт."}], template, "solderConn")
    assert "отрезок ТУТ — если он есть в составе операции" in alone and "если предусмотрен" not in alone


def test_a_heat_shrink_input_row_named_in_words_counts_as_tubes():
    text = _built([], [{"name": "Термоусадочная трубка", "norm": "1", "unit": "Шт."}],
                  "Контролировать трубки: количество, типоразмер, цвет и порядок — по КД; надрывов нет.")
    assert text == "Контролировать трубки: Термоусадочная трубка — 1 шт.; порядок — по чертежу; надрывов нет."
