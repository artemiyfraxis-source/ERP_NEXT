"""Карты операций 17.12.2026 (docs/data/operation-templates-389k3-1217): INS_LACE, POT_COMPOUND, SDR_2RM, INS_housing_2RM,
INS_SEAL_TUBE со строками БД.ОП «по аналогу». payload ↔ СТО ↔ проверенные пункты стандартов ↔ зеркало БД.ОП ↔ запись,
повтор, отказ на неожиданном «до», откат."""

from __future__ import annotations

import csv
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

from app.modules.references.application import CreateRecordCommand, create_record
from app.modules.references.domain import TechOperationTab
from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork
from app.modules.techcards.application import create_operation_templates_in, new_operation
from app.modules.techcards.infrastructure import OperationCardTemplateRow, RefreshRequestRow, SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.operation_cards import normalize_record_edit
from app.modules.techcards.td_grades import FITTER, default_grade
from app.modules.techcards.td_sto import sto_defect, sto_section
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow, create_schema
from app.workflows.new_operation import NewOperationUnitOfWork

ROOT = Path(__file__).resolve().parents[3]
FOLDER = ROOT / "docs" / "data" / "operation-templates-389k3-1217"
PAYLOAD = json.loads((FOLDER / "payload.json").read_text(encoding="utf-8"))
MIRROR = ROOT / "backend" / "data" / "reference-mirror"
NORMS_MAP = ROOT / "docs" / "data" / "operation-templates-2026-10-22" / "norms-map.md"
CODES = ["INS_LACE", "POT_COMPOUND", "SDR_2RM", "INS_housing_2RM", "INS_SEAL_TUBE"]
SECTIONS = {"INS_LACE": "4.9", "POT_COMPOUND": "4.11", "SDR_2RM": "4.4", "INS_housing_2RM": "4.7", "INS_SEAL_TUBE": "4.11"}
ANALOG = {"INS_LACE": "INS_стяжки", "POT_COMPOUND": "SEAL", "SDR_2RM": "SDR_GX16", "INS_housing_2RM": "INS_housing_SA",
          "INS_SEAL_TUBE": "INS_гофра_неразрез"}
ACTOR = Actor(id=UUID("40000000-0000-0000-0000-000000000001"), name="Технолог", department="Производство")
NOW = datetime(2026, 12, 17, 18, 0)


def _script():
    spec = importlib.util.spec_from_file_location("apply_templates_389k3", FOLDER / "apply_templates.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SCRIPT = _script()


def _tsv(name: str) -> list[list[str]]:
    return list(csv.reader((MIRROR / name).open(encoding="utf-8", newline=""), delimiter="\t"))


def _bd_op() -> tuple[list[str], dict[str, list[str]]]:
    rows = _tsv("БД.ОП.tsv")
    return rows[1], {row[0].strip(): row for row in rows[2:] if row and row[0].strip()}


def _steps_text(record: dict) -> list[str]:
    return [f"{step['text']} || {step['tolerance']}" for step in record["steps"]]


# ── payload ──

def test_payload_is_five_new_codes_with_a_control_step_and_the_safety_head():
    assert [item["code"] for item in PAYLOAD] == CODES
    for item in PAYLOAD:
        edit = normalize_record_edit(item["record"])
        assert any(step.kind == "Контроль" for step in edit.steps), item["code"]
        assert edit.safety.startswith("ВАЖНО! ТРЕБОВАНИЕ БЕЗОПАСНОСТИ:"), item["code"]
        assert item["create"]["row"]["copy_of"] == item["analog"]["code"] == ANALOG[item["code"]]
        assert "проверить" in item["analog"]["note"]
    names = {item["code"]: item["record"]["name"] for item in PAYLOAD}
    assert names == {"INS_LACE": "Нитяной бандаж", "POT_COMPOUND": "Заливка компаундом",
                     "SDR_2RM": "Пайка разъёма 2РМ / 2РМТ", "INS_housing_2RM": "Монтаж патрубка разъёма 2РМ / 2РМТ",
                     "INS_SEAL_TUBE": "Уплотнение входа кабеля скрученной трубкой"}


def test_codes_map_to_their_sto_sections_and_defects_cite_its_rows_by_name():
    assert {code: sto_section(code)["section"] for code in CODES} == SECTIONS
    wrong = []
    for item in PAYLOAD:
        text, section = item["record"]["defects"], SECTIONS[item["code"]]
        head = text.split("\n", 1)[0]
        assert head.startswith("ТИПОВЫЕ ДЕФЕКТЫ — по СТО ФРАК-001-2026, разд. " + section), item["code"]
        found = re.findall(r"(?:^|; )(\d+\.\d+\.\d+(?:\.\d+)?) ([^;\n]+?)(?=;|\.\n|\.$)", text, re.M)
        assert found, item["code"]
        for code, name in found:
            row = sto_defect(code)
            if row is None or row["defect"] != name.strip() or not code.startswith(section + "."):
                wrong.append(f"{item['code']}: {code} {name}")
    assert wrong == []


def test_new_codes_get_a_grade_pot_compound_by_its_analog_seal():
    assert default_grade("POT_COMPOUND") == default_grade("SEAL") == (FITTER, "3")
    assert {code: default_grade(code)[1] for code in CODES} == dict.fromkeys(CODES, "3")


def test_preconditions_are_steps_of_the_work_not_checks_read_after_it():
    """Лист «У станка» уводит каждый шаг «Контроль» в таблицу «Проверить» после работы: условия начала — шагами
    «Операция» в начале, «Контроль» — только проверки результата, после работы."""
    for item in PAYLOAD:
        steps = item["record"]["steps"]
        assert steps[0]["kind"] == "Операция", item["code"]
        for step in steps:
            if step["kind"] == "Контроль":
                assert not re.search(r"надет[ыа]? .*до|Начинать|без отметки|срок годности", step["text"]), (item["code"], step["text"])
    texts = {item["code"]: [step["text"] for step in item["record"]["steps"]] for item in PAYLOAD}
    assert texts["POT_COMPOUND"][0] == (
        "Начинать только после проверки качества пайки: соединения осмотрены до закрытия корпусом или трубкой, "
        "отметка о приёмке есть в сопроводительном листе; без отметки не заливать.")
    assert texts["INS_SEAL_TUBE"][0].startswith("Начинать только после отметки ОТК о приёмке пайки")
    # ТУТ поверх бандажа — не в карте: сборщик ЭТК добавляет её шаги по полю `cover` операции (G1, 17.12).
    assert texts["INS_LACE"][0].startswith("Поставить трубку")
    assert not any("ТУТ" in text for text in texts["INS_LACE"])
    assert texts["POT_COMPOUND"][1].startswith("Взять компаунд из комплекта операции")


def _verified_clauses() -> dict[str, set[str]]:
    """Пункты стандартов, пересказанные и проверенные аудитом 22.10 (norms-map.md, первая графа таблицы)."""
    clauses: dict[str, set[str]] = {}
    standard = None
    for line in NORMS_MAP.read_text(encoding="utf-8").splitlines():
        head = re.match(r"### (ГОСТ(?: Р МЭК)? [\d.]+-\d{2,4}) ", line)
        if head:
            standard = head.group(1)
            clauses.setdefault(standard, set())
            continue
        cell = re.match(r"\| ([^|]+) \|", line)
        if standard and cell:
            for part in re.split(r",\s*", cell.group(1)):
                bounds = re.match(r"^(\d+(?:\.\d+)*)(?:–(\d+(?:\.\d+)*))?", part.strip())
                if not bounds:
                    continue
                first, last = bounds.group(1), bounds.group(2)
                clauses[standard].add(first)
                if last and first.rsplit(".", 1)[0] == last.rsplit(".", 1)[0]:
                    stem = first.rsplit(".", 1)[0] + "." if "." in first else ""
                    for number in range(int(first.rsplit(".", 1)[-1]), int(last.rsplit(".", 1)[-1]) + 1):
                        clauses[standard].add(stem + str(number))
    return clauses


CITATION = re.compile(r"(ГОСТ(?: Р МЭК)? [\d.]+-\d{2,4}), п\. ((?:\d+(?:\.\d+)*(?:–\d+(?:\.\d+)*)?(?:, (?=\d))?)+)")


def test_every_clause_a_step_cites_is_one_the_audit_verified():
    verified, missing = _verified_clauses(), []
    for item in PAYLOAD:
        for line in _steps_text(item["record"]):
            for standard, items in CITATION.findall(line):
                for part in items.split(", "):
                    for clause in part.split("–"):
                        if clause not in verified.get(standard, set()):
                            missing.append(f"{item['code']}: {standard}, п. {clause}")
    assert missing == []


NUMBER = re.compile(r"\d+(?:,\d+)?\s*(?:–\s*\d+(?:,\d+)?\s*)?(?:мм|с\b|°С|петел|раз)")


def test_a_number_in_a_step_comes_with_its_source():
    """Число или допуск в шаге — с пунктом стандарта в той же строке; без источника — «по КД» / «не задано»."""
    unsourced = []
    for item in PAYLOAD:
        for line in _steps_text(item["record"]):
            if NUMBER.search(line) and not CITATION.search(line):
                unsourced.append(f"{item['code']}: {line}")
    assert unsourced == []
    texts = {item["code"]: json.dumps(item["record"], ensure_ascii=False) for item in PAYLOAD}
    assert texts["POT_COMPOUND"].count("по паспорту компаунда — не задано") >= 2
    assert "2–5 петель; ГОСТ 23586-96, п. 7.5" in texts["INS_LACE"] and "не более 1 мм; ГОСТ 23586-96, п. 7.5" in texts["INS_LACE"]
    assert "ГОСТ 23590-79, п. 35" in texts["SDR_2RM"] and "ГОСТ 23590-79, п. 16" in texts["INS_housing_2RM"]


def test_tolerances_read_cleanly_in_the_etk_view():
    """etk_wording.tolerance_text снимает часть допуска, начинающуюся с «2РМ» (мёртвая ссылка старых карт); вид «У станка»
    выносит ссылку на ГОСТ из допуска и оставляет «( , )» от ссылки в скобках — ссылка идёт через «; »."""
    for item in PAYLOAD:
        for step in item["record"]["steps"]:
            assert not re.search(r"(?:^|;\s*)2РМ", step["tolerance"]), (item["code"], step["tolerance"])
            assert "(ГОСТ" not in step["tolerance"], (item["code"], step["tolerance"])


# ── зеркало БД.ОП ──

def test_mirror_rows_are_the_analog_rows_with_the_payload_norms():
    header, ops = _bd_op()
    for item in PAYLOAD:
        mine, analog = ops[item["code"]], ops[item["analog"]["code"]]
        norms = item["create"]["row"]["norms"]
        assert {key: analog[header.index(key)] for key in norms} == item["analog"]["norms"], item["code"]
        assert {key: mine[header.index(key)] for key in norms} == norms, item["code"]
        changed = {header.index(key) for key in norms} | {0}
        assert [c for i, c in enumerate(mine) if i not in changed] == [
            c for i, c in enumerate(analog) if i not in changed], item["code"]
    lace = next(item for item in PAYLOAD if item["code"] == "INS_LACE")["create"]["row"]["norms"]
    assert (lace["Время Операции"], lace["Время Чел, сек/оп; сек/м"]) == ("20,00", "20,00")  # INS_стяжки ×2


# ── скрипт записи ──

@pytest.fixture()
def sessions():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    engine.dispose()


def _uow(sessions):
    return NewOperationUnitOfWork(SqlAlchemyTechcardsUnitOfWork(sessions))


def _production(sessions, codes=tuple(ANALOG.values()), *, extra_rows=()):
    """Карты аналогов и строки БД.ОП из зеркала — как на проде до записи (новых кодов нет)."""
    header, ops = _bd_op()
    with _uow(sessions) as uow:
        for code in codes:
            create_operation_templates_in(new_operation(code, "Операция"), ACTOR, NOW, uow)
        uow.commit()
    for code in (*codes, *extra_rows):
        fields = {name: value for name, value in zip(header, ops[code]) if name.strip()}
        create_record(CreateRecordCommand(TechOperationTab.OPERATION, fields, ACTOR, NOW),
                      SqlAlchemyReferencesUnitOfWork(sessions))


def _op_rows(sessions) -> dict[str, dict]:
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        return {r.fields["opNumber"]: r.fields for r in uow.tech_operations.list(
            tab=TechOperationTab.OPERATION, query="", limit=100_000)}


def _codes(sessions) -> set[str]:
    with sessions() as session:
        return set(session.scalars(select(OperationCardTemplateRow.code)))


def _run(sessions, payload=PAYLOAD, *, apply=True):
    with _uow(sessions) as uow:
        result = SCRIPT.apply_payload(payload, uow, who=SCRIPT.actor(), now=NOW)
        if apply:
            uow.commit()
    return result


def _rollback(sessions, data):
    with _uow(sessions) as uow:
        result = SCRIPT.rollback(data, uow, who=SCRIPT.actor(SCRIPT.ROLLBACK_AUTHOR), now=NOW)
        uow.commit()
    return result


NORM_KEYS = ("Время Операции", "Время Чел, сек/оп; сек/м", "Время подготовки, сек", "Время ручных работ")


def test_dry_run_leaves_nothing_then_apply_adds_five_cards_and_rows_and_changes_no_existing_one(sessions):
    _production(sessions)
    before_rows = _op_rows(sessions)
    with sessions() as session:
        before_cards = {row.code: (row.raw_rows, row.edited) for row in session.scalars(select(OperationCardTemplateRow))}
        requests = set(session.scalars(select(RefreshRequestRow.id)))

    dry = _run(sessions, apply=False)
    assert dry["created"] == CODES and dry["rows_created"] == CODES and dry["refused"] == []
    assert _codes(sessions) == set(ANALOG.values()) and _op_rows(sessions) == before_rows
    with sessions() as session:
        assert set(session.scalars(select(RefreshRequestRow.id))) == requests  # и очередь ЭТК откатилась

    result = _run(sessions)
    assert result["created"] == CODES and result["rows_created"] == CODES
    assert set(result["rollback"]["templates"]) == set(CODES) == set(result["rollback"]["rows"])
    with sessions() as session:
        rows = {row.code: row for row in session.scalars(select(OperationCardTemplateRow))}
        events = [row.event_type for row in session.scalars(select(AuditEventRow).where(
            AuditEventRow.actor_name == SCRIPT.AUTHOR))]
        assert {code: (row.raw_rows, row.edited) for code, row in rows.items() if code in before_cards} == before_cards
    assert set(rows) == {*CODES, *ANALOG.values()}
    assert rows["SDR_2RM"].category == "Пайка" and rows["INS_housing_2RM"].category == "Монтаж корпуса"
    assert rows["INS_LACE"].title == "INS_LACE | Нитяной бандаж"
    assert all(rows[code].saved_by == rows[code].edited_by == SCRIPT.AUTHOR for code in CODES)
    assert events.count("techcards.operation_template_created") == 5
    with _uow(sessions) as uow:
        for item in PAYLOAD:
            card = uow.operation_cards.get(rows[item["code"]].id)
            assert SCRIPT.card_hash(card) == SCRIPT.card_hash(normalize_record_edit(item["record"]))

    ops = _op_rows(sessions)
    assert {code: fields for code, fields in ops.items() if code in before_rows} == before_rows  # аналоги не тронуты
    assert [ops["INS_LACE"][key] for key in NORM_KEYS] == ["20,00", "20,00", "120", "10"]
    assert ops["INS_LACE"]["tOp"] == "20,00"
    assert [ops["SDR_2RM"][key] for key in NORM_KEYS] == [before_rows["SDR_GX16"][key] for key in NORM_KEYS]
    assert ops["POT_COMPOUND"]["Машина"] == before_rows["SEAL"]["Машина"]

    again = _run(sessions)
    assert (again["created"], again["rows_created"]) == ([], [])
    assert again["unchanged"] == CODES and again["rows_kept"] == CODES
    assert again["rollback"] == {"author": SCRIPT.AUTHOR, "templates": {}, "rows": {}}


def test_rows_already_loaded_from_the_mirror_are_kept_not_duplicated(sessions):
    """Демо и тесты грузят зеркало БД.ОП, где строки новых кодов уже есть: скрипт создаёт только карты."""
    _production(sessions, extra_rows=CODES)
    result = _run(sessions)
    assert result["created"] == CODES and result["rows_created"] == [] and result["rows_kept"] == CODES
    assert set(result["rollback"]["rows"]) == set()


def test_an_analog_with_other_norms_refuses_the_whole_write(sessions):
    _production(sessions)
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        record = next(r for r in uow.tech_operations.list(tab=TechOperationTab.OPERATION, query="", limit=100)
                      if r.fields["opNumber"] == "SEAL")
    from app.modules.references.application import FieldEdit, _edit_in
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        _edit_in(record.id, (FieldEdit(field="Время Операции", old="40,00", value="45,00"),), NOW, uow)
        uow.commit()
    with pytest.raises(SCRIPT.Refused, match="POT_COMPOUND: нормы аналога SEAL"):
        _run(sessions)
    assert _codes(sessions) == set(ANALOG.values())
    assert not set(CODES) & set(_op_rows(sessions))


def test_a_card_of_the_code_written_by_someone_else_refuses_the_whole_write(sessions):
    _production(sessions)
    with _uow(sessions) as uow:
        create_operation_templates_in(new_operation("INS_SEAL_TUBE", "Уплотнение"), ACTOR, NOW, uow)
        uow.commit()
    with pytest.raises(SCRIPT.Refused, match="INS_SEAL_TUBE: карта уже есть"):
        _run(sessions)
    assert _codes(sessions) == {*ANALOG.values(), "INS_SEAL_TUBE"}  # INS_LACE и др. тоже не созданы


def test_rollback_removes_exactly_the_created_cards_and_rows(sessions):
    _production(sessions)
    before_rows = _op_rows(sessions)
    data = json.loads(json.dumps(_run(sessions)["rollback"], ensure_ascii=False))  # как из файла
    done = _rollback(sessions, data)
    assert done == {"deleted": sorted(CODES), "rows_deleted": sorted(CODES)}
    assert _codes(sessions) == set(ANALOG.values()) and _op_rows(sessions) == before_rows
    assert _rollback(sessions, data) == {"deleted": [], "rows_deleted": []}  # повтор — ничего


def test_rollback_refuses_when_a_card_was_edited_after_the_write(sessions):
    _production(sessions)
    data = _run(sessions)["rollback"]
    record = next(item for item in PAYLOAD if item["code"] == "SDR_2RM")["record"]
    with _uow(sessions) as uow:
        edit = normalize_record_edit({**record, "name": "Пайка 2РМ"})
        uow.operation_cards.edit("SDR_2RM", edit, changed_at=NOW, changed_by="Технолог")
        uow.commit()
    with pytest.raises(SCRIPT.Refused, match="SDR_2RM"):
        _rollback(sessions, data)
    assert set(CODES) <= _codes(sessions) and set(CODES) <= set(_op_rows(sessions))


def test_rollback_refuses_when_an_etk_already_uses_a_new_card(sessions, monkeypatch):
    from app.modules.techcards.infrastructure import SqlAlchemyOperationCardRepository
    _production(sessions)
    data = _run(sessions)["rollback"]
    real = SqlAlchemyOperationCardRepository.card_documents_using

    def using(self, template_id, code):
        found = real(self, template_id, code)
        return found + ([(UUID(int=7), "100К.1", "КБ1", "Жгут", "issued", 1, [], {}, True)] if code == "INS_LACE" else [])
    monkeypatch.setattr(SqlAlchemyOperationCardRepository, "card_documents_using", using)
    with pytest.raises(SCRIPT.Refused, match="INS_LACE уже стоит в ЭТК .1: 100К.1 КБ1"):
        _rollback(sessions, data)
    assert set(CODES) <= _codes(sessions)


def test_artifacts_have_lf_line_endings():
    for name in ("payload.json", "apply_templates.py", "check.py", "README.md"):
        assert b"\r\n" not in (FOLDER / name).read_bytes(), name
