"""Буква конца провода из одного источника (план «etk-end-letters», T1 — сборщик, 22.12.2026).

A card whose config carries `endLetters: "АБ"` names the second wire end «Б» in every text the builder writes: its own
words, the ПФ names, the stored display field `side` and the end phrases of the operation templates (a closed list, each
anchored on its noun). Identifiers stay: `side` «A»/«B», `operation_key`, the ETK `connector`, field keys. A config
without the key builds byte for byte as on main: `fixtures/etk-end-letters-golden.json` holds the sha256 of each case as the
origin/main builder built it before this change. «Сохранить также в шаблон» from a card with the key keeps every letter
the template itself has and writes nothing this product put on the card (review #1568, rounds 3–4).

A property run covers every repo template text; `ETK_WORDING_TEMPLATES` may point to a private dump of the production
templates — absent, that part is skipped."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from itertools import permutations, product
import json
import os
from pathlib import Path
import re
import threading
from typing import Any, Iterator

import pytest

from app.modules.techcards import etk_derive, etk_wording
from app.modules.techcards.domain import pf_split
from app.modules.techcards.domain.route import RouteOp
from app.modules.techcards.etk_builder import build_etk, document_route, end_letter_warning, with_coax_connectors
from app.modules.techcards.etk_derive import derive, issued_document_changes
from app.modules.techcards.etk_live import edited_now, fresh_card, template_record
from app.modules.techcards.etk_wording import (END_LETTERS_AB, END_LETTERS_KEY, END_PHRASE, END_PHRASE_ANY, NATIVE_B,
                                               apply_card, card_texts, end_b, end_letters, end_name, end_phrases, end_title,
                                               left_end_letter, stored_end_phrases)
from app.modules.techcards.operation_cards import normalize_record_edit
from app.modules.techcards.project_cards import operation_key
from tests.techcards.test_etk_coax_fakra import FRESH, _fresh_cards
from tests.techcards.test_etk_crimp_batches import CARDS, CONFIG
from tests.techcards.etk_end_letters_golden import (WRITE_BACK, case_input, cases as golden_cases, digest, write_back,
                                                      write_back_configs)
from tests.techcards.test_etk_wording import _sources, _texts

ROOT = Path(__file__).resolve().parents[3]


# ── Own fixtures (review #1568, round 3: no fixture borrowed from another test module) ──

@pytest.fixture()
def sessions() -> Iterator[Any]:
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session, sessionmaker
    from sqlalchemy.pool import StaticPool
    from app.shared.persistence import create_schema
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    engine.dispose()


@pytest.fixture()
def refresh_base(sessions: Any) -> Any:
    """The reference mirror and both libraries, as `test_etk_refresh` seeds them."""
    from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork
    from app.modules.references.load_mirror import load_mirror
    from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
    from tests.workflows.test_etk_refresh import CARDS as REFRESH_CARDS, MIRROR, T0, _set_depth
    load_mirror(MIRROR, SqlAlchemyReferencesUnitOfWork(sessions), dry_run=False, now=T0)
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        uow.operation_cards.load(tuple(REFRESH_CARDS), imported_at=T0)
        uow.commit()
    _set_depth(sessions, "0,5")
    return sessions


@pytest.fixture()
def letters_api(sessions: Any) -> Iterator[Any]:
    """The HTTP app over `sessions` with an admin, as `test_operation_card_api.operation_library_api` builds it."""
    from datetime import datetime
    from uuid import UUID
    from fastapi.testclient import TestClient
    from app.main import app
    from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork
    from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
    from app.shared.clock import moscow_now
    from app.shared.http_auth import Principal, authenticated_principal
    from app.shared.identity import Actor
    app.state.techcards_uow_factory = lambda: SqlAlchemyTechcardsUnitOfWork(sessions)
    app.state.references_uow_factory = lambda: SqlAlchemyReferencesUnitOfWork(sessions)
    actor = Actor(id=UUID("30000000-0000-0000-0000-000000000009"), name="Администратор", department="ERP")
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=actor, email="admin@example.test", roles=frozenset({"admin"}),
        permissions={"techcards": "edit", "erptctpl": "edit", "tcgen": "edit", "erpref": "edit"})
    app.dependency_overrides[moscow_now] = lambda: datetime(2026, 12, 22, 12, 0)
    yield TestClient(app)
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(moscow_now, None)
    del app.state.techcards_uow_factory
    del app.state.references_uow_factory
SERIAL = json.loads((ROOT / "frontend" / "src" / "__fixtures__" / "coaxSerialEtk.json").read_text(encoding="utf-8"))["config"]
AB = {END_LETTERS_KEY: END_LETTERS_AB}

# A standalone letter: Cyrillic «В» or Latin «A»/«B», not part of a word, a code («В7», «ПВ-3») or a number («В.2»); and the
# fallback NAME of a connector end «В1» (an end key shown to people — owner via the coordinator, 22.12.2026).
_LETTER = re.compile(r"(?<![\w.-])(?:[ВAB](?![\w-])|В\d+(?![\w.-]))")
# «В» that is a word, not an end: the preposition opening a sentence («В процессе работы»), volts («2000 В»), an appendix
# («прил. В»).
_NOT_AN_END = re.compile(r"(?:^|(?<=[.!?:;]\s)|(?<=\n))В(?=\s+[а-яё«])|(?:(?<=\d)|(?<=\d )|(?<=прил\. ))В")
# Identifier fields of an operation (the ETK key and its parts, the template, the type): never display text.
_OP_IDS = frozenset({"side", "connector", "operation_key", "opKey", "code", "type", "template_id", END_LETTERS_KEY,
                     "dependsOn", "operation_fingerprint"})
# A whole value that is a side KEY (`side`, `mark.place`, `crimpEnds.ends`, `stripSides`, route block keys) — Latin.
_SIDE_KEYS = frozenset({"A", "B", "AB", "middle"})


def _texts_of(value: Any, path: tuple[Any, ...] = ()) -> Iterator[tuple[tuple[Any, ...], str]]:
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _texts_of(item, (*path, key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _texts_of(item, (*path, index))
    elif isinstance(value, str):
        yield path, value


def _display(path: tuple[Any, ...], text: str) -> bool:
    """False for the input copy, the provenance, the identifiers and the side keys; everything else is read by people."""
    if path[0] in ("build_config", "source") or text in _SIDE_KEYS:
        return False
    if path[0] == "operations" and len(path) == 3 and path[2] in _OP_IDS:
        return False
    if (path[:2] == ("topology", "nodes") and path[-1] in ("id", "side")) or (path[:2] == ("topology", "edges")
                                                                            and path[-1] in ("from", "to")):
        return False  # the node id «X5 (В)» is the topology's key, and the edges name nodes by it
    if path[-1] == "end" and len(path) > 1 and path[-2] in ("from", "to", "peer"):
        return False  # an end KEY of a connection row or a sketch link («А1» / «В1») — joined on, never shown as is
    return not (path[0] == "warnings" and text.startswith("В тексте шаблона "))  # it quotes the letter it reports


def _generator_texts(config: dict[str, Any]) -> list[str]:
    """What the generator wrote itself and the builder copies (captions, mark texts, the assembly and ПФ names): lane T2."""
    texts = [str(config.get("assemblyName") or "")]
    texts += [str(op.get(key) or "") for op in config.get("ops") or [] if isinstance(op, dict) for key in ("label", "name")]
    ops = [op for op in config.get("ops") or [] if isinstance(op, dict)]
    marks = [*((config.get("coax") or {}).get("marks") or []), *(mark for op in ops for mark in op.get("marks") or [])]
    texts += [str(mark.get("text") or "") for mark in marks if isinstance(mark, dict)]
    texts += [str(end.get("label") or "") for op in ops for end in (op.get("ep"), op.get("epB")) if isinstance(end, dict)]
    texts += [str(block.get("name") or "") for block in ((config.get("route") or {}).get("blocks") or []) if isinstance(block, dict)]
    return sorted({text for text in texts if text.strip()}, key=len, reverse=True)


def _end_letters_left(document: dict[str, Any]) -> list[str]:
    """Every display text of the built document with a standalone end letter «В» / «A» / «B». The generator's own texts
    (`_generator_texts`) are cut out of a string before it is read, not the string as a whole."""
    given = _generator_texts(document.get("build_config") or {})
    found = []
    for path, text in _texts_of(document):
        if not _display(path, text):
            continue
        for part in given:
            text = text.replace(part, "\0")
        words = {item.end() - 1 for item in _NOT_AN_END.finditer(text)}
        found.extend(f"{'/'.join(map(str, path))}: {text[max(0, match.start() - 40): match.end() + 20]}"
                     for match in _LETTER.finditer(text) if match.start() not in words)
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


def test_an_end_key_is_excluded_by_its_path_and_a_fallback_name_for_people_is_counted():
    keys = {"build_config": {}, "operations": [{"title": "Опрессовка терминалов Б1", "connector": "обжим В1",
                                                "fields": {"links": [{"pin": 1, "peer": {"end": "В1", "pin": 2}}]}}],
            "connections": [{"wire": "П1", "from": {"end": "А1", "pin": 1}, "to": {"end": "В1", "pin": 2}}]}
    assert _end_letters_left(keys) == []
    for text in ("Опрессовка терминалов В1", "Разъём В12: провода без номеров", "Опрессовка терминалов В"):
        assert _end_letters_left({"build_config": {}, "operations": [{"title": text}]}) != [], text
    assert _end_letters_left({"build_config": {}, "operations": [{"title": "Провод 12 В, ПВ-3, В1.5 мм, В-2"}]}) == []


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


# ── Exact places: the same place says «В» without the key and «Б» with it ──

PLACES = [  # (config, path into the document, text without the key, text with it)
    ("713К.4", ("operations", 2, "card", "steps", 1, "tolerance"), "Сторона В: 2–3 мм", "Сторона Б: 2–3 мм"),
    ("713К.4", ("operations", 40, "title"), "INS_terminal_2,54-6,3 | Монтаж терминалов (В)",
     "INS_terminal_2,54-6,3 | Монтаж терминалов (Б)"),
    ("713К.4", ("operations", 4, "result", 0, "name"),
     "НВ4 0,2 белый 340мм, обжатый терминал SYM-001T-P0.6 (А) / T-DS1071-SC600 (В)",
     "НВ4 0,2 белый 340мм, обжатый терминал SYM-001T-P0.6 (А) / T-DS1071-SC600 (Б)"),
    ("serial", ("operations", 0, "result", 0, "name"),
     "Кабель RTK 031 4855 мм, концы разделаны: А — под FAKRA-HF прямой, В — под FAKRA-HF угловой",
     "Кабель RTK 031 4855 мм, концы разделаны: А — под FAKRA-HF прямой, Б — под FAKRA-HF угловой"),
    ("serial", ("operations", 0, "output", "attrs", 3, "label"), "Сторона В: конец", "Сторона Б: конец"),
    ("serial", ("operations", 1, "fields", "marks", 2, "place"), "у разъёма В", "у разъёма Б"),
    ("serial", ("operations", 8, "fields", "crimpHex", 1, "side"), "В", "Б"),
    ("serial", ("operations", 11, "fields", "coaxEnd", "side"), "В", "Б"),
    ("serial", ("operations", 15, "output", "title"), "Кабельная сборка с разъёмами А и В", "Кабельная сборка с разъёмами А и Б"),
    ("serial", ("route", "blocks", 5, "name"), "Сторона В собрана", "Сторона Б собрана"),
]


def _at(document: Any, path: tuple[Any, ...]) -> Any:
    for key in path:
        document = document[key]
    return document


@pytest.mark.parametrize(("name", "path", "plain", "lettered"), PLACES, ids=lambda item: str(item)[:40])
def test_each_place_names_the_second_end_by_the_key(name, path, plain, lettered):
    config = {"713К.4": CONFIG, "serial": SERIAL}[name]
    assert _at(build_etk(deepcopy(config), CARDS), path) == plain
    assert _at(build_etk({**deepcopy(config), **AB}, CARDS), path) == lettered


def test_the_identifiers_keep_the_old_letter_with_the_key():
    document = build_etk({**deepcopy(CONFIG), **AB}, CARDS)
    connectors = [op["connector"] for op in document["operations"]]
    assert any("обжим А и В" in connector for connector in connectors)  # part of the ETK key code::connector::side
    assert {op["side"] for op in document["operations"]} <= {"", "A", "B"}
    serial = build_etk({**deepcopy(SERIAL), **AB}, CARDS)
    assert {mark["place"] for op in serial["operations"] for mark in op["fields"].get("coaxMarks") or []} <= {"A", "B", "middle"}


def test_every_template_text_field_gets_the_phrases_and_the_warning():
    """Steps, tolerances, name, safety, defects, tooling — and the title — of a template card (review #1568, item 2)."""
    card = {"name": "Лужение конца В", "safety": "Конец В держать пинцетом.", "defects": "Непропай конца В; торец В оплавлен.",
            "steps": [{"number": "1", "kind": "Операция", "text": "Облудить конец В.", "tolerance": "Сторона В: 2–3 мм"}],
            "tooling": [{"section": "Инструмент", "name": "Зажим для стороны В", "parameters": "под конец В", "norm": "1 на конец В"}]}
    with end_letters(END_LETTERS_AB):
        lettered = apply_card(deepcopy(card), {"type": "tin"})
    assert lettered["name"] == "Лужение конца Б" and lettered["safety"] == "Конец Б держать пинцетом."
    assert lettered["defects"] == "Непропай конца Б; торец В оплавлен."  # «торец В» is not on the list: reported, not guessed
    assert lettered["steps"][0] == {"number": "1", "kind": "Операция", "text": "Облудить конец Б.", "tolerance": "Сторона Б: 2–3 мм"}
    assert lettered["tooling"][0] == {"section": "Инструмент", "name": "Зажим для стороны Б", "parameters": "под конец Б",
                                      "norm": "1 на конец Б"}
    assert [text for text in card_texts(lettered) if left_end_letter(text)] == ["Непропай конца Б; торец В оплавлен."]
    assert apply_card(deepcopy(card), {"type": "tin"}) == {**card, "steps": [{**card["steps"][0]}]}  # no key — as stored

    cards = [replace(item, defects=item.defects + "\nТорец В оплавлен.") if item.code == "CUT_WIRE+1crimp" else item
             for item in CARDS]
    document = build_etk({**deepcopy(CONFIG), **AB}, cards)
    assert end_letter_warning("CUT_WIRE+1crimp") in document["warnings"]
    titled = [replace(item, title=item.title + " конца В") if item.code == "HEAT_TTK_short" else item for item in CARDS]
    document = build_etk({**deepcopy(CONFIG), **AB}, titled)
    assert all(op["title"].endswith("конца Б") for op in document["operations"] if op["code"] == "HEAT_TTK_short")


# ── Templates: a write-back keeps each template's own letter (review #1568, round 3) ──

def _template_fields(card: Any) -> list[str]:
    """Every text of a template as stored: name, safety, defects, each step and tolerance, each tooling line's texts."""
    texts = [card.name, card.safety, card.defects]
    texts += [text for step in card.steps for text in (step.text, step.tolerance)]
    return texts + [str(getattr(tool, key, "") or "") for tool in card.tooling for key in ("name", "parameters", "norm")]


def _dump_fields(document: dict[str, Any]) -> list[str]:
    texts = [str(document.get(key) or "") for key in ("name", "safety", "defects")]
    texts += [str(step.get(key) or "") for step in document.get("steps") or [] if isinstance(step, dict) for key in ("text", "tolerance")]
    return texts + [str(tool.get(key) or "") for tool in document.get("tooling") or [] if isinstance(tool, dict)
                    for key in ("name", "parameters", "norm")]


def _shown(text: str) -> str:
    with end_letters(END_LETTERS_AB):
        return end_phrases(text)


def _check_store(templates: list[list[str]]) -> tuple[int, int]:
    """For every text T of every template: what a keyed card shows, stored back unchanged, is T itself (no skip list);
    an edited variant — a word appended, an end phrase added, one removed — is stored so a keyed card shows it again as
    typed. (templates naming the end «Б» themselves, texts with an end phrase)."""
    native_count = phrases = 0
    seen: set[tuple[str, bool]] = set()
    for texts in templates:
        native = any(NATIVE_B.search(text) for text in texts)
        native_count += native
        for original in texts:
            if (original, native) in seen:
                continue
            seen.add((original, native))
            shown = _shown(original)
            stored = lambda typed: stored_end_phrases(typed, original, native_b=native)  # noqa: B023, E731
            assert stored(shown) == original, original
            assert stored(shown + " Повторить.") == original + " Повторить."
            added, before = shown + " Проверить конец Б.", "Сторона Б: " + shown
            # What the technologist did not touch keeps its own letters, whatever phrase he adds or removes beside it.
            assert stored(added).startswith(original) and stored(before).endswith(original), original
            variants = [added, before]
            first = END_PHRASE_ANY.search(shown)
            if first:
                phrases += 1
                removed = shown[:first.start()] + shown[first.end():]
                assert stored(removed) == original[:first.start()] + original[first.end():], original
                variants.append(removed)
            for typed in variants:
                assert _shown(stored(typed)) == typed, (original, typed)
    return native_count, phrases


def test_a_write_back_keeps_every_repo_template_text_and_shows_every_edit_as_typed():
    native, phrases = _check_store([_template_fields(card) for card in CARDS])
    assert native == 2 and phrases > 0  # CTRL_VSWR_coax and CUT_COAX+2strip name the end «Б» themselves


def test_a_write_back_keeps_every_production_template_text():
    dump = os.environ.get("ETK_WORDING_TEMPLATES", "")
    if not dump or not Path(dump).is_file():
        pytest.skip("no private dump of the production templates (ETK_WORDING_TEMPLATES)")
    data = json.loads(Path(dump).read_text(encoding="utf-8"))
    documents = [item.get("document") or {} for item in (data.get("details") or {}).values()] or [data]
    _check_store([_dump_fields(document) for document in documents])


@pytest.mark.parametrize(("typed", "original", "native", "stored"), [
    ("Проверить лужение конца Б с лупой, 6 мм.", "Проверить лужение конца В с лупой, 5 мм.", False,
     "Проверить лужение конца В с лупой, 6 мм."),
    ("Сторона Б: 2–4 мм", "Сторона В: 2–3 мм", False, "Сторона В: 2–4 мм"),
    ("для сторон А и Б, ножи проверить", "для сторон А и Б", True, "для сторон А и Б, ножи проверить"),
    ("концов А и Б; для сторон А и Б", "концов А и В; для сторон А и Б", True, "концов А и В; для сторон А и Б"),
    ("ступени концов А и Б. Проверить конец Б.", "ступени концов А и В.", True, "ступени концов А и В. Проверить конец Б."),
    ("Сторону Б беречь от нагрева.", "Конец В держать пинцетом.", True, "Сторону В беречь от нагрева."),  # reworded whole
    ("Новый шаг: конец Б зачистить.", None, False, "Новый шаг: конец В зачистить."),
    ("Новый шаг: конец Б зачистить.", None, True, "Новый шаг: конец Б зачистить."),
    ("Разъём Б7, ПВ-3, 12 В, прил. Б", "Разъём В7", False, "Разъём Б7, ПВ-3, 12 В, прил. Б"),
])
def test_each_end_phrase_takes_the_letter_the_template_had_there(typed, original, native, stored):
    assert stored_end_phrases(typed, original, native_b=native) == stored
    assert _shown(stored) == typed


def _vswr() -> tuple[Any, dict[str, Any], list[Any]]:
    from tests.techcards.test_etk_coax_vswr import CARDS as VSWR_CARDS, _config
    cards = list(VSWR_CARDS.values())
    return VSWR_CARDS["CTRL_VSWR_coax"], _config(), cards


def _card_of(document: dict[str, Any], code: str) -> dict[str, Any]:
    return next(op for op in document["operations"] if op["code"] == code)["card"]


def _opened(config: dict[str, Any], cards: Any, code: str) -> tuple[Any, dict[str, Any], dict[str, Any]]:
    """(the template, the card as the builder fills it now, the card the technologist edits) — as the application has them."""
    document = build_etk(deepcopy(config), cards)
    operation = next(op for op in document["operations"] if op["code"] == code)
    template = next(card for card in cards if card.code == code)
    return template, fresh_card(document, operation_key(operation), cards), deepcopy(operation["card"])


def _own(template: Any) -> list[dict[str, Any]]:
    return [tool.__dict__ for tool in template.tooling]


def _own_steps(template: Any) -> list[dict[str, Any]]:
    return [{"kind": step.kind, "text": step.text, "tolerance": step.tolerance} for step in template.steps]


def _line(card: dict[str, Any], name: str) -> dict[str, Any]:
    return next(tool for tool in card["tooling"] if tool["name"].startswith(name))


def _with_record(template: Any, record: dict[str, Any]) -> Any:
    from datetime import datetime
    return template.with_edit(normalize_record_edit(record), changed_at=datetime(2026, 12, 22, 9, 0), changed_by="т")


def test_ctrl_vswr_coax_edited_from_a_keyed_card_keeps_its_own_b_and_every_untouched_text():
    template, config, cards = _vswr()
    template, filled, shown = _opened({**config, **AB}, cards, "CTRL_VSWR_coax")
    before = build_etk(config, cards)

    edited = deepcopy(shown)
    edited["steps"][1]["text"] += " Проверить момент затяжки."
    record = template_record(template, filled, edited, letters=END_LETTERS_AB)
    assert record["steps"][1]["text"] == template.steps[1].text + " Проверить момент затяжки."  # «сторону Б» kept
    assert [step["text"] for index, step in enumerate(record["steps"]) if index != 1] == [
        step.text for index, step in enumerate(template.steps) if index != 1]
    assert [step["tolerance"] for step in record["steps"]] == [step.tolerance for step in template.steps]
    assert record["tooling"] == [tool.__dict__ for tool in template.tooling]
    assert (record["safety"], record["defects"]) == (template.safety, template.defects)
    after = build_etk(config, [_with_record(template, record) if card.code == template.code else card for card in cards])
    old_steps, new_steps = _card_of(before, template.code)["steps"], _card_of(after, template.code)["steps"]
    assert new_steps[1]["text"] == old_steps[1]["text"] + " Проверить момент затяжки."
    assert [step for index, step in enumerate(new_steps) if index != 1] == [step for index, step in enumerate(old_steps) if index != 1]

    edited = deepcopy(shown)
    line = next(index for index, tool in enumerate(edited["tooling"]) if "сторон А и Б" in tool["name"])
    edited["tooling"][line]["parameters"] = "по одному на сторону Б"
    record = template_record(template, filled, edited, letters=END_LETTERS_AB)
    assert [tool for index, tool in enumerate(record["tooling"]) if index != line] == [
        tool.__dict__ for index, tool in enumerate(template.tooling) if index != line]
    assert record["tooling"][line]["name"] == template.tooling[line].name  # «сторон А и Б» kept
    assert record["tooling"][line]["parameters"] == "по одному на сторону Б"  # a new phrase on a «Б» template: «Б»
    assert [step["text"] for step in record["steps"]] == [step.text for step in template.steps]


def test_cut_coax_2strip_edited_from_a_keyed_card_keeps_its_own_b_for_one_sided_cards():
    template = next(card for card in CARDS if card.code == "CUT_COAX+2strip")
    assert "для сторон А и Б" in template.steps[2].text

    def config(sides: list[str], **extra: Any) -> dict[str, Any]:
        op = {"type": "coaxCut", "opKey": "coaxCutStrip", "templateId": template.source_id, "stripSides": sides}
        return {"mode": "coax", "partQty": 1, "coax": {
            "cableArt": "RG-316", "fakraCutStrip": True, "sideA": {"article": "MMCX-male", "l1": "1,8", "l2": "4,5", "l3": "10"},
            "sideB": {"article": "N-male", "l1": "3", "l2": "6", "l3": "9"}}, "ops": [op], **extra}

    _, filled, edited = _opened(config(["A", "B"], **AB), CARDS, template.code)
    edited["steps"][2]["text"] += " Ножи проверить."
    record = template_record(template, filled, edited, letters=END_LETTERS_AB)
    assert record["steps"][2]["text"] == template.steps[2].text + " Ножи проверить."
    cards_after = [_with_record(template, record) if card.code == template.code else card for card in CARDS]
    for sides in (["A"], ["B"], ["A", "B"]):
        before, after = build_etk(config(sides), CARDS), build_etk(config(sides), cards_after)
        old_steps, new_steps = _card_of(before, template.code)["steps"], _card_of(after, template.code)["steps"]
        assert new_steps[2]["text"] == old_steps[2]["text"] + " Ножи проверить.", sides
        assert [step for index, step in enumerate(new_steps) if index != 2] == [
            step for index, step in enumerate(old_steps) if index != 2]
    assert "для стороны В" in _card_of(build_etk(config(["B"]), cards_after), template.code)["steps"][2]["text"]


def test_the_one_sided_strip_reads_either_letter_of_the_phrase():
    """«для сторон А и В» (a template that someone stored with «В») is one-sided too; no template says it today."""
    template = next(card for card in CARDS if card.code == "CUT_COAX+2strip")
    v_form = replace(template, steps=tuple(replace(step, text=step.text.replace("для сторон А и Б", "для сторон А и В"))
                                           for step in template.steps))
    op = {"type": "coaxCut", "opKey": "coaxCutStrip", "templateId": template.source_id, "stripSides": ["B"]}
    config = {"mode": "coax", "partQty": 1, "coax": {"cableArt": "RG-316", "fakraCutStrip": True, "sideA": {"article": "MMCX-male"},
                                                     "sideB": {"article": "N-male", "l1": "3", "l2": "6", "l3": "9"}}, "ops": [op]}
    cards = [v_form if card.code == template.code else card for card in CARDS]
    assert _card_of(build_etk(config, cards), template.code) == _card_of(build_etk(config, CARDS), template.code)


CUT_STEPS = ("Зачистить конец В провода", "Сторона В: 2–3 мм", "Проверить зачистку сторон А и В", "-")


def _strip_template() -> dict[str, Any]:
    from tests.techcards.test_operation_card_api import _template
    template = _template("cut-wire", "CUT_WIRE")
    template["rows"][10] = ["Операция", "1", CUT_STEPS[0], "", "", "", CUT_STEPS[1]]
    template["rows"].append(["Контроль", "2", CUT_STEPS[2], "", "", "", CUT_STEPS[3]])
    return template


def _cut_config(project: str, **extra: Any) -> dict[str, Any]:
    wire = {"name": "ПВ3 черный", "art": "ПВ3", "qty": 1, "length": 100}
    return {"projectNo": project, "assemblyIndex": "КБ1", "assemblyName": "Жгут", "partQty": 10, "wires": [wire],
            "ops": [{"type": "cutWire", "templateId": "cut-wire", "opNum": "CUT_WIRE", "wires": [wire], "tPrep": "60", "tOp": "5"}],
            **extra}


def _issued(client: Any, project: str, **extra: Any) -> dict[str, Any]:
    created = client.post("/api/techcards/projects", json={"project": project, "item_index": "КБ1", "product_name": "Жгут"}).json()
    built = client.post(f"/api/techcards/projects/{created['id']}/build",
                        json={"version": created["version"], "config": _cut_config(project, **extra)})
    assert built.status_code == 200, built.text
    issued = client.post(f"/api/techcards/projects/{created['id']}/issue", json={"version": built.json()["version"]})
    assert issued.status_code == 200, issued.text
    return issued.json()


def _put_steps(client: Any, card: dict[str, Any], steps: list[tuple[str, str]], **extra: Any) -> dict[str, Any]:
    operation = deepcopy(card["document"]["operations"][0])
    for step, (text, tolerance) in zip(operation["card"]["steps"], steps):
        step["text"], step["tolerance"] = text, tolerance
    key = f"{operation['code']}::{operation['connector']}::{operation['side']}"
    answer = client.put(f"/api/techcards/projects/{card['id']}/operations/{key}",
                        json={"version": card["version"], "operation": operation, **extra})
    assert answer.status_code == 200, answer.text
    return answer.json()


def _steps(card: dict[str, Any]) -> list[tuple[str, str]]:
    return [(step["text"], step["tolerance"]) for step in card["steps"]]


def test_save_to_template_from_a_keyed_card_keeps_v_in_the_template_and_old_cards(letters_api):
    """A rules-7 card shows «Б»; the technologist edits a step and a tolerance and saves them into the template too. The
    template stores «В»; an old card on that template, built again, reads exactly what a keyless edit would give it."""
    from tests.techcards.test_new_operation_api import _seed
    client = letters_api
    _seed(client, [_strip_template()])
    old = _issued(client, "P-400")
    keyed = _issued(client, "P-401", **AB)
    assert _steps(keyed["document"]["operations"][0]["card"]) == [
        ("Зачистить конец Б провода", "Сторона Б: 2–3 мм"), ("Проверить зачистку сторон А и Б", "")]

    saved = _put_steps(client, keyed, [("Зачистить конец Б провода ножом", "Сторона Б: 2–4 мм"),
                                       ("Проверить зачистку сторон А и Б", "Сторона Б: 2–4 мм")], to_template=True)

    template = client.get("/api/techcards/templates/cut-wire").json()["document"]
    assert [(step["text"], step["tolerance"]) for step in template["steps"]] == [
        ("Зачистить конец В провода ножом", "Сторона В: 2–4 мм"), ("Проверить зачистку сторон А и В", "Сторона В: 2–4 мм")]
    assert _steps(saved["document"]["operations"][0]["card"]) == [
        ("Зачистить конец Б провода ножом", "Сторона Б: 2–4 мм"), ("Проверить зачистку сторон А и Б", "Сторона Б: 2–4 мм")]
    # The old card built again on the edited template: byte for byte what a keyless technologist's edit gives it.
    edited = [card for card in _template_cards(client) if card.code == "CUT_WIRE"]
    expected = replace(edited[0], steps=tuple(replace(step, text=text, tolerance=tolerance) for step, (text, tolerance) in zip(
        edited[0].steps, [("Зачистить конец В провода ножом", "Сторона В: 2–4 мм"),
                          ("Проверить зачистку сторон А и В", "Сторона В: 2–4 мм")])))
    assert build_etk(_cut_config("P-400"), edited) == build_etk(_cut_config("P-400"), [expected])
    assert not NATIVE_B.search(json.dumps(build_etk(_cut_config("P-400"), edited)["operations"], ensure_ascii=False))
    assert client.get(f"/api/techcards/projects/{old['id']}").json()["revision"] == old["revision"]


def _template_cards(client: Any) -> list[Any]:
    from app.main import app
    with app.state.techcards_uow_factory() as uow:
        return list(uow.operation_cards.list())


def test_a_v_typed_by_habit_on_a_keyed_card_reads_b(letters_api):
    """The reverse trap: «конец В» typed into a card with the letters А/Б is the same end — the card shows «Б»; a card
    without the key keeps what was typed."""
    from tests.techcards.test_new_operation_api import _seed
    client = letters_api
    _seed(client, [_strip_template()])
    keyed = _issued(client, "P-401", **AB)
    old = _issued(client, "P-400")
    typed = [("Зачистить конец В провода острым ножом", "Сторона В: 2–3 мм"), ("Проверить зачистку сторон А и В", "")]
    assert _steps(_put_steps(client, keyed, typed)["document"]["operations"][0]["card"]) == [
        ("Зачистить конец Б провода острым ножом", "Сторона Б: 2–3 мм"), ("Проверить зачистку сторон А и Б", "")]
    assert _steps(_put_steps(client, old, typed)["document"]["operations"][0]["card"]) == typed
    # Said where the save shows up: the revision line of the keyed card names the letter it wrote; the old card's does not.
    from app.modules.techcards.application import RELETTERED

    def last_reason(card: dict[str, Any]) -> str:
        return client.get(f"/api/techcards/projects/{card['id']}/revisions").json()["items"][-1]["reason"]
    assert RELETTERED in last_reason(keyed) and RELETTERED not in last_reason(old)


# ── The golden: cards without the key, byte for byte as on main (review #1568, item 3a) ──

GOLDEN = golden_cases()
_golden_input = case_input
_digest = digest


def test_the_golden_covers_every_operation_family_of_the_builder_tests():
    types = {op.get("type") for case in GOLDEN for op in _golden_input(case)[0].get("ops") or [] if isinstance(op, dict)}
    modes = {_golden_input(case)[0].get("mode") for case in GOLDEN}
    assert len(GOLDEN) == 90 and {"coax", "rework", None} <= modes
    assert {"cutWire", "cutWireCrimp", "prsTerm", "insTerm", "coaxCut", "coaxVswr", "insMark", "splice"} <= types


@pytest.mark.parametrize("index", range(len(GOLDEN)))
def test_a_card_without_the_key_builds_byte_for_byte_as_on_main(index):
    config, cards, kwargs = _golden_input(GOLDEN[index])
    assert _digest(build_etk(config, cards, **kwargs)) == GOLDEN[index]["sha256"]


# ── ContextVar isolation (item 3b) ──

def _first_golden() -> tuple[dict[str, Any], list[Any], dict[str, Any], str]:
    case = next(case for case in GOLDEN if "config" in case)
    return (*_golden_input(case), case["sha256"])


def test_a_keyed_build_leaves_nothing_behind_in_its_thread():
    config, cards, kwargs, digest = _first_golden()
    build_etk({**deepcopy(CONFIG), **AB}, CARDS)
    assert end_b() == "В"
    assert _digest(build_etk(config, cards, **kwargs)) == digest


def test_a_build_that_fails_midway_leaves_no_key():
    config, cards, kwargs, digest = _first_golden()
    with pytest.raises(ValueError):
        build_etk({"mode": "wire", "ops": "не список", **AB}, CARDS)
    assert end_b() == "В"
    assert _digest(build_etk(config, cards, **kwargs)) == digest


def test_keyed_and_keyless_builds_in_two_threads_do_not_mix():
    config, cards, kwargs, digest = _first_golden()
    results: dict[str, list[str]] = {"plain": [], "keyed": []}

    def plain() -> None:
        for _ in range(3):
            results["plain"].append(_digest(build_etk(deepcopy(config), cards, **kwargs)))

    def keyed() -> None:
        for _ in range(3):
            results["keyed"].append(json.dumps(build_etk({**deepcopy(CONFIG), **AB}, CARDS)["operations"][2]["card"]["steps"][1],
                                               ensure_ascii=False))

    threads = [threading.Thread(target=plain), threading.Thread(target=keyed)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results["plain"] == [digest] * 3
    assert all("Сторона Б: 2–3 мм" in item for item in results["keyed"]) and len(results["keyed"]) == 3


# ── The automatic refresh (item 3c) ──

def test_refresh_leaves_an_old_card_alone_and_revises_a_card_that_gains_the_key_once(refresh_base):
    from tests.workflows.test_etk_refresh import CONFIG as COAX, T1, _derive, _revisions, _settle, _store
    from app.workflows.etk_refresh import run_refresh
    seeded = refresh_base
    card = _store(seeded, _derive(seeded))
    _settle(seeded)
    report = run_refresh(seeded, now=T1, dry_run=True, everything=True)
    assert report.count("revised", "refreshed") == 0, report.text()

    from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
    with SqlAlchemyTechcardsUnitOfWork(seeded) as uow:
        uow.techcards.save(replace(uow.techcards.get(card.id), inputs={**deepcopy(COAX), **AB}))
        uow.commit()
    run_refresh(seeded, now=T1, everything=True)
    revisions = _revisions(seeded)
    assert [item.revision for item in revisions] == [1, 2]
    assert "буквы концов: А/В → А/Б" in revisions[1].reason, revisions[1].reason
    assert "Буквы концов" in {item["field"] for item in revisions[1].diff["changes"]}
    run_refresh(seeded, now=T1, everything=True)
    assert [item.revision for item in _revisions(seeded)] == [1, 2]


def test_ctrl_vswr_coax_already_saying_b_gets_no_double_letter_nor_warning():
    """CTRL_VSWR_coax writes «сторону Б», «стороны Б», «сторон А и Б» itself (9 issued cards on prod): a card with the key
    keeps those texts as they are and says nothing about them; without the key the card is as before (the golden)."""
    from tests.techcards.test_etk_coax_vswr import CARDS as VSWR_CARDS, _config
    cards = list(VSWR_CARDS.values())
    plain = build_etk(_config(), cards)
    lettered = build_etk({**_config(), **AB}, cards)
    [control] = [op for op in lettered["operations"] if op["code"] == "CTRL_VSWR_coax"]
    [before] = [op for op in plain["operations"] if op["code"] == "CTRL_VSWR_coax"]
    texts = card_texts(control["card"])
    assert texts == card_texts(before["card"])  # the template's own «Б» is untouched; this card has no «В» phrase
    assert any("сторону Б" in text for text in texts) and not any(re.search(r"Б\s*Б", text) for text in texts)
    assert not [text for text in lettered["warnings"] if text.startswith("В тексте шаблона ")]




# ── End names: the key stays, the name for people takes the letter (coordinator 22.12.2026) ──

@pytest.mark.parametrize(("key", "label", "plain", "lettered"), [
    ("В1", "", "В1", "Б1"), ("В12", "", "В12", "Б12"), ("А1", "", "А1", "А1"), ("В1", "X5", "X5", "X5"),
    ("В", "", "В", "В"), ("В1а", "", "В1а", "В1а"), ("хвост", "", "хвост", "хвост"), ("С1", "", "С1", "С1"),
])
def test_an_end_is_named_by_its_designation_else_by_the_card_letter(key, label, plain, lettered):
    assert end_name(key, label) == plain
    with end_letters(END_LETTERS_AB):
        assert end_name(key, label) == lettered


def test_a_splice_end_without_a_designation_names_its_connector_end_by_the_card_letter():
    """`etk_links` (on read): the row KEYS stay «В1»; the «to» text people read says «Б1:1» in a card with the key."""
    from app.modules.techcards.etk_links import attach_links
    from tests.techcards.test_etk_links import _spliced
    config = _spliced()
    config["ops"][1]["ep"]["label"] = ""

    def read(extra: dict[str, Any]) -> dict[str, Any]:
        document = {"build_config": {**deepcopy(config), **extra},
                    "operations": [{"type": "splice", "opKey": "splice", "operation_key": "PRS::op:splice::", "fields": {}}]}
        return attach_links(document)

    plain, lettered = read({}), read(AB)
    tos = lambda document: [end["to"] for item in document["operations"][0]["fields"]["spliceSets"] for end in item["ends"]]  # noqa: E731
    assert "В1:1" in tos(plain) and "Б1:1" in tos(lettered) and "В1:1" not in tos(lettered)
    assert [row["to"].get("end") for row in plain["connections"]] == [row["to"].get("end") for row in lettered["connections"]]
    assert any(row["from"].get("end") == "В1" or row["to"].get("end") == "В1" for row in lettered["connections"])


# ── Letters by the phrase, not by its number (round 4): a template with both letters, moved and replaced phrases ──

_SENTENCES = ("Концов А и В проверить ступени.", "Для сторон А и Б настроить ножи.", "Конец В держать пинцетом.",
              "Проверить обрез конца Б под лупой.")
# The same words with different letters: only what stands around tells one phrase from the other.
_SAME_WORDS = ("Конец В зачистить на 5 мм.", "Конец Б лудить на 8 мм.", "Конец В обжать прессом.", "Конец Б осмотреть под лупой.")


def _edits(sentences: tuple[str, ...], new: str) -> list[tuple[str, list[str]]]:
    """(edit, the sentences after it) — each keeps the letter it was written with; `new` is a phrase the text never had."""
    first, second, *rest = sentences
    return [("swap", [second, first, *rest]), ("reverse", [*reversed(sentences)]), ("insert before", [new, *sentences]),
            ("insert between", [first, new, second, *rest]), ("remove first", [second, *rest]),
            ("remove last", [*sentences[:-1]]), ("duplicate words", [first, second, *rest, new + " " + new]),
            ("move and extend", [second + " Ещё раз.", *rest, first])]


@pytest.mark.parametrize("sentences", [_SENTENCES, _SENTENCES[::-1], _SENTENCES[1:], (_SENTENCES[2], _SENTENCES[0], _SENTENCES[3]),
                                       _SAME_WORDS, _SAME_WORDS[::-1], _SAME_WORDS[1:]])
@pytest.mark.parametrize("native", [False, True])
def test_a_phrase_of_a_mixed_text_keeps_its_letter_wherever_it_moves(sentences, native):
    original = " ".join(sentences)
    for edit, kept in _edits(sentences, "Новую сторону Б зачистить."):
        after = " ".join(kept)  # the new phrase is «Б» on a text that says «Б» itself
        assert stored_end_phrases(_shown(after), original, native_b=native) == after, edit


@pytest.mark.parametrize(("words", "joint"), [
    (("Концов А и {} проверить.", "Для сторон А и {} настроить.", "Конец {} держать."), " "),
    (("Конец {} зачистить на 5 мм.", "Конец {} лудить на 8 мм.", "Конец {} обжать прессом."), " "),
    (("конец {} зачистить на 5,5 мм", "конец {} лудить на 8 мм", "конец {} обжать прессом"), ", "),  # clauses of one sentence
    (("зачистить конец {} на 5 мм", "облудить конец {} на 8 мм", "осмотреть конец {} под лупой"), "; ")])
def test_every_order_and_every_mix_of_letters_comes_back(words, joint):
    for letters in product("ВБ", repeat=len(words)):
        own = [text.format(letter) for text, letter in zip(words, letters)]
        for size in (len(words), len(words) - 1):
            for order in permutations(own, size):
                after = joint.join(order)
                assert stored_end_phrases(_shown(after), joint.join(own), native_b=True) == after, (own, after)


def test_a_phrase_moved_to_another_text_of_a_mixed_template_brings_its_letter():
    first, second = "Концов А и В проверить ступени.", "Для сторон А и Б настроить ножи."
    moved = stored_end_phrases(f"{_shown(second)} {_shown(first)}", second, native_b=True, elsewhere=[first, second])
    assert moved == f"{second} {first}"
    assert stored_end_phrases("Конец Б пломбировать.", None, native_b=True, elsewhere=[first, second]) == "Конец Б пломбировать."
    # Through the card: a sentence cut from one step and pasted into another.
    base = next(card for card in CARDS if card.code == "CUT_COAX+2strip")
    steps = tuple(replace(step, text=step.text + " Проверить ступени концов А и В штангенциркулем.") if index == 5 else step
                  for index, step in enumerate(base.steps))
    template, filled, edited = _rotary([replace(base, steps=steps) if card.code == base.code else card for card in CARDS], END_LETTERS_AB)
    extra = len(edited["steps"]) - len(steps)
    edited["steps"][5 + extra]["text"] = edited["steps"][5 + extra]["text"].replace(" Проверить ступени концов А и Б штангенциркулем.", "")
    edited["steps"][2 + extra]["text"] += " Проверить ступени концов А и Б штангенциркулем."
    stored = template_record(template, filled, edited, letters=END_LETTERS_AB)["steps"]
    assert "для сторон А и Б" in stored[2]["text"] and stored[2]["text"].endswith("Проверить ступени концов А и В штангенциркулем.")


def test_a_phrase_replaced_by_another_leaves_the_letters_of_the_rest():
    original = "Концов А и В проверить ступени. Для сторон А и Б настроить ножи."
    typed = "Для сторон А и Б настроить ножи. Новую сторону Б зачистить щёткой."
    assert stored_end_phrases(typed, original, native_b=True).startswith("Для сторон А и Б настроить ножи.")
    typed = "Проверить лупой. Концов А и Б проверить ступени. Стороны Б не касаться."
    assert "Концов А и В проверить ступени." in stored_end_phrases(typed, original, native_b=True)
    # Only the case, the ending or a word beside it changed — still the same phrase.
    assert stored_end_phrases("концов А и Б проверить все ступени. Для стороны Б настроить ножи.", original, native_b=True) == \
        "концов А и В проверить все ступени. Для стороны Б настроить ножи."


@pytest.mark.parametrize(("field", "own", "tail"), [("safety", "Конец В держать пинцетом. Сторону Б не трогать.", " Очки надеть."),
                                                   ("defects", "Непропай конца В: перегрев. Скол стороны Б: удар.", " Царапины: ножи.")])
def test_safety_and_defects_keep_the_letters_of_the_template(field, own, tail):
    code = "HEAT_TTK_short"  # not a combined card: those get other operations' defects appended
    cards = [replace(card, **{field: own}) if card.code == code else card for card in CARDS]
    template, filled, edited = _opened({**CONFIG, **AB}, cards, code)
    assert edited[field] == _shown(own) != own
    assert template_record(template, filled, edited, letters=END_LETTERS_AB)[field] == own  # untouched
    edited[field] += tail
    assert template_record(template, filled, edited, letters=END_LETTERS_AB)[field] == own + tail
    first, second = _shown(own).split(". ", 1)
    edited[field] = f"{second} {first}."
    assert template_record(template, filled, edited, letters=END_LETTERS_AB)[field] == f"{own.split('. ', 1)[1]} {own.split('. ', 1)[0]}."


def test_a_v_only_template_keeps_v_after_a_keyed_edit():
    template, filled, edited = _opened({**CONFIG, **AB}, CARDS, "CUT_WIRE+2strip+tin")
    edited["steps"][1]["tolerance"] = edited["steps"][1]["tolerance"].replace("2–3", "2–4")
    record = template_record(template, filled, edited, letters=END_LETTERS_AB)
    assert record["steps"][1]["tolerance"] == template.steps[1].tolerance.replace("2–3", "2–4")
    assert "Сторона В: 2–4 мм" in record["steps"][1]["tolerance"]
    assert [step["text"] for step in record["steps"]] == [step.text for step in template.steps]


# ── What this product put on the card never reaches the shared template (round 4, items 1–2) ──

LETTERS = pytest.mark.parametrize("letters", ["", END_LETTERS_AB])
_COLUMNS = ("name", "inventory_number", "program", "parameters", "norm", "unit")


def _crimp_cut(letters: str) -> tuple[Any, dict[str, Any], dict[str, Any]]:
    """CUT_WIRE+1crimp with this product's applicator on the machine line, whose program the template leaves free («-»)."""
    config = deepcopy(CONFIG)
    config["ops"][0]["terminalNorm"] = {"applicator": "A19"}
    template, filled, shown = _opened({**config, **({END_LETTERS_KEY: letters} if letters else {})}, CARDS, "CUT_WIRE+1crimp")
    assert _line(shown, "BZW-2.0")["program"] == "A19" and next(t for t in template.tooling if t.name.startswith("BZW")).program == "-"
    return template, filled, shown


@LETTERS
@pytest.mark.parametrize("column", [column for column in _COLUMNS if column != "program"])
def test_an_edit_of_one_column_leaves_the_others_as_the_template_has_them(letters, column):
    template, filled, edited = _crimp_cut(letters)
    _line(edited, "BZW-2.0")[column] = "правка технолога"
    record = template_record(template, filled, edited, letters=letters)
    own = _own(template)
    place = next(index for index, tool in enumerate(own) if tool["name"].startswith("BZW-2.0"))
    assert record["tooling"] == [*own[:place], {**own[place], column: "правка технолога"}, *own[place + 1:]]


def test_another_product_on_the_template_gets_its_own_applicator_after_the_edit():
    template, filled, edited = _crimp_cut("")
    _line(edited, "BZW-2.0")["parameters"] = "давление 0,6 МПа"
    after = _with_record(template, template_record(template, filled, edited))
    config = deepcopy(CONFIG)
    config["ops"][0]["terminalNorm"] = {"applicator": "A2"}
    cards = [after if card.code == template.code else card for card in CARDS]
    machine = _line(_card_of(build_etk(config, cards), template.code), "BZW-2.0")
    assert (machine["program"], machine["parameters"]) == ("A2", "давление 0,6 МПа")


def _rotary(cards: Any, letters: str, machine: str = "", steps: bool = False) -> tuple[Any, dict[str, Any], dict[str, Any]]:
    template = next(card for card in cards if card.code == "CUT_COAX+2strip")
    op = {"type": "coaxCut", "opKey": "coaxCutStrip", "templateId": template.source_id, "stripSides": ["A", "B"]}
    if machine:
        op["machine"] = {"model": machine, "inventory": "ОБ.777", "name": "Станок резки провода с роторной зачисткой"}
    return _opened({"mode": "coax", "partQty": 1, "coax": {"cableArt": "RG-316", "sideA": {"article": "MMCX-male"}, "sideB": {
        "article": "N-male"}}, "ops": [op], **({END_LETTERS_KEY: letters} if letters else {})}, cards, template.code)


@LETTERS
def test_the_machine_not_chosen_stays_in_the_template_and_the_chosen_one_stays_itself(letters):
    """BZW-50X chosen: the card shows it as line 1 and leaves BZW-886 out. An edit of its parameters changes that line only."""
    template, filled, edited = _rotary(CARDS, letters, "BZW-50X")
    assert [tool["name"][:7] for tool in edited["tooling"] if tool["section"] == "Оборудование"] == ["BZW-50X"]
    _line(edited, "BZW-50X")["parameters"] = "прижим 2"
    assert template_record(template, filled, edited, letters=letters)["tooling"] == [
        {**tool, "parameters": "прижим 2"} if tool["name"].startswith("BZW-50X") else tool for tool in _own(template)]
    template, filled, edited = _rotary(CARDS, letters, "BZW-50X")
    edited["tooling"][0]["parameters"] = "300 мм"
    assert template_record(template, filled, edited, letters=letters)["tooling"] == [
        {**_own(template)[0], "parameters": "300 мм"}, *_own(template)[1:]]


@LETTERS
def test_an_edit_of_a_machine_the_template_does_not_have_is_refused(letters):
    """The template keeps one machine, the card chose another: its line stands in place of the template's. Editing any other
    line leaves the template's machine; editing the picked machine's line cannot be a template edit."""
    cards = [replace(card, tooling=tuple(tool for tool in card.tooling if not tool.name.startswith("BZW-886")))
             if card.code == "CUT_COAX+2strip" else card for card in CARDS]
    template, filled, edited = _rotary(cards, letters, "BZW-886+Q2")
    assert _line(edited, "BZW-886")["inventory_number"] == "ОБ.777"
    edited["tooling"][0]["parameters"] = "300 мм"
    assert template_record(template, filled, edited, letters=letters)["tooling"] == [
        {**_own(template)[0], "parameters": "300 мм"}, *_own(template)[1:]]
    _line(edited, "BZW-886")["parameters"] = "прижим 2"
    with pytest.raises(ValueError, match="Строка оснастки «BZW-886.*» .параметры. заполняется значениями этого изделия"):
        template_record(template, filled, edited, letters=letters)


@LETTERS
def test_the_dies_line_of_production_keeps_its_words_without_the_hex_of_this_product(letters):
    """PRS_SLEEVE_coax: «Шестигранные матрицы» is shown as «Шестигранные матрицы — HEX не задан — по чертежу разъёма»."""
    op = {"type": "coaxShield", "opKey": "coaxShield", "units": 2,
          "templateId": next(card for card in CARDS if card.code == "PRS_SLEEVE_coax").source_id}
    config = {"mode": "coax", "partQty": 1, "coax": {"cableArt": "RG-316", "sideA": {"article": "MMCX-male"}, "sideB": {
        "article": "N-male"}}, "ops": [op], **({END_LETTERS_KEY: letters} if letters else {})}
    template, filled, shown = _opened(config, CARDS, "PRS_SLEEVE_coax")
    assert _line(shown, "Шестигранные матрицы")["name"] == "Шестигранные матрицы — HEX не задан — по чертежу разъёма"
    dies = next(index for index, tool in enumerate(_own(template)) if tool["name"] == "Шестигранные матрицы")

    edited = deepcopy(shown)
    _line(edited, "SR-16M")["parameters"] = "0,6 МПа"  # another line
    assert template_record(template, filled, edited, letters=letters)["tooling"] == [
        {**tool, "parameters": "0,6 МПа"} if tool["name"].startswith("SR-16M") else tool for tool in _own(template)]
    edited = deepcopy(shown)
    _line(edited, "Шестигранные матрицы")["norm"] = "1 компл."
    assert template_record(template, filled, edited, letters=letters)["tooling"][dies] == {**_own(template)[dies], "norm": "1 компл."}
    edited = deepcopy(shown)  # the name carries this product's HEX: no edit of it, not even of the words beside it
    _line(edited, "Шестигранные матрицы")["name"] = "Матрицы шестигранные, Шестигранные матрицы — HEX не задан — по чертежу разъёма"
    with pytest.raises(ValueError, match="Строка оснастки «Шестигранные матрицы.*» .название. заполняется значениями этого изделия"):
        template_record(template, filled, edited, letters=letters)


@LETTERS
def test_removing_adding_and_renaming_a_tooling_line_touches_no_other_line(letters):
    template, filled, shown = _rotary(CARDS, letters)
    own = _own(template)
    edited = deepcopy(shown)
    del edited["tooling"][0]
    assert template_record(template, filled, edited, letters=letters)["tooling"] == own[1:]
    edited = deepcopy(shown)
    edited["tooling"].insert(1, {**shown["tooling"][0], "name": "Щуп для конца Б", "parameters": "0,1 мм"})
    stored = template_record(template, filled, edited, letters=letters)["tooling"]
    assert [stored[0], *stored[2:]] == own and stored[1]["name"] == "Щуп для конца Б"
    edited = deepcopy(shown)
    edited["tooling"][1]["name"] = "Метр складной"  # rewritten whole: the line at its place
    assert template_record(template, filled, edited, letters=letters)["tooling"] == [own[0], {**own[1], "name": "Метр складной"}, *own[2:]]


def test_an_untouched_line_keeps_the_template_text_when_another_line_is_edited():
    """A template with both letters: the untouched «… концов А и В … по КД» stays — neither «Б» nor «по чертежу»."""
    base = next(card for card in CARDS if card.code == "CUT_COAX+2strip")
    tool = replace(base.tooling[0], name="Шаблон длины зачистки концов А и В", parameters="по КД")
    cards = [replace(base, tooling=(tool, *base.tooling[1:])) if card.code == base.code else card for card in CARDS]
    template, filled, edited = _rotary(cards, END_LETTERS_AB)
    assert edited["tooling"][0]["name"] == "Шаблон длины зачистки концов А и Б"
    edited["tooling"][1]["parameters"] = "проверить перед сменой"
    own = _own(template)
    assert template_record(template, filled, edited, letters=END_LETTERS_AB)["tooling"] == [
        own[0], {**own[1], "parameters": "проверить перед сменой"}, *own[2:]]


def test_steps_the_builder_added_stay_out_and_do_not_shift_the_steps_of_a_mixed_template():
    base = next(card for card in CARDS if card.code == "CUT_COAX+2strip")
    steps = tuple(replace(step, text=step.text + " Проверить ступени концов А и В.") if index == 5 else step
                  for index, step in enumerate(base.steps))
    cards = [replace(base, steps=steps) if card.code == base.code else card for card in CARDS]
    template, filled, edited = _rotary(cards, END_LETTERS_AB)
    extra = len(edited["steps"]) - len(template.steps)
    assert extra == 2 and "концов А и Б" in edited["steps"][5 + extra]["text"]
    edited["steps"][2 + extra]["text"] += " Ножи проверить."
    own = _own_steps(template)
    own[2]["text"] += " Ножи проверить."
    assert template_record(template, filled, edited, letters=END_LETTERS_AB)["steps"] == own


def test_a_keyless_card_stores_what_main_stored_but_for_the_words_of_this_product():
    """«Сохранить также в шаблон» without the key, the same edits on real templates, beside what MAIN stores
    (`template-write-back-main.json`, taken with main's code): «T3» — the template's line 3 as it is, «S5» — the card's line 5
    as this product shows it. Main wrote S-lines and dropped template lines the card did not show; now the record is the
    template with the one edit, and where main wrote only the template's lines the two are equal."""
    main, ours = json.loads(WRITE_BACK.read_text(encoding="utf-8")), write_back()
    assert main.keys() == ours.keys()
    spoiled, refused = 0, []
    for name, (config, code) in write_back_configs().items():
        template = next(card for card in CARDS if card.code == code)
        whole = {"steps": [f"T{place}" for place in range(len(template.steps))],
                 "tooling": [f"T{place}" for place in range(len(template.tooling))]}
        for edit, stored in ours[name].items():
            if "refused" in stored:
                refused.append((name, edit, stored["refused"][0].split(" — ")[0]))
                continue
            for part, lines in stored.items():
                before, typed = main[name][edit][part], [line for line in lines if isinstance(line, dict)]
                own = [line for line in lines if isinstance(line, str)]
                missing = [line for line in whole[part] if line not in own]
                touched = part == ("steps" if edit.startswith("step") else "tooling") and edit != "nothing"
                assert not any(line.startswith("S") for line in own) and own == [line for line in whole[part] if line in own], (name, edit)
                assert (len(typed), len(missing)) == ({"added": (1, 0), "removed": (0, 1)}.get(edit.split()[-1], (1, 1)) if touched else (0, 0)), (
                    name, edit, part)
                if not any(isinstance(line, str) and line.startswith("S") for line in before) and len(before) == len(lines):
                    assert [line if isinstance(line, str) else sorted(line.items()) for line in before] == [
                        line if isinstance(line, str) else sorted(line.items()) for line in lines], (name, edit, part)
                spoiled += before != lines
    assert spoiled > 10  # main did spoil the templates: the reference is not empty
    # An empty tolerance the builder fills with the height and the pull force of a terminal: typed there, main gave it to every card.
    assert {said for *_, said in refused} == {f"Допуск шага {number} заполняется значениями этого изделия" for number in (6, 7)}, refused


def test_the_origin_of_a_line_never_gets_into_a_document():
    from app.modules.techcards.etk_builder import TEMPLATE_LINE, traced_lines
    for case in GOLDEN[::9]:
        config, cards, kwargs = _golden_input(case)
        with traced_lines():
            traced = build_etk(deepcopy(config), cards, **kwargs)
        assert TEMPLATE_LINE not in json.dumps(build_etk(config, cards, **kwargs), ensure_ascii=False, default=str)
        for op in traced["operations"]:
            for line in [*((op.get("card") or {}).get("steps") or []), *((op.get("card") or {}).get("tooling") or [])]:
                line.pop(TEMPLATE_LINE, None)
        assert _digest(traced) == case["sha256"]  # the trace changes nothing but itself


# ── End names: by the key only; two ends of one name are said (round 4, item 4) ──

def test_a_designation_is_shown_as_written_even_when_it_looks_like_a_key():
    from app.modules.techcards.etk_builder import _location
    op = {"type": "prsTerm", "side": "B", "opKey": "prsTermB1", "ep": {"label": "В6", "termArt": "T-DS1071"}}
    with end_letters(END_LETTERS_AB):
        assert _location(op, {"bigAssembly": True}) == "В6"
    card = next(item for item in CARDS if item.code == "INS_TUT")
    config = {"partQty": 1, "wires": [{"name": "RG-316", "qty": 1, "length": 500}], "ops": [
        {"type": "insTut", "opKey": "insTutHousing", "templateId": card.source_id, "housingOn": [{"art": "Гайка", "end": "В6"}]}]}
    assert "на конец В6" in build_etk({**config, **AB}, CARDS)["operations"][0]["card"]["steps"][0]["text"]


def _two_ends(first: str, second: str) -> dict[str, Any]:
    config = deepcopy(CONFIG)
    for op in config["ops"]:
        if op.get("opKey") in ("insTermB1", "insTermB2"):
            op["ep"]["label"] = first if op["opKey"] == "insTermB1" else second
    for row in config["connections"]:
        for side in ("from", "to"):
            if row[side]["end"] in ("В1", "В2"):
                row[side]["label"] = first if row[side]["end"] == "В1" else second
    return config


@pytest.mark.parametrize(("first", "second", "said"), [
    ("Б2", "", True), ("", "Б1", True), ("Б1", "", False), ("Б2", "X7", False), ("X5", "", False), ("В2", "", False), ("", "", False)])
def test_a_designation_equal_to_the_fallback_name_of_another_end_is_a_warning(first, second, said):
    config = _two_ends(first, second)
    line = f"Обозначение «{first or second}» совпадает с именем другого конца без обозначения — задайте обозначение второму"
    assert (line in build_etk({**config, **AB}, CARDS)["warnings"]) is said
    assert not any("совпадает с именем" in text for text in build_etk(config, CARDS)["warnings"])  # cards without the key: never


def test_a_pinout_key_written_with_the_name_letter_is_the_same_end():
    from app.modules.techcards.etk_links import attach_links
    from tests.techcards.test_etk_links import _spliced
    config = _spliced(**AB)
    plain = attach_links({"build_config": deepcopy(config), "operations": []})["connections"]
    config["pinout"]["ends"][1]["end"] = "Б1"
    assert attach_links({"build_config": config, "operations": []})["connections"] == plain
    assert any(row["from"].get("end") == "В1" for row in plain)


def test_the_refusal_reaches_the_technologist_and_saves_nothing(letters_api):
    """Through the API: the picked machine's line with «Сохранить также в шаблон» — 422 with the sentence, the card and the
    template as they were; without the tick the same edit is saved into the card."""
    from tests.techcards.test_new_operation_api import _seed
    template = _strip_template()
    template["rows"].append(["Оборудование", "1", "BZW-50X | Станок резки провода с роторной зачисткой больш.", "", "", "", "ОБ.095"])
    _seed(letters_api, [template])
    config = _cut_config("P-401")
    config["ops"][0].update(type="cutWireStrip", strip={"a": True, "lenA": "5", "b": False, "lenB": ""},
                            machine={"model": "BZW-886+Q2", "inventory": "ОБ.094", "name": "Станок резки провода с роторной зачисткой мал."})
    card = _issued(letters_api, "P-401", ops=config["ops"])
    operation = deepcopy(card["document"]["operations"][0])
    [machine] = [tool for tool in operation["card"]["tooling"] if tool["section"] == "Оборудование"]
    assert machine["name"].startswith("BZW-886")
    machine["parameters"] = "прижим 2"
    key = f"{operation['code']}::{operation['connector']}::{operation['side']}"
    before = letters_api.get("/api/techcards/templates/cut-wire").json()

    def save(**extra: Any) -> Any:
        return letters_api.put(f"/api/techcards/projects/{card['id']}/operations/{key}",
                               json={"version": card["version"], "operation": operation, **extra})
    refused = save(to_template=True)
    assert refused.status_code == 422 and "Строка оснастки «BZW-886" in refused.text and "без галочки" in refused.text
    assert letters_api.get("/api/techcards/templates/cut-wire").json() == before
    assert letters_api.get(f"/api/techcards/projects/{card['id']}").json()["revision"] == card["revision"]
    saved = save()
    assert saved.status_code == 200, saved.text
    assert _line(saved.json()["document"]["operations"][0]["card"], "BZW-886")["parameters"] == "прижим 2"


# ── A card never spoils its template (round 5): every operation of the golden cases, every kind of edit ──

def _every_operation() -> Iterator[tuple[Any, dict[str, Any], dict[str, Any], str]]:
    """(template, the filled card, the card to edit, letters) of every shape of an operation in the golden: which steps and
    lines are the template's, which are the builder's."""
    from app.modules.techcards.etk_builder import TEMPLATE_LINE, traced_lines
    from tests.techcards.test_etk_builder_389k3 import CARDS as LACE_CARDS, config as lace_config, lace, solder
    inputs = [_golden_input(case) for case in GOLDEN]
    inputs.append((lace_config(solder(), lace(cover={"name": "ТУТ 10/5", "lengthMm": 20})), LACE_CARDS, {}))
    done = set()
    for config, cards, kwargs in inputs:
        by_id = {card.source_id: card for card in cards}
        for letters in ("", END_LETTERS_AB):
            with traced_lines():
                document = build_etk({**deepcopy(config), **({END_LETTERS_KEY: letters} if letters else {})}, cards, **kwargs)
            for op in document["operations"]:
                template, card = by_id.get(op.get("template_id")), op.get("card")
                if template is None or not card:
                    continue
                shape = (letters, op["code"], *(tuple(line.get(TEMPLATE_LINE) for line in card[part]) for part in ("steps", "tooling")))
                if shape not in done:
                    done.add(shape)
                    yield template, {**card, TEMPLATE_LINE: True}, card, letters


def _as_shown(text: Any, letters: str) -> str:
    text = _shown(str(text or "")) if letters else str(text or "")
    return "" if text.strip() in ("-", "—") else text.strip()


def test_no_edit_of_any_card_writes_anything_else_into_its_template():
    from app.modules.techcards.etk_builder import TEMPLATE_LINE
    from app.modules.techcards.etk_fills import builder_fills
    from collections import Counter
    seen: dict[str, set[str]] = {"steps": set(), "tooling": set()}
    kept: Counter[str] = Counter()
    count = 0
    for template, filled, shown, letters in _every_operation():
        fills = {(part, place, key) for part, place, key, _ in builder_fills(template)}
        own = {"steps": _own_steps(template), "tooling": _own(template)}

        def stored(card: dict[str, Any]) -> dict[str, Any]:
            return template_record(template, filled, card, letters=letters)
        record = stored(deepcopy(shown))
        assert {part: record[part] for part in own} == own and (record["safety"], record["defects"]) == (template.safety, template.defects)
        for part, field in (("steps", "tolerance"), ("tooling", "norm")):
            for index, line in enumerate(shown[part]):
                edited, removed = deepcopy(shown), deepcopy(shown)
                edited[part][index][field] = "правка технолога"
                del removed[part][index]
                place = line.get(TEMPLATE_LINE)
                count += 1
                if place is None or place < 0:
                    seen[part].add(template.code)
                    for card in (edited, removed):
                        with pytest.raises(ValueError, match="заполняется значениями этого изделия"):
                            stored(card)
                    continue
                # Every field in turn: shown word for word as the template has it — the edit goes there, else it is refused.
                for name in ("text", "tolerance") if part == "steps" else _COLUMNS:
                    typed = deepcopy(shown)
                    typed[part][index][name] = f"{_as_shown(line.get(name), '')} Правка технолога.".strip()
                    if _as_shown(own[part][place][name], letters) == _as_shown(line.get(name), "") and (part, place, name) not in fills:
                        kept["word for word"] += 1
                        got = stored(typed)[part]
                        assert [item for number, item in enumerate(got) if number != place] == [
                            item for number, item in enumerate(own[part]) if number != place], (template.code, part, index, name)
                        assert {key: value for key, value in got[place].items() if key != name} == {
                            key: value for key, value in own[part][place].items() if key != name}
                        assert _as_shown(got[place][name], letters) == typed[part][index][name]
                        assert got[place][name] == f"{'' if own[part][place][name] in ('-', '—') else own[part][place][name]} Правка технолога.".strip()
                    else:
                        kept["filled"] += 1
                        with pytest.raises(ValueError, match="заполняется значениями этого изделия"):
                            stored(typed)
                # Removed, or rewritten so that nothing says it is this line, a new one beside it: a line all of which the card
                # shows word for word may go; one with anything of this product — refused (round 7).
                rewritten = deepcopy(shown)
                blank = {name: "" for name in line if name not in ("kind", "section", TEMPLATE_LINE)}
                rewritten[part][index:index + 1] = [{**line, **blank, name: word} for name, word in (
                    ("text" if part == "steps" else "name", "Ъ"), ("text" if part == "steps" else "name", "Щ"))]
                names = ("kind", "text", "tolerance") if part == "steps" else ("section", *_COLUMNS)
                if any(_as_shown(own[part][place][name], letters) != _as_shown(line.get(name), "") or (part, place, name) in fills for name in names):
                    kept["filled lines"] += 1
                    for card in (removed, rewritten):
                        with pytest.raises(ValueError, match="заполняется значениями этого изделия"):
                            stored(card)
                    continue
                kept["own lines"] += 1
                assert stored(removed)[part] == [item for number, item in enumerate(own[part]) if number != place], (template.code, part, index)
                assert {name: value for name, value in stored(rewritten).items() if name in own and name != part} == {
                    name: value for name, value in own.items() if name != part}, (template.code, part, index)
    assert count > 1000 and kept["filled"] > 100 and kept["word for word"] > 5000, kept
    assert kept["filled lines"] > 100 and kept["own lines"] > 500, kept
    assert {"INS_TUT", "INS_MARK_HARNESS", "CUT_COAX+2strip", "CTRL_VSWR_coax", "PRINT_MARK_LABEL", "INS_LACE"} <= seen["steps"]
    assert {"INS_LACE", "INS_MARK_HARNESS"} <= seen["tooling"]


@LETTERS
def test_put_on_marks_never_replaces_the_steps_of_the_tube_template(letters):
    """«Надеть метки» on INS_TUT: the card shows the marks set instead of the template's work steps. A tooling or a check edit
    leaves «Надеть … трубки» in the template; an edit of the marks step is refused by its words."""
    from tests.techcards.test_etk_mark_fit import fit_config
    config = {**fit_config(), **({END_LETTERS_KEY: letters} if letters else {})}
    document = build_etk(deepcopy(config), CARDS)
    operation = next(op for op in document["operations"] if op.get("opKey") == "onMarkA1")
    template = next(card for card in CARDS if card.code == "INS_TUT")
    filled, shown = fresh_card(document, operation_key(operation), CARDS), operation["card"]
    assert shown["steps"][0]["text"].startswith("Взять напечатанные метки")
    edited = deepcopy(shown)
    edited["safety"] = "Очки надеть."
    record = template_record(template, filled, edited, letters=letters)
    assert record["steps"] == _own_steps(template) and record["safety"] == "Очки надеть."
    edited = deepcopy(shown)
    edited["steps"][0]["text"] += " Сверить дважды."
    with pytest.raises(ValueError, match="^Шаг 1 заполняется значениями этого изделия — в шаблоне его можно править только в разделе «База данных → Операции»; в карте"):
        template_record(template, filled, edited, letters=letters)


@LETTERS
def test_a_card_without_a_screen_leaves_the_screen_step_in_the_housing_template(letters):
    from tests.techcards.test_etk_builder_389k3 import CARDS as HOUSINGS, WIRE, config as harness
    base = next(card for card in HOUSINGS if card.source_id == "housing")
    step = base.steps[0]
    template = replace(base, code="INS_housing_DB", steps=(step, replace(step, number="2", text="Подключить экран кабеля к зажиму кожуха."),
                                                          *base.steps[1:]))
    cards = [template if card.source_id == "housing" else card for card in HOUSINGS]
    op = {"type": "insHousing", "opKey": "insHousingA1", "templateId": "housing", "opNum": "INS_housing_DB", "tOp": "10", "side": "A",
          "label": "Монтаж в корпус X1", "ep": {"connArt": "DB-9", "label": "X1"}, "hoodSplit": True, "hoodPlain": True,
          "wires": [{"name": WIRE, "art": WIRE, "qty": 1, "length": 500}]}
    template, filled, edited = _opened({**harness(op), **({END_LETTERS_KEY: letters} if letters else {})}, cards, "INS_housing_DB")
    if any("Подключить экран" in item["text"] for item in edited["steps"]):
        pytest.fail("the card must not show the screen step")
    edited["steps"][-1]["text"] += " Подёргать."
    own = _own_steps(template)
    own[-1]["text"] += " Подёргать."
    assert template_record(template, filled, edited, letters=letters)["steps"] == own


@LETTERS
@pytest.mark.parametrize(("column", "value"), [("program", "A21"), ("program", ""), ("name", "HEX")])
def test_a_value_the_builder_put_into_a_template_line_cannot_be_changed_there(letters, column, value):
    """«A19» is this product's applicator, the HEX its die: changed to another they would stand on every card of the template."""
    if column == "program":
        template, filled, edited = _crimp_cut(letters)
        _line(edited, "BZW-2.0")["program"] = value
        said = "Строка оснастки «BZW-2.0.*» .программа. заполняется значениями этого изделия — в шаблоне её можно править только в разделе «База данных → Операции»"
    else:
        op = {"type": "coaxShield", "opKey": "coaxShield", "units": 2,
              "templateId": next(card for card in CARDS if card.code == "PRS_SLEEVE_coax").source_id}
        config = {"mode": "coax", "partQty": 1, "coax": {"cableArt": "RG-316", "sideA": {"article": "MMCX-male"}, "sideB": {
            "article": "N-male"}}, "ops": [op], **({END_LETTERS_KEY: letters} if letters else {})}
        template, filled, edited = _opened(config, CARDS, "PRS_SLEEVE_coax")
        _line(edited, "Шестигранные матрицы")["name"] = "Шестигранные матрицы — HEX 5,41 мм"
        said = "Строка оснастки «Шестигранные матрицы — HEX не задан.*» .название. заполняется значениями этого изделия"
    with pytest.raises(ValueError, match=said):
        template_record(template, filled, edited, letters=letters)


def test_without_a_filled_card_nothing_goes_into_the_template():
    template, _, edited = _crimp_cut("")
    for filled in (None, {}):
        with pytest.raises(ValueError, match="Сборщик не заполняет карту этой операции"):
            template_record(template, filled, edited)


def test_what_changed_in_the_card_since_it_was_stored_is_not_the_technologists_edit():
    """The stored card has no inventory number and lacks a line the builder adds now: an edit of another line neither empties
    the number in the template nor reads as a removal."""
    template, filled, shown = _crimp_cut("")
    seen = deepcopy(shown)
    _line(seen, "BZW-2.0")["inventory_number"] = ""
    seen["tooling"] = [tool for tool in seen["tooling"] if any(tool["name"] == own["name"] for own in _own(template))]
    seen["steps"][3]["tolerance"] = "прежнее правило"
    edited = deepcopy(seen)
    edited["tooling"][0]["parameters"] = "300 мм"
    own = _own(template)
    record = template_record(template, filled, edited_now(edited, seen, filled))
    assert record["tooling"] == [{**own[0], "parameters": "300 мм"}, *own[1:]] and record["steps"] == _own_steps(template)
    with pytest.raises(ValueError):
        template_record(template, filled, edited_now(edited, None, filled))  # a hand-edited card: whatever aged in it is refused


# ── A hand edit made before the card moved to the letters А/Б (round 5, item 2) ──

def _hand_edited(document: dict[str, Any], code: str) -> tuple[str, dict[str, Any]]:
    operation = deepcopy(next(op for op in document["operations"] if op["code"] == code and op["side"] == "B"))
    operation["card"]["steps"][0]["text"] = "Правка технолога: конец В держать."
    operation["edited"] = {"at": "20.12.2026 10:00", "by": "Технолог"}
    return operation_key(operation), operation


def _moved(way: str, config: dict[str, Any], lettered: bool) -> tuple[dict[str, Any], dict[str, Any]]:
    """(the hand-edited operation as kept, the operation the build gives) after a rebuild by either way."""
    from datetime import datetime
    from app.modules.techcards.project_cards import ProjectTechcard, TechcardStatus
    code = "INS_terminal_2,54-6,3"
    old = build_etk(deepcopy(config), CARDS)
    key, edited = _hand_edited(old, code)
    after = {**deepcopy(config), **(AB if lettered else {})}
    built = next(op for op in build_etk(deepcopy(after), CARDS)["operations"] if op.get("operation_key") == key)
    if way == "derive":
        document, _ = derive(after, {"operations": {key: {"operation": edited, "base_template_version": ""}}}, lambda value: value, CARDS,
                             previous_document=old)
    else:
        now = datetime(2026, 12, 22, 9, 0)
        card = ProjectTechcard.create(project="П", item_index="КБ1", product_name="Ж", source_calculation="", deadline=None, now=now)
        old["operations"] = [edited if op.get("operation_key") == key else op for op in old["operations"]]
        card = replace(card, status=TechcardStatus.ISSUED, revision=1, document=old, manual_operation_keys=(key,))
        document = card.rebuild(build_etk(deepcopy(after), CARDS), now).document
    return next(op for op in document["operations"] if op.get("operation_key") == key), built


@pytest.mark.parametrize("way", ["derive", "rebuild"])
def test_a_hand_edit_kept_through_the_move_to_the_new_letters_speaks_one_letter(way):
    kept, built = _moved(way, CONFIG, lettered=True)
    assert kept[END_LETTERS_KEY] == END_LETTERS_AB and kept["title"] == built["title"] and kept["title"].endswith("(Б)")
    assert kept["card"]["steps"][0]["text"] == "Правка технолога: конец Б держать." and kept["edited"]["by"] == "Технолог"
    assert _end_letters_left({"build_config": deepcopy(CONFIG), "operations": [kept]}) == []
    assert {name: value for name, value in kept.items() if name not in ("card", "edited")} == {
        name: value for name, value in built.items() if name != "card"}  # everything else is the build's


@pytest.mark.parametrize("way", ["derive", "rebuild"])
def test_a_hand_edit_of_a_card_without_the_key_is_kept_whole_as_before(way):
    old = build_etk(deepcopy(CONFIG), CARDS)
    _, edited = _hand_edited(old, "INS_terminal_2,54-6,3")
    kept, _ = _moved(way, CONFIG, lettered=False)
    assert kept == edited and END_LETTERS_KEY not in kept


def test_the_next_hand_edit_of_a_keyed_card_carries_the_key():
    from app.modules.techcards.application import _lettered
    operation = {"code": "X", "card": {"steps": [{"text": "конец В держать", "tolerance": ""}]}}
    lettered = _lettered({"build_config": AB}, operation)
    assert lettered[END_LETTERS_KEY] == END_LETTERS_AB and lettered["card"]["steps"][0]["text"] == "конец Б держать"
    assert _lettered({"build_config": AB}, {"code": "X"}) == {"code": "X", END_LETTERS_KEY: END_LETTERS_AB}
    assert _lettered({"build_config": {}}, operation) is operation


# ── A template changed by somebody else is not written over (round 5, item 5) ──

def _template_steps(client: Any) -> list[str]:
    return [step["text"] for step in client.get("/api/techcards/templates/cut-wire").json()["document"]["steps"]]


def _try_steps(client: Any, card: dict[str, Any], text: str, **extra: Any) -> Any:
    operation = deepcopy(card["document"]["operations"][0])
    operation["card"]["steps"][0]["text"] = text
    key = f"{operation['code']}::{operation['connector']}::{operation['side']}"
    return client.put(f"/api/techcards/projects/{card['id']}/operations/{key}",
                      json={"version": card["version"], "operation": operation, **extra})


def test_two_cards_of_one_template_the_later_save_does_not_erase_the_earlier(letters_api):
    from tests.techcards.test_new_operation_api import _seed
    _seed(letters_api, [_strip_template()])
    first, second = _issued(letters_api, "P-401"), _issued(letters_api, "P-402")
    saved = _try_steps(letters_api, first, "Зачистить конец В, первая правка", to_template=True)
    assert saved.status_code == 200, saved.text
    refused = _try_steps(letters_api, second, "Зачистить конец В, вторая правка", to_template=True)
    assert refused.status_code == 422 and "Шаблон операции CUT_WIRE изменили" in refused.text and "Откройте операцию заново" in refused.text
    assert _template_steps(letters_api)[0] == "Зачистить конец В, первая правка"
    assert letters_api.get(f"/api/techcards/projects/{second['id']}").json()["revision"] == second["revision"]
    # Into the card alone it is saved; that hand edit is made over the old template and never goes over the new one.
    alone = _try_steps(letters_api, second, "Зачистить конец В, вторая правка")
    assert alone.status_code == 200, alone.text
    again = _try_steps(letters_api, alone.json(), "Зачистить конец В, вторая правка, ещё", )
    assert again.status_code == 200, again.text
    for text in ("Зачистить конец В, вторая правка, ещё", "Зачистить конец В, третья правка"):  # over the old template, unchanged or not
        assert _try_steps(letters_api, again.json(), text, to_template=True).status_code == 422
    assert _template_steps(letters_api)[0] == "Зачистить конец В, первая правка"
    # The one who saved goes on saving: his card is the template as it is now.
    more = _try_steps(letters_api, saved.json(), "Зачистить конец В, первая правка, уточнение", to_template=True)
    assert more.status_code == 200, more.text
    assert _template_steps(letters_api)[0] == "Зачистить конец В, первая правка, уточнение"


def test_a_refresh_and_another_hand_edit_do_not_make_an_old_hand_edit_current(letters_api, sessions):
    """The automatic refresh keeps a hand edit over an old template and stamps the document with the new one; editing it once
    more by hand must not take that stamp: its texts still come from the old template."""
    from uuid import UUID
    from app.modules.techcards.etk_live import template_version
    from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
    from tests.techcards.test_new_operation_api import _seed
    _seed(letters_api, [_strip_template()])
    first, second = _issued(letters_api, "P-401"), _issued(letters_api, "P-402")
    kept = _try_steps(letters_api, second, "Зачистить конец В, правка по старому шаблону").json()
    assert _try_steps(letters_api, first, "Зачистить конец В, новый шаблон", to_template=True).status_code == 200
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:  # as `etk_refresh` leaves it: the new stamps, the edit in place
        card = uow.techcards.get(UUID(second["id"]))
        stamps = {"cut-wire": template_version(uow.operation_cards.get("cut-wire"))}
        uow.techcards.save(replace(card, version=card.version + 1,
                                   document={**card.document, "source": {**card.document["source"], "templates": stamps}}))
        uow.commit()
    kept["version"] += 1
    again = _try_steps(letters_api, kept, "Зачистить конец В, правка по старому шаблону, ещё")
    assert again.status_code == 200, again.text
    refused = _try_steps(letters_api, again.json(), "Зачистить конец В, в шаблон", to_template=True)
    assert refused.status_code == 422 and "изменили" in refused.text
    assert _template_steps(letters_api)[0] == "Зачистить конец В, новый шаблон"


def test_a_hand_edit_over_the_current_template_goes_into_it_later(letters_api):
    from tests.techcards.test_new_operation_api import _seed
    _seed(letters_api, [_strip_template()])
    card = _issued(letters_api, "P-401")
    alone = _try_steps(letters_api, card, "Зачистить конец В, правка карты").json()
    saved = _try_steps(letters_api, alone, "Зачистить конец В, правка карты", to_template=True)
    assert saved.status_code == 200, saved.text
    assert _template_steps(letters_api)[0] == "Зачистить конец В, правка карты"
    more = _try_steps(letters_api, saved.json(), "Зачистить конец В, правка карты и ещё", to_template=True)
    assert more.status_code == 200, more.text


def test_of_two_saves_at_once_the_second_changes_nothing(sessions):
    """Two units of work read the same template; the row is read anew under a lock when it is written (PostgreSQL —
    `test_etk_norm_edits_postgres`), so the later one sees the other's text and writes nothing."""
    from datetime import datetime
    from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
    card = next(card for card in CARDS if card.code == "HEAT_TTK_short")
    now = datetime(2026, 12, 22, 9, 0)

    def edit(text: str) -> Any:
        return normalize_record_edit({"name": card.name, "steps": [{"kind": "Операция", "text": text, "tolerance": ""}]})
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        uow.operation_cards.load((card,), imported_at=now)
        uow.commit()
    with SqlAlchemyTechcardsUnitOfWork(sessions) as later:
        read = later.operation_cards.get(card.source_id)
        with SqlAlchemyTechcardsUnitOfWork(sessions) as earlier:
            assert earlier.operation_cards.edit(card.code, edit("Первый"), changed_at=now, changed_by="А", over=read) == 1
            earlier.commit()
        assert later.operation_cards.edit(card.code, edit("Второй"), changed_at=now, changed_by="Б", over=read) == 0
        later.commit()
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        assert [step.text for step in uow.operation_cards.get(card.source_id).steps] == ["Первый"]


# ── «Identical or refuse» (round 6): what the builder fills or rewrites is no template's edit; the record is proved by a refill ──

def _saved_card(config: dict[str, Any], cards: Any, **changes: Any) -> Any:
    """The issued techcard of `config`, stamped with the templates it was built from."""
    from datetime import datetime
    from app.modules.techcards.etk_live import stamp_templates
    from app.modules.techcards.project_cards import ProjectTechcard, TechcardStatus
    now = datetime(2026, 12, 22, 9, 0)
    card = ProjectTechcard.create(project="П", item_index="КБ1", product_name="Ж", source_calculation="", deadline=None, now=now)
    return replace(card, **{"status": TechcardStatus.ISSUED, "revision": 1, "document": stamp_templates(build_etk(deepcopy(config), cards), cards),
                            **changes})


def _tick(card: Any, cards: Any, code: str, change: Any) -> Any:
    """The template's record after the tick over the operation `code` with `change(operation)` made to it."""
    from app.modules.techcards.application import operation_template_edit
    operation = deepcopy(next(op for op in card.document["operations"] if op["code"] == code))
    change(operation)
    return operation_template_edit(card, operation, list(cards))[1]


def _refused(card: Any, cards: Any, code: str, change: Any, said: str) -> None:
    from app.modules.techcards.project_cards import TechcardValidationError
    with pytest.raises(TechcardValidationError, match=said):
        _tick(card, cards, code, change)


def _tubes(letters: str = "") -> dict[str, Any]:
    card = next(item for item in CARDS if item.code == "INS_TUT")
    return {"partQty": 1, "wires": [{"name": "RG-316", "qty": 1, "length": 500}], **({END_LETTERS_KEY: letters} if letters else {}), "ops": [
        {"type": "insTut", "opKey": "insTut1", "templateId": card.source_id, "tutArt": "ТУТ 6/3", "tutName": "ТУТ 6/3", "tutCount": 2}]}


@LETTERS
def test_a_step_filled_for_this_product_takes_no_template_edit(letters):
    """INS_TUT step 1 is shown with this product's tubes: «Не растягивать.» typed there would carry «ТУТ 6/3 — 2 шт.» to
    every card. The same words in a step shown word for word go into the template."""
    card = _saved_card(_tubes(letters), CARDS)
    template = next(item for item in CARDS if item.code == "INS_TUT")
    shown = card.document["operations"][0]["card"]["steps"]
    assert "ТУТ 6/3 — 2 шт. на изделие" in shown[0]["text"] and "ТУТ 6/3" not in template.steps[0].text

    def add(place: int) -> Any:
        return lambda op: op["card"]["steps"][place].update(text=op["card"]["steps"][place]["text"] + " Не растягивать.")
    _refused(card, CARDS, "INS_TUT", add(0), "^Шаг 1 заполняется значениями этого изделия — в шаблоне его можно править только в разделе «База данных → Операции»")
    plain = next(place for place, step in enumerate(shown) if _shown(template.steps[place].text) == step["text"] and place)
    edit = _tick(card, CARDS, "INS_TUT", add(plain))
    assert [step.text for step in edit.steps] == [
        step.text + (" Не растягивать." if place == plain else "") for place, step in enumerate(template.steps)]


def test_a_value_that_aged_in_a_hand_edited_card_is_refused():
    """The hand edit was made when the card said «ТУТ 6/3 — 2 шт.»; the build says 3 now. The old number is in the edited
    step — it differs from what the builder shows now, so it is not the template's."""
    config = _tubes()
    old = _saved_card(config, CARDS)
    config["ops"][0]["tutCount"] = 3
    key = operation_key(old.document["operations"][0])
    document = {**build_etk(deepcopy(config), CARDS), "source": old.document["source"]}
    document["operations"][0] = {**deepcopy(old.document["operations"][0]), "edited": {"at": "22.12.2026 10:00", "by": "Т"}}
    version = old.document["source"]["templates"][old.document["operations"][0]["template_id"]]
    card = replace(old, document=document, manual_operation_keys=(key,),
                   overrides={"operations": {key: {"operation": document["operations"][0], "card_template_version": version}}})
    _refused(card, CARDS, "INS_TUT", lambda op: op["card"]["steps"][-1].update(tolerance="±1 мм"), "^Шаг 1 заполняется")


def _defects_of(change: Any) -> Any:
    return lambda op: op["card"].update(defects=change(op["card"]["defects"]))


def test_defects_written_by_the_builder_take_no_template_edit():
    """«Надеть детали корпуса» shows its own defects on the INS_TUT card: a changed line would replace the tube defects of
    every tube card."""
    config = _tubes()
    config["ops"][0] = {"type": "insTut", "opKey": "insTut1", "templateId": config["ops"][0]["templateId"],
                        "housingOn": [{"art": "Гайка", "end": "X1"}]}
    card = _saved_card(config, CARDS)
    template = next(item for item in CARDS if item.code == "INS_TUT")
    assert card.document["operations"][0]["card"]["defects"] != template.defects
    _refused(card, CARDS, "INS_TUT", _defects_of(lambda text: text.replace(text.split("\n")[0], text.split("\n")[0] + " Брак.")), "^Строка «.*» .дефекты. заполняется")
    edit = _tick(card, CARDS, "INS_TUT", lambda op: op["card"].update(safety=op["card"]["safety"] + "\nОчки надеть."))
    assert edit.defects == template.defects and edit.safety == template.safety + "\nОчки надеть."


def test_of_a_combined_card_only_its_own_defects_go_into_its_template():
    code = "CUT_WIRE+2strip+tin"
    template = next(item for item in CARDS if item.code == code)
    card = _saved_card(CONFIG, CARDS)
    shown = next(op for op in card.document["operations"] if op["code"] == code)["card"]["defects"]
    own = template.defects.strip().split("\n")
    assert len(shown.split("\n")) > len(own)  # the defects of the other operations it combines come after
    same = next(line for line in own if line.strip() and line in shown.split("\n"))
    edit = _tick(card, CARDS, code, _defects_of(lambda text: text.replace(same, same + " Проверить лупой.", 1)))
    assert edit.defects == template.defects.strip().replace(same, same + " Проверить лупой.", 1)
    foreign = next(line for line in reversed(shown.split("\n")) if line.strip() and line not in own)
    _refused(card, CARDS, code, _defects_of(lambda text: text.replace(foreign, foreign + " Ещё.")), "^Строка «.*» .дефекты. заполняется")


def test_a_step_added_to_a_card_whose_steps_the_builder_writes_is_refused():
    """The steps of «Надеть метки» are the builder's set: a step added there would go into the template and vanish from this
    very card at the next refresh. The card filled from the new template is compared with what the technologist left."""
    from tests.techcards.test_etk_mark_fit import fit_config
    config = fit_config()
    config["ops"] = [op for op in config["ops"] if op["opKey"] == "onMarkA1"]
    card = _saved_card({**config, "route": None}, CARDS)
    new = {"number": "", "kind": "Операция", "text": "Протереть трубку салфеткой.", "tolerance": ""}
    said = "^Шаг 2: карта, заполненная по такому шаблону, читалась бы не так, как вы её оставили"
    _refused(card, CARDS, "INS_TUT", lambda op: op["card"]["steps"].insert(1, new), said)

    def swap(op: dict[str, Any]) -> None:
        steps = op["card"]["steps"]
        steps[0], steps[1] = steps[1], steps[0]
    _refused(card, CARDS, "INS_TUT", swap, "^Шаг 1: карта, заполненная по такому шаблону, читалась бы не так")
    # On a card that shows the template's own steps the same two edits are the template's.
    plain = _saved_card(CONFIG, CARDS)
    assert "Протереть трубку салфеткой." in [step.text for step in _tick(plain, CARDS, "HEAT_TTK_short", lambda op: op["card"]["steps"].insert(1, new)).steps]
    own = [step.text for step in next(item for item in CARDS if item.code == "HEAT_TTK_short").steps]
    assert [step.text for step in _tick(plain, CARDS, "HEAT_TTK_short", swap).steps] == [own[1], own[0], *own[2:]]


def test_words_the_builder_would_rewrite_are_refused_by_the_refill():
    """«по ДИ» reads «по документации изготовителя» on every card; and a tolerance typed beside the temperature the builder
    writes itself has no place in the template."""
    card = _saved_card(CONFIG, CARDS)
    _refused(card, CARDS, "HEAT_TTK_short", lambda op: op["card"]["steps"][2].update(text="Нагреть по ДИ трубки."), "^Шаг 3: карта, заполненная")
    _refused(card, CARDS, "HEAT_TTK_short", lambda op: op["card"]["steps"][0].update(tolerance="±1 мм"), "^Допуск шага 1 заполняется")


def test_a_line_moved_to_another_section_carries_nothing_of_this_product():
    config = deepcopy(CONFIG)
    config["ops"][0]["terminalNorm"] = {"applicator": "A19"}
    card = _saved_card(config, CARDS)
    template = next(item for item in CARDS if item.code == "CUT_WIRE+1crimp")

    def move(name: str) -> Any:
        return lambda op: next(tool for tool in op["card"]["tooling"] if tool["name"].startswith(name)).update(section="Оснастка")
    _refused(card, CARDS, template.code, move("BZW-2.0"), "^Строка оснастки «BZW-2.0.*» .раздел. заполняется")
    moved = _tick(card, CARDS, template.code, move("Рулетка"))
    assert sorted((tool.section, tool.name, tool.program) for tool in moved.tooling) == sorted(
        ("Оснастка" if tool.name.startswith("Рулетка") else tool.section, tool.name, tool.program) for tool in template.tooling)


def _with_hand_edit(code: str, text: str) -> tuple[Any, dict[str, Any]]:
    """An issued card whose operation `code` got the line `text` in its safety text; its override is the caller's."""
    plain = _saved_card(CONFIG, CARDS)
    operation = next(op for op in plain.document["operations"] if op["code"] == code)
    operation["card"]["safety"] += f"\n{text}"
    operation["edited"] = {"at": "20.12.2026 10:00", "by": "Технолог"}
    return plain, operation


def test_an_edit_over_an_unknown_template_is_refused():
    """A hand edit from before `card_template_version` was kept: `base_template_version` may name a newer template than the
    edit was made over, so it does not count."""
    plain, operation = _with_hand_edit("HEAT_TTK_short", "Очки надеть.")
    key, now = operation_key(operation), plain.document["source"]["templates"][operation["template_id"]]
    change = lambda op: op["card"]["steps"][2].update(tolerance="±1 мм")  # noqa: E731
    for known in ({}, {"base_template_version": now}, {"base_template_version": now, "card_template_version": ""}):
        card = replace(plain, manual_operation_keys=(key,), overrides={"operations": {key: {"operation": operation, **known}}})
        _refused(card, CARDS, "HEAT_TTK_short", change, "^Неизвестно, по какому шаблону операции HEAT_TTK_short .*«База данных → Операции».*«Вернуть операцию к шаблону»")
    card = replace(plain, manual_operation_keys=(key,), overrides={"operations": {key: {"operation": operation, "card_template_version": now}}})
    assert _tick(card, CARDS, "HEAT_TTK_short", change).steps[2].tolerance == "±1 мм"


def test_a_template_change_that_never_revises_a_card_does_not_block_it():
    """A norm, a unit or a number a tool had not before, set in the template: the refresh finds nothing to revise and the
    stamp stays old for ever. The card counts as one of the template of today; what was set stays in the template."""
    card = _saved_card(CONFIG, CARDS)
    code = "HEAT_TTK_short"
    changed = [replace(item, tooling=tuple(replace(tool, inventory_number="СИ.999", norm="1", unit="шт") if not tool.inventory_number else tool for tool in item.tooling))
               if item.code == code else item for item in CARDS]
    assert changed != list(CARDS)
    change = lambda op: op["card"]["steps"][2].update(tolerance="±1 мм")  # noqa: E731
    edit = _tick(card, changed, code, change)
    assert [(tool.inventory_number, tool.norm, tool.unit) for tool in edit.tooling] == [
        (tool.inventory_number, tool.norm, tool.unit) for tool in next(item for item in changed if item.code == code).tooling]
    assert "СИ.999" in {tool.inventory_number for tool in edit.tooling} and edit.steps[2].tolerance == "±1 мм"
    reworded = [replace(item, steps=(replace(item.steps[0], text="Иначе."), *item.steps[1:])) if item.code == code else item for item in CARDS]
    _refused(card, reworded, code, change, "^Шаблон операции HEAT_TTK_short изменили")


@LETTERS
def test_a_corrected_strip_length_is_not_dropped_by_the_tick(letters):
    config = {**deepcopy(CONFIG), **({END_LETTERS_KEY: letters} if letters else {})}
    card = _saved_card(config, CARDS)
    code = next(op["code"] for op in card.document["operations"] if (op["fields"].get("strip") or {}).get("lenB"))

    def correct(op: dict[str, Any]) -> None:
        op["fields"]["strip"]["lenB"] = "7,5"
        op["card"]["safety"] += "\nОчки надеть."
    _refused(card, CARDS, code, correct, f"^Длина зачистки конца {'Б' if letters else 'В'} .7,5. исправлена в этой карте, по сборке — ")


def test_a_kept_hand_edit_takes_the_builders_lines_that_name_the_end_by_the_letter_alone():
    """«длину зачистки А 2,5 мм, В 5 мм» — the builder's words, no noun beside the letter: kept in a hand edit they stood
    beside «Б» in the numbers table."""
    old = build_etk(deepcopy(CONFIG), CARDS)
    operation = deepcopy(next(op for op in old["operations"] if op.get("opKey") == "cutWire"))
    bare = [step["text"] for step in operation["card"]["steps"] if "А 2,5 мм, В 5 мм" in step["text"]]
    assert len(bare) == 1
    key = operation_key(operation)
    operation["card"]["steps"][0]["text"] = "Правка технолога: торец В проверить, 12 В."
    for config, letter in ((CONFIG, "В"), ({**CONFIG, **AB}, "Б")):
        document, _ = derive(deepcopy(config), {"operations": {key: {"operation": operation}}}, lambda value: value, CARDS, previous_document=old)
        kept = next(op for op in document["operations"] if op.get("opKey") == "cutWire")
        assert [step["text"] for step in kept["card"]["steps"] if "А 2,5 мм, " in step["text"]] == [bare[0].replace("мм, В 5", f"мм, {letter} 5")]
        # The technologist's own words the list does not cover are said, not guessed.
        assert kept["card"]["steps"][0]["text"] == "Правка технолога: торец В проверить, 12 В."
        said = [text for text in document["warnings"] if text.endswith("(CUT_WIRE+1crimp): в тексте ручной правки осталась буква конца «В»")]
        assert len(said) == (1 if letter == "Б" else 0)


def test_the_template_screen_never_writes_over_a_save_it_did_not_see(monkeypatch, letters_api):
    """«Шаблоны техкарт» reads, compares its version and writes: the write itself compares again under the lock."""
    from app.modules.techcards.infrastructure import SqlAlchemyOperationCardRepository
    from tests.techcards.test_new_operation_api import _seed
    from tests.techcards.test_operation_card_api import EDIT, put_card
    _seed(letters_api, [_strip_template()])
    real = SqlAlchemyOperationCardRepository.edit

    def after_another_save(self: Any, code: str, edit: Any, *, over: Any = None, **stamp: Any) -> int:
        assert over is not None
        first = normalize_record_edit({"name": over.name, "steps": [{"kind": "Операция", "text": "Чужая правка", "tolerance": ""}]})
        assert real(self, code, first, **stamp) == 1
        return real(self, code, edit, over=over, **stamp)
    monkeypatch.setattr(SqlAlchemyOperationCardRepository, "edit", after_another_save)
    answer = put_card(letters_api, "/api/techcards/templates/cut-wire", EDIT)
    assert answer.status_code == 409 and "изменили после того, как вы открыли правку" in answer.text
    # `application.edit_operation_record` — the same write without the БД.ОП row.
    from datetime import datetime
    from uuid import uuid4
    from app.main import app
    from app.modules.techcards.application import EditOperationRecordCommand, OperationCardChanged, card_version, edit_operation_record
    from tests.factories import Actor
    with app.state.techcards_uow_factory() as uow:
        version = card_version(uow.operation_cards.get("cut-wire"))
    with pytest.raises(OperationCardChanged):
        edit_operation_record(EditOperationRecordCommand(
            source_id="cut-wire", record={"name": "Резка", "steps": [{"kind": "Операция", "text": "Моя правка", "tolerance": ""}]},
            actor=Actor(id=uuid4(), name="Т", department=""), now=datetime(2026, 12, 22, 9, 0), base_version=version),
            app.state.techcards_uow_factory())


def test_the_tick_probe_counts_and_writes_nothing(letters_api, sessions):
    from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
    from app.workflows.etk_tick_probe import probe
    from tests.techcards.test_new_operation_api import _seed
    _seed(letters_api, [_strip_template()])
    fine, unknown, _untouched = (_issued(letters_api, project) for project in ("P-401", "P-402", "P-403"))
    for card in (fine, unknown):
        assert _try_steps(letters_api, card, "Зачистить конец В, правка карты").status_code == 200
    from uuid import UUID
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        card = uow.techcards.get(UUID(unknown["id"]))
        [(key, edit)] = card.overrides["operations"].items()
        uow.techcards.save(replace(card, overrides={"operations": {key: {**edit, "card_template_version": ""}}}))
        uow.commit()
    before = _template_steps(letters_api)
    counts, lines = probe(sessions)
    assert dict(counts) == {
        "выданных карт": 3, "карт с ручными правками": 2, "операций с ручной правкой": 2, "из них без версии шаблона": 1,
        "галочка: отказ сейчас": 1, "галочка: отказ по правилу": 0, "  сейчас · версия шаблона неизвестна": 1}
    assert len(lines) == 2 and _template_steps(letters_api) == before


# ── Round 7: a filled line without a pair, the way back to the template, the reason in place of the tick ──

def test_a_filled_tooling_line_moved_and_edited_is_refused():
    """«BZW-2.0» carries this product's applicator: moved to another section and its norm edited it is recognised by nothing —
    as «removed + new» the template would lose its own line and take «A19»."""
    config = deepcopy(CONFIG)
    config["ops"][0]["terminalNorm"] = {"applicator": "A19"}
    card = _saved_card(config, CARDS)

    def change(op: dict[str, Any]) -> None:
        line = next(tool for tool in op["card"]["tooling"] if tool["name"].startswith("BZW-2.0"))
        line.update(section="Оснастка", norm="2")
    _refused(card, CARDS, "CUT_WIRE+1crimp", change, "^Строка оснастки «BZW-2.0.*» .программа. заполняется")
    _refused(card, CARDS, "CUT_WIRE+1crimp", lambda op: op["card"]["tooling"].remove(
        next(tool for tool in op["card"]["tooling"] if tool["name"].startswith("BZW-2.0"))), "^Строка оснастки «BZW-2.0")


@pytest.mark.parametrize("beside", [False, True])
def test_a_line_that_is_gone_from_the_card_of_today_takes_no_edit(beside):
    """The stored card has a line the builder writes no more. Edited — or rewritten whole beside a new one — it has no place in
    the template of today: as a new line it would carry this product's words. Left alone or removed, it is just gone."""
    template, filled, shown = _crimp_cut("")
    old = {"number": "9", "kind": "Операция", "text": "Проверить провод ПВ-3 чёрный 300 мм по КД 614К.1", "tolerance": ""}
    seen = deepcopy(shown)
    seen["steps"].append(deepcopy(old))
    own = _own_steps(template)
    for edited in (deepcopy(seen), deepcopy(shown)):
        assert template_record(template, filled, edited_now(edited, seen, filled))["steps"] == own
    edited = deepcopy(seen)
    if beside:
        edited["steps"][-1:] = [{**old, "text": "ПВ-3 300"}, {**old, "text": "Ъ"}]
    else:
        edited["steps"][-1]["text"] += ", дважды"
    with pytest.raises(ValueError, match="^Строки «Проверить провод ПВ-3 чёрный 300 мм по КД 614К.1» в карте.* уже нет"):
        edited_now(edited, seen, filled)


@pytest.mark.parametrize(("line", "said"), [
    ("Зачистить: А 2,5 мм, В 6 мм", True), ("усилие 50 (А) / 80 (В) Н", True), ("Зачистить: А 2,5 мм, Б 6 мм", False),
    ("ток 5 А, напряжение 12 В", False), ("В начале смены проверить", False), ("Маркировка А\nВ начале смены", False)])
def test_both_ends_by_the_letter_alone_are_said(line, said):
    from app.modules.techcards.project_cards import hand_edit_letter_warnings
    operation = {"code": "X", "position": "2", END_LETTERS_KEY: END_LETTERS_AB, "card": {"steps": [{"text": line, "tolerance": ""}]}}
    assert bool(hand_edit_letter_warnings([operation], [0])) is said
    assert hand_edit_letter_warnings([{**operation, END_LETTERS_KEY: ""}], [0]) == []


def test_a_builders_line_with_a_number_changed_by_hand_is_said():
    """«А 2,5 мм, В 5 мм» → «… В 6 мм»: no longer a line of the build, so nothing renames it — the warning names the operation."""
    old = build_etk(deepcopy(CONFIG), CARDS)
    operation = deepcopy(next(op for op in old["operations"] if op.get("opKey") == "cutWire"))
    line = next(step for step in operation["card"]["steps"] if "А 2,5 мм, В 5 мм" in step["text"])
    line["text"] = line["text"].replace("В 5 мм", "В 6 мм")
    key = operation_key(operation)
    document, _ = derive({**deepcopy(CONFIG), **AB}, {"operations": {key: {"operation": operation}}}, lambda value: value, CARDS, previous_document=old)
    kept = next(op for op in document["operations"] if op.get("opKey") == "cutWire")
    assert any("В 6 мм" in step["text"] for step in kept["card"]["steps"])
    assert [text for text in document["warnings"] if text.endswith("(CUT_WIRE+1crimp): в тексте ручной правки осталась буква конца «В»")]


def _key_of(card: dict[str, Any]) -> str:
    operation = card["document"]["operations"][0]
    return f"{operation['code']}::{operation['connector']}::{operation['side']}"


def _return(client: Any, card: dict[str, Any], *, version: int | None = None, seen: str | None = None) -> Any:
    url = f"/api/techcards/projects/{card['id']}/template-return/{_key_of(card)}"
    shown = client.get(url)
    return client.post(url, json={"version": version or card["version"], "seen": seen or (shown.json()["seen"] if shown.status_code == 200 else "-")})


def _stored(sessions: Any, card: dict[str, Any]) -> Any:
    from uuid import UUID
    from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        return uow.techcards.get(UUID(card["id"]))


def test_a_locked_hand_edit_says_so_and_goes_back_to_its_template(letters_api, sessions):
    """Another card changed the template after this hand edit: the served card names the reason (no tick is offered), the
    preview names the text that goes, «Вернуть операцию к шаблону» drops the private copy — a revision with the lost text —
    and the operation follows its template again, the tick included."""
    from tests.techcards.test_new_operation_api import _seed
    _seed(letters_api, [_strip_template()])
    first, second = _issued(letters_api, "P-401"), _issued(letters_api, "P-402")
    key = _key_of(second)
    assert "template_refusals" not in second
    kept = _try_steps(letters_api, second, "Зачистить конец В по месту").json()
    assert "template_refusals" not in kept  # over the template of today: the tick is open
    assert _try_steps(letters_api, first, "Зачистить конец В, новый шаблон", to_template=True).status_code == 200
    read = letters_api.get(f"/api/techcards/projects/{second['id']}").json()
    assert list(read["template_refusals"]) == [key]
    said = read["template_refusals"][key]
    assert said.startswith("Шаблон операции CUT_WIRE изменили") and "«База данных → Операции»" in said and "«Вернуть операцию к шаблону»" in said
    refused = _try_steps(letters_api, read, "Зачистить конец В по месту, ещё", to_template=True)
    assert refused.status_code == 422 and refused.json()["detail"].startswith(said[:-1] + "; в карте")  # what the screen shows is what the server answers

    preview = letters_api.get(f"/api/techcards/projects/{second['id']}/template-return/{key}")
    assert preview.status_code == 200, preview.text
    changes = preview.json()["changes"]
    assert [(item["field"], item["old"], item["new"]) for item in changes] == [
        ("Шаг 1", "Зачистить конец В по месту", "Зачистить конец В, новый шаблон")]
    assert letters_api.get(f"/api/techcards/projects/{second['id']}").json() == read  # the preview wrote nothing

    assert _return(letters_api, read, version=read["version"] - 1).status_code == 422
    back = _return(letters_api, read)
    assert back.status_code == 200, back.text
    body = back.json()
    operation = body["document"]["operations"][0]
    assert operation["card"]["steps"][0]["text"] == "Зачистить конец В, новый шаблон" and "edited" not in operation
    assert (body["revision"], body["manual_operation_keys"], operation["card_source"]) == (read["revision"] + 1, [], "template")
    assert "template_refusals" not in body
    stored = _stored(sessions, second)
    assert not (stored.overrides or {}).get("operations") and "template_line" not in str(stored.document)
    revision = letters_api.get(f"/api/techcards/projects/{second['id']}/revisions").json()["items"][-1]
    assert revision["reason"].startswith("Возвращена к шаблону: операция ") and revision["diff"]["changes"] == changes
    assert _template_steps(letters_api)[0] == "Зачистить конец В, новый шаблон"
    assert _return(letters_api, body).status_code == 422  # nothing is left to return
    # The answer was lost and the same return comes again: it is done, not refused — and only for this very version.
    again = _return(letters_api, read)
    assert again.status_code == 200 and (again.json()["version"], again.json()["revision"]) == (body["version"], body["revision"])
    assert _return(letters_api, read, version=read["version"] - 1).status_code == 422
    assert _try_steps(letters_api, body, "Зачистить конец В, дальше", to_template=True).status_code == 200


def test_the_operation_returned_is_the_one_a_build_gives(letters_api, sessions):
    """A returned operation is what the card would have without the hand edit: the strip correction goes too, and is named."""
    from tests.techcards.test_new_operation_api import _seed
    _seed(letters_api, [_strip_template()])
    config = _cut_config("P-401")
    config["ops"][0].update(type="cutWireStrip", strip={"a": True, "lenA": "5", "b": True, "lenB": "7"})
    card = _issued(letters_api, "P-401", ops=config["ops"])
    before = _stored(sessions, card).document["operations"][0]
    fixed = letters_api.patch(f"/api/techcards/projects/{card['id']}/operations/{_key_of(card)}/sizes",
                              json={"version": card["version"], "strip_back_mm": "8"})
    assert fixed.status_code == 200, fixed.text
    assert "Длина зачистки конца В (8) исправлена в этой карте" in fixed.json()["template_refusals"][_key_of(card)]
    changes = letters_api.get(f"/api/techcards/projects/{card['id']}/template-return/{_key_of(card)}").json()["changes"]
    assert [(item["field"], item["old"], item["new"]) for item in changes] == [("Зачистка конца (сторона В), мм", "8", "7")]
    assert _return(letters_api, fixed.json()).status_code == 200
    assert _stored(sessions, card).document["operations"][0] == before


def test_a_hand_edit_that_reads_as_the_template_now_goes_back_by_the_tick(letters_api, sessions):
    """The template came to say what this card was edited to: the version is current whatever the edit was made over, and a save
    with the tick returns the operation to the template."""
    from tests.techcards.test_new_operation_api import _seed
    _seed(letters_api, [_strip_template()])
    first, second = _issued(letters_api, "P-401"), _issued(letters_api, "P-402")
    kept = _try_steps(letters_api, second, "Зачистить конец В, как решили").json()
    assert _try_steps(letters_api, first, "Зачистить конец В, как решили", to_template=True).status_code == 200
    read = letters_api.get(f"/api/techcards/projects/{second['id']}").json()
    assert "template_refusals" not in read and read["manual_operation_keys"] == kept["manual_operation_keys"] != []
    before = letters_api.get("/api/techcards/templates/cut-wire").json()
    back = _try_steps(letters_api, read, "Зачистить конец В, как решили", to_template=True)
    assert back.status_code == 200, back.text
    assert (back.json()["revision"], back.json()["manual_operation_keys"]) == (read["revision"] + 1, [])
    assert not (_stored(sessions, second).overrides or {}).get("operations")
    assert letters_api.get("/api/techcards/templates/cut-wire").json() == before  # the template holds it already


def test_the_way_back_needs_an_issued_hand_edited_operation(letters_api, monkeypatch):
    from app.modules.techcards import application
    from tests.techcards.test_new_operation_api import _seed
    _seed(letters_api, [_strip_template()])
    card = _issued(letters_api, "P-401")
    url = f"/api/techcards/projects/{card['id']}/template-return/"
    for answer in (letters_api.get(url + _key_of(card)), _return(letters_api, card)):
        assert answer.status_code == 422 and "вручную не правили" in answer.text
    assert letters_api.get(url + "NO::1::").status_code == 422
    # The builder cannot fill it (the template is gone): the hand edit stays, the refusal says why.
    kept = _try_steps(letters_api, card, "Зачистить конец В по месту").json()
    monkeypatch.setattr(application, "load_templates", lambda *args: [])
    refused = _return(letters_api, kept)
    monkeypatch.undo()
    assert refused.status_code == 422 and "вернуть её к шаблону нельзя" in refused.text
    assert letters_api.get(f"/api/techcards/projects/{card['id']}").json()["revision"] == kept["revision"]


@pytest.mark.parametrize("hand", [False, True])
def test_the_lost_race_says_what_to_do_with_this_card(letters_api, monkeypatch, hand):
    from app.modules.techcards.infrastructure import SqlAlchemyOperationCardRepository
    from tests.techcards.test_new_operation_api import _seed
    _seed(letters_api, [_strip_template()])
    card = _issued(letters_api, "P-401")
    if hand:
        card = _try_steps(letters_api, card, "Зачистить конец В по месту").json()
    monkeypatch.setattr(SqlAlchemyOperationCardRepository, "edit", lambda self, *args, **kwargs: 0)
    refused = _try_steps(letters_api, card, "Зачистить конец В, ещё", to_template=True)
    assert refused.status_code == 422 and "Шаблон операции CUT_WIRE изменили после того" in refused.text
    assert ("«Вернуть операцию к шаблону»" in refused.text) is hand and ("Откройте операцию заново" in refused.text) is not hand
    assert letters_api.get(f"/api/techcards/projects/{card['id']}").json()["revision"] == card["revision"]


def test_a_hand_edit_the_builder_cannot_fill_says_so_before_the_tick(letters_api, sessions):
    """No build config (an imported ETK) — the save would be refused whatever is typed: the served card says it."""
    from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
    from tests.techcards.test_new_operation_api import _seed
    _seed(letters_api, [_strip_template()])
    card = _try_steps(letters_api, _issued(letters_api, "P-401"), "Зачистить конец В по месту").json()
    stored = _stored(sessions, card)
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        uow.techcards.save(replace(stored, document={name: value for name, value in stored.document.items() if name != "build_config"}))
        uow.commit()
    read = letters_api.get(f"/api/techcards/projects/{card['id']}").json()
    assert read["template_refusals"][_key_of(card)].startswith("Сборщик не заполняет карту этой операции")
    refused = _try_steps(letters_api, read, "Зачистить конец В, ещё", to_template=True)
    assert refused.status_code == 422 and refused.json()["detail"].startswith("Сборщик не заполняет карту этой операции")


# ── Round 8: a mark the card shows as it stands, everything the return changes, repeats ──

def _library_operation(code: str, change: Any) -> tuple[Any, list[Any]]:
    """(an issued «Ручная сборка» of one operation «из библиотеки», its templates); `change` — of the template."""
    from tests.techcards.test_etk_golden import CARDS as LIBRARY
    cards = [change(item) if item.code == code else item for item in LIBRARY]
    template = next(item for item in cards if item.code == code)
    config = {"mode": "manual", "projectNo": "П", "assemblyIndex": "КБ1", "assemblyName": "Ж", "partQty": 10, "ops": [
        {"type": "libraryOp", "templateId": template.source_id, "opNum": code, "label": template.name, "qty": 1, "tPrep": "60", "tOp": "5"}]}
    return _saved_card(config, cards), cards


def _builder_marks() -> list[str]:
    from app.modules.techcards.etk_builder import BUILDER_MARKS
    return list(BUILDER_MARKS)


def test_every_mark_the_builder_fills_is_in_the_one_list():
    assert set(_builder_marks()) >= {"‹шаг›", "‹провода›", "‹температура усадки материала›", "[L КД]", "{{LENGTH}}", "{{WIRE_NAME}}", "{{ДОПУСК}}"}


@pytest.mark.parametrize("mark", _builder_marks())
@pytest.mark.parametrize("field", ["text", "tolerance"])
def test_a_mark_shown_as_it_stands_is_the_builders_place(mark, field):
    """«Ручная сборка» has no pitch, pairs or material to fill the marks with: the card shows «‹шаг›». A value typed over it
    is this twist's — in the template it would stand on every twist."""
    def with_mark(item: Any) -> Any:
        return replace(item, steps=(replace(item.steps[0], text="Скрутить провода.", tolerance=""), replace(item.steps[1], **{"text": "Проверить.", "tolerance": "", field: f"не более {mark}"}), *item.steps[2:]))
    card, cards = _library_operation("TWIST", with_mark)
    step = card.document["operations"][0]["card"]["steps"][1]
    said = "^Допуск шага 2 заполняется" if field == "tolerance" else "^Шаг 2 заполняется"
    _refused(card, cards, "TWIST", lambda op: op["card"]["steps"][1].update({field: "не более 30 мм"}), said)
    _refused(card, cards, "TWIST", lambda op: op["card"]["steps"].pop(1), "^(Шаг|Допуск шага) 2 заполняется")
    edit = _tick(card, cards, "TWIST", lambda op: op["card"]["steps"][0].update(text="Скрутить провода ровно."))
    assert edit.steps[0].text == "Скрутить провода ровно." and mark in getattr(edit.steps[1], field), step


@pytest.mark.parametrize(("text", "tolerance"), [
    ("‹температура усадки материала›", ""), ("Включить термофен, дождаться выхода на заданный температурный режим.", "150 °C")])
def test_the_material_requirement_step_takes_no_template_edit(text, tolerance):
    """The step a shrink requirement takes the place of — by its mark or as the known legacy default."""
    card, cards = _library_operation("HEAT_TTK_short", lambda item: replace(item, steps=(replace(item.steps[0], text=text, tolerance=tolerance), *item.steps[1:])))
    assert card.document["operations"][0]["type"] == "libraryOp"
    for change in (lambda op: op["card"]["steps"][0].update(text="Температура усадки материала: 120 °C."),
                   lambda op: op["card"]["steps"][0].update(tolerance="120 °C"), lambda op: op["card"]["steps"].pop(0)):
        _refused(card, cards, "HEAT_TTK_short", change, "^(Шаг|Допуск шага) 1 заполняется значениями этого изделия")
    assert _tick(card, cards, "HEAT_TTK_short", lambda op: op["card"].update(safety=op["card"]["safety"] + "\nОчки надеть.")).steps[0].text == text


def _returned_fields(change: Any) -> list[tuple[str, str]]:
    """What the window lists when the hand-edited operation is `change`d against the one the builder gives."""
    from app.modules.techcards.application import _return_changes
    fresh = next(op for op in build_etk(deepcopy(CONFIG), CARDS)["operations"] if op.get("opKey") == "cutWire")
    stored = deepcopy(fresh)
    assert _return_changes(stored, fresh) == []
    stored["edited"] = {"at": "22.12.2026 10:00", "by": "Т"}
    assert _return_changes(stored, fresh) == []
    change(stored)
    return [(item["field"], item["old"]) for item in _return_changes(stored, fresh) if item["label"] and item["operation_key"] == operation_key(fresh)]


def test_the_return_lists_everything_that_changes():
    def machine(op: dict[str, Any]) -> None:
        next(tool for tool in op["card"]["tooling"] if tool["section"] == "Оборудование")["equipment_model_id"] = "другой"

    def each(op: dict[str, Any]) -> None:
        op["times"]["operation_seconds"] = "777"
    assert _returned_fields(lambda op: op["card"].update(name="Прежнее имя")) == [("Название операции", "Прежнее имя")]
    assert _returned_fields(lambda op: op.update(title="Прежний заголовок")) == [("Название операции", "Прежний заголовок")]
    [(field, old)] = _returned_fields(machine)
    assert field == "Станок" and "другой" in old
    [(field, old)] = _returned_fields(each)
    assert field == "Норма времени" and "12 мин 57 с" in old, old
    for name, value, said in (("coreA", "9,5", ("Жила, у коаксиала — диэлектрик (сторона А), мм", "9,5")), ("braidB", "9", ("Оплётка (сторона В), мм", "9")),
                              ("a", False, ("Разделка (сторона А)", "нет")), ("program", "7", None)):
        listed = _returned_fields(lambda op: op["fields"]["strip"].update({name: value}))
        assert listed == [said] if said else [field.startswith("Параметры операции") for field, _ in listed] == [True], (name, listed)
    assert [field for field, _ in _returned_fields(lambda op: op["fields"]["strip"].update(lenA="99"))] == ["Зачистка начала (сторона А), мм"]
    assert [field for field, _ in _returned_fields(lambda op: op.update(unknown_part="1"))] == ["Данные сборщика"]


def test_a_renamed_template_is_named_by_the_window_and_the_revision(letters_api):
    from tests.techcards.test_new_operation_api import _seed
    from tests.techcards.test_operation_card_api import put_card
    _seed(letters_api, [_strip_template()])
    card = _issued(letters_api, "P-401")
    kept = _try_steps(letters_api, card, "Зачистить конец В по месту").json()
    record = letters_api.get("/api/techcards/templates/cut-wire").json()["document"]
    shown = letters_api.get(f"/api/techcards/projects/{card['id']}/template-return/{_key_of(card)}").json()
    renamed = put_card(letters_api, "/api/techcards/templates/cut-wire", {name: record[name] for name in ("safety", "defects", "steps", "tooling")} | {"name": "Резка по-новому"})
    assert renamed.status_code == 200, renamed.text
    # Confirmed over what the window showed before the template changed: refused, nothing written.
    stale = _return(letters_api, kept, seen=shown["seen"])
    assert stale.status_code == 422 and "посмотрите ещё раз" in stale.text
    assert letters_api.get(f"/api/techcards/projects/{card['id']}").json()["revision"] == kept["revision"]
    now = letters_api.get(f"/api/techcards/projects/{card['id']}/template-return/{_key_of(card)}").json()
    assert "Название операции" in [item["field"] for item in now["changes"]]
    back = _return(letters_api, kept, seen=now["seen"])
    assert back.status_code == 200 and back.json()["document"]["operations"][0]["card"]["name"] == "Резка по-новому"
    assert letters_api.get(f"/api/techcards/projects/{card['id']}/revisions").json()["items"][-1]["diff"]["changes"] == now["changes"]


def test_the_tick_returns_only_an_operation_that_is_the_same_whole(letters_api, sessions):
    """The text reads as the template, the time is of an older build: the tick (a retry after a lost answer, too) keeps the
    hand edit — what else changes is named only by the window."""
    from app.modules.techcards.etk_live import template_version
    from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
    from tests.techcards.test_new_operation_api import _seed
    _seed(letters_api, [_strip_template()])
    kept = _try_steps(letters_api, _issued(letters_api, "P-401"), "Зачистить конец В, как решили").json()
    stored = _stored(sessions, kept)
    document = deepcopy(stored.document)
    document["operations"][0]["times"]["operation_seconds"] = "777"
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        uow.techcards.save(replace(stored, document=document))
        uow.commit()
    for _ in range(2):
        saved = _try_steps(letters_api, kept, "Зачистить конец В, как решили", to_template=True)
        assert saved.status_code == 200, saved.text
        assert (saved.json()["version"], saved.json()["manual_operation_keys"]) == (kept["version"], kept["manual_operation_keys"])
    after = _stored(sessions, kept)
    assert after.document["operations"][0]["times"]["operation_seconds"] == "777"
    # The kept edit is one of the template as saved now — also when a rule later fills the card otherwise.
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        [edit] = after.overrides["operations"].values()
        assert edit["card_template_version"] == template_version(uow.operation_cards.get("cut-wire"))
    # A new text with the tick over such a hand edit: the template takes the text, the operation keeps its mark — the older
    # time is nobody's choice until the window has named it.
    more = _try_steps(letters_api, kept, "Зачистить конец В, как решили, ещё", to_template=True)
    assert more.status_code == 200 and more.json()["manual_operation_keys"] == kept["manual_operation_keys"], more.text
    assert more.json()["document"]["operations"][0]["card_source"] == "edited" and more.json()["revision"] == kept["revision"] + 1
    assert _template_steps(letters_api)[0] == "Зачистить конец В, как решили, ещё"
    after = _stored(sessions, kept)
    [edit] = after.overrides["operations"].values()
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        now = template_version(uow.operation_cards.get("cut-wire"))
    # Both say the template as this save has just written it: else every later revision would say it changed after the edit.
    assert (edit["card_template_version"], edit["base_template_version"]) == (now, now)
    shown = letters_api.get(f"/api/techcards/projects/{kept['id']}/template-return/{_key_of(kept)}").json()["changes"]
    assert [item["field"] for item in shown] == ["Норма времени"]
    kept, document = more.json(), deepcopy(after.document)
    # The same whole: the tick returns it, and the same request again answers with that revision.
    document["operations"][0]["times"] = deepcopy(stored.document["operations"][0]["times"])
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        uow.techcards.save(replace(_stored(sessions, kept), document=document))
        uow.commit()
    back = [_try_steps(letters_api, kept, "Зачистить конец В, как решили, ещё", to_template=True) for _ in range(2)]
    assert [answer.status_code for answer in back] == [200, 200], back[-1].text
    assert {answer.json()["revision"] for answer in back} == {kept["revision"] + 1} and back[-1].json()["manual_operation_keys"] == []
    assert _try_steps(letters_api, kept, "Зачистить конец В, другое", to_template=True).status_code == 422


@pytest.mark.parametrize("way", ["return", "tick", "edit"])
def test_the_letter_warning_goes_with_the_hand_edit(way):
    from datetime import datetime
    from app.modules.techcards.application import _without_settled_warnings
    from app.modules.techcards.etk_derive import ACCEPTED_KEY, accepted_warnings, normalized_key
    plain = _saved_card({**CONFIG, **AB}, CARDS)
    operation = plain.document["operations"][0]
    operation.update(edited={"at": "22.12.2026 10:00", "by": "Т"})
    text = f"Операция {operation['position']} ({operation['code']}): в тексте ручной правки осталась буква конца «В»"
    operation["card"]["safety"] = "Торец В проверить."
    key = operation_key(operation)
    before = replace(plain, manual_operation_keys=(key,), document={**plain.document, "warnings": ["Другое", text]})
    after = deepcopy(operation)
    if way != "edit":
        after.pop("edited")
    # The texts still say «Торец В» — the warning stays, whichever way the card was saved.
    same = before.edit_operation(key, after, datetime(2026, 12, 22, 9, 0), live=way != "edit")
    assert _without_settled_warnings(before, same, key) is same
    after["card"]["safety"] = "Торец Б проверить."
    accepted = [{"key": normalized_key(text), "text": text, "reason": "так на чертеже", "by": "Т", "at": "22.12.2026", "origin": "server"},
                {"key": normalized_key("Другое"), "text": "Другое", "reason": "да", "by": "Т", "at": "22.12.2026", "origin": "server"}]
    before = replace(before, document={**before.document, ACCEPTED_KEY: accepted})
    assert [item["text"] for item in accepted_warnings(before.document)] == [text, "Другое"]
    updated = before.edit_operation(key, after, datetime(2026, 12, 22, 9, 0), live=way != "edit")
    document = _without_settled_warnings(before, updated, key).document
    assert document["warnings"] == ["Другое"]
    assert [item["text"] for item in accepted_warnings(document)] == ["Другое"]  # «В» come back is open again


def test_a_td_issue_keeps_no_hint_of_the_edit_screen(letters_api, sessions):
    from app.main import app
    from app.modules.techcards.api import EtkCards
    from app.modules.techcards.td_issues_api import _snapshot_of
    from tests.techcards.test_new_operation_api import _seed
    _seed(letters_api, [_strip_template()])
    first, second = _issued(letters_api, "P-401"), _issued(letters_api, "P-402")
    _try_steps(letters_api, second, "Зачистить конец В по месту")
    assert _try_steps(letters_api, first, "Зачистить конец В, новый шаблон", to_template=True).status_code == 200
    card = _stored(sessions, second)
    etk = EtkCards(app.state.techcards_uow_factory, None, None)
    assert "template_refusals" in etk.one(card)
    assert "template_refusals" not in _snapshot_of(app.state.techcards_uow_factory, etk, {})(card.id)


def test_the_first_tick_decides_and_a_repeat_after_a_lost_answer_finds_it_done(letters_api):
    """A hand edit put into the template as it is: from then on the operation is the template's, whole — decided in the request
    that wrote the template. The same request again (the answer was lost) writes nothing more: no second revision, no ТД set."""
    from tests.techcards.test_new_operation_api import _seed
    _seed(letters_api, [_strip_template()])
    kept = _try_steps(letters_api, _issued(letters_api, "P-401"), "Зачистить конец В по месту").json()
    first = _try_steps(letters_api, kept, "Зачистить конец В по месту", to_template=True)
    assert first.status_code == 200, first.text
    assert (first.json()["revision"], first.json()["manual_operation_keys"]) == (kept["revision"] + 1, [])
    template = letters_api.get("/api/techcards/templates/cut-wire").json()
    again = _try_steps(letters_api, kept, "Зачистить конец В по месту", to_template=True)
    assert again.status_code == 200 and again.json() == first.json()
    revisions = letters_api.get(f"/api/techcards/projects/{kept['id']}/revisions").json()["items"]
    assert [item["revision"] for item in revisions] == [1, 2, 3] and revisions[-1]["reason"].startswith("Возвращена к шаблону")
    assert letters_api.get("/api/techcards/templates/cut-wire").json() == template


def test_a_link_the_edit_form_drops_is_no_difference_of_the_edit():
    from app.modules.techcards.application import _return_changes, _same_whole
    fresh = next(op for op in build_etk(deepcopy(CONFIG), CARDS)["operations"] if op.get("opKey") == "cutWire")
    machine = next(tool for tool in fresh["card"]["tooling"] if tool["section"] == "Оборудование")
    machine["equipment_model_id"] = "станок-1"
    stored = deepcopy(fresh)
    line = next(tool for tool in stored["card"]["tooling"] if tool["section"] == "Оборудование")
    del line["equipment_model_id"]
    assert _same_whole(stored, fresh) and [item["field"] for item in _return_changes(stored, fresh)] == ["Станок"]
    # Another link is an identity too (`etk_refresh.without_identity`): the text says the machine, the builder's line brings its link.
    line["equipment_model_id"] = "станок-2"
    assert _same_whole(stored, fresh) and [item["field"] for item in _return_changes(stored, fresh)] == ["Станок"]
    line["name"] = "Другой станок"
    assert not _same_whole(stored, fresh)


def test_the_window_names_every_difference_in_the_letters_of_the_card():
    from app.modules.techcards.application import _return_changes
    fresh = next(op for op in build_etk({**deepcopy(CONFIG), **AB}, CARDS)["operations"] if op.get("opKey") == "cutWire")
    stored = deepcopy(fresh)
    stored["fields"]["strip"]["lenB"], stored["fields"]["strip"]["coreB"] = "99", "7"
    assert [item["field"] for item in _return_changes(stored, fresh)] == [
        "Зачистка конца (сторона Б), мм", "Жила, у коаксиала — диэлектрик (сторона Б), мм"]
    # A difference without a name beside a named one; the heading and the card's name, each with its own words.
    stored = deepcopy(fresh)
    stored["times"]["operation_seconds"], stored["dependsOn"] = "777", ["x"]
    assert [item["field"] for item in _return_changes(stored, fresh)] == ["Норма времени", "Данные сборщика"]
    stored = deepcopy(fresh)
    stored["title"], stored["card"]["name"] = "Старый заголовок", "Старое имя"
    assert [(item["field"], item["old"]) for item in _return_changes(stored, fresh)] == [
        ("Название операции", "Старый заголовок"), ("Название карты операции", "Старое имя")]
    stored["title"], stored["card"]["name"] = "X | Старое имя", "Старое имя"
    fresh["title"], fresh["card"]["name"] = "X | Новое имя", "Новое имя"
    assert [item["field"] for item in _return_changes(stored, fresh)] == ["Название операции"]


def test_the_revision_names_the_machine_link_that_comes_back_with_a_new_text(letters_api, monkeypatch):
    """A new text with the tick over a hand edit that differs by nothing but the link the edit form drops: the operation goes back, and
    the revision says both — the text and the machine."""
    from app.modules.techcards import application
    from tests.techcards.test_new_operation_api import _seed
    template = _strip_template()
    template["rows"].append(["Оборудование", "1", "BZW-50X | Станок резки провода", "", "", "", "ОБ.095"])
    _seed(letters_api, [template])
    kept = _try_steps(letters_api, _issued(letters_api, "P-401"), "Зачистить конец В по месту").json()
    real = application.fresh_operation

    def linked(*args: Any, **kwargs: Any) -> Any:
        found = real(*args, **kwargs)
        for tool in (found or {"card": {"tooling": []}})["card"]["tooling"]:
            if tool["section"] == "Оборудование":
                tool["equipment_model_id"] = "станок-1"
        return found
    monkeypatch.setattr(application, "fresh_operation", linked)
    saved = _try_steps(letters_api, kept, "Зачистить конец В по месту, ровно", to_template=True)
    assert saved.status_code == 200 and saved.json()["manual_operation_keys"] == [], saved.text
    revision = letters_api.get(f"/api/techcards/projects/{kept['id']}/revisions").json()["items"][-1]
    assert [item["field"] for item in revision["diff"]["changes"]] == ["Шаг 1", "Станок"]


def _with_accepted_letter(sessions: Any) -> tuple[Any, str, dict[str, Any], dict[str, Any]]:
    """(an issued card with the letters А/Б whose hand edit still says «Торец В», the warning of it, its acceptance, its config) —
    built, warned and accepted as the shop does it; every other warning is accepted too."""
    from datetime import datetime
    from app.modules.techcards.etk_derive import ACCEPTED_KEY, normalized_key
    from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
    config = {**deepcopy(CONFIG), **AB}
    card = _saved_card(config, CARDS)
    operation = next(op for op in card.document["operations"] if op.get("opKey") == "cutWire")
    operation["card"]["safety"] += "\nТорец В проверить."
    operation["edited"] = {"at": "22.12.2026 10:00", "by": "Технолог"}
    key = operation_key(operation)
    text = f"Операция {operation['position']} ({operation['code']}): в тексте ручной правки осталась буква конца «В»"
    warnings = [*card.document["warnings"], text]
    accepted = [{"key": normalized_key(item), "text": item, "reason": "так на чертеже", "by": "Технолог", "at": "2026-12-22T10:00", "origin": "server"}
                for item in warnings]
    card = replace(card, manual_operation_keys=(key,), overrides={"operations": {key: {"operation": deepcopy(operation)}}}, inputs=config,
                   document={**card.document, "warnings": warnings, ACCEPTED_KEY: accepted})
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        uow.operation_cards.load(tuple(CARDS), imported_at=datetime(2026, 12, 22, 8, 0))
        uow.techcards.save(card)
        uow.commit()
    return card, text, accepted[-1], config


def _generator_build(sessions: Any, card: Any, config: dict[str, Any], **fields: Any) -> Any:
    from datetime import datetime
    from uuid import uuid4
    from app.modules.techcards.application import AutoBuildProjectTechcardCommand, auto_build_project_techcard
    from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
    from tests.factories import Actor
    return auto_build_project_techcard(AutoBuildProjectTechcardCommand(
        card_id=card.id, expected_version=card.version, actor=Actor(id=uuid4(), name="Генератор", department=""), now=datetime(2026, 12, 23, 9, 0),
        config=config, inputs=config, **fields), SqlAlchemyTechcardsUnitOfWork(sessions))


def test_an_accepted_letter_of_a_hand_edit_stays_accepted_through_every_rebuild(sessions):
    """«В» in the technologist's own words, accepted as it is on the drawing: the automatic refresh and the generator's revision build the
    card anew and find the same «В» — it is not open again, and the generator's «Выпустить ревизию» is not refused for it."""
    from app.modules.techcards.etk_derive import accepted_warnings, open_warnings
    from app.workflows.techcards_rebuild import _new_warnings
    card, text, acceptance, config = _with_accepted_letter(sessions)
    assert open_warnings(card.document) == []
    refreshed, _ = derive(deepcopy(config), card.overrides, lambda value: value, CARDS, previous_document=card.document)
    assert text in refreshed["warnings"] and acceptance in accepted_warnings(refreshed)
    changed = {**deepcopy(config), "partQty": 7}
    built = _generator_build(sessions, card, changed, only_if_changed=True, reason="Новый тираж")
    assert built.revision == card.revision + 1 and built.document["warnings"].count(text) == 1
    assert acceptance in accepted_warnings(built.document) and open_warnings(built.document) == []  # who and when as they were
    assert _new_warnings(card.document, built.document) == []  # the rebuild of issued cards does not hold the card for it


def test_a_rollback_brings_the_accepted_letter_back(sessions):
    from app.modules.techcards.etk_derive import accepted_warnings, open_warnings
    card, text, acceptance, config = _with_accepted_letter(sessions)
    lost = _generator_build(sessions, card, config, accepted_warnings=())
    assert text in open_warnings(lost.document) and accepted_warnings(lost.document) == []
    back = _generator_build(sessions, lost, config, restored_warnings=tuple(accepted_warnings(card.document)))
    assert acceptance in accepted_warnings(back.document) and open_warnings(back.document) == []


def test_the_letter_accepted_in_the_generator_lets_the_revision_out(sessions):
    """Opened by an earlier build and accepted anew in the form: the acceptance holds, with its new author."""
    from app.modules.techcards.etk_derive import accepted_warnings, open_warnings
    card, text, _, config = _with_accepted_letter(sessions)
    lost = _generator_build(sessions, card, config, accepted_warnings=())
    entries = [{"key": item, "text": item, "reason": "по чертежу"} for item in open_warnings(lost.document)]
    built = _generator_build(sessions, lost, {**deepcopy(config), "partQty": 7}, only_if_changed=True, accepted_warnings=entries)
    assert built.revision == lost.revision + 1 and open_warnings(built.document) == []
    [mine] = [item for item in accepted_warnings(built.document) if item["text"] == text]
    assert (mine["by"], mine["reason"], mine["origin"]) == ("Генератор", "по чертежу", "server")


def test_a_raw_rebuild_says_the_letter_once_and_keeps_its_acceptance(sessions):
    """«Пересобрать» with a ready document: the card's own warnings go in with it, and the kept hand edit is asked about again."""
    from datetime import datetime
    from uuid import uuid4
    from app.modules.techcards.application import RebuildProjectTechcardCommand, rebuild_project_techcard
    from app.modules.techcards.etk_derive import accepted_warnings, open_warnings
    from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
    from tests.factories import Actor
    card, text, acceptance, config = _with_accepted_letter(sessions)
    built = rebuild_project_techcard(RebuildProjectTechcardCommand(
        card_id=card.id, expected_version=card.version, actor=Actor(id=uuid4(), name="Т", department=""), now=datetime(2026, 12, 23, 9, 0),
        document=build_etk(deepcopy(config), CARDS)), SqlAlchemyTechcardsUnitOfWork(sessions))
    assert built.document["warnings"].count(text) == 1 and acceptance in accepted_warnings(built.document)
    assert open_warnings(built.document) == []
