"""Карта INS_TUT_long «Монтаж длинной трубки» (docs/data/operation-templates-tut-long-1217): payload ↔ СТО ↔ зеркало БД.ОП ↔
запись, повтор, отказ, откат; время от длины трубки по «Погонной» строке (1400 мм — 33 с, 3700 мм — 79 с)."""

from __future__ import annotations

import csv
import importlib.util
import json
import re
from datetime import datetime
from decimal import Decimal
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
from app.modules.techcards.etk_builder import _time, linear_seconds
from app.modules.techcards.infrastructure import OperationCardTemplateRow, RefreshRequestRow, SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.operation_cards import normalize_record_edit
from app.modules.techcards.td_grades import FITTER, default_grade
from app.modules.techcards.td_sto import sto_defect, sto_section
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow, create_schema
from app.workflows.new_operation import NewOperationUnitOfWork
from app.workflows.techcard_build import enrich_linear_timing

ROOT = Path(__file__).resolve().parents[3]
FOLDER = ROOT / "docs" / "data" / "operation-templates-tut-long-1217"
PAYLOAD = json.loads((FOLDER / "payload.json").read_text(encoding="utf-8"))
MIRROR = ROOT / "backend" / "data" / "reference-mirror"
CODE, ANALOG = "INS_TUT_long", "INS_гофра_неразрез"
CODES = [CODE]
ACTOR = Actor(id=UUID("40000000-0000-0000-0000-000000000001"), name="Технолог", department="Производство")
NOW = datetime(2026, 12, 17, 18, 0)


def _script():
    spec = importlib.util.spec_from_file_location("apply_templates_tut_long", FOLDER / "apply_templates.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SCRIPT = _script()


def _tsv(name: str) -> list[list[str]]:
    return list(csv.reader((MIRROR / name).open(encoding="utf-8", newline=""), delimiter="\t"))


def _bd_op() -> tuple[list[str], dict[str, list[str]]]:
    rows = _tsv("БД.ОП.tsv")
    return rows[1], {row[0].strip(): row for row in rows[2:] if row and row[0].strip()}


# ── payload ──

def test_payload_is_one_card_with_the_neighbours_shape():
    assert [item["code"] for item in PAYLOAD] == CODES
    item = PAYLOAD[0]
    edit = normalize_record_edit(item["record"])
    assert edit.name == "Монтаж длинной трубки"
    assert edit.safety.startswith("ВАЖНО! ТРЕБОВАНИЕ БЕЗОПАСНОСТИ:")
    assert [step.kind for step in edit.steps] == ["Операция"] * 5 + ["Контроль"]  # условия — шагами до работы, контроль — после
    text = " ".join(step.text for step in edit.steps)
    for word in ("заусенц", "без перекрещивания", "не цеплялись", "без перекрута и растяжения", "по чертежу", "рулеткой"):
        assert word in text, word
    assert [tool.name for tool in edit.tooling] == ["Рулетка измерительная металлическая ГОСТ 7502-98"]
    assert item["create"]["row"]["copy_of"] == item["analog"]["code"] == ANALOG
    assert "предварительно" in item["analog"]["note"] and "проверить" in item["analog"]["note"]


def test_only_standards_of_the_repo_base_and_no_invented_clauses():
    """В шагах нет ссылок на пункты стандартов; дефекты — только строки СТО ФРАК-001-2026, разд. 4.5, по имени."""
    item = PAYLOAD[0]
    assert not re.search(r"п\. \d", " ".join(f"{s['text']} {s['tolerance']}" for s in item["record"]["steps"]))
    assert sto_section(CODE)["section"] == "4.5" and default_grade(CODE) == (FITTER, "3")
    text = item["record"]["defects"]
    assert text.startswith("ТИПОВЫЕ ДЕФЕКТЫ — по СТО ФРАК-001-2026, разд. 4.5")
    found = re.findall(r"(?:^|; )(\d+\.\d+\.\d+) ([^;\n]+?)(?=;|\.\n|\.$)", text, re.M)
    assert found
    for code, name in found:
        row = sto_defect(code)
        assert row is not None and row["defect"] == name.strip(), (code, name)


HEAT_OLD = {item["code"]: item["record"] for item in json.loads(
    (ROOT / "docs" / "data" / "operation-templates-2026-10-23" / "payload.json").read_text(encoding="utf-8"))}
TEXTS = json.loads((FOLDER / "heat-long-texts.json").read_text(encoding="utf-8"))
ROWS = json.loads((FOLDER / "heat-rows.json").read_text(encoding="utf-8"))
HEAT = ["HEAT_TYT_long", "HEAT_TTK_long"]


def test_corrected_texts_of_the_heat_long_cards_are_ready_data():
    assert [item["code"] for item in TEXTS] == HEAT
    for item in TEXTS:
        was = HEAT_OLD[item["code"]]["steps"]
        assert item["old_steps"] == [{k: s[k] for k in ("kind", "text", "tolerance")} for s in was]  # прод-текст 03.12
        edit = normalize_record_edit({**HEAT_OLD[item["code"]], "steps": item["steps"]})
        assert [s.kind for s in edit.steps] == ["Операция"] * 4 + ["Контроль"] * 2
        text = " ".join(s["text"] for s in item["steps"])
        for word in ("участок жгута", "последовательно по участкам", "остыть", "рулеткой", "от середины к торцам"):
            assert word in text, (item["code"], word)
        assert not re.search(r"п\. \d", text + " ".join(s["tolerance"] for s in item["steps"]))
        assert [tool["name"] for tool in item["add_tooling"]] == ["Рулетка измерительная металлическая ГОСТ 7502-98"]
    assert "валик клея" in json.dumps(TEXTS[1], ensure_ascii=False) and "валик" not in json.dumps(TEXTS[0]["steps"], ensure_ascii=False)


def test_heat_rows_are_per_metre_and_the_mirror_carries_them():
    header, ops = _bd_op()
    cols = {name: header.index(name) for name in ("Тип операции", "Скорость проката, сек/м", "Скорость работы инструмента", "Время ручных работ")}
    for edit, (fixed, per_metre) in zip(ROWS, ((10, 30), (20, 55))):
        row = ops[edit["code"]]
        assert {key: row[header.index(key)] for key in edit["new"]} == edit["new"]
        from app.workflows.techcard_build import operation_linear_timing
        timing = operation_linear_timing({name: value for name, value in zip(header, row) if name.strip()})
        seconds = linear_seconds(timing, Decimal("1.4"))
        assert abs(seconds - (fixed + Decimal("1.4") * per_metre)) < Decimal("0.1"), (edit["code"], seconds)
        assert linear_seconds(timing, Decimal("0.05")) == Decimal(15 if edit["code"] == "HEAT_TYT_long" else 27)  # нижняя граница — ручные


# ── зеркало БД.ОП и время от длины ──

def _mirror_row() -> dict[str, str]:
    header, ops = _bd_op()
    return {name: value for name, value in zip(header, ops[CODE]) if name.strip()}


def test_mirror_row_is_the_analog_with_the_per_metre_norm():
    header, ops = _bd_op()
    mine, analog = ops[CODE], ops[ANALOG]
    norms = PAYLOAD[0]["create"]["row"]["norms"]
    assert {key: analog[header.index(key)] for key in norms} == PAYLOAD[0]["analog"]["norms"]
    assert {key: mine[header.index(key)] for key in norms} == norms
    changed = {header.index(key) for key in norms} | {0}
    assert [c for i, c in enumerate(mine) if i not in changed] == [c for i, c in enumerate(analog) if i not in changed]
    assert ops["CUT_TUT_long"][header.index("Тип операции")] == "Погонный"  # тот же тип, что у резки длинной трубки


@pytest.mark.parametrize(("length", "seconds"), [(1400, "33"), (3700, "79"), (1200, "29"), (4000, "85")])
def test_time_is_five_seconds_plus_twenty_per_metre(length, seconds):
    from app.workflows.techcard_build import operation_linear_timing

    timing = operation_linear_timing(_mirror_row())
    assert timing is not None and timing["rollSpeed"] == "0,05"
    assert linear_seconds(timing, Decimal(length) / 1000) == Decimal(seconds)


def _op_norm(op: dict, quantity: int = 60) -> str:
    config = enrich_linear_timing({"partQty": quantity, "ops": [op]}, [_mirror_row()])
    return _time(config["ops"][0], config, "Результат")[0]["norm"]


def test_pvc_trunk_tube_time_comes_from_its_length():
    trunk = {"type": "insWrap", "opNum": CODE, "wrapKind": "tube", "wrapCut": True, "wrapLen": "1400", "tPrep": "120", "tOp": "25"}
    assert _op_norm(trunk) == "33"            # 33 с × 60 / 60
    assert _op_norm({**trunk, "wrapLen": "3700"}) == "79"
    assert _op_norm({**trunk, "tutCount": 2}) == "66"
    assert _op_norm({k: v for k, v in trunk.items() if k != "wrapLen"}) == "25"  # длины нет — «Время операции» строки


def test_shrink_layer_on_a_branch_takes_its_time_from_the_layer_length():
    layer = {"type": "insTut", "opNum": CODE, "tubeLen": "1400", "tutCount": 1, "tOp": ""}
    assert _op_norm(layer) == "33"
    assert _op_norm({**layer, "tubeLen": "3700"}) == "79"


def test_shrink_of_a_layer_has_no_time_until_its_row_is_per_metre_then_it_comes_from_the_length():
    heat = {"type": "heatTut", "opNum": "HEAT_TYT_long", "tubeLen": "1400", "tutCount": 1, "tOp": ""}
    assert _time(heat, {"partQty": 60, "ops": [heat]}, "Результат")[0]["norm"] == ""  # строка статичная: linearTiming нет
    row = {"opNumber": "HEAT_TYT_long", "Номер": "HEAT_TYT_long", "Тип операции": "Погонный", "Скорость проката, сек/м": "0,03333",
           "Скорость работы инструмента": "10", "Кол-во операций инструмента": "1"}
    config = enrich_linear_timing({"partQty": 60, "ops": [heat]}, [row])
    assert _time(config["ops"][0], config, "Результат")[0]["norm"] == "52"  # 10 + 1,4 / 0,03333 = 52,0 с


def test_the_sheet_gets_the_tube_length_and_name_for_its_figure():
    from app.modules.techcards.etk_builder import _fields

    trunk = {"type": "insWrap", "opNum": CODE, "wrapKind": "tube", "wrapLen": "1400", "wrapName": "Трубка ТВ-40 12мм"}
    assert _fields(trunk, {}) == {"tubeLen": "1400", "tubeName": "Трубка ТВ-40 12мм"}
    assert _fields({"type": "insTut", "opNum": CODE, "tubeLen": "300", "tutArt": "ТУТ 16/8мм"}, {}) == {"tubeLen": "300", "tubeName": "ТУТ 16/8мм"}
    assert _fields({"type": "insTut", "opNum": CODE}, {}) == {}                       # длины и материала нет — пробел, не выдумка
    assert "tubeLen" not in _fields({"type": "insWrap", "opNum": "INS_TUT", "wrapLen": "1400"}, {})  # чужие карты не трогаются


def test_short_sleeve_and_old_cards_keep_their_fixed_norm():
    short = {"type": "insTut", "opNum": "INS_TUT", "tutCount": 4, "tOp": "3"}
    assert _op_norm(short) == "12"  # 3 с × 4 × 60 / 60
    # Старая карта: рукав ПВХ на карте INS_TUT, строки «Погонный» у кода нет — длина времени не меняет.
    old = {"type": "insWrap", "opNum": "INS_TUT", "wrapKind": "tube", "wrapCut": True, "wrapLen": "1400", "tOp": "3"}
    assert _op_norm(old) == "3"


# ── скрипт записи ──

@pytest.fixture()
def sessions():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    engine.dispose()


def _uow(sessions):
    return NewOperationUnitOfWork(SqlAlchemyTechcardsUnitOfWork(sessions))


def _production(sessions, *, extra_rows=()):
    """Карта аналога и строки БД.ОП из зеркала — как на проде до записи (нового кода нет)."""
    header, ops = _bd_op()
    with _uow(sessions) as uow:
        create_operation_templates_in(new_operation(ANALOG, "Операция"), ACTOR, NOW, uow)
        uow.commit()
    for code in (ANALOG, "CUT_TUT_long", *extra_rows):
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


def _run(sessions, payload=PAYLOAD, *, apply=True, edits=None, texts=None):
    with _uow(sessions) as uow:
        result = SCRIPT.apply_payload(payload, uow, who=SCRIPT.actor(), now=NOW, edits=edits, texts=texts)
        if apply:
            uow.commit()
    return result


def _rollback(sessions, data):
    with _uow(sessions) as uow:
        result = SCRIPT.rollback(data, uow, who=SCRIPT.actor(SCRIPT.ROLLBACK_AUTHOR), now=NOW)
        uow.commit()
    return result


def test_dry_run_leaves_nothing_then_apply_adds_the_card_and_the_row_and_changes_no_existing_one(sessions):
    _production(sessions)
    before_rows = _op_rows(sessions)
    with sessions() as session:
        before_cards = {row.code: (row.raw_rows, row.edited) for row in session.scalars(select(OperationCardTemplateRow))}
        requests = set(session.scalars(select(RefreshRequestRow.id)))

    dry = _run(sessions, apply=False)
    assert dry["created"] == CODES and dry["rows_created"] == CODES and dry["refused"] == []
    assert _codes(sessions) == {ANALOG} and _op_rows(sessions) == before_rows
    with sessions() as session:
        assert set(session.scalars(select(RefreshRequestRow.id))) == requests

    result = _run(sessions)
    assert result["created"] == CODES and result["rows_created"] == CODES
    with sessions() as session:
        rows = {row.code: row for row in session.scalars(select(OperationCardTemplateRow))}
        events = [row.event_type for row in session.scalars(select(AuditEventRow).where(AuditEventRow.actor_name == SCRIPT.AUTHOR))]
        assert {code: (row.raw_rows, row.edited) for code, row in rows.items() if code in before_cards} == before_cards
    assert set(rows) == {CODE, ANALOG}
    assert rows[CODE].category == "Монтаж" and rows[CODE].title == "INS_TUT_long | Монтаж длинной трубки"
    assert rows[CODE].saved_by == rows[CODE].edited_by == SCRIPT.AUTHOR
    assert events.count("techcards.operation_template_created") == 1
    with _uow(sessions) as uow:
        card = uow.operation_cards.get(rows[CODE].id)
        assert SCRIPT.card_hash(card) == SCRIPT.card_hash(normalize_record_edit(PAYLOAD[0]["record"]))

    ops = _op_rows(sessions)
    assert {code: fields for code, fields in ops.items() if code in before_rows} == before_rows
    mine = ops[CODE]
    assert (mine["Тип операции"], mine["Скорость проката, сек/м"], mine["Скорость работы инструмента"],
            mine["Кол-во операций инструмента"], mine["tPrep"], mine["tOp"]) == ("Погонный", "0,05", "5", "1", "120", "25,00")
    assert mine["Машина"] == before_rows[ANALOG]["Машина"] == ""
    # Записанная строка даёт те же секунды, что зеркало: 5 с + 20 с/м.
    from app.workflows.techcard_build import operation_linear_timing
    assert linear_seconds(operation_linear_timing(mine), Decimal("1.4")) == Decimal(33)

    again = _run(sessions)
    assert (again["created"], again["rows_created"]) == ([], [])
    assert again["unchanged"] == CODES and again["rows_kept"] == CODES


def test_a_row_already_loaded_from_the_mirror_is_kept_not_duplicated(sessions):
    _production(sessions, extra_rows=CODES)
    result = _run(sessions)
    assert result["created"] == CODES and result["rows_created"] == [] and result["rows_kept"] == CODES


def test_an_analog_with_other_norms_refuses_the_whole_write(sessions):
    _production(sessions)
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        record = next(r for r in uow.tech_operations.list(tab=TechOperationTab.OPERATION, query="", limit=100)
                      if r.fields["opNumber"] == ANALOG)
    from app.modules.references.application import FieldEdit, _edit_in
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        _edit_in(record.id, (FieldEdit(field="Время Операции", old="25,00", value="30,00"),), NOW, uow)
        uow.commit()
    with pytest.raises(SCRIPT.Refused, match=f"{CODE}: нормы аналога {ANALOG}"):
        _run(sessions)
    assert _codes(sessions) == {ANALOG} and CODE not in _op_rows(sessions)


def test_a_card_of_the_code_written_by_someone_else_refuses_the_whole_write(sessions):
    _production(sessions)
    with _uow(sessions) as uow:
        create_operation_templates_in(new_operation(CODE, "Монтаж"), ACTOR, NOW, uow)
        uow.commit()
    with pytest.raises(SCRIPT.Refused, match=f"{CODE}: карта уже есть"):
        _run(sessions)


def test_rollback_removes_exactly_the_created_card_and_row(sessions):
    _production(sessions)
    before_rows = _op_rows(sessions)
    data = json.loads(json.dumps(_run(sessions)["rollback"], ensure_ascii=False))
    assert _rollback(sessions, data) == {"deleted": CODES, "rows_deleted": CODES}
    assert _codes(sessions) == {ANALOG} and _op_rows(sessions) == before_rows
    assert _rollback(sessions, data) == {"deleted": [], "rows_deleted": []}


def test_rollback_refuses_when_the_card_was_edited_after_the_write(sessions):
    _production(sessions)
    data = _run(sessions)["rollback"]
    with _uow(sessions) as uow:
        uow.operation_cards.edit(CODE, normalize_record_edit({**PAYLOAD[0]["record"], "name": "Другое"}), changed_at=NOW, changed_by="Технолог")
        uow.commit()
    with pytest.raises(SCRIPT.Refused, match=CODE):
        _rollback(sessions, data)
    assert CODE in _codes(sessions) and CODE in _op_rows(sessions)


def test_artifacts_have_lf_line_endings():
    for name in ("payload.json", "apply_templates.py", "check.py", "README.md"):
        assert b"\r\n" not in (FOLDER / name).read_bytes(), name


# ── усадка длинной трубки: ячейки строк и тексты прод-карт ──

PROD_DEFECTS = "ТИПОВЫЕ ДЕФЕКТЫ — текст прод-карты (ред. 4), его скрипт не трогает"


def _heat_seed(sessions):
    """Прод до записи: карты HEAT_*_long с прежними шагами (дефекты и безопасность — свои) и прежние ячейки строк (статичные)."""
    header, ops = _bd_op()
    with _uow(sessions) as uow:
        for code in HEAT:
            create_operation_templates_in(new_operation(code, "Усадка"), ACTOR, NOW, uow)
            uow.operation_cards.edit(code, normalize_record_edit({**HEAT_OLD[code], "defects": PROD_DEFECTS}), changed_at=NOW, changed_by="СТО ФРАК-001 ред. 4")
        uow.commit()
    for code in HEAT:
        fields = {name: value for name, value in zip(header, ops[code]) if name.strip()}
        fields.update(next(edit for edit in ROWS if edit["code"] == code)["old"])
        create_record(CreateRecordCommand(TechOperationTab.OPERATION, fields, ACTOR, NOW), SqlAlchemyReferencesUnitOfWork(sessions))


def _steps(sessions, code):
    with _uow(sessions) as uow:
        row = next(r for r in uow.operation_cards.sheets() if r.code == code)
        card = uow.operation_cards.get(row.id)
        return [{"kind": s.kind, "text": s.text, "tolerance": s.tolerance} for s in card.steps], card


def test_dry_run_shows_old_and_new_then_apply_writes_cells_and_texts_keeping_defects(sessions):
    _production(sessions)
    _heat_seed(sessions)
    before = _op_rows(sessions)
    dry = _run(sessions, apply=False, edits=ROWS, texts=TEXTS)
    shown = "\n".join(dry["changes"])
    assert "HEAT_TYT_long · Тип операции: «Статичный» → «Погонный»" in shown
    assert "HEAT_TTK_long · Скорость проката, сек/м: «» → «0,01818»" in shown
    assert "шагов 5 → 6" in shown
    assert _op_rows(sessions) == before and _steps(sessions, "HEAT_TYT_long")[0] == TEXTS[0]["old_steps"]

    result = _run(sessions, edits=ROWS, texts=TEXTS)
    assert result["rows_edited"] == HEAT and result["texts_edited"] == HEAT
    ops = _op_rows(sessions)
    for edit in ROWS:
        assert {key: ops[edit["code"]][key] for key in edit["new"]} == edit["new"]
        assert ops[edit["code"]]["tOp"] == before[edit["code"]]["tOp"]  # «Время Операции» — запасное — то же
    for item in TEXTS:
        steps, card = _steps(sessions, item["code"])
        assert steps == item["steps"] and card.defects == PROD_DEFECTS and card.name == "Усадка"
        assert [tool.name for tool in card.tooling][-1] == "Рулетка измерительная металлическая ГОСТ 7502-98"
    with sessions() as session:
        events = [row.event_type for row in session.scalars(select(AuditEventRow).where(AuditEventRow.actor_name == SCRIPT.AUTHOR))]
    assert events.count("techcards.operation_row_edited") == 2 and events.count("techcards.operation_template_text_edited") == 2

    again = _run(sessions, edits=ROWS, texts=TEXTS)
    assert (again["rows_edited"], again["texts_edited"]) == ([], []) and again["edits_kept"] == HEAT and again["texts_kept"] == HEAT


def test_unexpected_text_or_cells_refuse_the_whole_write(sessions):
    _production(sessions)
    _heat_seed(sessions)
    with _uow(sessions) as uow:  # карту правили после 03.12
        uow.operation_cards.edit("HEAT_TTK_long", normalize_record_edit({**HEAT_OLD["HEAT_TTK_long"], "steps": HEAT_OLD["HEAT_TTK_long"]["steps"][:3]}),
                                 changed_at=NOW, changed_by="Технолог")
        uow.commit()
    with pytest.raises(SCRIPT.Refused, match="HEAT_TTK_long: шаги карты сейчас не прежние"):
        _run(sessions, edits=ROWS, texts=TEXTS)
    assert CODE not in _codes(sessions) and _steps(sessions, "HEAT_TYT_long")[0] == TEXTS[0]["old_steps"]
    assert _op_rows(sessions)["HEAT_TYT_long"]["Тип операции"] == "Статичный"

    other = [{**ROWS[0], "old": {**ROWS[0]["old"], "Тип операции": "Переменный"}}, ROWS[1]]
    with pytest.raises(SCRIPT.Refused, match="HEAT_TYT_long: ячейки строки сейчас"):
        _run(sessions, edits=other)


def test_rollback_restores_cells_and_texts_and_refuses_after_a_later_edit(sessions):
    _production(sessions)
    _heat_seed(sessions)
    before = _op_rows(sessions)
    data = json.loads(json.dumps(_run(sessions, edits=ROWS, texts=TEXTS)["rollback"], ensure_ascii=False))
    done = _rollback(sessions, data)
    assert done["edits_restored"] == sorted(HEAT) and done["texts_restored"] == sorted(HEAT)
    ops = _op_rows(sessions)
    assert ops["HEAT_TYT_long"]["Тип операции"] == "Статичный" and ops["HEAT_TYT_long"]["Скорость проката, сек/м"] == ""
    assert _steps(sessions, "HEAT_TTK_long")[0] == TEXTS[1]["old_steps"]

    data = _run(sessions, edits=ROWS, texts=TEXTS)["rollback"]
    with _uow(sessions) as uow:
        uow.operation_cards.edit("HEAT_TYT_long", normalize_record_edit({**HEAT_OLD["HEAT_TYT_long"], "name": "Усадка 2"}), changed_at=NOW, changed_by="Технолог")
        uow.commit()
    with pytest.raises(SCRIPT.Refused, match="HEAT_TYT_long"):
        _rollback(sessions, data)


def test_dry_run_lists_the_etks_that_use_the_heat_cards(sessions, monkeypatch):
    from app.modules.techcards.infrastructure import SqlAlchemyOperationCardRepository
    _production(sessions)
    _heat_seed(sessions)
    real = SqlAlchemyOperationCardRepository.card_documents_using

    def using(self, template_id, code):
        return real(self, template_id, code) + ([(UUID(int=9), "100К.1", "КБ1", "Жгут", "Выдана", 3, [], {}, True)] if code == "HEAT_TYT_long" else [])
    monkeypatch.setattr(SqlAlchemyOperationCardRepository, "card_documents_using", using)
    shown = "\n".join(_run(sessions, apply=False, edits=ROWS, texts=TEXTS)["changes"])
    assert "HEAT_TYT_long · ЭТК с картой: 100К.1 КБ1 (Выдана, ревизия 3) — после правки текста получит новую ревизию" in shown


def test_check_py_reports_states_and_the_unchanged_time_of_an_issued_etk(tmp_path):
    import subprocess
    import sys
    from app.modules.techcards.infrastructure import ProjectTechcardRow

    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'c.db'}")
    create_schema(engine)
    live = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    _production(live)
    _heat_seed(live)
    # Выданная ЭТК с усадкой на HEAT_TYT_long без длины слоя: 60 шт × 15 с запасного времени строки.
    heat = {"type": "heatTut", "opKey": "heatHs", "opNum": "HEAT_TYT_long", "tOp": "15", "tPrep": "600", "tutCount": 60}
    with live() as session:
        session.add(ProjectTechcardRow(id=UUID(int=5), version=1, project="100К.1", item_index="КБ1", product_name="Жгут", source_calculation="",
                                       status="Выдана", revision=7, document={"build_config": {"partQty": 1, "ops": [heat]}}, manual_operation_keys=[],
                                       created_at=NOW, updated_at=NOW))
        session.commit()
    env = {**__import__("os").environ, "ERP_DATABASE_URL": f"sqlite+pysqlite:///{tmp_path / 'c.db'}", "PYTHONPATH": str(ROOT / "backend"), "PYTHONUTF8": "1"}
    run = lambda: subprocess.run([sys.executable, str(FOLDER / "check.py")], env=env, capture_output=True, text=True, encoding="utf-8", check=True).stdout
    before = run()
    assert "ячейки HEAT_TYT_long — прежние" in before and "текст HEAT_TTK_long — прежние" in before
    assert "ЭТК 100К.1 КБ1 (Выдана): HEAT_TYT_long heatHs — время, мин на партию: 15 → 15" in before and "ИЗМЕНИТСЯ" not in before
    _run(live, edits=ROWS, texts=TEXTS)
    after = run()
    assert "ячейки HEAT_TYT_long — новые" in after and "текст HEAT_TTK_long — новые" in after
