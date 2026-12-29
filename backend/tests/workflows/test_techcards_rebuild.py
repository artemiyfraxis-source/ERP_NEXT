"""Rebuilding and patching ISSUED techcards (ETK content pass, R1): `python -m app.workflows.techcards_rebuild`.
A dry run shows exactly what changes and writes nothing; a named patch changes its own operation and nothing else; a card the
command cannot be sure of is held and listed with the reason; a write is one journaled revision, and the rollback file brings
the same document back. Synthetic recipes only."""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.modules.identity.application import _principal_for
from app.modules.identity.domain import LEVEL_SEED, AccessMode, IdentityUser, hash_password
from app.modules.identity.import_staff import SourceEmployee, import_staff
from app.modules.identity.infrastructure import SqlAlchemyIdentityUnitOfWork, provision_user
from app.modules.references.application import RecordArchiveCommand, set_record_archived
from app.modules.references.domain import CABLE_TABS, TechOperationRecord, TechOperationTab, archive_key
from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork
from app.modules.references.shrink_temperature import DOCUMENT, KIND, LOWER, UPPER
from app.modules.references.technology import TECH_SNAPSHOT_SCHEMA_VERSION
from app.modules.techcards import application, etk_derive
from app.modules.techcards.application import (
    AutoBuildProjectTechcardCommand,
    CreateProjectTechcardCommand,
    EditTechcardOperationCommand,
    IssueProjectTechcardCommand,
    SaveTechcardRouteCommand,
    auto_build_project_techcard,
    create_project_techcard,
    edit_project_operation,
    issue_project_techcard,
    save_project_route,
)
from app.modules.techcards.etk_builder import FORM_WARNINGS_KEY, WORDING_KEY
from app.modules.techcards.etk_derive import comparable_document, open_warnings
from app.modules.techcards.infrastructure import (
    OperationCardTemplateRow,
    ProjectTechcardRow,
    SqlAlchemyTechcardsUnitOfWork,
    TechcardRevisionRow,
)
from app.modules.techcards.kitsets import KitAssembly, KitComponent, Kitset
from app.modules.techcards.operation_cards import normalize_record_edit, parse_operation_library
from app.modules.techcards.project_cards import OperationSketch, ProjectTechcard, TechcardStatus, operation_key
from app.modules.techcards.td_issues_infrastructure import TdIssueRow
from app.shared.http_auth import section_allowed
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow, create_schema
from app.workflows import techcards_all
from app.workflows import techcards_rebuild as tool
from app.workflows.etk_refresh import run_refresh
from app.workflows.techcard_build import Refs, with_technology
from tests.references.legacy_rows import plant
from tests.references.test_load_mirror import sessions  # noqa: F401  (fixture)
from tests.workflows.test_etk_refresh import CONFIG as COAX_CONFIG, _derive, _store, base  # noqa: F401

DATA = Path(__file__).resolve().parents[2] / "data"
T0, NOW = datetime(2026, 12, 1, 9, 0), datetime(2026, 12, 22, 12, 0)
TECHNOLOGIST = Actor(id=uuid4(), name="Технолог", department="")
ACTOR = Actor(id=uuid4(), name=tool.ACTOR_NAME, department="")

# Operation code → set-up, per piece, machine: seconds of БД.ОП.
NORMS = {
    "CUT_COAX+2strip": ("1200", "10", "10"), "CUT_WIRE+1strip": ("600", "4", "4"), "CUT_TUT_short": ("300", "1", "1"),
    "PRINT_MARK": ("600", "2", "2"), "STRIP_WIRE": ("120", "5", "2"), "PRS_TERMINAL_auto": ("1800", "6", "3"),
    "INS_terminal_2,54-6,3": ("120", "8", "0"), "INS_TUT": ("120", "3", "0"), "HEAT_TYT_short": ("120", "9", "5"),
    "HEAT_TTK_short": ("600", "15", "10"), "PRS_TERMINAL_press": ("1800", "6", "3"), "CUT_CABLE+2strip": ("1200", "10", "10"),
    "CUT_WIRE_auto": ("180", "3", "3"), "SEAL": ("60", "1", "0"),
}


def _library() -> tuple[Any, ...]:
    """The repository's cards of these operations, and what the shop has changed since: the press, the multicore cut, a name of
    its own for the glue-lined shrink."""
    templates = [item for name in ("techcard-library.json", "techcard-library-erp.json")
                 for item in json.loads((DATA / name).read_text(encoding="utf-8"))["templates"]]
    cards = {card.code: card for card in parse_operation_library(templates) if card.code in NORMS}
    for code, new, name in (("PRS_TERMINAL_auto", "PRS_TERMINAL_press", "Опрессовка терминалов на прессе"),
                            ("CUT_COAX+2strip", "CUT_CABLE+2strip", "Резка многожильного кабеля с разделкой"),
                            ("HEAT_TTK_short", "HEAT_TTK_short", "Усадка трубки с клеем")):
        cards[new] = replace(cards[code], source_id=f"new-{new}", code=new, title=f"{new} | {name}", name=name)
    return tuple(cards.values())


CARDS = _library()
IDS = {card.code: card.source_id for card in CARDS}
LIBRARY = tool.Library.of(CARDS, Refs(None, operation_norms=tuple(
    {"code": code, "tPrep": prep, "tOp": per, "tMachine": machine} for code, (prep, per, machine) in NORMS.items())))


# ── A synthetic harness ──

CABLE = {"name": "Кабель пробный 2x0,5", "art": "Кабель пробный 2x0,5", "qty": 1, "length": 500, "cores": 2}
RED = {"name": "Провод пробный 0,5 красный", "art": "Провод пробный 0,5 красный", "qty": 1, "length": 300}
BLACK = {"name": "Провод пробный 0,5 черный", "art": "Провод пробный 0,5 черный", "qty": 1, "length": 300}
GLUE, TUBE, MARK_TUBE = "ТТК 4/2мм, черная", "ТУТ 6/3мм, черная", "Трубка маркировочная 6 мм"
MARK = {"art": MARK_TUBE, "name": MARK_TUBE, "qty": 1, "target": "Разъём X1", "text": "ПИТ", "place": "20 мм от конца",
        "placeKind": "dist", "placeMm": "20", "lengthMm": 15, "row": 0}


def op(kind: str, key: str, code: str, **values: Any) -> dict[str, Any]:
    prep, per, machine = NORMS[code]
    return {"type": kind, "opKey": key, "templateId": IDS[code], "opNum": code, "tPrep": prep, "tOp": per, "tMachine": machine,
            **deepcopy(values)}


def tube(*articles: str) -> dict[str, Any]:
    return {"shrinkMaterials": [{"art": article, "name": article} for article in articles], "tutArt": "", "tutName": "",
            "tutCount": len(articles)}


def crimp(side: str, wires: list[dict[str, Any]], kind: str = "prsTerm", label: str = "X1") -> dict[str, Any]:
    ends = {"connArt": "ПР-2F", "connName": "ПР-2F", "termArt": "ПР-Т", "termName": "ПР-Т", "sdrTmpl": None, "double": False, "label": label}
    code = "PRS_TERMINAL_auto" if kind == "prsTerm" else "INS_terminal_2,54-6,3"
    return op(kind, f"{kind}{side}1", code, side=side, firstTerm=kind == "prsTerm" and side == "A", ep=ends, wires=wires,
              wireSources=[""] * len(wires))


def recipe_of(ops: list[dict[str, Any]], wires: list[dict[str, Any]]) -> dict[str, Any]:
    return {"tab": "inter", "assemblyIndex": "КБ1", "assemblyName": "Кабельная сборка пробная", "partQty": 60, "bigAssembly": False,
            "wires": deepcopy(wires), "twist": {"enabled": False}, "tin": {"enabled": False},
            "strip": {"a": False, "b": False, "lenA": "", "lenB": ""}, "ops": ops}


def harness() -> dict[str, Any]:
    """A two-core cable with one connector: every patch has exactly one operation of it to change (`PLANNED`)."""
    return recipe_of([
        op("cutWireStrip", "cutWire", "CUT_COAX+2strip", wires=[CABLE], strip={"a": True, "lenA": "20", "b": True, "lenB": "20"}),
        op("cutTut", "cutTubes", "CUT_TUT_short", label="Резка трубок", tutArt="", tutName="", tutCount=1,
           tutParts=[{"art": GLUE, "name": GLUE, "count": 1, "len": "25"}], tutSegs=[{"len": "25", "count": 1}]),
        op("cutTut", "cutKdMark", "PRINT_MARK", label="Печать маркировки — «ПИТ»", tutArt=MARK_TUBE, tutName=MARK_TUBE, tutCount=1,
           markTube=True, kdPrint=True, marks=[MARK], markTexts=["ПИТ"], tutSegs=[{"len": "15", "count": 1}],
           tutParts=[{"art": MARK_TUBE, "name": MARK_TUBE, "count": 1, "len": "15"}]),
        op("stripCable", "stripCoresA1", "STRIP_WIRE", tutArt="", tutName="", tutCount=2),
        crimp("A", [CABLE]),
        crimp("A", [CABLE], "insTerm"),
        op("insTut", "onHousingA1", "INS_TUT", label="Надеть детали корпуса X1 «ПИТ»", tutArt="", tutName="", tutCount=1, harness=True,
           branch="X1 «ПИТ»"),
        op("insTut", "insSleeves", "INS_TUT", label="Надеть трубки на жгут — 1 шт", harness=True, **tube(GLUE)),
        op("heatTut", "heatHs", "HEAT_TYT_short", label="Усадка термоусадки на жгуте — 1 шт", harness=True, **tube(GLUE)),
        op("insTut", "onMarkA1", "INS_TUT", label="Надеть маркировку X1 — «ПИТ»", markTube=True, **tube(MARK_TUBE)),
        op("heatTut", "heatMark", "HEAT_TYT_short", label="Усадка маркировки — 1 шт", markTube=True, **tube(MARK_TUBE)),
    ], [CABLE])


def two_wires(*, a: bool = False, b: bool = True) -> dict[str, Any]:
    """Two single wires crimped at both ends; the cut strips the ends said."""
    wires = [RED, BLACK]
    strip = {"a": a, "lenA": "4" if a else "", "b": b, "lenB": "4" if b else ""}
    return recipe_of([op("cutWireStrip", "cutWire", "CUT_WIRE+1strip", wires=wires, strip=strip), crimp("A", wires), crimp("A", wires, "insTerm"),
                      crimp("B", wires, label="X2"), crimp("B", wires, "insTerm", label="X2")], wires)


def with_form(recipe: dict[str, Any], **form: Any) -> dict[str, Any]:
    """The recipe of a card built since the generator saves its form."""
    state = {"times": {}, "selectedTemplates": {item["opKey"]: item["templateId"] for item in recipe["ops"]}, "manualTemplates": [], **form}
    return {**recipe, "gen_state": {"v": 1, "tab": "inter", "S": state}}


KIT = (
    KitComponent(CABLE["art"], type="Кабель", name=CABLE["name"], per_unit=Decimal("0.5")),
    KitComponent("ПР-2F", type="Соединитель", name="Розетка пробная в корпусе", per_unit=Decimal(1)),
    KitComponent("ПР-Т", type="Терминал", name="Контакт пробный", per_unit=Decimal(2)),
)

# patch → the place of the operation it changes in the harness, and what it writes there; not a byte more.
PLANNED: dict[str, tuple[int, dict[str, Any]]] = {
    "press": (5, {"templateId": IDS["PRS_TERMINAL_press"], "opNum": "PRS_TERMINAL_press"}),
    "shrink-card": (9, {"templateId": IDS["HEAT_TTK_short"], "opNum": "HEAT_TTK_short", "tPrep": "600", "tOp": "15", "tMachine": "10"}),
    "cable-card": (1, {"templateId": IDS["CUT_CABLE+2strip"], "opNum": "CUT_CABLE+2strip", "cardWant": "CUT_CABLE+2strip"}),
    "housing-parts": (7, {"housingOn": [{"art": "корпус разъёма ПР-2F", "end": "X1 «ПИТ»", "side": "A"}], "tutCount": 0}),
    "mark-places": (10, {"marks": [MARK]}),
}


def planned(recipe: dict[str, Any], name: str) -> dict[str, Any]:
    result = deepcopy(recipe)
    place, values = PLANNED[name]
    result["ops"][place - 1].update(deepcopy(values))
    return result


# ── The shop's database ──

def memory() -> Engine:
    return create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)


def raw(engine: Engine) -> sqlite3.Connection:
    connection = engine.raw_connection().driver_connection
    assert isinstance(connection, sqlite3.Connection)
    return connection


def fill(engine: Engine) -> None:
    """The schema, the operation library and БД.ОП."""
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        uow.operation_cards.load(CARDS, imported_at=T0)
        uow.commit()
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        uow.tech_operations.replace(tuple(TechOperationRecord(
            id=uuid4(), tab=TechOperationTab.OPERATION, display_text=code, normalized_search=code.casefold(), source_sheet="БД.ОП",
            sort_key=code, fields={"opNumber": code, "opName": code, "tPrep": prep, "tOp": per, "tMachine": machine},
        ) for code, (prep, per, machine) in NORMS.items()),
            schema_version=TECH_SNAPSHOT_SCHEMA_VERSION, source_updated_at=None, imported_at=T0)
        uow.commit()


@pytest.fixture(scope="module")
def seed():
    """Made once: the schema takes a second, and every test takes its own copy."""
    engine = memory()
    fill(engine)
    yield engine
    engine.dispose()


@pytest.fixture()
def shop(seed):
    engine = memory()
    raw(seed).backup(raw(engine))
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    yield SimpleNamespace(engine=engine, sessions=sessions, techcards=lambda: SqlAlchemyTechcardsUnitOfWork(sessions),
                          references=lambda: SqlAlchemyReferencesUnitOfWork(sessions))
    engine.dispose()


def dump(shop) -> list[str]:
    return list(raw(shop.engine).iterdump())


def issue(shop, recipe: dict[str, Any] | None = None, item: str = "КБ1", *, project: str = "100К.", components=KIT,
          accept: str = "") -> ProjectTechcard:
    """An issued card as the generator leaves it: the kit of the project, the build from the recipe, «Выпустить ЭТК» —
    `accept`: every warning of the build accepted «как есть» with this reason."""
    recipe = harness() if recipe is None else recipe
    with shop.techcards() as uow:
        known = {kitset.project: kitset for kitset in uow.kitsets.list()}.get(project)
        if components is not None:
            assembly = KitAssembly(item, "Сборка", Decimal(60), tuple(components), calc_ops=())
            uow.kitsets.save(Kitset(project=project, customer="", calc_source="", updated_at=T0, updated_by="т", created_at=T0,
                                    assemblies=(*(known.assemblies if known else ()), assembly)))
            uow.commit()
    card = create_project_techcard(CreateProjectTechcardCommand(
        project=project, item_index=item, product_name="Сборка", source_calculation="", deadline=None, actor=TECHNOLOGIST, now=T0,
    ), shop.techcards())
    config, source = with_technology(recipe, shop.references)
    card = auto_build_project_techcard(AutoBuildProjectTechcardCommand(
        card_id=card.id, expected_version=card.version, actor=TECHNOLOGIST, now=T0, config=config, inputs=recipe, technology_source=source,
    ), shop.techcards())
    accepted = tuple({"key": text, "text": text, "reason": accept} for text in card.document["warnings"]) if accept else ()
    return issue_project_techcard(IssueProjectTechcardCommand(
        card_id=card.id, expected_version=card.version, actor=TECHNOLOGIST, now=T0, refuse_open_warnings=False,
        accepted_warnings=accepted), shop.techcards())


def stored(shop, item: str = "КБ1", project: str = "100К.") -> ProjectTechcard:
    with shop.techcards() as uow:
        return uow.techcards.by_key(project, item)


def journal(shop, item: str = "КБ1") -> list[TechcardRevisionRow]:
    with shop.sessions() as session:
        return list(session.scalars(select(TechcardRevisionRow).where(TechcardRevisionRow.project_card_id == stored(shop, item).id)
                                    .order_by(TechcardRevisionRow.revision)))


def codes(card: ProjectTechcard) -> list[str]:
    return [item["code"] for item in card.document["operations"]]


def edit(shop, place: int, item: str = "КБ1") -> ProjectTechcard:
    """«Править операцию» of the technologist: another first step."""
    card = stored(shop, item)
    operation = deepcopy(card.document["operations"][place - 1])
    operation["card"]["steps"][0]["text"] = "Правка технолога"
    return edit_project_operation(EditTechcardOperationCommand(
        card_id=card.id, expected_version=card.version, actor=TECHNOLOGIST, now=T0, operation_key=operation_key(operation),
        operation=operation), shop.techcards())


def set_row(shop, **values: Any) -> None:
    """What no command does any more: a card as an older version of the program left it."""
    with shop.sessions() as session:
        row = session.scalars(select(ProjectTechcardRow)).one()
        for name, value in values.items():
            setattr(row, name, value)
        row.version += 1
        session.commit()


def change_template(shop, code: str) -> None:
    """The technologist edits the card of an operation in the library: every ETK with it is to be refreshed."""
    with shop.techcards() as uow:
        record = {**uow.operation_cards.get(IDS[code]).document(), "safety": "Новое требование безопасности"}
        uow.operation_cards.edit(code, normalize_record_edit(record), changed_at=NOW, changed_by="Технолог")
        uow.commit()


Run = tuple[str, int]
ONE = tool.Scope.of([], ["100К. КБ1"])


def opened(shop, running=()) -> tool.Shop:
    return tool.Shop.open(shop.techcards, shop.references, ACTOR, NOW, running)


def patch(shop, name: str, scope: tool.Scope = tool.Scope(), writing: tool.Writing | None = None, *, running=(),
          say: Callable[[str], None] = lambda _line: None) -> Run:
    out: list[str] = []
    code = tool.run_patch(opened(shop, running), name, scope, writing, lambda line: (out.append(line), say(line)))
    return "\n".join(out), code


def roll_back(shop, path: Path, scope: tool.Scope = tool.Scope(), writing: tool.Writing | None = None) -> Run:
    out: list[str] = []
    entries, torn = tool.read_rollback(path)
    code = tool.run_rollback(opened(shop), entries, scope, writing, out.append, torn)
    return "\n".join(out), code


# ── Patches ──

@pytest.mark.parametrize("name", list(PLANNED))
def test_a_dry_run_shows_the_one_planned_change_and_writes_nothing(shop, name):
    issue(shop)
    before = dump(shop)

    text, code = patch(shop, name)

    assert code == 0 and "── 100К. КБ1 · ревизия 1 · изменить" in text and "Изменить: 1 — 100К. КБ1\nДержать: 0" in text, text
    assert [line.split()[1] for line in text.splitlines() if line.startswith("    * ")] == [str(PLANNED[name][0])]
    # everything the technologist checks a card by is in the report, changed or not
    assert "операции 11 → 11, порядок прежний:" in text and "А 20 · В 20" in text and f"{GLUE} 1×25" in text
    assert "длины реза прежние: Кабель пробный 2x0,5 500 мм × 1, жил 2" in text and "схема ПФ прежняя" in text
    assert "комплект прежний: Кабель пробный 2x0,5, м 30; ТТК 4/2мм, черная, шт 60;" in text
    minutes = "78 + подготовка 79" + (" → 84 + подготовка 87" if name == "shrink-card" else "")
    assert f"минуты на партию 60: {minutes}\n" in text
    assert text.startswith(f"== patch {name}: выбрано выданных ЭТК: 1 — все\nКасается карт: 1\n")
    assert f"\n  в журнал: <причина>: {tool.TITLES[name]} — операция {PLANNED[name][0]}: " in text
    assert "Проверка без записи: в базе ничего не изменилось." in text and dump(shop) == before


@pytest.mark.parametrize("name", list(PLANNED))
def test_apply_is_one_journaled_revision_and_the_rollback_gives_the_same_document(shop, tmp_path, name):
    recipe = harness()
    issued = issue(shop, recipe)
    old = tmp_path / "old.jsonl"

    text, code = patch(shop, name, ONE, tool.Writing("правила ЭТК 22.12", old))

    assert code == 0 and "── 100К. КБ1 · ревизия 1 · записана ревизия 2" in text and "Записано: 1 из 1" in text, text
    changed = stored(shop)
    assert changed.revision == 2 and changed.inputs == planned(recipe, name)
    line, place = journal(shop)[1], PLANNED[name][0]
    assert (line.revision, line.actor_name, line.source) == (2, "пересборка выданных ЭТК", "manual")
    # why, which fix, what changed on the sheet
    assert line.reason.startswith(f"правила ЭТК 22.12: {tool.TITLES[name]} — операция {place}: ") and f"\n  в журнале: {line.reason}" in text
    assert f"; на листе изменилось: операция {place} — " in line.reason and line.reason.count("операция ") == 2, line.reason
    assert not any(code in line.reason for code in NORMS)  # the shop reads names of operations, not codes
    # «Что изменилось» of the journal: the operation that changed, found on the new sheet by its key
    listed = [item for item in line.diff["changes"] if item["operation_key"]]
    assert line.diff["reason"] == line.reason and {item["operation_key"] for item in listed} == {operation_key(changed.document["operations"][place - 1])}
    assert all(item["old"] != item["new"] and item["field"] != "Операция" for item in listed) and "accepted" not in line.diff
    with shop.sessions() as session:
        event = session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == "techcards.project_auto_built",
                                                            AuditEventRow.actor_name == tool.ACTOR_NAME)).one()
    assert event.details["revision"] == 2 and event.details["reason"] == line.reason
    # the night refresh has nothing to add to it and nothing to take back
    assert run_refresh(shop.sessions, now=NOW, everything=True, dry_run=True).count("revised", "conflict") == 0

    before = dump(shop)
    text, code = roll_back(shop, old)
    assert code == 0 and "документ станет точно таким, каким был" in text and dump(shop) == before
    text, code = roll_back(shop, old, ONE, tool.Writing("вернуть как было"))
    back = stored(shop)
    assert code == 0 and "записана ревизия 3" in text and back.inputs == recipe
    assert comparable_document(back.document) == comparable_document(issued.document)
    assert journal(shop)[2].reason.startswith(f"вернуть как было: возврат к рецепту ревизии 1; на листе изменилось: операция {place} — ")
    assert [item["field"] for item in journal(shop)[2].diff["changes"]] == [item["field"] for item in line.diff["changes"]]

    text, code = patch(shop, name, ONE, tool.Writing("правила ЭТК 22.12", tmp_path / "again.jsonl"))
    assert code == 0 and comparable_document(stored(shop).document) == comparable_document(changed.document)


@pytest.mark.parametrize(("name", "words"), [
    ("housing-parts", "названы детали корпуса — операция 7: корпус разъёма ПР-2F, конец X1 «ПИТ»; на листе изменилось: операция 7 — ход операции, брак"),
    ("mark-places", "названы места меток — операция 10: «ПИТ» — 20 мм от конца; на листе изменилось: "
                    "операция 10 — ход операции, параметры операции: места меток"),
])
def test_the_journal_reads_as_a_sentence_of_the_shop(shop, name, words):
    issue(shop)
    assert f"  в журнал: <причина>: {words}\n" in patch(shop, name)[0]


def set_td(shop, status: str, item: str = "КБ1") -> None:
    """The ТД set of the card moved on by the people who sign it."""
    with shop.sessions() as session:
        session.scalars(select(TdIssueRow).where(TdIssueRow.project_card_id == stored(shop, item).id)).one().status = status
        session.commit()


def notices(shop) -> list[TdIssueRow]:
    with shop.sessions() as session:
        return list(session.scalars(select(TdIssueRow).order_by(TdIssueRow.change_no)))


@pytest.mark.parametrize("name", ["press", "shrink-card", "cable-card"])
def test_the_printed_reason_of_the_td_notice_is_the_journal_line_without_codes(shop, tmp_path, name):
    """«Лист регистрации изменений» of the ТД set prints the reason as it is; here with one name for both cards, as in the
    repository's library."""
    with shop.sessions() as session:
        for row in session.scalars(select(OperationCardTemplateRow)):
            row.title = f"{row.code} | {row.code.split('_')[0].title()}"
        session.commit()
    issue(shop)
    set_td(shop, "active")
    patch(shop, name, ONE, tool.Writing("правила", tmp_path / "old.jsonl"))
    [_first, notice] = notices(shop)
    line = journal(shop)[1]
    assert notice.change_no == 1 and notice.reason == line.reason and "» — «" in notice.reason
    # the journal shows the change list beside the reason: by its texts, the key of the operation is not one of them
    shown = notice.reason + "".join(item[name] for item in line.diff["changes"] for name in ("label", "field", "old", "new"))
    assert not [code for code in NORMS if code in shown], shown


def test_a_card_is_held_while_a_td_set_of_its_project_is_on_signature(shop, tmp_path):
    """Its new revision would take the set back to a draft, and no rollback gives the signature stage back."""
    issue(shop)
    issue(shop, item="КБ2")
    old = tmp_path / "old.jsonl"
    patch(shop, "press", ONE, tool.Writing("правила", old))
    set_td(shop, "signing", "КБ2")
    before = dump(shop)
    held_by = "  ! держит: ТД на подписи — КБ2"
    for text, code in (patch(shop, "shrink-card"), patch(shop, "shrink-card", tool.Scope.of(["100К."], []), tool.Writing("правила", tmp_path / "2.jsonl")),
                       roll_back(shop, old), roll_back(shop, old, ONE, tool.Writing("назад"))):
        assert held_by in text and "Изменить: 1" not in text and "Записано: 1" not in text, text
    assert code == 1 and dump(shop) == before and not (tmp_path / "2.jsonl").exists()
    set_td(shop, "draft", "КБ2")
    assert roll_back(shop, old, ONE, tool.Writing("назад"))[1] == 0


def after_the_build(monkeypatch, happens: Callable[[], None], item: str = "КБ1") -> None:
    """Somebody acts when the write has built the new document of the card and has not saved it yet."""
    real = application._auto_built

    def slow(command, uow, current):
        built = real(command, uow, current)
        if command.before_save is not None and current.item_index == item:  # the write, not a preview
            happens()
        return built
    monkeypatch.setattr(application, "_auto_built", slow)


@pytest.mark.parametrize("moment", ["planned", "built"])
@pytest.mark.parametrize("way", ["patch", "rollback"])
def test_a_td_set_sent_for_signature_after_the_plan_stops_the_write(shop, tmp_path, monkeypatch, way, moment):
    """Two transactions that really run at once: test_techcards_rebuild_postgres.py."""
    issue(shop)
    old = tmp_path / "old.jsonl"
    if way == "rollback":
        patch(shop, "press", ONE, tool.Writing("правила", old))
    before = stored(shop)
    if moment == "built":
        after_the_build(monkeypatch, lambda: set_td(shop, "signing"))
    else:
        write = tool._write
        monkeypatch.setattr(tool, "_write", lambda *args: (set_td(shop, "signing"), write(*args))[1])
    text, code = patch(shop, "press", ONE, tool.Writing("правила", old)) if way == "patch" else roll_back(shop, old, ONE, tool.Writing("назад"))
    assert code == 1 and "── 100К. КБ1 · НЕ ЗАПИСАНА: держит: ТД на подписи — КБ1" in text and "Записано: 0 из 1" in text, text
    assert stored(shop) == before and [(row.status, row.etk_revision) for row in notices(shop)] == [("signing", before.revision)]
    assert old.exists() is (way == "rollback")  # nothing was written — nothing to return


def test_the_patches_follow_one_another_and_find_nothing_the_second_time(shop, tmp_path):
    issue(shop)
    for name in PLANNED:
        text, code = patch(shop, name, ONE, tool.Writing("правила", tmp_path / f"{name}.jsonl"))
        assert code == 0 and "Записано: 1 из 1" in text, text

    card = stored(shop)
    assert card.revision == 1 + len(PLANNED)
    assert [codes(card)[place - 1] for place in (1, 5, 9)] == ["CUT_CABLE+2strip", "PRS_TERMINAL_press", "HEAT_TTK_short"]
    before = dump(shop)
    for name in PLANNED:
        text, code = patch(shop, name, ONE, tool.Writing("правила", tmp_path / f"{name}-2.jsonl"))
        assert code == 0 and "Касается карт: 0" in text and "Записано: 0 из 0" in text
    assert dump(shop) == before and not list(tmp_path.glob("*-2.jsonl"))


def given(recipe: dict[str, Any], *, components: Any = KIT, library: tool.Library = LIBRARY) -> tool.PatchInput:
    kit = KitAssembly("КБ1", "Сборка", Decimal(60), tuple(components)) if components is not None else None
    return tool.PatchInput(recipe, recipe, library, kit)


def test_the_saved_form_remembers_the_card_so_the_next_rebuild_keeps_it():
    recipe = with_form(harness())
    for name in ("press", "shrink-card", "cable-card"):
        place, values = PLANNED[name]
        key = recipe["ops"][place - 1]["opKey"]
        form = tool.PATCHES[name](given(recipe)).recipe["gen_state"]["S"]
        assert form == {**recipe["gen_state"]["S"], "selectedTemplates": {**recipe["gen_state"]["S"]["selectedTemplates"], key: values["templateId"]},
                        # the generator still picks the shrink card by its own rule: only a chosen card survives it
                        "manualTemplates": [key] if name == "shrink-card" else []}
    for name in PLANNED:
        assert "gen_state" not in tool.PATCHES[name](given(harness())).recipe  # nothing is made up for a card without a form


def _jacket(recipe: dict[str, Any], **strip: str) -> None:
    recipe["ops"][3].update(opKey="stripCableA1", strip={"a": True, "lenA": "20", **strip})


def _second_cut(recipe: dict[str, Any]) -> None:
    """The black wire comes from its own cut, which leaves the end whole."""
    first = recipe["ops"][0]
    first["wires"] = [dict(RED)]
    whole = {"a": False, "lenA": "", "b": False, "lenB": ""}
    recipe["ops"].insert(1, {**deepcopy(first), "opKey": "cutWire1", "wires": [dict(BLACK)], "strip": whole})


@pytest.mark.parametrize(("recipe", "change", "places"), [
    (two_wires, lambda r: None, [4]),  # the cut strips end В only
    (lambda: two_wires(a=True), lambda r: None, [2, 4]),
    (lambda: two_wires(b=False), lambda r: None, []),  # the automat strips both ends itself
    (harness, lambda r: r["ops"].insert(5, r["ops"].pop(3)), []),  # stripped after the crimp: not this operation's end
    (harness, _jacket, []),  # only the jacket is off, the cores are whole
    (harness, lambda r: _jacket(r, coreA="4"), [5]),  # one operation takes off the jacket and strips the cores
    (harness, lambda r: r["ops"][4].update(templateId="", opNum="PRS_TERMINAL_auto"), [5]),  # an operation without a template: by its code
], ids=["cut-b", "cut-both", "whole", "later", "jacket", "jacket-and-cores", "no-template"])
def test_the_press_is_for_an_end_that_arrives_stripped(recipe, change, places):
    recipe = recipe()
    change(recipe)
    result = tool.PATCHES["press"](given(recipe))
    assert [item.index + 1 for item in result.changes] == places and not result.holds


def test_the_shrink_card_follows_the_tube_both_ways_and_an_unnamed_tube_says_nothing():
    recipe = harness()
    recipe["ops"][8] = op("heatTut", "heatHs", "HEAT_TTK_short", label="Усадка", harness=True, **tube(TUBE))
    recipe["ops"].append(op("heatTut", "heatSpl", "HEAT_TTK_short", label="Усадка трубки на сростках", tutArt="", tutName="", tutCount=1))
    result = tool.PATCHES["shrink-card"](given(recipe))
    assert [(item.index + 1, item.code) for item in result.changes] == [(9, "HEAT_TYT_short")] and not result.holds
    assert [result.recipe["ops"][8][name] for name in ("tPrep", "tOp", "tMachine")] == ["120", "9", "5"]


@pytest.mark.parametrize(("name", "said"), [
    ("press", "операция 5: вместо «Опрессовка (автомат, сам зачищает конец)» — «Опрессовка (пресс, конец уже зачищен)»"),
    ("shrink-card", "операция 9: вместо «Усадка (трубка без клея)» — «Усадка (трубка с клеем)»"),
    ("cable-card", "операция 1: вместо «Резка (коаксиальный кабель)» — «Резка (многожильный кабель)»"),
])
def test_two_cards_of_one_name_are_told_apart_in_words(name, said):
    """The reason is printed in the ТД set: a code means nothing there."""
    word = {"PRS": "Опрессовка", "HEAT": "Усадка", "CUT": "Резка"}
    same = replace(LIBRARY, names={key: word.get(key.split("_")[0].upper(), value) for key, value in LIBRARY.names.items()})
    [change] = tool.PATCHES[name](given(harness(), library=same)).changes
    assert change.said == said and " → " in change.what  # the report of the command keeps the codes


@pytest.mark.parametrize(("warning", "words"), [
    ("Операция 5 (PRS_TERMINAL_auto): нет нормы; вместо HEAT_TTK_short", "Операция 5 «Опрессовка терминалов»: нет нормы; вместо «Усадка трубки с клеем»"),
    ("Операция 5 (SEAL): число мест не задано", "Операция 5 «Герметизация»: число мест не задано"),
    ("Операция 7 (GONE_CARD+2x): нет нормы", "Операция 7: нет нормы"),  # not in the library any more
    # an operation without a code: the builder writes its type there
    ("Операция 5 (prsTerm): не задана норма времени", "Операция 5: не задана норма времени"),
    ("Операция 5 (prsTerm): нет карточки PRS_NEW — заведите карточку операции", "Операция 5: нет карточки — заведите карточку операции"),
    ("Операция 5 (): нет карточки шаблон не выбран", "Операция 5: нет карточки шаблон не выбран"),
    ("Операция 6 (PRINT_MARK): нет нормы времени «Нарезка трубок» (MARK_CUT) — неполное",
     "Операция 6 «Печать маркировки на трубке и ленте»: нет нормы времени «Нарезка трубок» — неполное"),
    ("Операция 2 (cutTut): а\nОперация 3 (heatTut): б", "Операция 2: а\nОперация 3: б"),
    # what people named stays: the name of an operation of «Ручная сборка», an article, a mark
    *[(text, text) for text in ("Операция 3 (Обжим пробный): не задана норма времени", "разъём INS_TUT-2 (папа), провод 0,5",
                                "у метки «SEAL» нет места, у TWIST и «INS_TUT» — тоже", "Монтаж X1 (ПР-2F): провода без номеров гнёзд (1 из 2)")],
])
def test_a_warning_of_the_builder_goes_into_the_journal_without_its_code(warning, words):
    assert LIBRARY.in_words(warning) == words


def test_a_card_the_library_has_no_name_for_is_not_named_by_its_code():
    unnamed = replace(LIBRARY, names={**LIBRARY.names, archive_key("CUT_COAX+2strip"): "", archive_key("PRS_TERMINAL_auto"): ""})
    assert tool._card_change(unnamed, 0, "CUT_COAX+2strip", "CUT_CABLE+2strip").said == (
        "операция 1: вместо «коаксиальный кабель» — «Резка многожильного кабеля с разделкой (многожильный кабель)»")
    assert tool._card_change(unnamed, 0, "GONE_CARD", "PRS_TERMINAL_press").said == "операция 1: «Опрессовка терминалов на прессе (пресс, конец уже зачищен)»"


def test_the_reason_and_a_mark_keep_a_word_that_is_an_operation_code_too(shop, tmp_path):
    """SEAL is «Герметизация» in the library, and a mark of the customer; what people typed is printed as they typed it."""
    recipe = harness()
    for item in recipe["ops"]:
        item.update({name: json.loads(json.dumps(item[name], ensure_ascii=False).replace("ПИТ", "SEAL 1")) for name in ("marks", "markTexts", "label", "branch")
                     if name in item})
    issue(shop, recipe)
    assert patch(shop, "mark-places", ONE, tool.Writing("TWIST и SEAL по КД", tmp_path / "old.jsonl"))[1] == 0
    line = journal(shop)[1]
    assert line.reason.startswith("TWIST и SEAL по КД: названы места меток — операция 10: «SEAL 1» — 20 мм от конца; на листе изменилось: операция 10 — ")
    shown = "".join(item[name] for item in line.diff["changes"] for name in ("label", "field", "old", "new"))
    assert "текст SEAL 1" in shown and "Герметизация" not in shown + line.reason, shown


def test_an_accepted_warning_reads_in_words_in_the_journal_and_goes_back_as_it_was(shop, tmp_path, monkeypatch):
    """The builder names the operation by its code; the reason of the acceptance is what the technologist wrote."""
    real = application.build_etk

    def build(config, *args, **kwargs):
        built = real(config, *args, **kwargs)
        automatic = config["ops"][4]["opNum"] == "PRS_TERMINAL_auto"
        return {**built, "warnings": [*built["warnings"], *(["Операция 5 (PRS_TERMINAL_auto): конец уже зачищен"] if automatic else [])]}
    monkeypatch.setattr(application, "build_etk", build)
    monkeypatch.setattr(etk_derive, "build_etk", build)
    issued = issue(shop, accept="на PRS_TERMINAL_auto пока можно")
    old, words = tmp_path / "old.jsonl", "Операция 5 «Опрессовка терминалов»: конец уже зачищен"
    assert patch(shop, "press", ONE, tool.Writing("правила", old))[1] == 0
    assert roll_back(shop, old, ONE, tool.Writing("назад"))[1] == 0
    for line, (was, now) in ((journal(shop)[1], ("на PRS_TERMINAL_auto пока можно", "")), (journal(shop)[2], ("", "на PRS_TERMINAL_auto пока можно"))):
        [taken] = [item for item in line.diff["changes"] if item["label"] == "Принято как есть" and "зачищен" in item["field"]]
        assert (taken["field"], taken["old"], taken["new"]) == (words, was, now)
        [warned] = [item for item in line.diff["changes"] if item["field"] == "Предупреждения сборки"]
        assert words in warned["old"] + warned["new"] and "PRS_" not in warned["old"] + warned["new"]
    assert f"«{words}» — причина «на PRS_TERMINAL_auto пока можно», Технолог, 01.12.2026" in line.reason
    assert stored(shop).document["accepted_warnings"] == issued.document["accepted_warnings"]  # the card itself keeps the text it had


def test_the_only_marking_operation_of_a_card_takes_all_the_printed_marks():
    recipe = harness()
    recipe["ops"][9].update(opKey="onMark", label="Надеть маркировку — «ПИТ»")
    recipe["ops"][2]["marks"][0]["target"] = "Весь кабель"
    result = tool.PATCHES["mark-places"](given(recipe))
    assert result.recipe["ops"][9]["marks"] == recipe["ops"][2]["marks"] and not result.holds


HOUSING = KitComponent("ПР-К", type="Прочее", name="Кожух разъёма пробный", per_unit=Decimal(1))


@pytest.mark.parametrize(("name", "change", "why"), [
    ("press", lambda r: (r.update(two_wires()), _second_cut(r)), "провода разъёма нарезаны разными операциями — одни зачищены, другие нет"),
    ("shrink-card", lambda r: r["ops"][8].update(tube(GLUE, TUBE)), f"и клеевые, и обычные трубки — {GLUE}, {TUBE}"),
    ("cable-card", lambda r: r["ops"][0]["wires"][0].pop("cores"), "коаксиал это или многожильный, решает технолог"),
    ("cable-card", lambda r: r["ops"][0].update(wires=[]), "коаксиал это или многожильный, решает технолог"),
    ("housing-parts", lambda r: [r["ops"][place]["ep"].update(connArt="") for place in (4, 5)], "разъём этого конца в рецепте не назван"),
    ("housing-parts", lambda r: [r["ops"][place]["ep"].update(connArt="ПР-9F") for place in (4, 5)], "разъёма ПР-9F нет в составе КБ"),
    ("mark-places", lambda r: r["ops"].pop(2), "в карте нет операции печати с метками"),
    ("mark-places", lambda r: r["ops"][5]["ep"].update(label="X7"), "обозначение разъёма A1 в рецепте не одно"),
    ("mark-places", lambda r: r["ops"][2]["marks"][0].update(target="Разъём X2"), "ни одна напечатанная метка не названа для этого разъёма"),
    ("mark-places", lambda r: r["ops"][9].update(tutCount=2), "напечатано меток 1, надевается 2"),
    ("mark-places", lambda r: r["ops"][2]["marks"][0].update(text="ЗЕМЛЯ"), "надписи меток не те, что названы в операции"),
    ("mark-places", lambda r: r["ops"][2]["marks"][0].update(place=""), "у метки не задано место"),
    # the time or the card is somebody's decision, not the norm of the present card
    ("press", lambda r: r["ops"][4].update(tOp="7"), "время операции — не норма PRS_TERMINAL_auto из БД.ОП"),
    ("press", lambda r: r.update(with_form(r, times={"prsTermA1": {"tmpl": IDS["PRS_TERMINAL_auto"], "tOp": "6"}})),
     "время операции введено технологом"),
    ("shrink-card", lambda r: r.update(with_form(r, manualTemplates=["heatHs"])), "карту HEAT_TYT_short технолог выбрал сам"),
])
def test_a_card_that_leaves_a_choice_is_held(name, change, why):
    recipe = harness()
    change(recipe)
    result = tool.PATCHES[name](given(recipe))
    assert not result.changes and len(result.holds) == 1 and why in result.holds[0], result.holds
    assert result.recipe == recipe  # held means untouched


@pytest.mark.parametrize(("components", "why"), [
    (None, "состав КБ не найден"),
    ((*KIT, HOUSING), "в составе есть отдельные детали корпуса (ПР-К) — какая к этому разъёму, решает технолог"),
    ((*KIT, replace(HOUSING, per_unit=Decimal(0))), ""),  # a row set to 0 is not used: the generator does not get it
    ((KIT[0], replace(KIT[1], article="ПР-2Ж", name="ПР-2F"), KIT[2]), ""),  # the calculation replaced the connector
    ((KIT[0], replace(KIT[1], per_unit=Decimal(0)), KIT[2]), "разъёма ПР-2F нет в составе КБ"),
], ids=["no-kit", "separate-part", "part-not-used", "connector-replaced", "connector-not-used"])
def test_housing_parts_are_named_only_when_the_kit_allows_one_reading(components, why):
    result = tool.PATCHES["housing-parts"](given(harness(), components=components))
    assert result.holds == ((f"операция 7: {why}",) if why else ())
    assert result.recipe == (harness() if why else planned(harness(), "housing-parts"))


@pytest.mark.parametrize(("library", "why"), [
    (replace(LIBRARY, ids={code: value for code, value in LIBRARY.ids.items() if "press" not in code}),
     "карты PRS_TERMINAL_press нет в библиотеке операций"),
    (replace(LIBRARY, norms={code: value for code, value in LIBRARY.norms.items() if "press" not in code}),
     "строки PRS_TERMINAL_press нет в БД.ОП"),
    (replace(LIBRARY, archived=frozenset({"prs_terminal_press"})), "операция PRS_TERMINAL_press в архиве"),
    (replace(LIBRARY, norms={code: {**value, "tOp": "5"} if "press" in code else value for code, value in LIBRARY.norms.items()}),
     "нормы PRS_TERMINAL_auto и PRS_TERMINAL_press в БД.ОП разные — время операции изменилось бы"),
])
def test_the_new_card_must_exist_and_keep_the_time(library, why):
    result = tool.PATCHES["press"](given(harness(), library=library))
    assert not result.changes and len(result.holds) == 1 and why in result.holds[0], result.holds


# ── A card of the shop is held ──

def held(text: str, code: int, why: str) -> None:
    assert code == 0 and "── 100К. КБ1 · ревизия" in text and "· ДЕРЖАТЬ\n" in text and "Изменить: 0\nДержать: 1 — 100К. КБ1" in text, text
    assert any(line.startswith("  ! ") and why in line for line in text.splitlines()), text


def test_a_card_that_waits_for_the_automatic_refresh_is_held(shop):
    issue(shop)
    change_template(shop, "INS_TUT")
    held(*patch(shop, "press"), "карта ещё не обновлена по справочникам и правилам сборки (Безопасность) — сначала etk_refresh")
    run_refresh(shop.sessions, now=NOW, everything=True)
    assert "Изменить: 1" in patch(shop, "press")[0]


def test_a_card_without_the_saved_recipe_is_held(shop):
    issue(shop)
    set_row(shop, inputs=None)
    held(*patch(shop, "press"), "у карты нет сохранённого рецепта — сначала etk_inputs_backfill")


def test_the_operation_rewritten_by_hand_is_held_and_another_one_keeps_its_edit(shop, tmp_path):
    issue(shop)
    edit(shop, 5)
    held(*patch(shop, "press"), "операция 5 — правлено вручную: лист остался бы прежним")

    before = edit(shop, 8)
    text, code = patch(shop, "shrink-card", ONE, tool.Writing("правила", tmp_path / "old.jsonl"))
    assert code == 0 and "· правлено вручную: операция 5, операция 8 — листы остаются как есть" in text, text
    after = stored(shop)
    assert [after.document["operations"][place]["card"]["steps"][0]["text"] for place in (4, 7)] == ["Правка технолога"] * 2
    assert (after.manual_operation_keys, after.overrides) == (before.manual_operation_keys, before.overrides)
    roll_back(shop, tmp_path / "old.jsonl", ONE, tool.Writing("назад"))
    assert comparable_document(stored(shop).document) == comparable_document(before.document)


def test_a_hand_cut_scheme_or_a_sketch_of_the_operation_does_not_map_onto_another_card(shop):
    card = issue(shop)
    key = operation_key(card.document["operations"][8])
    with shop.techcards() as uow:
        uow.techcards.put_sketch(card.id, OperationSketch(key, "tube.png", "image/png", 3, "Технолог", T0), b"png")
        uow.commit()
    held(*patch(shop, "shrink-card"), "не собирается с исправлением: Эскиз не сопоставлен с операцией")

    with shop.techcards() as uow:
        uow.techcards.delete_sketch(card.id, key)
        uow.commit()
    whole = [{"key": "all", "name": "Кабельная сборка", "ops": list(range(1, 12)), "final": True}]
    save_project_route(SaveTechcardRouteCommand(card_id=card.id, expected_version=card.version, actor=TECHNOLOGIST, now=T0,
                                                route={"blocks": whole, "edges": []}), shop.techcards())
    held(*patch(shop, "shrink-card"), "не собирается с исправлением: Ручная схема ПФ не подошла")
    assert "Изменить: 1" in patch(shop, "mark-places")[0]  # the same card, no other key: the scheme stays


def _warn(monkeypatch, *when_pressed: str) -> None:
    """The builder says it once the press is in the card."""
    real = application.build_etk

    def build(config, *args, **kwargs):
        built = real(config, *args, **kwargs)
        pressed = any(item["opNum"] == "PRS_TERMINAL_press" for item in config["ops"])
        return {**built, "warnings": [*built["warnings"], *(when_pressed if pressed else ())]}
    monkeypatch.setattr(application, "build_etk", build)


def test_a_warning_the_issued_revision_did_not_have_holds_the_card(shop, monkeypatch):
    issue(shop)
    _warn(monkeypatch, "Операция 5 (PRS_TERMINAL_press): оснастка не найдена")
    held(*patch(shop, "press"), "новое предупреждение: Операция 5 (PRS_TERMINAL_press): оснастка не найдена")


def test_the_same_warning_of_the_operation_under_its_new_card_is_not_new_but_an_accepted_one_opens_again():
    was = {"operations": [{"code": "PRS_TERMINAL_auto"}], "warnings": ["Операция 1 (PRS_TERMINAL_auto): нет нормы"]}
    now = {"operations": [{"code": "PRS_TERMINAL_press"}], "warnings": ["Операция 1 (PRS_TERMINAL_press): нет нормы"]}
    assert tool._new_warnings(was, now) == []
    accepted = {**was, "accepted_warnings": [{"key": was["warnings"][0], "text": "нет нормы", "reason": "норма будет"}]}
    assert tool._new_warnings(accepted, now) == ["принятое предупреждение снова открыто: Операция 1 (PRS_TERMINAL_press): нет нормы"]
    assert tool._new_warnings(accepted, accepted) == []


def _length(recipe: dict[str, Any]) -> None:
    for wire in [*recipe["wires"], *(wire for item in recipe["ops"] for wire in item.get("wires") or ())]:
        wire["length"] = 510


GREEDY: list[tuple[Callable[[dict[str, Any]], Any], str]] = [
    (_length, "длина реза — было Кабель пробный 2x0,5 — 500 мм × 1, жил 2"),
    (lambda r: r["ops"][0]["strip"].update(lenA="25"), "зачистка — операция 1: А 20 · В 20 → А 25 · В 20"),
    (lambda r: r["ops"][1]["tutParts"][0].update(len="30"), f"отрезки — операция 2: {GLUE} 1×25 → {GLUE} 1×30"),
    (lambda r: r["ops"][5].update(tOp="9"), "минуты — операция 6: 16 + 2 → 18 + 2"),
    (lambda r: r["ops"][1]["tutParts"][0].update(count=2), f"комплект — {GLUE}, шт: 60 → 120"),
    (lambda r: r["ops"].pop(9), "операции 10 «Монтаж» (INS_TUT) больше нет"),
    (lambda r: r["ops"].append(op("insTut", "onExtra", "INS_TUT", label="Лишняя", **tube(GLUE))), "новая операция «Монтаж» (INS_TUT)"),
    (lambda r: r["ops"].insert(6, r["ops"].pop(7)), "порядок операций другой"),
    (lambda r: r["ops"][9].update(templateId=IDS["CUT_TUT_short"], opNum="CUT_TUT_short"), "операция 10: карта INS_TUT → CUT_TUT_short"),
    (lambda r: r.update(partQty=61), "партия 60 → 61"),
]


@pytest.mark.parametrize(("change", "words"), GREEDY, ids=[
    "length", "strip", "piece", "minutes", "kit", "gone", "new", "order", "card", "batch"])
def test_a_patch_that_would_change_more_than_it_names_is_held(shop, monkeypatch, change, words):
    issue(shop)
    real = tool.PATCHES["press"]

    def greedy(source: tool.PatchInput) -> tool.Patched:
        result = real(source)
        change(result.recipe)
        return result
    monkeypatch.setattr(tool, "PATCHES", {**tool.PATCHES, "press": greedy})
    held(*patch(shop, "press"), f"лишнее изменение: {words}")


def test_a_fix_the_sheet_does_not_show_is_held_and_a_broken_card_does_not_stop_the_list(shop, monkeypatch):
    issue(shop)
    issue(shop, item="КБ2")

    def silent(source: tool.PatchInput) -> tool.Patched:
        return tool.Patched({**source.recipe, "customerNote": "по образцу"}, (tool.OpChange(0, "операция 1: отметка"),))
    monkeypatch.setattr(tool, "PATCHES", {"press": silent})
    text, code = patch(shop, "press", ONE)
    held(text, code, "исправление не видно в ЭТК")

    def broken(source: tool.PatchInput) -> tool.Patched:
        raise RuntimeError("сломанный рецепт")
    monkeypatch.setattr(tool, "PATCHES", {"press": broken})
    text, code = patch(shop, "press")
    assert code == 0 and text.count("проверка карты упала — RuntimeError: сломанный рецепт") == 2


def test_a_running_task_is_named_and_does_not_stop_the_card(shop):
    card = issue(shop)
    tasks = [SimpleNamespace(number="ПЗ-7", techcard_id=card.id, techcard_revision=1, project="100К.", item="КБ1"),
             SimpleNamespace(number="ПЗ-8", techcard_id=None, techcard_revision=None, project="100к", item="КБ1"),
             SimpleNamespace(number="ПЗ-9", techcard_id=uuid4(), techcard_revision=1, project="100К.", item="КБ1")]
    text, _ = patch(shop, "press", running=tasks)
    assert "· в работе ПЗ-7 (ревизия 1), ПЗ-8: остаётся на своей ревизии — мастеру сказать отдельно" in text and "Изменить: 1" in text


def test_only_issued_cards_of_the_generator_are_touched(shop):
    issue(shop, {**harness(), "mode": "manual"})
    create_project_techcard(CreateProjectTechcardCommand(project="100К.", item_index="КБ5", product_name="Черновик", source_calculation="",
                                                         deadline=None, actor=TECHNOLOGIST, now=T0), shop.techcards())
    assert "выбрано выданных ЭТК: 1 — все\nКасается карт: 0" in patch(shop, "press")[0]


def test_an_old_card_without_the_keys_of_the_generator_is_read_by_place(shop):
    """Built before `opKey`: the table pairs the operations by type, side and place; a patch that needs the key leaves it."""
    recipe = harness()
    for item in recipe["ops"]:
        item.pop("opKey")
    issue(shop, recipe)
    text, _ = patch(shop, "shrink-card")
    assert "Изменить: 1" in text and "heatTut#1" in text and "HEAT_TYT_short → HEAT_TTK_short" in text
    assert "Касается карт: 0" in patch(shop, "press")[0] and "Касается карт: 0" in patch(shop, "mark-places")[0]


# ── Writing ──

def test_two_writers_the_card_changed_after_the_plan_stays_with_its_new_revision(shop, tmp_path):
    issue(shop)
    issue(shop, item="КБ2")
    old = tmp_path / "old.jsonl"

    text, code = patch(shop, "press", tool.Scope.of(["100К"], []), tool.Writing("правила", old),
                       say=lambda line: edit(shop, 2) if line.startswith("Касается карт") else None)  # planned, not yet written

    assert code == 1 and "── 100К. КБ1 · НЕ ЗАПИСАНА: ЭТК 100К. КБ1 изменилась" in text and "Записано: 1 из 2" in text, text
    first, second = stored(shop), stored(shop, "КБ2")
    assert (first.revision, codes(first)[4]) == (2, "PRS_TERMINAL_auto") and [row.reason[:6] for row in journal(shop)] == ["Первая", "Правка"]
    assert (second.revision, codes(second)[4]) == (2, "PRS_TERMINAL_press")
    text, code = roll_back(shop, old, writing=tool.Writing("назад"))  # the file has only the card that was written
    assert code == 0 and "карт в файле 1," in text and "Записано: 1 из 1" in text and stored(shop).revision == 2


def test_a_write_that_fails_leaves_the_card_as_it_was_and_goes_on(shop, tmp_path, monkeypatch):
    issue(shop)
    issue(shop, item="КБ2")
    before = dump(shop)
    text, code = patch(shop, "press", ONE, tool.Writing("правила", tmp_path / "нет папки" / "old.jsonl"))
    assert code == 1 and "КБ1 · НЕ ЗАПИСАНА:" in text and dump(shop) == before  # no old recipe on the disk — no write

    def broken(command, _uow):
        raise RuntimeError("нет места на диске")
    monkeypatch.setattr(tool, "auto_build_project_techcard", broken)
    text, code = patch(shop, "press", tool.Scope.of(["100К."], []), tool.Writing("правила", tmp_path / "old.jsonl"))
    assert code == 1 and text.count("НЕ ЗАПИСАНА: нет места на диске") == 2 and "Записано: 0 из 2" in text and dump(shop) == before


@pytest.mark.parametrize("moment", ["built", "checked"])
def test_two_writers_a_save_between_the_read_and_the_update_wins(shop, tmp_path, monkeypatch, moment):
    """The version was right when the card was read and is not when the row is updated: the last check sees it, and a writer that
    asks for no lock and comes after it — the update matches nothing."""
    issue(shop)
    issue(shop, item="КБ2")
    old = tmp_path / "old.jsonl"

    def saved_by_another() -> None:
        with shop.sessions() as session:
            session.execute(update(ProjectTechcardRow).where(ProjectTechcardRow.item_index == "КБ1").values(version=ProjectTechcardRow.version + 1))
            session.commit()
    if moment == "built":
        after_the_build(monkeypatch, saved_by_another)
    else:
        keep = tool._keep
        monkeypatch.setattr(tool, "_keep", lambda path, line: (keep(path, line), saved_by_another() if '"КБ1"' in line else None))
    text, code = patch(shop, "press", tool.Scope.of(["100К."], []), tool.Writing("правила", old))
    assert code == 1 and "── 100К. КБ1 · НЕ ЗАПИСАНА: карту изменили одновременно с этой записью" in text and "Записано: 1 из 2" in text, text
    assert [(stored(shop, item).revision, codes(stored(shop, item))[4]) for item in ("КБ1", "КБ2")] == [
        (1, "PRS_TERMINAL_auto"), (2, "PRS_TERMINAL_press")]
    assert len(journal(shop)) == 1
    # a line of a card that was not written after all has nothing to return
    text, code = roll_back(shop, old, writing=tool.Writing("назад"))
    assert code == 0 and "Записано: 1 из 1" in text and ("Без изменений: 1 — 100К. КБ1" in text) is (moment == "checked"), text


def test_a_held_card_of_the_scope_makes_the_write_fail_loudly_and_the_others_are_written(shop, tmp_path):
    issue(shop)
    issue(shop, item="КБ2")
    edit(shop, 5)
    text, code = patch(shop, "press", tool.Scope.of(["100К."], []), tool.Writing("правила", tmp_path / "old.jsonl"))
    assert code == 1 and "Записано: 1 из 1\nДержать: 1 — 100К. КБ1" in text
    assert codes(stored(shop))[4] == "PRS_TERMINAL_auto" and codes(stored(shop, "КБ2"))[4] == "PRS_TERMINAL_press"


# ── Rollback ──

def test_the_rollback_file_holds_the_recipe_the_card_had(shop, tmp_path):
    card = issue(shop)
    old = tmp_path / "old.jsonl"
    patch(shop, "press", ONE, tool.Writing("правила", old))
    [entry], torn = tool.read_rollback(old)
    assert torn == ()
    assert [entry[name] for name in ("card_id", "project", "item_index", "revision", "reason")] == [str(card.id), "100К.", "КБ1", 1, "правила"]
    assert entry["inputs"] == harness() and entry["accepted"] == []


PASTED = "Надеть\u2028трубки\u2029на\x85жгут — 1 шт"  # a text pasted from a table


def test_line_separators_inside_a_recipe_do_not_tear_the_rollback_file(shop, tmp_path):
    recipe = harness()
    recipe["ops"][7]["label"] = PASTED
    issue(shop, recipe)
    issue(shop, item="КБ2")
    old = tmp_path / "old.jsonl"
    patch(shop, "press", tool.Scope.of(["100К."], []), tool.Writing("правила", old))
    text = old.read_text(encoding="utf-8")
    assert len(text.splitlines()) == 2 and not {"\u2028", "\u2029", "\x85"} & set(text)
    assert roll_back(shop, old, writing=tool.Writing("назад"))[1] == 0
    assert stored(shop).inputs == recipe and [stored(shop, item).revision for item in ("КБ1", "КБ2")] == [3, 3]
    # a file of another writer that left them as they are is read too
    raw_line = json.dumps(json.loads(text.splitlines()[0]), ensure_ascii=False)
    old.write_text(raw_line + "\n", encoding="utf-8")
    assert "\u2028" in raw_line and tool.read_rollback(old)[0][0]["inputs"] == recipe


def test_a_torn_line_is_named_and_the_other_cards_still_go_back(shop, tmp_path):
    """A full disk or a power cut in the middle of a line: the next card starts on its own line. The command says of the torn
    one only what the card itself shows: not written — nothing to return; written since — look into its journal."""
    for item in ("КБ1", "КБ2", "КБ3", "КБ9"):
        issue(shop, item=item)
    old = tmp_path / "old.jsonl"
    patch(shop, "press", tool.Scope.of([], ["100К. КБ1"]), tool.Writing("правила", old))
    whole = old.read_bytes()
    old.write_bytes(whole + whole.replace("КБ1".encode(), "КБ9".encode())[:400])
    patch(shop, "press", tool.Scope.of([], ["100К. КБ2"]), tool.Writing("правила", old))  # the same file goes on after the tear
    patch(shop, "press", tool.Scope.of([], ["100К. КБ3"]), tool.Writing("правила", old))
    settled = old.read_bytes().rpartition(b'{"format"')[0]
    old.write_bytes(settled)
    text, code = roll_back(shop, old)
    assert code == 0 and "── строка 2 файла отката оборвана (100К. КБ9): карта осталась на ревизии 1, её не записывали — возвращать нечего" in text
    old.write_bytes(settled + b'{"format": 1, "card_id": "' + b'\n' + whole.replace("КБ1".encode(), "КБ3".encode())[:400])  # a copy cut off
    text, code = roll_back(shop, old, writing=tool.Writing("назад"))
    assert "── строка 4 файла отката оборвана, карту по ней не узнать" in text
    assert "── строка 5 файла отката оборвана (100К. КБ3): в откате этой карты нет — сверьте её журнал ревизий" in text, text
    assert "Записано: 2 из 2" in text and code == 1  # КБ3 was written and does not go back: loud
    assert [stored(shop, item).revision for item in ("КБ1", "КБ2", "КБ3", "КБ9")] == [3, 3, 2, 1]


def test_a_card_built_again_since_is_not_rolled_back(shop, tmp_path):
    issue(shop)
    patch(shop, "press", ONE, tool.Writing("правила", tmp_path / "1.jsonl"))
    patch(shop, "mark-places", ONE, tool.Writing("правила", tmp_path / "2.jsonl"))
    before = dump(shop)
    text, code = roll_back(shop, tmp_path / "1.jsonl", writing=tool.Writing("назад"))
    assert code == 1 and "после записи карту пересобирали — рецепт уже другой" in text and dump(shop) == before
    for number in (2, 1):  # the last write first
        assert roll_back(shop, tmp_path / f"{number}.jsonl", writing=tool.Writing("назад"))[1] == 0
    assert stored(shop).inputs == harness()


def test_a_rollback_after_a_reference_change_says_the_document_will_differ(shop, tmp_path):
    issue(shop)
    patch(shop, "press", ONE, tool.Writing("правила", tmp_path / "old.jsonl"))
    change_template(shop, "INS_TUT")
    text, code = roll_back(shop, tmp_path / "old.jsonl")
    assert code == 0 and "не точно таким, каким был: с тех пор менялись справочники, правила или сама карта" in text


def test_a_hand_edit_made_since_the_write_stays_through_the_rollback(shop, tmp_path):
    issue(shop)
    old = tmp_path / "old.jsonl"
    patch(shop, "press", ONE, tool.Writing("правила", old))
    edit(shop, 8)  # another operation: the recipe is still the one written
    text, code = roll_back(shop, old, writing=tool.Writing("назад"))
    back = stored(shop)
    assert code == 0 and "не точно таким, каким был" in text and codes(back)[4] == "PRS_TERMINAL_auto" and back.inputs == harness()
    assert back.document["operations"][7]["card"]["steps"][0]["text"] == "Правка технолога"

    patch(shop, "press", ONE, tool.Writing("правила", tmp_path / "again.jsonl"))
    edit(shop, 5)  # the operation whose card goes back: the edit has nowhere to go
    before = dump(shop)
    text, code = roll_back(shop, tmp_path / "again.jsonl", writing=tool.Writing("назад"))
    assert code == 1 and "! откат не проходит: " in text and dump(shop) == before


NO_CARD = "Кабель 1: карты резки многожильного кабеля с разделкой нет — в ЭТК показана карта резки коаксиального кабеля"


def asked_for_its_card() -> dict[str, Any]:
    """The generator asked for the multicore card before the library had it: the builder warns, and `cable-card` ends that."""
    recipe = harness()
    recipe["ops"][0]["cardWant"] = "CUT_CABLE+2strip"
    return recipe


def test_the_rollback_brings_an_accepted_warning_back_with_its_reason_author_and_date(shop, tmp_path):
    issued = issue(shop, asked_for_its_card(), accept="карту заведём")
    was = next(item for item in issued.document["accepted_warnings"] if item["key"] == NO_CARD)
    assert [was[name] for name in ("reason", "by", "at", "origin")] == ["карту заведём", "Технолог", "2026-12-01T09:00", "server"]
    old, words = tmp_path / "old.jsonl", f"«{NO_CARD}» — причина «карту заведём», Технолог, 01.12.2026"

    text, code = patch(shop, "cable-card", ONE, tool.Writing("правила", old))
    assert code == 0 and f"· вместе с предупреждением уйдёт и его принятие (откат его вернёт): {words}" in text, text
    assert was not in stored(shop).document["accepted_warnings"]

    before = dump(shop)
    text, code = roll_back(shop, old)
    assert code == 0 and f"· вернётся принятое предупреждение: {words}" in text and "снова появится открытое" not in text, text
    assert "документ станет точно таким, каким был" in text and dump(shop) == before

    text, code = roll_back(shop, old, ONE, tool.Writing("назад"))
    back, line = stored(shop), journal(shop)[2]
    assert code == 0 and was in back.document["accepted_warnings"]  # not the command's name and time
    assert comparable_document(back.document) == comparable_document(issued.document) and open_warnings(back.document) == []
    assert f"; откат вернул принятые предупреждения с их автором и датой: {words}" in line.reason and line.diff["accepted"] == [was]


@pytest.mark.parametrize(("name", "change", "named"), [
    ("cable-card", {"key": "Кабель 9: такого предупреждения в карте нет"}, "Кабель 9: такого предупреждения в карте нет"),
    ("cable-card", {"origin": "screen"}, NO_CARD),  # a check of the screen: the server cannot tell it is there again
    ("mark-places", {"reason": "другая причина"}, NO_CARD),  # still accepted in the card, for another reason
], ids=["not-in-the-card", "screen-check", "accepted-otherwise"])
def test_an_acceptance_that_cannot_come_back_as_it_was_holds_the_card_and_is_named(shop, tmp_path, name, change, named):
    issue(shop, asked_for_its_card(), accept="карту заведём")
    old = tmp_path / "old.jsonl"
    patch(shop, name, ONE, tool.Writing("правила", old))
    entry = json.loads(old.read_text(encoding="utf-8"))
    next(item for item in entry["accepted"] if item["key"] == NO_CARD).update(change)
    old.write_text(json.dumps(entry, ensure_ascii=False), encoding="utf-8")
    before = dump(shop)
    text, code = roll_back(shop, old, ONE, tool.Writing("назад"))
    assert code == 1 and f"! откат не проходит: Принятое предупреждение не вернуть таким, каким было: {named}" in text, text
    assert dump(shop) == before


def test_an_acceptance_the_change_left_alone_is_not_restored_again(shop, tmp_path):
    issued = issue(shop, asked_for_its_card(), accept="карту заведём")
    patch(shop, "mark-places", ONE, tool.Writing("правила", tmp_path / "old.jsonl"))
    text, _ = roll_back(shop, tmp_path / "old.jsonl", ONE, tool.Writing("назад"))
    assert "вернётся принятое" not in text and "откат вернул" not in journal(shop)[2].reason
    assert stored(shop).document["accepted_warnings"] == issued.document["accepted_warnings"]


def test_a_rollback_says_which_open_warning_comes_back(shop, tmp_path):
    issue(shop, asked_for_its_card())  # issued with the warning open, as half of the shop's cards are
    patch(shop, "cable-card", ONE, tool.Writing("правила", tmp_path / "old.jsonl"))
    text, code = roll_back(shop, tmp_path / "old.jsonl")
    assert code == 0 and f"· снова появится открытое предупреждение: {NO_CARD}" in text and "точно таким, каким был" in text


def test_the_rollback_takes_one_card_of_the_file_and_names_a_deleted_one(shop, tmp_path):
    issue(shop)
    issue(shop, item="КБ2")
    old = tmp_path / "old.jsonl"
    patch(shop, "press", tool.Scope.of(["100К."], []), tool.Writing("правила", old))
    gone = {**json.loads(old.read_text(encoding="utf-8").splitlines()[0]), "card_id": str(uuid4()), "item_index": "КБ8"}
    with old.open("a", encoding="utf-8", newline="\n") as file:
        file.write(json.dumps(gone, ensure_ascii=False) + "\n")
    text, code = roll_back(shop, old, tool.Scope.of([], ["100К./КБ2"]), tool.Writing("назад"))
    assert code == 0 and "карт в файле 3, выбрано выданных ЭТК: 1 — карта 100К./КБ2" in text and "── 100К. КБ8 · карты больше нет" in text
    assert [stored(shop, item).revision for item in ("КБ1", "КБ2")] == [2, 3] and "Не возвращаются" not in text  # not asked for
    with pytest.raises(tool.RebuildRefused, match="В файле отката нет: 100К. КБ9"):
        roll_back(shop, old, tool.Scope.of([], ["100К. КБ9"]))


def test_a_card_of_the_file_with_nothing_to_go_back_to_is_named_and_the_rollback_fails_loudly(shop, tmp_path):
    """Deleted since, or its ETK is not issued any more: the others go back, the exit code says that not everything did."""
    for item in ("КБ1", "КБ2"):
        issue(shop, item=item)
    old = tmp_path / "old.jsonl"
    patch(shop, "press", tool.Scope.of(["100К."], []), tool.Writing("правила", old))
    gone = {**json.loads(old.read_text(encoding="utf-8").splitlines()[0]), "card_id": str(uuid4()), "item_index": "КБ8"}
    with old.open("a", encoding="utf-8", newline="\n") as file:
        file.write(json.dumps(gone, ensure_ascii=False) + "\n")
    with shop.sessions() as session:
        session.execute(update(ProjectTechcardRow).where(ProjectTechcardRow.item_index == "КБ2").values(status=TechcardStatus.DRAFT.value))
        session.commit()
    named = ("── 100К. КБ2 · ЭТК сейчас не выдана — прежний рецепт возвращать некуда", "── 100К. КБ8 · карты больше нет — прежний рецепт возвращать некуда")

    text, code = roll_back(shop, old)
    assert code == 0 and all(line in text for line in named) and "Не возвращаются: 100К. КБ2, 100К. КБ8" in text, text
    text, code = roll_back(shop, old, writing=tool.Writing("назад"))
    assert code == 1 and all(line in text for line in named) and "Записано: 1 из 1" in text and text.endswith("Не возвращаются: 100К. КБ2, 100К. КБ8")
    assert [stored(shop, item).revision for item in ("КБ1", "КБ2")] == [3, 2]
    text, code = roll_back(shop, old, tool.Scope.of([], ["100К. КБ8"]), tool.Writing("назад"))  # it is in the file: no «В файле отката нет»
    assert code == 1 and "выбрано выданных ЭТК: 0 — карта 100К. КБ8" in text and text.endswith("Не возвращаются: 100К. КБ8")


@pytest.mark.parametrize("text", [
    "", "не json", "[]", '{"format": 1}', '{"format": 2, "card_id": "1", "written": "2", "inputs": {}, "accepted": []}',
    '{"format": 1, "card_id": "1", "written": "2", "inputs": {}}',  # without the acceptances a rollback would lose them silently
])
def test_another_file_is_not_a_rollback_file(tmp_path, text):
    path = tmp_path / "old.jsonl"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(tool.RebuildRefused):
        tool.read_rollback(path)
    with pytest.raises(tool.RebuildRefused, match="не прочитан"):
        tool.read_rollback(tmp_path / "нет.jsonl")


# ── Replay: the form of the generator again ──

def replay(shop, answer: Callable[[dict[str, Any]], dict[str, Any]], scope: tool.Scope = tool.Scope(),
           writing: tool.Writing | None = None, *, from_recipe: bool = False, asked: list[dict[str, Any]] | None = None) -> Run:
    """The form in Node.js answers with `answer(the card's recipe)` — a config, or the whole result."""
    def generator(payload: dict[str, Any]) -> dict[str, Any]:
        if asked is not None:
            asked.append(payload)
        items = []
        for item in payload["items"]:
            result = answer(deepcopy(item["document"]["build_config"]))
            result = result if "config" in result else {"config": result}
            items.append({"key": item["key"], "from": "form", "error": "", "lost": [], "warnings": [], "outside": [], "dropped": [], **result})
        return {"items": items}
    out: list[str] = []
    code = tool.run_replay(opened(shop), generator, scope, writing, from_recipe=from_recipe, say=out.append)
    return "\n".join(out), code


def rebuilt(change: Callable[[dict[str, Any]], Any] = lambda r: None) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """The form gives the recipe it was opened from, but for `change`."""
    def answer(_enriched: dict[str, Any]) -> dict[str, Any]:
        recipe = with_form(harness())
        change(recipe)
        return recipe
    return answer


def test_a_replay_that_gives_the_same_card_writes_nothing(shop, tmp_path):
    issue(shop, {**with_form(harness()), "materialsSheet": False})  # a flag the form does not write any more
    before = dump(shop)
    asked: list[dict[str, Any]] = []
    text, code = replay(shop, rebuilt(lambda r: r["gen_state"]["S"].update(note="снимок формы другой")), ONE,
                        tool.Writing("правила", tmp_path / "old.jsonl"), asked=asked)
    assert code == 0 and "Без изменений: 1 — 100К. КБ1" in text and dump(shop) == before and not (tmp_path / "old.jsonl").exists()
    assert "те же: 1 из 1" in text
    [payload] = asked  # what the form is opened with: its references and the kit of the card
    assert payload["mode"] == "rebuild" and {"templates", "op", "ter", "coax", "kab_coax", "mat", "coax_cards"} <= payload["refs"].keys()
    [item] = payload["items"]
    assert item["item_index"] == "КБ1" and [row["art"] for row in item["bom"]["components"]] == [part.article for part in KIT]

    # a value the form adds and the sheet does not show is said, not issued as a new revision of the same sheet
    text, code = replay(shop, rebuilt(lambda r: r.update(customerNote="по образцу")), ONE, tool.Writing("правила", tmp_path / "old.jsonl"))
    assert code == 0 and "── 100К. КБ1 · лист тот же, ревизия не нужна; в рецепте: customerNote: — → по образцу" in text
    assert "Записано: 0 из 0" in text and "Без изменений: 1 — 100К. КБ1" in text and dump(shop) == before


def glue(shop, low: str) -> TechOperationRecord:
    """A row of «Термоусадка» with the name of the tube of the harness; two of them — a duplicate of an older base."""
    record = TechOperationRecord(
        id=uuid4(), tab=TechOperationTab.HEAT_SHRINK, display_text=GLUE, normalized_search=GLUE.casefold(), source_sheet="БД.МАТ", sort_key=low,
        fields={"Наименование": GLUE, "Группа": "ТТК", LOWER: low, UPPER: "140", KIND: "оптимальная", DOCUMENT: "Паспорт"})
    with shop.references() as uow:
        uow.tech_operations.save(record)
        uow.commit()
    return record


def shrink(card: ProjectTechcard) -> Any:
    return next(item for item in card.document["operations"] if item.get("opKey") == "heatHs")["fields"]["shrinkRequirements"]


@pytest.mark.parametrize("lows", [("115", "115"), ("115", "120")])
@pytest.mark.parametrize("shelve", [0, 1])
def test_a_rebuild_of_an_issued_card_reads_the_tubes_it_was_built_from(shop, tmp_path, lows, shelve):
    """REF-W15: one of two duplicates is in the archive — a replay has nothing to change, and a patch carries only its own change."""
    both = [glue(shop, low) for low in lows]
    issued = issue(shop, with_form(harness()))
    before = shrink(issued)
    assert before[0]["status"] == ("resolved" if lows[0] == lows[1] else "review")  # the card was built from both
    set_record_archived(RecordArchiveCommand(record_id=both[shelve].id, reason="дубль", actor=TECHNOLOGIST, now=NOW, archive=True), shop.references())
    run_refresh(shop.sessions, now=NOW)

    text, code = replay(shop, rebuilt(), ONE, tool.Writing("правила", tmp_path / "old.jsonl"))
    assert code == 0 and "Без изменений: 1 — 100К. КБ1" in text and "Записано: 0 из 0" in text, text
    assert len(journal(shop)) == 1 and stored(shop).document == issued.document

    text, code = patch(shop, "press", ONE, tool.Writing("оснастка", tmp_path / "press.jsonl"))
    assert code == 0 and "Записано: 1 из 1" in text, text
    assert shrink(stored(shop)) == before and "усадк" not in journal(shop)[1].reason
    assert roll_back(shop, tmp_path / "press.jsonl", writing=tool.Writing("назад"))[1] == 0
    assert comparable_document(stored(shop).document) == comparable_document(issued.document)

    # only a card built new leaves the archived one out
    fresh = with_technology(harness(), shop.references)[0]
    requirement = next(item for item in fresh["ops"] if item["opKey"] == "heatHs")["shrinkRequirements"][0]
    assert requirement["reference_id"] == str(both[1 - shelve].id)


def test_the_form_gets_archived_rows_after_the_active_ones_and_marked(shop):
    def row(tab: TechOperationTab, article: str, **fields: str) -> TechOperationRecord:
        return TechOperationRecord(id=uuid4(), tab=tab, display_text=article, normalized_search=article.casefold(), source_sheet="",
                                   sort_key=article, fields={"Артикул": article, **fields})
    def connector(pin: str, archived: bool) -> TechOperationRecord:
        made = row(TechOperationTab.COAX, "КО-1", coaxArticle="КО-1", coaxWire="RG316", coaxPinType=pin, **{"Провод": "RG316"})
        (rows if archived else active).append(made)
        return made
    active: list[TechOperationRecord] = []
    rows = [row(TechOperationTab.TERMINAL, "ПР-А", terArticle="ПР-А"), row(TechOperationTab.TERMINAL, "ПР-Б", terArticle="ПР-Б"),
            row(TechOperationTab.MATERIAL, "ЛН-А", Наименование="Припой А"), row(TechOperationTab.MATERIAL, "ЛН-Б", Наименование="Припой Б")]
    connector("пайка", False), connector("обжим", True)
    with shop.references() as uow:
        for item in (*active, *rows):
            uow.tech_operations.save(item)
        uow.commit()
    for item in (rows[0], rows[2], rows[4]):
        set_record_archived(RecordArchiveCommand(record_id=item.id, reason="дубль", actor=TECHNOLOGIST, now=T0, archive=True), shop.references())
    refs = tool.form_references(opened(shop))
    assert [(item["fields"]["terArticle"], item.get("archived", False)) for item in refs["ter"]] == [("ПР-Б", False), ("ПР-А", True)]
    assert [[item["Наименование"] for item in refs[name]] for name in ("mat", "mat_archived")] == [["Припой Б"], ["Припой А"]]
    # the form would take the row that has the contact type; an archived one never wins over an active one of the same key
    assert [item["coaxPinType"] for item in refs["coax"]] == ["пайка"]


def test_a_replay_with_other_names_and_minutes_is_written_and_rolled_back(shop, tmp_path):
    recipe = {**with_form(harness()), FORM_WARNINGS_KEY: [], WORDING_KEY: 1}
    issued = issue(shop, recipe)
    old = tmp_path / "old.jsonl"
    text, code = replay(shop, rebuilt(lambda r: r["ops"][7].update(tOp="4", label="Надеть трубки: ТТК — 1 шт")), ONE, tool.Writing("правила", old))
    assert code == 0 and "3 + 2 → 4 + 2" in text and "минуты на партию 60: 78 + подготовка 79 → 79 + подготовка 79" in text, text
    assert "те же: 1 из 1" in text
    assert journal(shop)[1].reason == "правила: пересобрана генератором; на листе изменилось: операция 8 — норма времени; минуты в схеме ПФ"
    assert [item["field"] for item in journal(shop)[1].diff["changes"]] == ["Норма времени", "Изменены параметры сборки: схема ПФ"]
    changed = stored(shop).inputs
    assert changed["ops"][7]["tOp"] == "4" and (changed[FORM_WARNINGS_KEY], changed[WORDING_KEY]) == ([], 1)  # stored beside the recipe: kept
    assert roll_back(shop, old, writing=tool.Writing("назад"))[1] == 0
    assert stored(shop).inputs == recipe and comparable_document(stored(shop).document) == comparable_document(issued.document)


def test_a_new_warning_of_the_form_holds_a_card_that_records_them_and_is_only_said_of_an_older_one(shop):
    """The screen writes its own warnings into the ETK since 21.12 (`etkWording` marks the card); before that nobody can tell
    whether the technologist saw one."""
    was, new = "• Провод вне диапазона терминала А1", "Гильза не выбрана"
    changed = rebuilt(lambda r: r["ops"][7].update(tOp="4"))
    issue(shop, {**with_form(harness()), WORDING_KEY: 1, FORM_WARNINGS_KEY: [was]})
    assert was in stored(shop).document["warnings"]
    text, code = replay(shop, lambda config: {"config": changed(config), "warnings": [was, new]})
    held(text, code, "новое предупреждение формы: Гильза не выбрана")
    assert was not in text  # the issued card has it already
    text, _ = replay(shop, lambda config: {"config": changed(config), "warnings": [was]})
    assert "Изменить: 1" in text and "предупрежд" not in text.lower().partition("== итог")[0]
    text, _ = replay(shop, changed)  # the form does not give it any more: neither will the ETK
    assert "Изменить: 1" in text and "Предупреждения сборки" in text

    issue(shop, with_form(harness()), item="КБ2")
    text, _ = replay(shop, lambda config: {"config": changed(config), "warnings": [new]}, tool.Scope.of([], ["100К. КБ2"]))
    assert "Изменить: 1" in text and "· форма предупреждает, в выданной ЭТК этого нет: Гильза не выбрана" in text


def test_an_accepted_warning_of_the_wiring_stays_with_its_reason_through_a_written_replay(shop, tmp_path):
    """«Провод не подключён», «Двойной обжим с одним проводом» (#1812): the generator names them in a replay as the screen wrote them
    (tcGenRebuild.test.ts), so the card keeps the lines, their acceptance and who gave it."""
    said = ["Провод не подключён: № 1.2 МГТФ 0,12 — на схеме нет контакта ни на одном разъёме",
            "Двойной обжим с одним проводом: А1 (XHP-2), контакт 1 — подключите второй провод или снимите двойной обжим"]
    issued = issue(shop, {**with_form(harness()), WORDING_KEY: 1, FORM_WARNINGS_KEY: said}, accept="опытный образец")
    was = [item for item in issued.document["accepted_warnings"] if item["key"] in said]
    assert [item["key"] for item in was] == said
    changed = rebuilt(lambda r: r["ops"][7].update(tOp="4"))
    text, code = replay(shop, lambda config: {"config": changed(config), "warnings": said}, ONE, tool.Writing("правила", tmp_path / "old.jsonl"))
    assert code == 0 and "принятие" not in text, text
    card = stored(shop)
    assert card.revision == issued.revision + 1 and card.inputs[FORM_WARNINGS_KEY] == said
    assert [line for line in card.document["warnings"] if line in said] == said
    assert [item for item in card.document["accepted_warnings"] if item["key"] in said] == was

    # A card issued before the check: the replay names the fault and leaves it to the technologist.
    issue(shop, {**with_form(harness()), WORDING_KEY: 1}, item="КБ2")
    text, _code = replay(shop, lambda config: {"config": changed(config), "warnings": said[:1]}, tool.Scope.of([], ["100К. КБ2"]))
    assert "Держать: 1 — 100К. КБ2" in text and f"новое предупреждение формы: {said[0]}" in text, text


def test_a_replay_of_a_card_that_waits_for_the_refresh_is_held(shop):
    issue(shop, with_form(harness()))
    change_template(shop, "INS_TUT")
    held(*replay(shop, rebuilt(lambda r: r["ops"][7].update(tOp="4"))),
         "карта ещё не обновлена по справочникам и правилам сборки (Безопасность) — сначала etk_refresh")
    run_refresh(shop.sessions, now=NOW, everything=True)
    assert "Изменить: 1" in replay(shop, rebuilt(lambda r: r["ops"][7].update(tOp="4")))[0]


def test_a_new_or_a_reopened_warning_of_the_rebuilt_card_holds_a_replay(shop, monkeypatch):
    real = application.build_etk

    def build(config, *args, **kwargs):
        built, ops = real(config, *args, **kwargs), config["ops"]
        said = [f"Операция 5 ({ops[4]['opNum']}): нет нормы обжима", *(["Операция 8: лишняя трубка"] if ops[7]["tOp"] == "4" else [])]
        return {**built, "warnings": [*built["warnings"], *said]}
    monkeypatch.setattr(application, "build_etk", build)
    monkeypatch.setattr(etk_derive, "build_etk", build)
    issue(shop, with_form(harness()), accept="норма будет")
    held(*replay(shop, rebuilt(lambda r: r["ops"][7].update(tOp="4"))), "новое предупреждение: Операция 8: лишняя трубка")
    press = PLANNED["press"][1]
    held(*replay(shop, rebuilt(lambda r: r["ops"][4].update(press))),
         "принятое предупреждение снова открыто: Операция 5 (PRS_TERMINAL_press): нет нормы обжима")


def test_the_journal_line_names_what_is_on_the_sheet_and_stays_short():
    ops = [{"code": "INS_TUT", "side": f"k{index}"} for index in range(6)]
    steps = [{"operation_key": operation_key(item), "label": "Операция", "field": field} for item in ops for field in ("Ход операции", "ОТК")]
    card = [{"operation_key": "", "label": "Карта", "field": field} for field in
            ("Предупреждения сборки", "Изменены параметры сборки: схема ПФ", "Изменены параметры сборки: наименование")]
    taken = [{"operation_key": "", "label": "Принято как есть", "field": "Нет нормы"}]
    assert tool._on_sheet([*card, *taken, *steps[:2]], {"operations": ops}) == (
        "предупреждения сборки, минуты в схеме ПФ; операция 1 — ход операции, ОТК")
    assert tool._on_sheet(steps, {"operations": ops}).endswith("; операция 4 — ход операции, ОТК и ещё 2")
    plan = tool.Plan(SimpleNamespace(), tool.CHANGE, said="х" * 5000)
    assert len(tool._journal(plan, "правила")) == 2000  # a longer reason could not be edited in the ТД window


@pytest.mark.parametrize(("change", "what"), [
    (_length, "длины реза"), (GREEDY[1][0], "зачистки"), (GREEDY[2][0], "отрезки"), (GREEDY[4][0], "отрезки, комплект"),
    (lambda r: r["ops"].pop(9), "операции"), (lambda r: r.update(partQty=61), "комплект, партия 60 → 61"),
], ids=["length", "strip", "piece", "kit", "operation", "batch"])
def test_a_replay_never_moves_an_operation_a_length_a_strip_or_the_kit_by_itself(shop, tmp_path, change, what):
    issue(shop, with_form(harness()))
    before = dump(shop)
    text, code = replay(shop, rebuilt(change), ONE, tool.Writing("правила", tmp_path / "old.jsonl"))
    assert code == 1 and any(line.startswith("  ! без решения технолога изменились: ") and what in line for line in text.splitlines()), text
    assert dump(shop) == before


@pytest.mark.parametrize(("change", "result", "why"), [
    (lambda r: None, {"lost": ["операция «Герметизация»"]}, "не вернулось из выданной ЭТК: операция «Герметизация»"),
    (lambda r: None, {"outside": ["ПР-К"]}, "состав КБ вне операций: ПР-К"),
    (lambda r: r.pop("customerNote"), {}, "потеряно из рецепта: customerNote: по образцу → —"),
], ids=["lost", "outside", "value"])
def test_a_form_that_does_not_come_back_whole_is_held(shop, change, result, why):
    issue(shop, {**with_form(harness()), "customerNote": "по образцу"})
    answer = rebuilt(lambda r: (r.update(customerNote="по образцу"), change(r)))
    held(*replay(shop, lambda config: {"config": answer(config), **result}), why)


# ── A time typed by hand ──

CRIMP = 4  # its place in the harness, from 0
RETYPE = "; откройте карту в генераторе: введите время заново или сохраните с нормой"


def lost(what: str) -> str:
    """The whole reason of the hold when the typed time of the crimp goes."""
    return f"  ! снимается введённое время: операция 5 «Опрессовка терминалов Б1», {what}{RETYPE}\n"


def crimped(change: Callable[[dict[str, Any]], Any] = lambda r: None) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """What the form gives back without the typed time: the norm of БД.ОП for the same operation."""
    return rebuilt(lambda r: (r["ops"][CRIMP].update(label="Опрессовка терминалов Б1"), change(r)))


def by_hand(recipe: dict[str, Any], *, key: str = "", **time: str) -> dict[str, Any]:
    """The recipe with a time typed for the crimp in the form; `key` — of the entry, when it is not the operation's own."""
    op, typed = recipe["ops"][CRIMP], {"tPrep": "77", "tOp": "9", "tMachine": "3", **time}
    op.update(typed, label="Опрессовка терминалов Б1")
    recipe["gen_state"]["S"]["times"][key or op["opKey"]] = {"tmpl": op["templateId"], **typed, "fp": "отпечаток"}
    return recipe


def test_a_replay_that_would_drop_a_typed_time_is_held_and_says_which_and_how_much(shop, tmp_path):
    issue(shop, by_hand(with_form(harness())))
    before, note = dump(shop), "«Опрессовка терминалов Б1»: изменились разъём, терминал или число — введённое время снято"
    answer = crimped()
    text, code = replay(shop, lambda config: {"config": answer(config), "dropped": [note]})
    held(text, code, "снимается введённое время")
    assert lost("минуты 18 + 1,28 → 12 + 30") in text and text.count("  ! ") == 1, text  # nothing else holds it
    assert f"  · введённое время: {note}" in text  # why the form dropped the time
    text, code = replay(shop, answer, ONE, tool.Writing("правила", tmp_path / "old.jsonl"))
    assert code == 1 and "Записано: 0 из 0\nДержать: 1 — 100К. КБ1" in text, text
    assert dump(shop) == before and not (tmp_path / "old.jsonl").exists()


def test_a_typed_time_the_form_brings_back_does_not_hold_the_card(shop, tmp_path):
    issue(shop, by_hand(with_form(harness())))
    assert "Без изменений: 1" in replay(shop, rebuilt(by_hand))[0]
    changed = rebuilt(lambda r: (by_hand(r, tPrep="77,0"), r["ops"][7].update(tOp="4")))  # a number written otherwise is the same time
    text, code = replay(shop, changed, ONE, tool.Writing("правила", tmp_path / "old.jsonl"))
    assert code == 0 and "Записано: 1 из 1" in text and "введённое время" not in text, text


PREP, EACH, MACHINE = NORMS["PRS_TERMINAL_auto"]


@pytest.mark.parametrize(("typed", "what"), [
    ({"tMachine": "5"}, "машинное 5 → 3 с"),
    ({"tMachine": "5", "tOp": "9"}, "минуты 18 + 30 → 12 + 30, машинное 5 → 3 с"),
    # The sheet does not move today, but the next change of the norm would take the operation along.
    ({}, "введённое равно норме БД.ОП"),
], ids=["machine", "machine-and-minutes", "the-norm"])
def test_the_reason_shows_what_of_the_time_differs(shop, typed, what):
    """The minutes of the sheet hold neither the machine's time nor the fact that a person typed the norm."""
    issue(shop, by_hand(with_form(harness()), **{"tPrep": PREP, "tOp": EACH, "tMachine": MACHINE, **typed}))
    text, code = replay(shop, crimped())
    held(text, code, "снимается введённое время")
    assert lost(what) in text, text


def test_a_time_the_minutes_do_not_show_is_shown_in_seconds():
    """A cut is counted by the speed of the machine: its time per piece may move and the minutes stay."""
    def recipe(time: str, **times: Any) -> dict[str, Any]:
        return with_form(recipe_of([op("cutWire", "cutWire", "CUT_WIRE_auto", tOp=time, label="Резка")], [RED]), times=times)
    row = tool.OpRow("cutWire", "CUT_WIRE_auto", "Резка", "", "", Decimal(4), Decimal(3))
    table = tool.Sheet((row,), (), "", {}, (), "")
    typed = recipe("7", cutWire={"tmpl": IDS["CUT_WIRE_auto"], "tPrep": "180", "tOp": "7", "tMachine": "3"})
    assert tool._dropped_times(typed, recipe("3"), table, table) == (
        [f"снимается введённое время: операция 1 «Резка», на штуку 7 → 3 с{RETYPE}"], [])


def test_several_typed_times_are_one_reason(shop):
    recipe = by_hand(with_form(harness()))
    mount = recipe["ops"][CRIMP + 1]
    mount.update(tPrep="60", label="Монтаж Б1")
    recipe["gen_state"]["S"]["times"][mount["opKey"]] = {"tmpl": mount["templateId"], **{name: mount[name] for name in ("tPrep", "tOp", "tMachine")}}
    issue(shop, recipe)
    text, _ = replay(shop, crimped(lambda r: r["ops"][CRIMP + 1].update(label="Монтаж Б1")))
    assert lost("минуты 18 + 1,28 → 12 + 30; операция 6 «Монтаж Б1», минуты 16 + 1 → 16 + 2") in text and text.count("  ! ") == 1, text


def test_the_typed_time_of_an_operation_the_sheet_leaves_out_is_only_said(shop):
    """«Контроль КСВН: не проверять»: the recipe keeps the operation, the ETK has none — nobody works by its time."""
    def checked(recipe: dict[str, Any], prep: str) -> dict[str, Any]:
        recipe["coax"] = {"vswrControl": {"mode": "none"}}
        recipe["ops"].append(op("coaxVswr", "coaxVswr", "SEAL", label="Контроль КСВН", tPrep=prep))
        return recipe
    recipe = checked(with_form(harness()), "77")
    recipe["gen_state"]["S"]["times"]["coaxVswr"] = {"tmpl": IDS["SEAL"], "tPrep": "77", "tOp": "1", "tMachine": "0"}
    issue(shop, recipe)
    assert len(stored(shop).document["operations"]) == len(recipe["ops"]) - 1
    text, _ = replay(shop, rebuilt(lambda r: (checked(r, "60"), r["ops"][7].update(tOp="4"))))
    assert "Изменить: 1" in text and "  · введённое время снимается у операции, которой на листе нет: «Контроль КСВН»\n" in text, text


def test_the_time_of_a_group_of_ends_is_the_typed_time_of_its_first_end(shop):
    """«Опрессовка А1–А2 × 2» works by the time typed for А1 before the ends were put together (`tmplFrom`)."""
    def grouped(recipe: dict[str, Any]) -> dict[str, Any]:
        recipe["ops"][CRIMP]["opKey"] = "prsTermA1G"
        return recipe
    issue(shop, by_hand(grouped(with_form(harness())), key="prsTermA1"))
    assert lost("минуты 18 + 1,28 → 12 + 30") in replay(shop, crimped(grouped))[0]
    assert "Без изменений: 1" in replay(shop, rebuilt(lambda r: by_hand(grouped(r), key="prsTermA1")))[0]


def test_a_leftover_of_the_form_the_sheet_never_worked_by_is_only_said(shop):
    leftovers = {"prsTermA1": {"tmpl": "другая карта", "tPrep": "77", "tOp": "9", "tMachine": "3"},
                 "twist1": {"tmpl": IDS["PRS_TERMINAL_auto"], "tPrep": "77", "tOp": "9", "tMachine": "3"}}
    issue(shop, with_form(harness(), times=leftovers))
    answer = rebuilt(lambda r: r["ops"][7].update(tOp="4"))
    text, _ = replay(shop, lambda config: {"config": answer(config), "dropped": ["«twist1»: операции больше нет — введённое время снято"]})
    assert "Изменить: 1" in text and "снимается" not in text and "· введённое время: «twist1»: операции больше нет" in text


def test_a_typed_time_is_named_when_its_operation_goes_or_the_card_does_not_build(shop):
    card = issue(shop, by_hand(with_form(harness())))
    text = replay(shop, rebuilt(lambda r: r["ops"].pop(CRIMP)))[0]
    assert lost("минуты 18 + 1,28 — операции больше нет") in text, text
    save_project_route(SaveTechcardRouteCommand(
        card_id=card.id, expected_version=card.version, actor=TECHNOLOGIST, now=T0,
        route={"blocks": [{"key": "all", "name": "Сборка", "ops": list(range(1, 12)), "final": True}], "edges": []}), shop.techcards())
    text = replay(shop, crimped(lambda r: r["ops"].pop(9)))[0]
    assert "  ! не собирается заново: " in text and lost("подготовка 77 → 1800 с, на штуку 9 → 6 с") in text, text


def test_what_the_server_writes_on_every_build_is_never_called_lost():
    """The form does not send these keys back, the next build writes them again: a new one missing here would hold every card."""
    keys = json.loads((DATA.parents[1] / "frontend" / "src" / "genEnrichedKeys.json").read_text(encoding="utf-8"))
    assert {*keys["top"], *keys["op"], *keys["coax"], *keys["coaxEnd"]} <= tool._NOT_RECIPE
    assert set(keys["opMachine"]) - {"model"} <= tool._NOT_RECIPE | tool._MACHINE_WORDS  # another machine is a change
    assert keys["opWhenBuildHasNone"] == ["shrinkMaterials"] and not tool._lost(("ops.heatHs.shrinkMaterials", [{"art": TUBE}], None))
    assert tool._lost(("coax.vswrControl.reason", "по КД", None)) and not tool._lost(("coax.cableCard", None, "RG-316"))


def test_a_form_that_does_not_open_and_a_card_without_its_kit_are_held(shop):
    issue(shop, with_form(harness()))
    text, code = replay(shop, lambda _config: {"config": None, "error": "разъём не выбран", "warnings": ["Нет распиновки", "Нет распиновки"]})
    held(text, code, "форма не собирается: разъём не выбран")
    assert "· форма предупреждает, в выданной ЭТК этого нет: Нет распиновки ×2" in text
    assert "Меняются: 100К. КБ1 (не собирается)" in text

    issue(shop, with_form(harness()), project="200К.", components=None)
    text, _ = replay(shop, rebuilt(), tool.Scope.of(["200К."], []))
    assert "! состав КБ не найден — форме не из чего открыться" in text


def test_a_replay_that_does_not_build_still_says_what_would_change(shop):
    card = issue(shop, with_form(harness()))
    save_project_route(SaveTechcardRouteCommand(
        card_id=card.id, expected_version=card.version, actor=TECHNOLOGIST, now=T0,
        route={"blocks": [{"key": "all", "name": "Сборка", "ops": list(range(1, 12)), "final": True}], "edges": []}), shop.techcards())
    text, code = replay(shop, rebuilt(lambda r: r["ops"].pop(9)))
    held(text, code, "не собирается заново: ")
    assert "── 100К. КБ1" in text and "INS_TUT — убрана" in text and "Меняются: 100К. КБ1 (операции)" in text


NODE_ENTRY = """import { existsSync, readFileSync } from "node:fs";
import { registerHooks } from "node:module";
registerHooks({
  resolve: (name, context, next) => next(name.startsWith(".") && !existsSync(new URL(name, context.parentURL)) ? `${name}.ts` : name, context),
  load: (url, context, next) => url.endsWith(".json")
    ? { format: "module", shortCircuit: true, source: `export default ${readFileSync(new URL(url), "utf8")}` } : next(url, context),
});
await import(%s);
"""


@pytest.fixture()
def node(tmp_path) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """The generator the way the server runs it — a Node process, JSON both ways — but from the TypeScript entry itself: Node
    strips the types, so there is no bundle to be stale and no node_modules to be missing in the backend job of CI."""
    if not (os.getenv("ERP_NODE") or shutil.which("node")):
        assert not os.getenv("CI"), "в CI есть Node.js: без него стык Python → Node остался бы непроверенным"
        pytest.skip("нет Node.js")
    script = tmp_path / "entry.mjs"
    script.write_text(NODE_ENTRY % json.dumps((DATA.parents[1] / "frontend" / "src" / "tcGenBatchCli.ts").as_uri()), encoding="utf-8")
    return techcards_all.node_generator(script)


WIRE_KIT = (KitComponent(RED["art"], type="Провод", name=RED["name"], per_unit=Decimal("0.3")),
            KitComponent("ПР-Т", type="Терминал", name="Контакт пробный", per_unit=Decimal(2)),
            KitComponent("ПР-2F", type="Соед", name="Розетка пробная", per_unit=Decimal(2)))


def generated(shop, node) -> dict[str, Any]:
    """The recipe the generator makes of a wire with a connector at each end."""
    assembly = KitAssembly("КБ1", "Жгут пробный 300мм", Decimal(60), WIRE_KIT, calc_ops=())
    kitset = Kitset(project="100К.", customer="", calc_source="", assemblies=(assembly,), updated_at=T0, updated_by="т", created_at=T0)
    asked = opened(shop)
    [made] = node({"refs": tool.form_references(asked), "items": [{"key": "1", "bom": tool.form_bom(asked, None)(kitset, assembly)}]})["items"]
    assert [item["opKey"] for item in made["config"]["ops"]] == ["cutWire", "prsTermA1", "insTermA1", "prsTermB1", "insTermB1"]
    return made["config"]


def test_the_real_generator_in_node_answers_the_command(shop, node):
    """Nothing is faked between Python and the form: `mode: "rebuild"` reaches it, a payload without a mode still generates."""
    made = generated(shop, node)
    answers: list[dict[str, Any]] = []

    def ask(payload: dict[str, Any]) -> dict[str, Any]:
        answers.append(node(payload))
        return answers[-1]
    issue(shop, made, components=WIRE_KIT)
    out: list[str] = []
    assert tool.run_replay(opened(shop), ask, ONE, from_recipe=True, say=out.append) == 0
    text = "\n".join(out)
    assert "· форма восстановлена по сборке" in text and "те же: 1 из 1" in text and "проверка карты упала" not in text, text
    assert "снимается введённое время" not in text  # no saved form — which times were typed nobody can tell, so none is lost
    [restored] = answers[0]["items"]
    assert restored["error"] == "" and restored["config"]["ops"] == made["ops"]

    # a card with a saved form: what the form has just sent
    issue(shop, {**restored["config"], "assemblyIndex": "КБ2"}, item="КБ2", components=WIRE_KIT)
    out.clear()
    assert tool.run_replay(opened(shop), ask, tool.Scope.of([], ["100К. КБ2"]), say=out.append) == 0
    assert "Без изменений: 1 — 100К. КБ2" in "\n".join(out) and answers[1]["items"][0]["from"] == "form", "\n".join(out)


@pytest.mark.parametrize("place", ["а", "я"], ids=["архивная первой в базе", "архивная последней"])
def test_a_generated_card_takes_the_live_row_of_an_article_that_an_archived_one_has_too(shop, node, place):
    """The duplicate «ПР-Т» went to the archive and its article into the row that stays, as the BAG one (coordinator 24.12.2026). The form takes the first row of an
    article: wherever the base has the archived one, the card is the one it would be without it — the cut length with the L+ of the live row among its numbers."""
    def terminal(place: str, reel: str, bag: str, strip: str, step: str, plus: str, minus: str) -> TechOperationRecord:
        return TechOperationRecord(id=uuid4(), tab=TechOperationTab.TERMINAL, display_text=reel, normalized_search=reel.casefold(), source_sheet="", sort_key=place, fields={
            "terArticle": reel, "terArticleBag": bag, "terStrip": strip, "terStep": step, "terLPlus": plus, "terLMinus": minus})
    components = (KitComponent(RED["art"], type="Провод", name=RED["name"], per_unit=Decimal("0.3")), KitComponent("ПР-Т", type="Терминал", name="Контакт пробный", per_unit=Decimal(2)),
                  KitComponent("ПР-2F", type="Соед", name="Розетка пробная", per_unit=Decimal(2)))
    assembly = KitAssembly("КБ1", "Жгут пробный 300мм", Decimal(60), components, calc_ops=())
    kitset = Kitset(project="100К.", customer="", calc_source="", assemblies=(assembly,), updated_at=T0, updated_by="т", created_at=T0)

    def generated() -> list[dict[str, Any]]:
        """The batch («все ЭТК разом») and the rebuild: the row the form finds, the card it builds."""
        found = []
        for refs in (techcards_all.generator_refs(shop.techcards, shop.references), tool.form_references(opened(shop))):
            row = next(item["fields"] for item in refs["ter"] if "ПР-Т" in (item["fields"]["terArticle"], item["fields"]["terArticleBag"]))
            [made] = node({"refs": refs, "items": [{"key": "1", "bom": tool.form_bom(opened(shop), None)(kitset, assembly)}]})["items"]
            found.append({**{name: row[name] for name in ("terStrip", "terStep", "terLPlus", "terLMinus")}, "card": made["config"], "error": made["error"]})
        return found
    plant(shop.sessions, terminal("м", "ПР-КАТУШКА", "ПР-Т", "3,1", "2,50", "11", "12"))
    alone = generated()
    assert [item["error"] for item in alone] == ["", ""] and {wire["length"] for wire in alone[0]["card"]["wires"]} == {300 + 11 + 11}
    plant(shop.sessions, terminal(place, "ПР-Т", "", "9,9", "9,99", "99", "98"), archived="дубль")
    assert generated() == alone


def test_a_generated_card_takes_the_live_row_beside_its_archived_twin_with_another_dash(shop, node):
    """«SCZH–003T-P0.5» went to the archive for «SCZH-003T-P0.5» (0286): one key, two articles, and the kit writes a third way. The batch marks the archived row, so the card has the
    numbers of the live one. Rows without any mark — another caller — give the first row in their order, never none: a card without them has a wrong cut length and no word of it."""
    def terminal(article: str, plus: str) -> TechOperationRecord:
        return TechOperationRecord(id=uuid4(), tab=TechOperationTab.TERMINAL, display_text=article, normalized_search=article.casefold(), source_sheet="", sort_key=article, fields={
            "terArticle": article, "terStrip": "2,5", "terStep": "2,50", "terLPlus": plus, "terLMinus": "2"})
    components = (KitComponent(RED["art"], type="Провод", name=RED["name"], per_unit=Decimal("0.3")), KitComponent("SCZH 003T-P0.5", type="Терминал", name="Контакт пробный", per_unit=Decimal(2)),
                  KitComponent("ПР-2F", type="Соед", name="Розетка пробная", per_unit=Decimal(2)))
    assembly = KitAssembly("КБ1", "Жгут пробный 300мм", Decimal(60), components, calc_ops=())
    kitset = Kitset(project="100К.", customer="", calc_source="", assemblies=(assembly,), updated_at=T0, updated_by="т", created_at=T0)
    plant(shop.sessions, terminal("SCZH-003T-P0.5", "11"))
    plant(shop.sessions, terminal("SCZH–003T-P0.5", "99"), archived="дубль")
    refs = techcards_all.generator_refs(shop.techcards, shop.references)
    twins = [(row["fields"]["terArticle"], row.get("archived")) for row in refs["ter"] if "003T" in row["fields"]["terArticle"]]
    assert twins == [("SCZH-003T-P0.5", None), ("SCZH–003T-P0.5", True)]  # the mark, as in a rebuild (`form_references`); the live row first

    def lengths(refs: dict[str, Any]) -> tuple[str, set[int]]:
        [made] = node({"refs": refs, "items": [{"key": "1", "bom": tool.form_bom(opened(shop), None)(kitset, assembly)}]})["items"]
        return made["error"], {wire["length"] for wire in made["config"]["wires"]}
    unmarked = {**refs, "ter": [{name: value for name, value in row.items() if name != "archived"} for row in refs["ter"]]}
    assert [lengths(given) for given in (refs, tool.form_references(opened(shop)), unmarked)] == [("", {300 + 11 + 11})] * 3


def test_a_time_typed_at_the_second_end_comes_back_from_the_real_form(shop, node):
    """Rules 7 name that end «Б1», the form stamps the time by its name from before them («В1»), and so does the rebuild. A stamp of
    another operation takes the time off — then the card is held."""
    answers: list[dict[str, Any]] = []

    def ask(payload: dict[str, Any]) -> dict[str, Any]:
        answers.append(node(payload))
        return answers[-1]

    def replayed(recipe: dict[str, Any], item: str, **options: Any) -> tuple[str, dict[str, Any]]:
        issue(shop, {**recipe, "assemblyIndex": item}, item=item, components=WIRE_KIT)
        out: list[str] = []
        assert tool.run_replay(opened(shop), ask, tool.Scope.of([], [f"100К. {item}"]), say=out.append, **options) == 0
        return "\n".join(out), answers[-1]["items"][0]["config"]

    def typed(recipe: dict[str, Any], **stamp: str) -> dict[str, Any]:
        recipe = deepcopy(recipe)
        op = next(item for item in recipe["ops"] if item["opKey"] == "prsTermB1")
        op.update(tPrep="77")
        recipe["gen_state"]["S"]["times"] = {"prsTermB1": {"tmpl": op["templateId"], "tPrep": "77", "tOp": op["tOp"], "tMachine": op["tMachine"], **stamp}}
        return recipe
    _text, form = replayed(generated(shop, node), "КБ1", from_recipe=True)
    label = next(item["label"] for item in form["ops"] if item["opKey"] == "prsTermB1")
    text, back = replayed(typed(form), "КБ2")
    stamp = back["gen_state"]["S"]["times"]["prsTermB1"]["fp"]
    assert "Без изменений: 1" in text and "Б1" in label and json.loads(stamp)[0] == label.replace("Б1", "В1"), text
    text, back = replayed(typed(form, fp=stamp), "КБ3")
    assert "Без изменений: 1" in text and back["gen_state"]["S"]["times"]["prsTermB1"]["fp"] == stamp, text
    text, _back = replayed(typed(form, fp=stamp.replace("crimp", "solder")), "КБ4")
    assert "Держать: 1" in text and f"! снимается введённое время: операция 4 «{label}», минуты 6 + 1,28 → 6 + 30;" in text, text


def test_a_generator_built_before_this_mode_is_refused_not_believed(shop, tmp_path):
    """It does not know `mode: "rebuild"` and answers with freshly generated cards: no «from» in them."""
    issue(shop, with_form(harness()))
    before = dump(shop)
    old = lambda payload: {"items": [{"key": item["key"], "config": harness(), "error": "", "warnings": []} for item in payload["items"]]}  # noqa: E731
    with pytest.raises(tool.RebuildRefused, match="Собранный генератор старше этой команды"):
        tool.run_replay(opened(shop), old, ONE, tool.Writing("правила", tmp_path / "old.jsonl"), say=lambda _line: None)
    assert dump(shop) == before


def _raise(error: Exception) -> Callable[[dict[str, Any]], dict[str, Any]]:
    def fail(_payload: dict[str, Any]) -> dict[str, Any]:
        raise error
    return fail


@pytest.mark.parametrize(("generator", "words"), [
    (_raise(subprocess.TimeoutExpired(["node"], 900)), "не ответил за 900 с — ничего не записано; возьмите карты частями"),
    (_raise(json.JSONDecodeError("Expecting value", "", 0)), "не прочитан — ничего не записано"),
    (_raise(OSError("нет памяти")), "не прочитан — ничего не записано"),
    (lambda _payload: {}, "не прочитан — ничего не записано"), (lambda _payload: [], "не прочитан — ничего не записано"),
], ids=["timeout", "broken-json", "no-process", "no-items", "not-an-answer"])
def test_a_generator_that_does_not_answer_is_a_refusal_in_words(shop, tmp_path, generator, words):
    issue(shop, with_form(harness()))
    before = dump(shop)
    with pytest.raises(tool.RebuildRefused, match=words):
        tool.run_replay(opened(shop), generator, ONE, tool.Writing("правила", tmp_path / "old.jsonl"), say=lambda _line: None)
    assert dump(shop) == before


def test_a_card_that_used_a_now_archived_record_replays_to_the_same_text(base, node, monkeypatch):  # noqa: F811
    """A coax card on the repository's reference mirror: its connector and cable rows go «В архив», with no active twin."""
    _store(base, _derive(base))
    techcards, references = lambda: SqlAlchemyTechcardsUnitOfWork(base), lambda: SqlAlchemyReferencesUnitOfWork(base)
    coax = COAX_CONFIG["coax"]
    parts = (KitComponent(coax["cableArt"], type="Кабель", name=coax["cableName"], per_unit=Decimal("0.1")),
             *(KitComponent(article, type="Соед", name=article, per_unit=Decimal(1)) for article in dict.fromkeys(
                 (coax["sideA"]["article"], coax["sideB"]["article"]))))
    with techcards() as uow:
        uow.kitsets.save(Kitset(project="228К.20", customer="", calc_source="", updated_at=T0, updated_by="т", created_at=T0, assemblies=(
            KitAssembly("КБ1", COAX_CONFIG["assemblyName"], Decimal(COAX_CONFIG["partQty"]), parts, calc_ops=()),)))
        uow.commit()

    def text() -> str:
        out: list[str] = []
        shop = tool.Shop.open(techcards, references, ACTOR, NOW)
        assert tool.run_replay(shop, node, tool.Scope(), say=out.append) == 0
        return "\n".join(out)
    before = text()
    assert "проверяю карт: 1" in before and "проверка карты упала" not in before and "форма не собирается" not in before, before
    used = {coax["sideA"]["article"], coax["sideB"]["article"], coax["cableArt"]}
    with references() as uow:
        rows = [item for tab in (TechOperationTab.COAX, *CABLE_TABS) for item in uow.tech_operations.list(tab=tab, query="", limit=100_000)
                if used & {str(value) for value in item.fields.values()}]
    assert rows
    for item in rows:
        set_record_archived(RecordArchiveCommand(record_id=item.id, reason="ошибочная", actor=TECHNOLOGIST, now=T0, archive=True), references())
    assert text() == before
    # not for want of looking: without the archived rows the form gives another card
    monkeypatch.setattr(techcards_all, "resolvable_records", lambda records, shelved: [item for item in records if item.id not in shelved])
    assert text() != before


def test_from_recipe_measures_the_cards_without_a_form_and_never_writes(shop, tmp_path):
    issue(shop, with_form(harness()))
    issue(shop, item="КБ2")
    before = dump(shop)
    longer = harness()
    _length(longer)
    text, code = replay(shop, lambda _config: {"config": longer, "from": "recipe"}, from_recipe=True)
    assert code == 0 and text.startswith("== replay --from-recipe: выбрано выданных ЭТК: 2 — все\nБез сохранённой формы, проверяю карт: 1\n"), text
    assert "· форма восстановлена по сборке" in text
    assert "те же: 0 из 1\nМеняются: 100К. КБ2 (длины реза)" in text and "С сохранённой формой: 1 — replay без --from-recipe" in text
    with pytest.raises(tool.RebuildRefused, match="только пробный прогон"):
        replay(shop, rebuilt(), ONE, tool.Writing("правила", tmp_path / "old.jsonl"), from_recipe=True)
    assert dump(shop) == before
    text, _ = replay(shop, rebuilt())
    assert text.startswith("== replay: выбрано выданных ЭТК: 2 — все\nС сохранённой формой, проверяю карт: 1\n")
    assert "Без сохранённой формы: 1 — replay --from-recipe" in text
    warned = sum(bool(stored(shop, item).document["warnings"]) for item in ("КБ1", "КБ2"))
    assert f"Экран не даст пересобрать, пока открыты предупреждения: {warned} из 2" in text


# ── Scope and command line ──

def test_the_scope_names_cards_the_way_people_write_them_and_refuses_what_is_not_issued(shop):
    issue(shop)
    issue(shop, project="200К.1")
    # a dry run takes both the project and the card, and says how many cards that is before anything else
    assert patch(shop, "press", tool.Scope.of(["100к"], ["200К.1/КБ1"]))[0].startswith(
        "== patch press: выбрано выданных ЭТК: 2 — проект 100к, карта 200К.1/КБ1\n")
    assert "выбрано выданных ЭТК: 1 — карта 100К./кб1\n" in patch(shop, "press", tool.Scope.of([], ["100К./кб1"]))[0]
    for scope, missing in ((tool.Scope.of(["300К."], []), "300К"), (tool.Scope.of([], ["100К. КБ1", "100К. КБ9"]), "КБ9")):
        with pytest.raises(tool.RebuildRefused, match=f"Выданной ЭТК нет: .*{missing}"):
            patch(shop, "press", scope)
    with pytest.raises(tool.RebuildRefused, match="нужны № проекта и КБ"):
        tool.Scope.of([], ["КБ1"])


APPLY = ["--apply", "--actor", "anna", "--reason", "правила", "--rollback-out"]


@pytest.mark.parametrize("argv", [
    [], ["patch"], ["patch", "всё"], ["replay", "press"], ["patch", "press", "--rollback", "x"], ["--rollback", "x", "--rollback-out", "y"],
    ["patch", "press", "--reason", "правила"], ["patch", "press", "--actor", "anna"], ["patch", "press", "--card", "100К. КБ1", "--apply"],
    ["patch", "press", "--card", "100К. КБ1", "--apply", "--actor", "anna", "--reason", " ", "--rollback-out", "new.jsonl"],
    ["patch", "press", "--card", "100К. КБ1", "--apply", "--actor", "anna", "--reason", "правила"],
    ["patch", "press", "--card", "100К. КБ1", "--apply", "--reason", "правила", "--rollback-out", "new.jsonl"],  # nobody answers for it
    ["--rollback", "taken.jsonl", "--card", "100К. КБ1", "--apply", "--reason", "назад"],
    ["patch", "press", *APPLY, "new.jsonl"], ["patch", "press", "--project", "1К.", "--project", "2К.", *APPLY, "new.jsonl"],
    ["replay", "--from-recipe", "--card", "100К. КБ1", *APPLY, "new.jsonl"], ["patch", "press", "--from-recipe"],
    ["patch", "press", "--card", "100К. КБ1", *APPLY, "taken.jsonl"], ["patch", "press", "--card", "100К. КБ1", *APPLY, "нет/new.jsonl"],
    ["--rollback", "taken.jsonl", "--apply"], ["--rollback", "taken.jsonl", *APPLY, "new.jsonl"],
    # a card beside a project would write the whole project, and a card beside two — both of them
    ["patch", "press", "--project", "100К.", "--card", "100К. КБ1", *APPLY, "new.jsonl"],
    ["patch", "press", "--card", "1К. КБ1", "--project", "2К.", "--project", "3К.", *APPLY, "new.jsonl"],
    ["replay", "--project", "100К.", "--card", "100К. КБ1", *APPLY, "new.jsonl"],
    ["--rollback", "taken.jsonl", "--project", "100К.", "--card", "100К. КБ1", "--apply", "--actor", "anna", "--reason", "назад"],
])
def test_the_command_line_refuses_a_write_nobody_could_take_back(tmp_path, monkeypatch, argv):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "taken.jsonl").write_text("прежние рецепты", encoding="utf-8")
    with pytest.raises(SystemExit) as stopped:
        tool.main(argv)
    assert stopped.value.code == 2 and (tmp_path / "taken.jsonl").read_text(encoding="utf-8") == "прежние рецепты"


def test_only_somebody_the_api_would_let_revise_an_issued_card_answers_for_the_write(shop):
    """The right decides, not the login: the staff import gives one to everybody, a fitter who has only a PIN too."""
    def identity() -> SqlAlchemyIdentityUnitOfWork:
        return SqlAlchemyIdentityUnitOfWork(shop.sessions)
    roles = ("staff", "master", "prodhead", "buyer", "management")
    import_staff([SourceEmployee(email=f"{role}{number}@example.test", name=f"{role.title()} {number}", department="Цех", role=role)
                  for role in roles for number in (1, 2)], identity(), NOW, apply=True, reset_pins=False)
    with identity() as uow:
        for level, cells in LEVEL_SEED.items():
            uow.identity.replace_level_access(level, cells)
        people = {person.login: person for person in uow.identity.all_users()}
        uow.identity.replace_user_level_access(people["staff2@example.test"].id, {"techcards": AccessMode.EDIT})  # exceptions of a person
        uow.identity.replace_user_level_access(people["buyer2@example.test"].id, {"techcards": AccessMode.VIEW})
        uow.commit()
    state, may = SimpleNamespace(identity_uow_factory=identity), set()
    for login, person in people.items():
        with identity() as uow:
            principal = _principal_for(uow, person)
        if section_allowed(principal, ("techcards",), "edit"):  # the line of the API: `may_revise`
            assert tool._employee(state, login) == principal.actor
            may.add(login.partition("@")[0])
        else:
            with pytest.raises(tool.RebuildRefused, match=f"{person.name}.* не может быть автором ревизий. {application.REVISE_DENIED[:40]}"):
                tool._employee(state, login)
    assert may == {"staff2", "prodhead1", "prodhead2", "buyer1", "management1", "management2"}


def test_the_command_end_to_end(seed, tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    assert tool.main(["patch", "press"]) == 2 and "ERP_DATABASE_URL" in capsys.readouterr().err

    path = tmp_path / "erp.db"
    engine = create_engine(f"sqlite+pysqlite:///{path.as_posix()}")
    raw(seed).backup(raw(engine))
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    shop = SimpleNamespace(sessions=sessions, techcards=lambda: SqlAlchemyTechcardsUnitOfWork(sessions),
                           references=lambda: SqlAlchemyReferencesUnitOfWork(sessions))
    issue(shop, with_form(harness()))
    anna = IdentityUser(id=uuid4(), login="anna", email="anna@example.test", name="Анна Петрова", department="Технологи", role="engineer",
                        site=None, active=True)
    with sessions() as session:
        provision_user(session, anna, hash_password("anna-password"))
        provision_user(session, replace(anna, id=uuid4(), login="gone", email="gone@example.test", active=False), hash_password("gone-password"))
        provision_user(session, replace(anna, id=uuid4(), login="petr", email="petr@example.test", name="Пётр", role="staff"), hash_password("petr-password"))
        session.commit()
    with SqlAlchemyIdentityUnitOfWork(sessions) as uow:
        uow.identity.replace_level_access("tech_lead", LEVEL_SEED["tech_lead"])
        uow.commit()
    monkeypatch.setenv("ERP_DATABASE_URL", f"sqlite+pysqlite:///{path.as_posix()}")
    old = str(tmp_path / "old.jsonl")

    assert tool.main(["patch", "press"]) == 0 and "Изменить: 1 — 100К. КБ1" in capsys.readouterr().out
    for login, why in (("nobody", "Сотрудника с логином «nobody» нет или вход ему закрыт"), ("gone", "Сотрудника с логином «gone» нет или вход ему закрыт"),
                       ("petr", "--actor petr (Пётр) не может быть автором ревизий. Ревизию выданной ЭТК выпускает сотрудник с правом")):
        assert tool.main(["patch", "press", "--card", "100К./КБ1", *[login if word == "anna" else word for word in APPLY], old]) == 2
        assert why in capsys.readouterr().err and stored(shop).revision == 1 and not Path(old).exists()
    assert tool.main(["patch", "press", "--card", "100К./КБ1", *APPLY, old]) == 0
    assert "записана ревизия 2" in capsys.readouterr().out and codes(stored(shop))[4] == "PRS_TERMINAL_press"
    with sessions() as session:  # who answers for the write: the author of the revision and of the audit event
        event = session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == "techcards.project_auto_built")
                                .order_by(AuditEventRow.occurred_at.desc())).first()
    assert journal(shop)[1].actor_name == event.actor_name == "Анна Петрова" and event.actor_id == anna.id
    assert tool.main(["patch", "press", "--card", "100К./КБ7"]) == 2 and "Выданной ЭТК нет" in capsys.readouterr().err
    assert tool.main(["--rollback", old]) == 0 and "Изменить: 1" in capsys.readouterr().out
    assert tool.main(["--rollback", old, "--card", "100К./КБ1", "--apply", "--actor", "anna", "--reason", "назад"]) == 0
    assert journal(shop)[2].actor_name == "Анна Петрова"
    assert stored(shop).revision == 3 and codes(stored(shop))[4] == "PRS_TERMINAL_auto"
    assert tool.main(["--rollback", str(tmp_path / "нет.jsonl")]) == 2

    def form(payload: dict[str, Any]) -> dict[str, Any]:
        return {"items": [{"key": item["key"], "from": "form", "config": with_form(harness())} for item in payload["items"]]}
    monkeypatch.setattr(techcards_all, "node_generator", lambda: form)
    capsys.readouterr()
    assert tool.main(["replay"]) == 0 and "Без изменений: 1 — 100К. КБ1" in capsys.readouterr().out

    def missing() -> None:
        raise techcards_all.GeneratorUnavailable("Node.js не найден")
    monkeypatch.setattr(techcards_all, "node_generator", lambda: _raise(json.JSONDecodeError("Expecting value", "", 0)))
    assert tool.main(["replay"]) == 2 and "не прочитан" in capsys.readouterr().err
    monkeypatch.setattr(techcards_all, "node_generator", missing)
    assert tool.main(["replay"]) == 2 and "Node.js не найден" in capsys.readouterr().err
    engine.dispose()
