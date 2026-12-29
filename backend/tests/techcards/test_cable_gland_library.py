"""Карта кабельного ввода в поставке ERP и тексты карт для жгута из коаксиальных кабелей
(docs/data/operation-templates-cable-gland-1229)."""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.modules.techcards.application import create_operation_templates_in, new_operation
from app.modules.techcards.infrastructure import OperationCardTemplateRow, SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.operation_cards import normalize_record_edit, parse_operation_library
from app.shared.persistence import AuditEventRow, create_schema
from app.workflows.new_operation import NewOperationUnitOfWork

ROOT = Path(__file__).resolve().parents[3]
FOLDER = ROOT / "docs" / "data" / "operation-templates-cable-gland-1229"
ERP = json.loads((ROOT / "backend/data/techcard-library-erp.json").read_text(encoding="utf-8"))["templates"]
BEFORE = json.loads((ROOT / "docs/data/operation-templates-2026-10-23/payload.json").read_text(encoding="utf-8"))
TEXTS = json.loads((FOLDER / "texts.json").read_text(encoding="utf-8"))


def _card():
    [card] = [card for card in parse_operation_library(ERP) if card.code == "INS_гермоввод"]
    return card


def _script():
    spec = importlib.util.spec_from_file_location("cable_gland_apply_1229", FOLDER / "apply_texts.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.SCRIPT


def test_gland_card_goes_by_blocks_and_keeps_unknown_values_unset():
    card = _card()
    assert (card.name, card.category) == ("Монтаж кабельного ввода на ствол жгута", "Монтаж")
    [sheet] = [item for item in ERP if item["title"].startswith("INS_гермоввод |")]
    heads = [row[0] for row in sheet["rows"] if row and row[0]]
    blocks = ["Вход", "Оснастка: Инструмент · Оборудование · Расходники", "Ход операции", "Результат", "Расчётное время"]
    assert [head for head in heads if head in blocks] == blocks
    assert {tool.section for tool in card.tooling} == {"Инструмент", "Оборудование", "Расходники"}
    assert [step.number for step in card.steps] == [str(number) for number in range(1, len(card.steps) + 1)]
    assert all(step.tolerance not in ("", "-") for step in card.steps if step.kind == "Контроль")
    defects = card.defects.splitlines()[1:]
    assert defects and all(" — " in line for line in defects)
    assert any(step.tolerance.startswith("момент затяжки — не задано") for step in card.steps)
    assert "Н·м" not in json.dumps(sheet, ensure_ascii=False)
    before_ends = [step for step in card.steps if "до оконцевания вторых концов" in step.text]
    assert [step.kind for step in before_ends] == ["Операция"]


def test_texts_apply_to_the_cards_they_were_taken_from_and_only_once():
    script = _script()
    records = {item["code"]: item["record"] for item in BEFORE if item.get("code") in {t["code"] for t in TEXTS}}
    assert set(records) == {"INS_tape", "INS_гофра_неразрез"}
    for item in TEXTS:
        was = records[item["code"]]
        assert script.mismatches(item, was) == [] and not script.is_done(item, was)
        new = normalize_record_edit(script.new_record(item, was))
        now = {**was, "steps": [step.__dict__ for step in new.steps]}
        assert script.is_done(item, now)
        assert (now["name"], now["defects"], now["tooling"]) == (was["name"], was["defects"], was["tooling"])
        assert "оаксиальн" in " ".join(step["text"] for step in now["steps"])


def test_write_and_rollback_are_signed_by_this_pass():
    script = _script()
    assert script.actor().name == script.AUTHOR and "29.12.2026" in script.AUTHOR
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)

    def uow():
        return NewOperationUnitOfWork(SqlAlchemyTechcardsUnitOfWork(sessions))

    def signatures():
        with sessions() as session:
            events = session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == script.EVENT)).all()
            cards = session.scalars(select(OperationCardTemplateRow)).all()
            return {event.actor_name for event in events}, {card.edited_by for card in cards}

    now = datetime(2026, 12, 29, 12, 0)
    for item in BEFORE:
        if item["code"] in {t["code"] for t in TEXTS}:
            with uow() as work:
                create_operation_templates_in(new_operation(item["code"], "Карта", "", "Монтаж"), script.actor(), now, work)
                work.operation_cards.edit(item["code"], normalize_record_edit(item["record"]), changed_at=now,
                                          changed_by="Технолог")
                work.commit()
    with uow() as work:
        saved = script.apply_texts(TEXTS, work, who=script.actor(), now=now)["rollback"]
        work.commit()
    assert signatures() == ({script.AUTHOR}, {script.AUTHOR})
    with uow() as work:
        script.rollback(saved, work, who=script.actor(script.ROLLBACK_AUTHOR), now=now)
        work.commit()
    assert signatures() == ({script.AUTHOR, script.ROLLBACK_AUTHOR}, {script.ROLLBACK_AUTHOR})
    engine.dispose()
