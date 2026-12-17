"""Слова шагов ЭТК (владелец 12.12.2026, lane TC-WORDS-T1): the sheet never shows «ДИ», «из входа „Полуфабрикат N“», the
dead tolerance «2РМ — ГОСТ 23590-79, п. 31, 32» or «провода (кабель, жгут)». The rules (etk_wording) are fixed at the builder,
so a new or refreshed card reads right; the templates, numbers, units and standards references stay as they are, and a
hand-edited operation keeps its stored words.

A property run covers every repo template text; `ETK_WORDING_TEMPLATES` may point to a private dump of the production
templates (`GET /api/techcards/templates/{id}` per template) — absent, that part is skipped."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
from typing import Any

import pytest

from app.modules.techcards.etk_wording import (
    KIT_TUBES, apply_card, defects_text, maker_docs, put_on_context, step_text, tolerance_text,
)
from app.modules.techcards.project_cards import ProjectTechcard, operation_key
from tests.techcards.test_etk_crimp_batches import CONFIG, build, op_by_key

ROOT = Path(__file__).resolve().parents[3]
FORBIDDEN = re.compile(r"(?<![\w-])ДИ(?![\w-])|Полуфабрикат|(?<![\w-])2РМ\s*(?:[—–:-]\s*)?(?:по\s+)?ГОСТ\s+23590|\(кабель, жгут\)|\(ленты\)")
NOW = datetime(2026, 12, 12, tzinfo=timezone.utc)

# old → new, step texts (real template sentences of the shop, classes 1, 3 and 5).
TEXTS = [
    ("Проверить соответствие аппликатора контакту и сечению провода по ДИ контакта.",
     "Проверить соответствие аппликатора контакту и сечению провода по документации изготовителя контакта."),
    ("Испытать пробный образец на отрыв на разрывной машине: усилие отрыва — не ниже значения по ДИ наконечника, при "
     "отсутствии в ДИ — по ГОСТ Р 72182.2-2025, п. 5.5.7.6.",
     "Испытать пробный образец на отрыв на разрывной машине: усилие отрыва — не ниже значения по документации изготовителя "
     "наконечника, если в ней значения нет — по ГОСТ Р 72182.2-2025, п. 5.5.7.6."),
    ("Высота — по ДИ контакта, допуск — по ДИ, при отсутствии в ДИ — по примеру допусков табл. 3.",
     "Высота — по документации изготовителя контакта, допуск — по документации изготовителя, если в ней значения нет — по "
     "примеру допусков табл. 3."),
    ("Включить термовоздушную станцию, установить температуру и расход воздуха по документации изготовителя трубки (ДИ); "
     "дождаться выхода на режим.",
     "Включить термовоздушную станцию, установить температуру и расход воздуха по документации изготовителя трубки; "
     "дождаться выхода на режим."),
    ("Подготовить вилку и обжимной инструмент по документации изготовителя (ДИ) вилки.",
     "Подготовить вилку и обжимной инструмент по документации изготовителя вилки."),
    ("Проверить прочность надписи пробой протиранием по ДИ маркиратора.",
     "Проверить прочность надписи пробой протиранием по руководству изготовителя маркиратора."),
    ("Включить станок, нагреть нож до рабочей температуры по ДИ станка.",
     "Включить станок, нагреть нож до рабочей температуры по руководству изготовителя станка."),
    ("Паять не дольше 3 с (ГОСТ Р 72182.3-2025, п. 4.5.15, если ДИ разъёма не требует иного).",
     "Паять не дольше 3 с (ГОСТ Р 72182.3-2025, п. 4.5.15, если документация изготовителя разъёма не требует иного)."),
    ("Проверить зазор: если ДИ не задаёт, зазора между диэлектриком и контактом нет.",
     "Проверить зазор: если документация изготовителя не задаёт, зазора между диэлектриком и контактом нет."),
    ("сверить с ДИ нумерацию контактов на изоляторе, ключ и КД;",
     "сверить с документацией изготовителя нумерацию контактов на изоляторе, ключ и КД;"),
    ("суммарное сечение жил — в диапазоне ДИ контакта (ГОСТ 23592-96, п. 9.1).",
     "суммарное сечение жил — в диапазоне по документации изготовителя контакта (ГОСТ 23592-96, п. 9.1)."),
    ("Обжать хвостовик контакта по наладке ДИ разъёма.", "Обжать хвостовик контакта по наладке из документации изготовителя разъёма."),
    ("Задать длины ступеней разделки конца А по КД и ДИ разъёма.",
     "Задать длины ступеней разделки конца А по КД и документации изготовителя разъёма."),
    ("Надеть на кабель до пайки в порядке и ориентации по ДИ Weipu: кабельный зажим.",
     "Надеть на кабель до пайки в порядке и ориентации по документации Weipu: кабельный зажим."),
    ("Для сечений до 10 мм² — по ДИ, для сечений до 10 мм² при отсутствии в ДИ — по ГОСТ Р 72182.2-2025, п. 5.5.7.6.",
     "Для сечений до 10 мм² — по документации изготовителя, для сечений до 10 мм², если в ней значения нет — по ГОСТ Р "
     "72182.2-2025, п. 5.5.7.6."),
    ("Обрезать жилы, оставив длину жил по ДИ вилки, при отсутствии в ДИ — 15 мм.",
     "Обрезать жилы, оставив длину жил по документации изготовителя вилки, если в ней значения нет — 15 мм."),
    ("При отсутствии в ДИ — 15 мм.", "Если в документации изготовителя значения нет — 15 мм."),
    ("Надеть на провода (кабель, жгут) до пайки и монтажа разъёма нарезанные термоусаживаемые трубки из входа "
     "«Полуфабрикат 2»: типоразмер, цвет, количество и порядок — согласно КД.",
     "Надеть на провода до пайки и монтажа разъёма нарезанные термоусаживаемые трубки из комплекта операции: типоразмер, "
     "цвет, количество и порядок — согласно КД."),
    ("Надеть на свободный конец каждой неиспользуемой жилы отрезок термоусаживаемой трубки из входа «Полуфабрикат 2» так, "
     "чтобы трубка выступала за торец жилы на 3–5 мм (линейкой).",
     "Надеть на свободный конец каждой неиспользуемой жилы отрезок термоусаживаемой трубки из комплекта операции так, "
     "чтобы трубка выступала за торец жилы на 3–5 мм (линейкой)."),
    ("Надвинуть ТТК на место по КД — торец оплётки (ленты), зону соединения или хвостовик разъёма.",
     "Надвинуть ТТК на место по КД — торец оплётки или ленты, зону соединения или хвостовик разъёма."),
    ("Удалить оплётку экрана; ДИЭЛЕКТРИК не повреждать, ДИ-1 не трогать.",
     "Удалить оплётку экрана; ДИЭЛЕКТРИК не повреждать, ДИ-1 не трогать."),  # not the word «ДИ»
]

# old → new, tolerances (classes 1 and 4).
TOLERANCES = [
    ("по ДИ", "по документации изготовителя"),
    ("По ДИ разъёма", "По документации изготовителя разъёма"),
    ("ДИ материала", "по документации изготовителя материала"),
    ("по КД / ДИ разъёма", "по КД или документации изготовителя разъёма"),
    ("раскрутка пар — по КД / ДИ разъёма", "раскрутка пар — по КД или документации изготовителя разъёма"),
    ("по КД, ДИ контакта", "по КД и документации изготовителя контакта"),
    ("по КД, при отсутствии в КД — по ДИ контакта", "по КД, если значения нет в карте — по документации изготовителя контакта"),
    ("при отсутствии в КД/ДИ — по ГОСТ 23592-96, п. 4.4.7", "если значения нет в карте — по ГОСТ 23592-96, п. 4.4.7"),
    ("(240 ± 10) °С, по ДИ припоя", "(240 ± 10) °С, по документации изготовителя припоя"),
    ("по ДИ станка", "по руководству изготовителя станка"),
    ("по КД; 2РМ — ГОСТ 23590-79, п. 31, 32", "по КД"),
    ("по КД; ГОСТ 23592-96, п. 4.4.7; 2РМ — ГОСТ 23590-79, п. 22", "по КД; ГОСТ 23592-96, п. 4.4.7"),
    ("2РМ — ГОСТ 23590-79, п. 31, 32; ГОСТ 23586-96, п. 6.4", "ГОСТ 23586-96, п. 6.4"),
    ("2РМ — ГОСТ 23590-79, п. 31, 32", ""),
    # Only the dead clause goes (389К.3, 17.12.2026): a part naming a real 2РМ / 2РМТ connector stays.
    ("2РМ, 2РМТ — по документации изготовителя разъёма", "2РМ, 2РМТ — по документации изготовителя разъёма"),
    ("по КД; 2РМТ42 — 50 контактов", "по КД; 2РМТ42 — 50 контактов"),
    ("по КД; 2РМ — ГОСТ 23590–79, п. 31", "по КД"),
    ("по КД; 2РМ — по ГОСТ 23590-79, п. 31", "по КД"),
    ("2РМ: ГОСТ 23590-79, п. 22; ГОСТ 23586-96, п. 6.4", "ГОСТ 23586-96, п. 6.4"),
    ("2РМ — ГОСТ 23592-96, п. 4.4.7", "2РМ — ГОСТ 23592-96, п. 4.4.7"),
    ("ГОСТ 23592-96, п. 4.4.7; 2РМ — ГОСТ 23590-79, п. 22; 2РМ — паять со стороны монтажа",
     "ГОСТ 23592-96, п. 4.4.7; 2РМ — паять со стороны монтажа"),
    ("ГОСТ Р 72182.2-2025, п. 5.5.1", "ГОСТ Р 72182.2-2025, п. 5.5.1"),
]

INS_TUT_STEP = next(old for old, _ in TEXTS if old.startswith("Надеть на провода (кабель, жгут)"))

DEFECTS = [
    ("Критерии, метод контроля и действие — по СТО ФРАК-001-2026; при расхождении приоритет у КД и ДИ изготовителя.",
     "Критерии, метод контроля и действие — по СТО ФРАК-001-2026; при расхождении приоритет у данных карты и документации "
     "изготовителя."),
    ("4.7.23 RJ: расплетение пар сверх ДИ.", "4.7.23 RJ: расплетение пар сверх допустимого по документации изготовителя."),
    ("4.3.30 ТМЛ: геометрия обжима вне ДИ / ГОСТ;", "4.3.30 ТМЛ: геометрия обжима вне допуска по документации изготовителя / ГОСТ;"),
    ("4.12.1 Складывание жилы без указания в КД / ДИ;", "4.12.1 Складывание жилы без указания в КД или документации изготовителя;"),
    ("5.5.9 Угловой контакт: положение жилы в лотке не по ДИ;",
     "5.5.9 Угловой контакт: положение жилы в лотке не по документации изготовителя;"),
]


@pytest.mark.parametrize(("old", "new"), TEXTS)
def test_step_text_rule(old: str, new: str):
    assert step_text(old) == new
    assert step_text(new) == new  # idempotent


@pytest.mark.parametrize(("old", "new"), TOLERANCES)
def test_tolerance_rule(old: str, new: str):
    assert tolerance_text(old) == new
    assert tolerance_text(new) == new


@pytest.mark.parametrize(("old", "new"), DEFECTS)
def test_defects_rule(old: str, new: str):
    assert defects_text(old) == new
    assert defects_text(new) == new


def test_the_put_on_names_what_the_operation_puts_on():
    harness = {"type": "insTut", "harness": True, "tutCount": 2,
               "shrinkMaterials": [{"art": "ТТК 12/4мм, черная", "name": "ТТК 12/4мм, черная"}]}
    assert put_on_context(harness) == ("жгут", "ТТК 12/4мм, черная — 2 шт. на изделие")
    assert put_on_context({"type": "coaxInsTut", "tutArt": "ТУТ 6/3"}) == ("кабель", "ТУТ 6/3")
    several = {"type": "insTut", "tutCount": "9", "shrinkMaterials": [{"art": "ТТК 8/2"}, {"name": "ТТК 3/1"}]}
    assert put_on_context(several) == ("провода", "ТТК 8/2; ТТК 3/1 — всего 9 шт. на изделие")
    assert put_on_context({"type": "endCap", "tutCount": 4, "shrinkMaterials": [{"art": "ТУТ 3/1"}]}) == ("провода", "ТУТ 3/1")
    assert put_on_context({"type": "insTut"}) == ("провода", "")
    assert put_on_context(None) == ("провода", "")
    noun, tubes = put_on_context(harness)
    text = step_text(INS_TUT_STEP, noun=noun, tubes=tubes)
    assert text == ("Надеть на жгут до пайки и монтажа разъёма нарезанные термоусаживаемые трубки из комплекта операции "
                    "(ТТК 12/4мм, черная — 2 шт. на изделие): типоразмер, цвет, количество и порядок — согласно КД.")
    assert step_text(text, noun=noun, tubes=tubes) == text


def test_apply_card_fixes_steps_defects_and_tooling_in_place():
    card = {"steps": [{"number": "1", "kind": "Операция", "text": INS_TUT_STEP, "tolerance": "по КД; 2РМ — ГОСТ 23590-79, п. 31, 32"}],
            "defects": DEFECTS[0][0], "safety": "Работать в очках.",
            "tooling": [{"section": "Инструмент", "name": "Ключ гаечный по размеру хвостовика и зажима (по ДИ)",
                         "parameters": "", "norm": ""}]}
    assert apply_card(card, {"type": "insTut", "harness": True}) is card
    assert card["steps"][0]["text"].startswith(f"Надеть на жгут до пайки и монтажа разъёма нарезанные термоусаживаемые трубки {KIT_TUBES}:")
    assert card["steps"][0]["tolerance"] == ""  # «по КД» says nothing; the 2РМ clause is dropped
    assert card["defects"] == DEFECTS[0][1] and card["safety"] == "Работать в очках."
    assert card["tooling"][0]["name"] == "Ключ гаечный по размеру хвостовика и зажима (по документации изготовителя)"
    assert apply_card(None) is None


# ── Property: every template text of the repo (and the production dump, when given) ──

_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_REFERENCE = re.compile(r"(?:ГОСТ(?:\s+Р)?|ОСТ|СТО\s+[А-ЯA-Z]+|IPC[\w/-]*|IEC|MIL[\w-]*)\s*[-\d][\d.\-]*|пп?\.\s*\d+(?:\.\d+)*")
# What a rule drops on purpose: the input slot «Полуфабрикат N» and the whole 2РМ clause.
_DROPPED = re.compile(r"«Полуфабрикат\s*\d*»|(?<![\w-])2РМ\s*(?:[—–:-]\s*)?(?:по\s+)?ГОСТ\s+23590\s*[—–-]\s*79[^;\n]*")
_FIELDS: dict[str, Callable[[str], str]] = {"text": step_text, "tolerance": tolerance_text, "defects": defects_text}


def _texts(value: Any) -> Iterator[tuple[str, str]]:
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, str) and key in (*_FIELDS, "name"):
                yield key, item
            else:
                yield from _texts(item)
    elif isinstance(value, list):
        for item in value:
            yield from _texts(item)


def _sources() -> list[Path]:
    files = [ROOT / "backend" / "data" / "techcard-library.json", ROOT / "backend" / "data" / "techcard-library-erp.json",
             *sorted((ROOT / "docs" / "data").glob("operation-templates-*/payload.json"))]
    return [path for path in files if path.exists()]


def _check(texts: list[tuple[str, str]]) -> int:
    changed = 0
    for key, old in texts:
        rule = _FIELDS.get(key, maker_docs)
        new = rule(old)
        assert rule(new) == new, old
        if key in _FIELDS:
            assert not FORBIDDEN.search(new), (old, new)
        else:
            assert not re.search(r"(?<![\w-])ДИ(?![\w-])", new), (old, new)
        kept = _DROPPED.sub("", old)
        assert Counter(_NUMBER.findall(new)) == Counter(_NUMBER.findall(kept)), (old, new)
        assert Counter(_REFERENCE.findall(new)) == Counter(_REFERENCE.findall(kept)), (old, new)
        changed += new != old
    return changed


def test_every_repo_template_text_comes_out_clean():
    texts = [item for path in _sources() for item in _texts(json.loads(path.read_text(encoding="utf-8")))]
    assert texts and _check(texts) > 0


def test_every_production_template_text_comes_out_clean():
    dump = os.environ.get("ETK_WORDING_TEMPLATES", "")
    if not dump or not Path(dump).is_file():
        pytest.skip("no private dump of the production templates (ETK_WORDING_TEMPLATES)")
    data = json.loads(Path(dump).read_text(encoding="utf-8"))
    documents = [item.get("document") or {} for item in (data.get("details") or {}).values()] or [data]
    texts = [item for document in documents for item in _texts({key: document.get(key) for key in ("steps", "defects", "tooling")})]
    assert texts and _check(texts) > 0


# ── The builder ──

def _sheet_texts(document: dict[str, Any]) -> Iterator[str]:
    for operation in document["operations"]:
        card = operation.get("card") or {}
        yield str(card.get("defects") or "")
        for step in card.get("steps") or []:
            yield str(step.get("text") or "")
            yield str(step.get("tolerance") or "")
        for tool in card.get("tooling") or []:
            yield str(tool.get("name") or "")


def test_a_built_card_shows_none_of_the_internal_words():
    document = build(deepcopy(CONFIG))
    assert not [text for text in _sheet_texts(document) if FORBIDDEN.search(text)]
    steps = op_by_key(document, "onTubesA1")["card"]["steps"]
    assert steps[0]["text"].startswith(f"Надеть на жгут нарезанные термоусаживаемые трубки {KIT_TUBES} "
                                       "(ТТК 8/2мм, черная — 1 шт. на изделие)")
    splice = op_by_key(document, "insSpl1")["card"]["steps"][0]["text"]
    assert splice.startswith(f"Надеть на провода нарезанные термоусаживаемые трубки {KIT_TUBES} (ТТК 3/1мм, черная — 2 шт. на изделие)")


def test_a_hand_edited_operation_keeps_its_stored_words():
    """Правка технолога (`manual_operation_keys`): the rebuild keeps the operation as edited — old words included."""
    document = build(deepcopy(CONFIG))
    card = ProjectTechcard.create(project="713", item_index="К.4 КБ1", product_name="Жгут НВ4", source_calculation="",
                                  deadline=None, now=NOW).rebuild(document, NOW).issue(NOW)
    position = next(index for index, op in enumerate(card.document["operations"]) if op.get("opKey") == "onTubesA1")
    edited = deepcopy(card.document["operations"][position])
    edited["card"]["steps"][0]["text"] = "Надеть трубки из входа «Полуфабрикат 2» по ДИ трубки."
    edited["card"]["steps"][0]["tolerance"] = "по КД; 2РМ — ГОСТ 23590-79, п. 31, 32"
    key = operation_key(edited)
    card = card.edit_operation(key, edited, NOW)
    rebuilt = card.rebuild(build(deepcopy(CONFIG)), NOW)
    kept = rebuilt.document["operations"][position]["card"]["steps"][0]
    assert (kept["text"], kept["tolerance"]) == (
        "Надеть трубки из входа «Полуфабрикат 2» по ДИ трубки.", "по КД; 2РМ — ГОСТ 23590-79, п. 31, 32")
    other = next(op for op in rebuilt.document["operations"] if op.get("opKey") == "onTubesA2")
    assert KIT_TUBES in other["card"]["steps"][0]["text"]
