"""Тексты карт листов G5 (docs/data/operation-templates-sheets-1218): замены по прежнему тексту, вставки, пробный прогон,
повтор, отказ при чужом тексте, откат. Карты в тесте — выдуманные, с теми же шагами, что в payload под `old`."""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.modules.techcards.application import create_operation_templates_in, new_operation
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.operation_cards import normalize_record_edit
from app.shared.identity import Actor
from app.shared.persistence import create_schema
from app.workflows.new_operation import NewOperationUnitOfWork

FOLDER = Path(__file__).resolve().parents[3] / "docs" / "data" / "operation-templates-sheets-1218"
PAYLOAD = json.loads((FOLDER / "texts.json").read_text(encoding="utf-8"))
ACTOR = Actor(id=UUID("40000000-0000-0000-0000-000000000001"), name="Технолог", department="Производство")
NOW = datetime(2026, 12, 18, 12, 0)


def _script():
    spec = importlib.util.spec_from_file_location("apply_texts_sheets_1218", FOLDER / "apply_texts.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SCRIPT = _script()


def _old_steps(item: dict) -> list[dict]:
    """Шаги карты «до»: замены берут свой `old`, вставки ещё не стоят; остальные шаги — заполнители по номерам прежней карты."""
    top = max([e["number"] for e in item["edits"] if e["op"] == "replace"] + [e["after"] for e in item["edits"] if e["op"] == "insert"])
    steps = [{"kind": "Операция", "text": f"шаг {number}", "tolerance": ""} for number in range(1, top + 1)]
    for edit in item["edits"]:
        if edit["op"] == "replace":
            steps[edit["number"] - 1]["text"] = edit["old"]
        else:
            steps[edit["after"] - 1]["text"] = edit["anchor"]
    return steps


@pytest.fixture()
def sessions():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    engine.dispose()


def _uow(sessions):
    return NewOperationUnitOfWork(SqlAlchemyTechcardsUnitOfWork(sessions))


def _production(sessions, *, skip: str = "", change: str = "", anchor: str = ""):
    for item in PAYLOAD:
        if item["code"] == skip:
            continue
        steps = _old_steps(item)
        if item["code"] == change:
            steps[0] = {**steps[0], "text": "кто-то правил шаг"}
        if item["code"] == anchor:
            steps[17] = {**steps[17], "text": "кто-то правил шаг перед вставкой"}
        with _uow(sessions) as uow:
            create_operation_templates_in(new_operation(item["code"], "Карта", "", "Пайка"), ACTOR, NOW, uow)
            record = {"name": "Карта", "safety": "", "defects": "", "revision": "", "steps": steps, "tooling": []}
            uow.operation_cards.edit(item["code"], normalize_record_edit(record), changed_at=NOW, changed_by="Технолог")
            uow.commit()


def _steps(sessions, code: str) -> list[str]:
    with _uow(sessions) as uow:
        row = next(r for r in uow.operation_cards.sheets() if r.code == code)
        return [step.text for step in uow.operation_cards.get(row.id).steps]


def _run(sessions, *, apply=True):
    with _uow(sessions) as uow:
        result = SCRIPT.apply_texts(PAYLOAD, uow, who=SCRIPT.actor(), now=NOW)
        if apply:
            uow.commit()
    return result


def test_payload_names_the_continuity_and_every_replacement_has_its_old_text():
    banana = next(item for item in PAYLOAD if item["code"] == "SDR_BANANA")
    inserts = [e for e in banana["edits"] if e["op"] == "insert"]
    assert any("Прозвонить тестером" in e["text"] and e["kind"] == "Контроль" for e in inserts)
    assert any("найти жилу" in e["text"] and "тестером" in e["text"] for e in inserts)
    assert any("прозвонка" in e["text"] and "не заливать" in e["text"] for item in PAYLOAD if item["code"] == "POT_COMPOUND" for e in item["edits"] if e["op"] == "insert")
    # Карта правится для каждого листа, где она стоит: слов про таблицу «Концы операции» и «Другой конец» (есть только у «× N» по правилам 5) нет.
    text = json.dumps(PAYLOAD, ensure_ascii=False)
    assert "Концы операции" not in text and "Другой конец" not in text and "одного цвета" not in text
    assert [item["code"] for item in PAYLOAD] == ["SDR_BANANA", "POT_COMPOUND"]  # карты резки с «2–3 пробных образца» не правятся
    assert all(e["op"] != "insert" or e["anchor"] for item in PAYLOAD for e in item["edits"])
    assert all(e["old"] and e["new"] and e["old"] != e["new"] for item in PAYLOAD for e in item["edits"] if e["op"] == "replace")
    assert not any("высоковольтн" in e.get("new", "") for item in PAYLOAD for e in item["edits"])


def test_dry_run_writes_nothing_then_apply_replaces_inserts_and_repeat_is_quiet(sessions):
    _production(sessions)
    before = {item["code"]: _steps(sessions, item["code"]) for item in PAYLOAD}
    dry = _run(sessions, apply=False)
    assert dry["texts_edited"] == [item["code"] for item in PAYLOAD]
    assert {item["code"]: _steps(sessions, item["code"]) for item in PAYLOAD} == before
    done = _run(sessions)
    assert done["texts_edited"] == [item["code"] for item in PAYLOAD]
    banana = _steps(sessions, "SDR_BANANA")
    assert len(banana) == len(before["SDR_BANANA"]) + 2
    assert banana[4].startswith("Если провода нельзя отличить") and any(s.startswith("Прозвонить тестером") for s in banana)
    assert any(s.startswith("Убедиться, что прозвонка") for s in _steps(sessions, "POT_COMPOUND"))
    again = _run(sessions)
    assert again["texts_edited"] == [] and again["texts_kept"] == [item["code"] for item in PAYLOAD]


def test_a_card_edited_by_someone_else_refuses_everything(sessions):
    _production(sessions, change="POT_COMPOUND")
    with pytest.raises(SCRIPT.Refused):
        _run(sessions)
    assert not any(s.startswith("Если провода нельзя отличить") for s in _steps(sessions, "SDR_BANANA"))


def test_an_insertion_anchor_that_changed_refuses_everything(sessions):
    _production(sessions, anchor="SDR_BANANA")
    with pytest.raises(SCRIPT.Refused, match="вставка"):
        _run(sessions)
    assert not any(s.startswith("Убедиться, что прозвонка") for s in _steps(sessions, "POT_COMPOUND"))


def test_a_missing_card_refuses(sessions):
    _production(sessions, skip="POT_COMPOUND")
    with pytest.raises(SCRIPT.Refused):
        _run(sessions)


def test_rollback_restores_the_old_text_and_refuses_after_a_later_edit(sessions):
    _production(sessions)
    before = {item["code"]: _steps(sessions, item["code"]) for item in PAYLOAD}
    with _uow(sessions) as uow:
        saved = SCRIPT.apply_texts(PAYLOAD, uow, who=SCRIPT.actor(), now=NOW)["rollback"]
        uow.commit()
    with _uow(sessions) as uow:
        assert SCRIPT.rollback(saved, uow, who=SCRIPT.actor(SCRIPT.ROLLBACK_AUTHOR), now=NOW)["texts_restored"]
        uow.commit()
    assert {item["code"]: _steps(sessions, item["code"]) for item in PAYLOAD} == before
    _run(sessions)
    with _uow(sessions) as uow:
        row = next(r for r in uow.operation_cards.sheets() if r.code == "POT_COMPOUND")
        card = uow.operation_cards.get(row.id)
        record = {"name": card.name, "safety": card.safety, "defects": card.defects, "revision": card.revision,
                  "steps": [{"kind": s.kind, "text": s.text + " (правка)", "tolerance": s.tolerance} for s in card.steps], "tooling": []}
        uow.operation_cards.edit("POT_COMPOUND", normalize_record_edit(record), changed_at=NOW, changed_by="Другой")
        uow.commit()
    with _uow(sessions) as uow:
        with pytest.raises(SCRIPT.Refused):
            SCRIPT.rollback(saved, uow, who=SCRIPT.actor(SCRIPT.ROLLBACK_AUTHOR), now=NOW)
