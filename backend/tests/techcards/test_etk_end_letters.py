"""Буква конца провода из одного источника (план «etk-end-letters», T1 — сборщик, 22.12.2026).

A card whose config carries `endLetters: "АБ"` names the second wire end «Б» in every text the builder writes: its own
words, the ПФ names, the stored display field `side` and the end phrases of the operation templates (a closed list, each
anchored on its noun). Identifiers stay: `side` «A»/«B», `operation_key`, the ETK `connector`, field keys. A config
without the key builds as before — `test_etk_golden` pins the digests, and the local replay of every builder-test config
against origin/main gave 0 differences (PR description).

A property run covers every repo template text; `ETK_WORDING_TEMPLATES` may point to a private dump of the production
templates — absent, that part is skipped."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import json
import os
from pathlib import Path
import re
from typing import Any, Iterator

import pytest

from app.modules.techcards import etk_derive, etk_wording
from app.modules.techcards.domain import pf_split
from app.modules.techcards.domain.route import RouteOp
from app.modules.techcards.etk_builder import build_etk, document_route, end_letter_warning, with_coax_connectors
from app.modules.techcards.etk_derive import derive, issued_document_changes
from app.modules.techcards.etk_wording import (END_LETTERS_AB, END_LETTERS_KEY, END_PHRASE, apply_card, end_letters,
                                               end_phrases, end_title, left_end_letter)
from tests.techcards.test_etk_coax_fakra import FRESH, _fresh_cards
from tests.techcards.test_etk_crimp_batches import CARDS, CONFIG
from tests.techcards.test_etk_wording import _sources, _texts

ROOT = Path(__file__).resolve().parents[3]
SERIAL = json.loads((ROOT / "frontend" / "src" / "__fixtures__" / "coaxSerialEtk.json").read_text(encoding="utf-8"))["config"]
AB = {END_LETTERS_KEY: END_LETTERS_AB}

# A standalone letter: Cyrillic «В» or Latin «A»/«B», not part of a word, a code («В7», «ПВ-3») or a number («В.2»).
_LETTER = re.compile(r"(?<![\w.-])[ВAB](?![\w-])")
# «В» that is a word, not an end: the preposition opening a sentence («В процессе работы»), volts («2000 В»), an appendix
# («прил. В»).
_NOT_AN_END = re.compile(r"(?:^|(?<=[.!?:;]\s)|(?<=\n))В(?=\s+[а-яё«])|(?:(?<=\d)|(?<=\d )|(?<=прил\. ))В")
# Identifiers and the generator's input: never display text of the builder.
_ID_KEYS = frozenset({"build_config", "source", "side", "connector", "operation_key", "opKey", "code", "type", "template_id",
                      END_LETTERS_KEY, "dependsOn", "key", "from", "to", "place", "ends", "coaxStripSides", "stripSides",
                      "topology", "operation_fingerprint"})


def _strings(value: Any, skip: frozenset[str] = _ID_KEYS) -> Iterator[str]:
    if isinstance(value, dict):
        for key, item in value.items():
            if key not in skip:
                yield from _strings(item, skip)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item, skip)
    elif isinstance(value, str):
        yield value


def _end_letters_left(document: dict[str, Any]) -> list[str]:
    """Every display text of the built document with a standalone end letter «В» / «A» / «B» — except texts the generator
    wrote itself (copied from the config as they are: captions, marks, the assembly name — generator lane T2)."""
    given = set(_strings(document["build_config"], frozenset()))
    found = []
    for text in _strings(document):
        if text in given:
            continue
        words = {item.end() - 1 for item in _NOT_AN_END.finditer(text)}
        found.extend(text[max(0, match.start() - 40): match.end() + 20] for match in _LETTER.finditer(text)
                     if match.start() not in words)
    return found


def _identifiers(document: dict[str, Any]) -> list[tuple[str, ...]]:
    return [tuple(str(op.get(key) or "") for key in ("position", "code", "side", "connector", "operation_key", "opKey"))
            for op in document["operations"]]


def _field_keys(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _field_keys(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_field_keys(item) for item in value]
    return None


# ── Phrases ──

@pytest.mark.parametrize(("old", "new"), [
    ("Проверить длину лужения конца В штангенциркулем.", "Проверить длину лужения конца Б штангенциркулем."),
    ("Задать время выдержки конца В в припое", "Задать время выдержки конца Б в припое"),
    ("Настроить высоту обжима сторон А и В по ДИ контактов.", "Настроить высоту обжима сторон А и Б по ДИ контактов."),
    ("Проверить ступени L1, L2, L3 концов А и В штангенциркулем.", "Проверить ступени L1, L2, L3 концов А и Б штангенциркулем."),
    ("две позиции надписи — у концов А и В, на расстоянии", "две позиции надписи — у концов А и Б, на расстоянии"),
    ("(если сторона В зачищается).", "(если сторона Б зачищается)."),
    ("на стороне В — режим по пробным образцам", "на стороне Б — режим по пробным образцам"),
    ("Подключить сторону В к порту 2", "Подключить сторону Б к порту 2"),
    ("Сторона В: 2–3 мм", "Сторона Б: 2–3 мм"),
    ("FROM — у стороны А, TO — у стороны В.", "FROM — у стороны А, TO — у стороны Б."),
    ("конец В, концу В, концом В, концы В, концах В", "конец Б, концу Б, концом Б, концы Б, концах Б"),
])
def test_the_end_phrases_of_the_closed_list_name_the_second_end_b(old, new):
    with end_letters(END_LETTERS_AB):
        assert end_phrases(old) == new
        assert end_phrases(new) == new
        assert not left_end_letter(new)
    assert end_phrases(old) == old  # no key — as stored


@pytest.mark.parametrize("text", [
    "Напряжение 12 В, ток 2 А.", "до 2000 В (ГОСТ 23585-79, п. 4.2)", "Провод ПВ-3 0,5 мм²", "Провод МГТФ 0,12",
    "разъём В7 по чертежу", "прил. В, рис. В.2 а)", "В процессе работы использовать СИЗ.", "В начале и в конце вязки",
    "конец вне области A", "Надеть гильзу A на неразделанный кабель", "В этой операции обрабатывать только указанный конец.",
    "сторона Вилки", "конца В7", "сторона В-2", "в стороне «В»",
    # end KEYS (letter + digits) the generator keeps by design — not letters
    "Опрессовка терминалов В1", "сторона В1", "конец В12", "разъём В1 (X5)",
])
def test_cable_marks_volts_articles_and_prepositions_are_never_touched(text):
    with end_letters(END_LETTERS_AB):
        assert end_phrases(text) == text
        assert end_title(text) == text


def test_a_former_pair_title_takes_b():
    with end_letters(END_LETTERS_AB):
        assert end_title("INS_terminal | Монтаж контактов (В)") == "INS_terminal | Монтаж контактов (Б)"
        assert end_title("Резка (В) кабеля") == "Резка (В) кабеля"
    assert end_title("INS_terminal | Монтаж контактов (В)") == "INS_terminal | Монтаж контактов (В)"


@pytest.mark.parametrize(("text", "left"), [
    ("Опрессовка терминалов В1", False), ("сторона В1", False), ("торец В2", False),
    ("Проверить торец В под лупой", True), ("разъёма В по чертежу", True), ("концам В", True), ("А/В", True),
    ("А и В", True), ("корпус (А), разъём (В)", True), ("12 В", False), ("разъём В7", False), ("В процессе", False),
    ("в корпусе", False), ("разъём в корпусе", False),
])
def test_what_may_still_be_an_end_letter_is_only_reported(text, left):
    assert left_end_letter(text) is left


def test_apply_card_replaces_steps_and_tolerances_only_with_the_letters():
    card = {"steps": [{"number": "1", "kind": "Контроль", "text": "Проверить лужение конца В с лупой.",
                       "tolerance": "Сторона В: 2–3 мм"}], "defects": "", "safety": "", "tooling": []}
    plain = apply_card(deepcopy(card), {"type": "tin"})
    assert plain["steps"][0]["text"] == "Проверить лужение конца В с лупой." and plain["steps"][0]["tolerance"] == "Сторона В: 2–3 мм"
    with end_letters(END_LETTERS_AB):
        lettered = apply_card(deepcopy(card), {"type": "tin"})
    assert lettered["steps"][0]["text"] == "Проверить лужение конца Б с лупой." and lettered["steps"][0]["tolerance"] == "Сторона Б: 2–3 мм"


# ── Property run over the templates ──

def _template_texts(document: Any) -> list[str]:
    return [text for key, text in _texts(document) if key in ("text", "tolerance")]


def _check_templates(texts: list[str]) -> tuple[int, int]:
    """(texts changed, texts left with a warning): every phrase of the list replaced, the text otherwise untouched —
    the change is exactly «В» → «Б» at the matched letters."""
    changed = left = 0
    with end_letters(END_LETTERS_AB):
        for old in texts:
            new = end_phrases(old)
            letters = [match.end() - 1 for match in END_PHRASE.finditer(old)]
            assert len(new) == len(old), old
            assert [index for index, (a, b) in enumerate(zip(old, new)) if a != b] == letters, old
            assert all(new[index] == "Б" for index in letters), old
            assert not END_PHRASE.search(new), new
            assert end_phrases(new) == new
            changed += new != old
            left += left_end_letter(new)
    return changed, left


def test_every_end_phrase_of_the_repo_templates_is_replaced_and_nothing_else():
    """The template payloads under docs/data and the bundled libraries (`backend/data/techcard-library*.json`, raw rows
    parsed into steps as the builder reads them)."""
    texts = [text for path in _sources() for text in _template_texts(json.loads(path.read_text(encoding="utf-8")))]
    changed, left = _check_templates(texts)
    assert changed > 0 and left == 0
    library = [text for card in CARDS for step in card.steps for text in (step.text, step.tolerance)]
    changed, left = _check_templates(library)
    assert changed == 10 and left == 0  # CUT_WIRE+1crimp+tin 4, CUT_WIRE+2strip+tin 3, INS_MARK_LABEL 1, CUT_WIRE+1strip, +2strip


def test_every_end_phrase_of_the_production_templates_is_replaced_and_nothing_else():
    dump = os.environ.get("ETK_WORDING_TEMPLATES", "")
    if not dump or not Path(dump).is_file():
        pytest.skip("no private dump of the production templates (ETK_WORDING_TEMPLATES)")
    data = json.loads(Path(dump).read_text(encoding="utf-8"))
    documents = [item.get("document") or {} for item in (data.get("details") or {}).values()] or [data]
    changed, _left = _check_templates([text for document in documents for text in _template_texts({"steps": document.get("steps")})])
    assert changed >= 0


# ── The builder ──

def _coax_configs() -> list[tuple[str, dict[str, Any], Any]]:
    return [*((item["kb"], item["config"], _fresh_cards(item["config"])) for item in FRESH), ("serial", SERIAL, CARDS)]


def test_a_cut_and_crimp_card_with_the_key_names_no_end_v():
    document = build_etk({**deepcopy(CONFIG), **AB}, CARDS)
    assert _end_letters_left(document) == []
    assert all(op[END_LETTERS_KEY] == END_LETTERS_AB for op in document["operations"])
    assert document["build_config"][END_LETTERS_KEY] == END_LETTERS_AB
    steps = " ".join(step["text"] + " " + step["tolerance"] for op in document["operations"] for step in (op.get("card") or {}).get("steps") or [])
    assert "стороны Б" in steps and "Сторона Б" in steps and "стороны В" not in steps and "Сторона В" not in steps


@pytest.mark.parametrize("index", range(len(FRESH) + 1))
def test_a_coax_card_with_the_key_names_no_end_v_nor_latin_letters(index):
    _name, config, cards = _coax_configs()[index]
    document = build_etk({**deepcopy(config), **AB}, cards)
    assert _end_letters_left(document) == []
    assert all(op[END_LETTERS_KEY] == END_LETTERS_AB for op in document["operations"])
    sides = [end["side"] for op in document["operations"] for key in ("coaxParts", "coaxEnd")
             for end in ([(op["fields"].get(key) or {})] if key == "coaxEnd" else (op["fields"].get(key) or {}).get("ends") or [])
             if end.get("side")]
    assert sides and set(sides) <= {"А", "Б"}


def _all_configs() -> list[tuple[str, dict[str, Any], Any]]:
    return [("713К.4", CONFIG, CARDS), *_coax_configs()]


@pytest.mark.parametrize("index", range(len(FRESH) + 2))
def test_the_key_changes_nothing_but_the_letter_of_the_second_end(index):
    """The same document but for the key itself and «В» → «Б» in place: identifiers, field keys, numbers, order equal."""
    _name, config, cards = _all_configs()[index]
    plain = build_etk(deepcopy(config), cards)
    lettered = build_etk({**deepcopy(config), **AB}, cards)
    assert _identifiers(lettered) == _identifiers(plain)
    assert [_field_keys(op["fields"]) for op in lettered["operations"]] == [_field_keys(op["fields"]) for op in plain["operations"]]
    assert END_LETTERS_KEY not in json.dumps(plain, ensure_ascii=False)
    stripped = deepcopy(lettered)
    stripped["build_config"].pop(END_LETTERS_KEY)
    for op in stripped["operations"]:
        op.pop(END_LETTERS_KEY)
    stripped["warnings"] = [text for text in stripped["warnings"] if not text.startswith("В тексте шаблона ")]
    left, right = json.dumps(plain, ensure_ascii=False), json.dumps(stripped, ensure_ascii=False)
    assert len(left) == len(right)
    changed = {(a, b) for a, b in zip(left, right) if a != b}
    assert changed == {("В", "Б")}


def test_a_template_phrase_outside_the_list_is_a_warning_not_a_guess():
    cards = [card if card.code != "CUT_WIRE+2strip+tin" else card.__class__(**{
        **card.__dict__, "steps": (*card.steps, card.steps[0].__class__(number="99", kind="Контроль",
                                                                         text="Проверить торец В под лупой.", tolerance=""))})
             for card in CARDS]
    document = build_etk({**deepcopy(CONFIG), **AB}, cards)
    assert end_letter_warning("CUT_WIRE+2strip+tin") in document["warnings"]
    texts = [step["text"] for op in document["operations"] for step in (op.get("card") or {}).get("steps") or []]
    assert "Проверить торец В под лупой." in texts
    assert end_letter_warning("CUT_WIRE+2strip+tin") not in build_etk(deepcopy(CONFIG), cards)["warnings"]


OWNER_CABLE = [  # test_pf_split: cut → crimp A → side A → crimp B → side B; side B written «Б» on the last one
    RouteOp(1, "cutWire", "CUT_WIRE_auto", "Провод отрезанный", key="cutWire"),
    RouteOp(2, "prsTerm", "PRS_TERMINAL_auto", "Провод с терминалом", side="A", key="prsTermA1"),
    RouteOp(3, "insTerm", "INS_terminal_2,54-6,3", "Сторона А", side="A", key="insTermA1"),
    RouteOp(4, "prsTerm", "PRS_TERMINAL_auto", "Провод с терминалом", side="B", key="prsTermB1"),
    RouteOp(5, "insTerm", "INS_terminal_1.00", "Кабель", side="Б", key="insTermB1"),
    RouteOp(6, "insTut", "INS_TUT", "ТУТ надета", key="insHs"),
]


def test_the_pf_names_follow_the_letters_and_a_side_b_reads_as_b():
    assert pf_split._side(OWNER_CABLE[4]) == pf_split.SIDE_B
    names = [block.name for block in pf_split.generator_split(OWNER_CABLE, "Кабель", end_b="Б").blocks]
    assert names == ["Нарезанные провода", "Обжатые провода, сторона А", "Сторона А собрана", "Обжатые провода, сторона Б",
                     "Сторона Б собрана", "Кабель"]
    assert [block.name for block in pf_split.generator_split(OWNER_CABLE, "Кабель").blocks] == [
        "Нарезанные провода", "Обжатые провода, сторона А", "Сторона А собрана", "Обжатые провода, сторона В",
        "Сторона В собрана", "Кабель"]


def test_the_coax_ends_added_on_read_take_the_letters_of_the_card():
    """`with_coax_connectors` (etk_live, on read) adds `coaxParts.ends` with the display field `side`."""
    document = build_etk({**deepcopy(SERIAL), **AB}, CARDS)
    ops = [op for op in document["operations"] if op["fields"].get("coaxParts") and not op.get("side")]
    assert ops

    def sides(config: dict[str, Any]) -> set[str]:
        return {end["side"] for op in ops for end in with_coax_connectors(op, config)["fields"]["coaxParts"].get("ends") or []}
    assert sides(document["build_config"]) == {"А", "Б"}
    assert sides(SERIAL) == {"А", "В"}


def test_the_read_path_names_the_pf_as_the_build_did():
    config = {key: value for key, value in deepcopy(CONFIG).items() if key != "route"}
    document = build_etk({**config, "tab": "inter", **AB}, CARDS)
    assert document_route(document) == document["route"]
    assert "сторона В" not in json.dumps(document["route"], ensure_ascii=False)


def test_end_keys_letter_and_digits_are_not_counted_as_end_letters():
    assert _end_letters_left({"build_config": {}, "operations": [{"title": "Опрессовка терминалов В1", "connector": "В1"}],
                              "warnings": ["Разъём В12: провода без номеров"]}) == []
    assert _end_letters_left({"build_config": {}, "operations": [{"title": "Опрессовка терминалов В"}]}) != []


@pytest.mark.parametrize("cables,expected", [(1, 3), (4, 12)])
def test_a_rules_7_coax_label_ending_with_b_keeps_its_recounted_unit_count(cables, expected):
    """Generator rules 7 (#1569) ends a coax label with «(Б)»: the trailing «×N» before it is recounted as before «(В)»."""
    frozen = json.loads((ROOT / "frontend/src/__fixtures__/fakra708Configs.json").read_text(encoding="utf-8"))
    config = deepcopy(next(item for item in frozen if item["config"]["coax"].get("cables") == 4)["config"])
    config["coax"]["cables"] = cables
    tube_types = {"coaxCutTut", "coaxInsTut", "coaxHeat"}
    for op in config["ops"]:
        if op["type"] in tube_types:
            op.update(units=3, label=f"{op['type']} ×3 (Б)", tOp="60")
    by_code = {card.code: card for card in CARDS}
    cards = [replace(by_code[op["opNum"]], source_id=op["templateId"]) for op in config["ops"] if op.get("opNum") in by_code]
    document = build_etk({**config, **AB}, cards)
    tubes = [op for op in document["operations"] if op["type"] in tube_types]
    assert tubes and all(op["card"]["name"] == f"{op['type']} ×{expected} (Б)" for op in tubes)


# ── The automatic rebuild ──

def test_derive_keeps_the_letters_and_the_builder_hash_covers_them():
    document, conflicts = derive({**deepcopy(CONFIG), **AB}, None, lambda config: config, CARDS)
    assert conflicts == [] and document is not None
    assert all(op[END_LETTERS_KEY] == END_LETTERS_AB for op in document["operations"])
    assert etk_wording in etk_derive._BUILDER_MODULES
    plain, _ = derive(deepcopy(CONFIG), None, lambda config: config, CARDS)
    lines = issued_document_changes(plain, document)
    assert any(line["field"] == "Изменены параметры сборки: буквы концов" for line in lines)
