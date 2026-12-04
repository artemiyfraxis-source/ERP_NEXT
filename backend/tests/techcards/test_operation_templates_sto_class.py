"""Defect rows into the class group СТО ФРАК-001-2026 ред. 4 gives them (docs/data/operation-templates-sto-class-1204).

ред. 4: 4.7.2 and 4.11.1 are «Критический»; the delivered templates list them under «Значительные». The script moves
such rows inside their block, keeps every other line, reports a person's wording and unexpected shapes. Production is
the historical deliveries (23.10 audit + 23.11 readability + 25.10 new codes) after the 04.12 apply_sto_r4 run."""

from __future__ import annotations

import importlib.util
import json
import re
from datetime import datetime
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.modules.techcards.application import create_operation_templates_in, new_operation
from app.modules.techcards.infrastructure import OperationCardTemplateRow, RefreshRequestRow, SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.operation_cards import normalize_record_edit, parse_operation_template
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow, create_schema
from app.workflows.new_operation import NewOperationUnitOfWork

ROOT = Path(__file__).resolve().parents[3]
FOLDER = ROOT / "docs" / "data" / "operation-templates-sto-class-1204"
ACTOR = Actor(id=UUID("40000000-0000-0000-0000-000000000001"), name="Технолог", department="Производство")
NOW = datetime(2026, 12, 4, 18, 0)
CODE = r"\d+\.\d+\.\d+(?:\.\d+)?"
MOVED = {"INS_RJ_cat5", "INS_RJ_cat6/7", "INS_housing_DB/DH/СНП", "INS_housing_GX", "INS_housing_SA", "INS_housing_USB",
         "INS_lock", "INS_terminal_1.00", "INS_terminal_1.25", "INS_terminal_1.5", "INS_terminal_2",
         "INS_terminal_2,54-6,3", "MOLD_auto", "MOLD_hand", "PLASM", "SEAL"}


def _script():
    spec = importlib.util.spec_from_file_location("apply_sto_class_1204", FOLDER / "apply_sto_class.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SCRIPT = _script()
R4 = SCRIPT.r4
CODES = SCRIPT.load_codes()


def _records() -> dict[str, dict]:
    records = {}
    for path in ("operation-templates-2026-10-23", "operation-templates-etk-readability", "operation-templates-2026-10-25"):
        records |= {item["code"]: item["record"]
                    for item in json.loads((ROOT / "docs/data" / path / "payload.json").read_text(encoding="utf-8"))}
    return records


RECORDS = _records()


def _regroup(text):
    notes = SCRIPT.Notes()
    return SCRIPT.regroup_defects(text, CODES, notes), notes


def _misplaced(defects: str) -> list[str]:
    """Rows whose single ред. 4 class differs from the class of the group they sit in."""
    found, doc, group = [], None, None
    for line in defects.split("\n"):
        header = R4.HEADER.match(line)
        if header:
            doc, group = header.group(1), None
        elif R4.GROUP.match(line):
            group = SCRIPT._group_class(R4.GROUP.match(line).group(1))
        elif doc and R4.ITEMS.match(line):
            for code in re.findall(rf"(?:^|; )({CODE}) ", line):
                expected = (CODES.rows[doc].get(code) or {}).get("class")
                if expected in SCRIPT.CLASSES and group != expected:
                    found.append(f"{code}: {group} ≠ {expected}")
    return found


# ── the transform on text ──

HEAD = "ТИПОВЫЕ ДЕФЕКТЫ — по СТО ФРАК-001-2026, разд. 4.7 «Установка контактов в корпуса и фиксаторы, оконцовка вилок RJ»:"
TAIL = "Критерии, метод контроля и действие — по СТО ФРАК-001-2026; при расхождении приоритет у КД и ДИ изготовителя."


def test_the_row_moves_into_the_critical_group_in_code_order_and_a_rerun_changes_nothing():
    text = (f"{HEAD}\n1. Критические — не допускаются:\n4.7.3 Недосыл контакта; 4.7.8 Неверная распиновка.\n"
            "2. Значительные — не допускаются:\n4.7.1 Соединитель не расконсервирован; 4.7.2 Детали кожуха не надеты до "
            f"заделки; 4.7.7 Повреждение пластикового корпуса.\n{TAIL}")
    result, notes = _regroup(text)
    assert result == (f"{HEAD}\n1. Критические — не допускаются:\n4.7.2 Детали кожуха не надеты до заделки; "
                      "4.7.3 Недосыл контакта; 4.7.8 Неверная распиновка.\n2. Значительные — не допускаются:\n"
                      f"4.7.1 Соединитель не расконсервирован; 4.7.7 Повреждение пластикового корпуса.\n{TAIL}")
    assert notes.moves == ["4.7.2: «Значительные — не допускаются:» → «Критические — не допускаются:»"]
    assert notes.check == []
    again, notes = _regroup(result)
    assert again == result and (notes.moves, notes.check) == ([], [])


def test_a_missing_critical_group_is_created_first_and_an_emptied_group_goes():
    head = "ТИПОВЫЕ ДЕФЕКТЫ — по СТО ФРАК-001-2026, разд. 4.11 «Литьё, герметизация, плазменная обработка, ультразвуковая сварка»:"
    text = (f"Вводный текст.\n{head}\n1. Значительные — не допускаются:\n4.11.1 Заливка или герметизация до приёмки пайки.\n"
            "2. Малозначительные — допускаются только перечисленные:\n4.6.16 Трубка-маркер: следы красящей ленты, вмятины "
            f"от роликов.\n{TAIL}\nПримечание.")
    result, notes = _regroup(text)
    assert result == (f"Вводный текст.\n{head}\n1. Критические — не допускаются:\n4.11.1 Заливка или герметизация до "
                      "приёмки пайки.\n2. Малозначительные — допускаются только перечисленные:\n4.6.16 Трубка-маркер: "
                      f"следы красящей ленты, вмятины от роликов.\n{TAIL}\nПримечание.")
    assert len(notes.moves) == 1 and notes.check == []


def test_a_persons_wording_and_unexpected_shapes_are_reported_not_changed():
    hand = (f"{HEAD}\n1. Значительные — не допускаются:\n4.7.2 Кожух забыли надеть до пайки.\n{TAIL}")
    result, notes = _regroup(hand)
    assert result == hand and notes.moves == [] and len(notes.check) == 1 and "ручная правка" in notes.check[0]

    twice = (f"{HEAD}\n1. Критические — не допускаются:\n4.7.3 Недосыл контакта.\n2. Значительные — не допускаются:\n"
             "4.7.2 Детали кожуха не надеты до заделки.\n3. Критические — не допускаются:\n4.7.8 Неверная распиновка.")
    result, notes = _regroup(twice)
    assert result == twice and notes.moves == [] and "не одна" in notes.check[0]

    numbering = (f"{HEAD}\n1. Критические — не допускаются:\n4.7.3 Недосыл контакта.\n3. Значительные — не допускаются:\n"
                 "4.7.2 Детали кожуха не надеты до заделки.")
    result, notes = _regroup(numbering)
    assert result == numbering and "нумерация" in notes.check[0]

    loose = f"{HEAD}\n4.7.2 Детали кожуха не надеты до заделки.\n{TAIL}"
    result, notes = _regroup(loose)
    assert result == loose and "вне группы класса" in notes.check[0]

    free = "Типовые дефекты: детали кожуха не надеты (СТО ФРАК-001-2026, 4.7.2)."
    result, notes = _regroup(free)
    assert result == free and "свободном тексте" in notes.check[0]


def test_a_two_class_row_is_never_moved():
    head = "ТИПОВЫЕ ДЕФЕКТЫ — по СТО ФРАК-001-2026, разд. 4.4.2 «Пайка: общие дефекты (все паяные соединения)»:"
    text = f"{head}\n1. Значительные — не допускаются:\n4.4.2.17 Остатки флюса не удалены.\n{TAIL}"
    assert CODES.rows["СТО ФРАК-001-2026"]["4.4.2.17"]["class"] == "Критический / Значительный"
    result, notes = _regroup(text)
    assert result == text and (notes.moves, notes.check) == ([], [])


# ── the guarded script on production content ──

@pytest.fixture()
def sessions():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    engine.dispose()


def _uow(sessions):
    return NewOperationUnitOfWork(SqlAlchemyTechcardsUnitOfWork(sessions))


def _production(sessions, records=RECORDS):
    """The deliveries as production holds them, then the 04.12 apply_sto_r4 run."""
    with _uow(sessions) as uow:
        for code, record in records.items():
            create_operation_templates_in(new_operation(code, record["name"]), ACTOR, NOW, uow)
            uow.operation_cards.edit(code, normalize_record_edit(record), changed_at=NOW,
                                     changed_by="Аудит ГОСТ Р 23.10.2026")
        uow.commit()
    with _uow(sessions) as uow:
        R4.apply_sto_r4(uow, who=R4.actor(), now=NOW, lock=True)
        uow.commit()


def _run(sessions, *, expect=None, commit=True):
    with _uow(sessions) as uow:
        result, plan, rollback = SCRIPT.apply_sto_class(uow, who=SCRIPT.actor(), now=NOW, expect=expect, lock=commit)
        if commit:
            uow.commit()
    return result, plan, rollback


def _cards(sessions) -> dict:
    with _uow(sessions) as uow:
        return {card.code: R4.card_record(card) for card in uow.operation_cards.list()}


def _hashes(sessions) -> dict:
    return {code: R4.record_hash(record) for code, record in _cards(sessions).items()}


def test_dry_run_then_apply_moves_4_7_2_and_4_11_1_into_the_critical_group(sessions):
    _production(sessions)
    before = _cards(sessions)
    assert {code for code, record in before.items() if _misplaced(record["defects"])} == MOVED
    _, plan, _ = _run(sessions, commit=False)
    assert _hashes(sessions) == {code: R4.record_hash(record) for code, record in before.items()}  # rolled back
    digest = R4.plan_hash(plan)

    result, plan, rollback = _run(sessions, expect=digest)
    assert rollback["plan_hash"] == digest
    assert {key: len(values) for key, values in result.items()} == \
        {"changed": 16, "unchanged": len(RECORDS) - 16, "check": 0, "seed": 0, "error": 0}
    assert plan["totals"] == {"templates": 16, "moved": 16, "check": 0}
    assert {entry["code"] for entry in plan["templates"]} == MOVED

    cards = _cards(sessions)
    for code, record in cards.items():
        assert _misplaced(record["defects"]) == [], code
        if code not in MOVED:
            assert record == before[code], code
            continue
        assert {key: value for key, value in record.items() if key != "defects"} == \
            {key: value for key, value in before[code].items() if key != "defects"}
        old, new = before[code]["defects"].split("\n"), record["defects"].split("\n")
        # the same rows, only regrouped: no code lost or added, header and closing line untouched
        assert sorted(re.findall(rf"(?:^|; )({CODE}) ", "\n".join(old), re.M)) == \
            sorted(re.findall(rf"(?:^|; )({CODE}) ", "\n".join(new), re.M))
        assert (old[0], old[-1]) == (new[0], new[-1])
    assert "1. Критические — не допускаются:\n4.11.1 Заливка или герметизация до приёмки пайки.\n2. Значительные" \
        in cards["PLASM"]["defects"]
    assert "1. Критические — не допускаются:\n4.7.2 Детали кожуха не надеты до заделки; 4.7.3 Недосыл контакта;" \
        in cards["INS_terminal_2"]["defects"]
    with sessions() as session:
        assert len(session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == SCRIPT.EVENT)).all()) == 16
        assert session.scalar(select(RefreshRequestRow).where(RefreshRequestRow.reason == "template")) is not None
        signed = {row.code: row.edited_by for row in session.scalars(select(OperationCardTemplateRow))}
        assert {code for code, name in signed.items() if name == SCRIPT.AUTHOR} == MOVED

    again, plan, rollback = _run(sessions)  # idempotent
    assert len(again["changed"]) == 0 and plan["templates"] == [] and rollback["templates"] == []


def test_a_stale_plan_hash_writes_nothing_and_rollback_restores(sessions):
    subset = {code: RECORDS[code] for code in ("PLASM", "INS_lock", "SDR_DB")}
    _production(sessions, subset)
    before = _cards(sessions)
    _, plan, _ = _run(sessions, commit=False)
    with _uow(sessions) as uow:  # a card of the plan edited after the dry run
        record = json.loads(json.dumps(before["INS_lock"], ensure_ascii=False))
        record["steps"][0]["text"] += " Сверить с КД."
        uow.operation_cards.edit("INS_lock", normalize_record_edit(record), changed_at=NOW, changed_by="Иванов И. И.")
        uow.commit()
    edited = _hashes(sessions)
    with pytest.raises(ValueError, match="изменились после пробного прогона"):
        _run(sessions, expect=R4.plan_hash(plan))
    assert _hashes(sessions) == edited
    with sessions() as session:
        assert not session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == SCRIPT.EVENT)).all()

    with _uow(sessions) as uow:
        uow.operation_cards.edit("INS_lock", normalize_record_edit(before["INS_lock"]), changed_at=NOW,
                                 changed_by="Иванов И. И.")
        uow.commit()
    with sessions() as session:
        columns = {row.code: (row.edited, row.edited_by, row.edited_at)
                   for row in session.scalars(select(OperationCardTemplateRow))}
    _, _, rollback = _run(sessions)
    rollback = json.loads(json.dumps(rollback, ensure_ascii=False))  # as the file round-trips it
    assert sorted(item["code"] for item in rollback["templates"]) == ["INS_lock", "PLASM"]
    with _uow(sessions) as uow:
        restored = SCRIPT.rollback_sto_class(rollback, uow, who=SCRIPT.actor(SCRIPT.ROLLBACK_AUTHOR), now=NOW)
        uow.commit()
    assert sorted(restored) == ["INS_lock", "PLASM"]
    after = _cards(sessions)
    assert after["PLASM"] == before["PLASM"] and after["INS_lock"] == before["INS_lock"]
    with sessions() as session:
        restored_columns = {row.code: (row.edited, row.edited_by, row.edited_at)
                            for row in session.scalars(select(OperationCardTemplateRow))}
    assert restored_columns["PLASM"] == columns["PLASM"] and restored_columns["INS_lock"] == columns["INS_lock"]

    _, _, rollback = _run(sessions)
    with _uow(sessions) as uow:
        uow.operation_cards.edit("PLASM", normalize_record_edit(before["PLASM"]), changed_at=NOW, changed_by="Иванов И. И.")
        uow.commit()
    with _uow(sessions) as uow, pytest.raises(ValueError, match="изменился после записи"):
        SCRIPT.rollback_sto_class(rollback, uow, who=SCRIPT.actor(SCRIPT.ROLLBACK_AUTHOR), now=NOW)


def test_a_hand_edited_row_is_listed_and_the_card_left_alone(sessions):
    _production(sessions, {"MOLD_hand": RECORDS["MOLD_hand"]})
    record = _cards(sessions)["MOLD_hand"]
    record["defects"] = record["defects"].replace("4.11.1 Заливка или герметизация до приёмки пайки",
                                                  "4.11.1 Заливка до приёмки пайки ОТК")
    with _uow(sessions) as uow:
        uow.operation_cards.edit("MOLD_hand", normalize_record_edit(record), changed_at=NOW, changed_by="Иванов И. И.")
        uow.commit()
    before = _hashes(sessions)
    result, plan, rollback = _run(sessions)
    assert len(result["check"]) == 1 and rollback["templates"] == [] and _hashes(sessions) == before
    [entry] = plan["templates"]
    assert entry["outcome"] == "check" and "ручная правка" in entry["check"][0] and plan["totals"]["check"] == 1


# ── the seed ──

def test_the_erp_seed_has_no_row_outside_the_group_of_its_class():
    sheets = json.loads((ROOT / "backend/data/techcard-library-erp.json").read_text(encoding="utf-8"))["templates"]
    for sheet in sheets:
        card = parse_operation_template(source_id=sheet["id"], title=sheet["title"], category=sheet["category"],
                                        rows=sheet["rows"])
        assert _misplaced(card.defects) == [], sheet["title"]
        result, notes = _regroup(card.defects)
        # 4.7.2 / 4.11.1 (and any single-class row) only under its own class; in free text they would be «check»
        assert result == card.defects and notes.moves == [] and notes.check == [], sheet["title"]


def test_artifacts_have_lf_line_endings():
    for path in (FOLDER / "apply_sto_class.py", FOLDER / "README.md"):
        assert b"\r\n" not in path.read_bytes(), path.name
