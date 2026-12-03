"""Operation templates after СТО ФРАК-001-2026 ред. 4 and СТО ФРАК-003-2026 (docs/data/operation-templates-sto-r4).

The script rewrites the production texts in place: no «ред. N» after the СТО designation, moved coax rows under their
own СТО ФРАК-003-2026 header (coax operations only), merged / retired rows gone, ред. 3 names refreshed, a person's
wording kept and flagged. Seeded from the historical deliveries (23.10 audit + 23.11 readability), as production holds
them."""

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

from app.modules.techcards.application import ERP_TEMPLATE_AUTHOR, create_operation_templates_in, new_operation
from app.modules.techcards.infrastructure import OperationCardTemplateRow, RefreshRequestRow, SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.operation_cards import normalize_record_edit, parse_operation_template
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow, create_schema
from app.workflows.new_operation import NewOperationUnitOfWork

ROOT = Path(__file__).resolve().parents[3]
FOLDER = ROOT / "docs" / "data" / "operation-templates-sto-r4"
AUDIT = json.loads((ROOT / "docs/data/operation-templates-2026-10-23/payload.json").read_text(encoding="utf-8"))
READABLE = json.loads((ROOT / "docs/data/operation-templates-etk-readability/payload.json").read_text(encoding="utf-8"))
ERP = json.loads((ROOT / "backend/data/techcard-library-erp.json").read_text(encoding="utf-8"))["templates"]
CODES = json.loads((FOLDER / "sto-codes.json").read_text(encoding="utf-8"))
ACTOR = Actor(id=UUID("40000000-0000-0000-0000-000000000001"), name="Технолог", department="Производство")
NOW = datetime(2026, 12, 3, 18, 0)
CODE = r"\d+\.\d+\.\d+(?:\.\d+)?"


def _script():
    spec = importlib.util.spec_from_file_location("apply_sto_r4_1203", FOLDER / "apply_sto_r4.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SCRIPT = _script()


def _records() -> dict[str, dict]:
    """Production content: the 23.10 audit record of every code, the 23.11 readability record over its 24 codes."""
    records = {item["code"]: item["record"] for item in AUDIT}
    records |= {item["code"]: item["record"] for item in READABLE}
    return records


RECORDS = _records()


# ── frozen СТО rows ──

def _rows(path: Path) -> tuple[dict, dict]:
    rows, sections = {}, {}

    def walk(items):
        for item in items:
            sections[item["code"]] = item["title"]
            for row in item.get("rows") or []:
                rows[row["code"]] = {"defect": row["defect"], "class": row["class"]}
            walk(item.get("subsections") or [])
    walk(json.loads(path.read_text(encoding="utf-8"))["sections"])
    return rows, sections


def test_frozen_rows_are_the_sto_files_of_this_release():
    sto001 = json.loads((ROOT / "backend/data/sto-frak-001-2026.json").read_text(encoding="utf-8"))
    assert (CODES["sto001_rows"], CODES["sto001_sections"]) == _rows(ROOT / "backend/data/sto-frak-001-2026.json")
    assert (CODES["sto003_rows"], CODES["sto003_sections"]) == _rows(ROOT / "backend/data/sto-frak-003-2026.json")
    rev4, _ = _rows(ROOT / "backend/tests/fixtures/sto-frak-001-2026-r4.json")
    assert CODES["rev4_names"] == {code: row["defect"] for code, row in rev4.items()}
    rev3 = json.loads((Path(__file__).with_name("sto_rev3_defect_names.json")).read_text(encoding="utf-8"))
    assert {code: row["defect"] for code, row in CODES["rev3_rows"].items()} == rev3
    assert CODES["moved_codes"] == sto001["moved_codes"] and CODES["retired_codes"] == sto001["retired_codes"]
    sto003 = json.loads((ROOT / "backend/data/sto-frak-003-2026.json").read_text(encoding="utf-8"))
    assert sto003["code_map"] == CODES["moved_codes"]
    assert set(CODES["moved_codes"].values()) == set(CODES["sto003_rows"])
    assert SCRIPT.load_codes().moved_sections == {"4.4.5", "4.8"}


def test_coax_operations_follow_the_td_sto_mapping():
    expected = {"INS_housing_COAX": "5.6", "INS_housing_COAX_clamp": "5.6", "PRS_CAP_COAX": "5.6", "SDR_COAX_pin": "5.5",
                "SDR_COAX_housing": "5.5", "PRS_MHF_LK": "5.4", "PRS_SLEEVE_coax": "5.3", "CUT_COAX+1strip": "5.1",
                "STRIP_COAX_auto": "5.2", "INS_SLEEVE_coax": "5.7",
                "PRS_FAKRA_ST_PIN": "5.3", "PRS_HFM_SHIELD": "5.3", "PRS_PIN_coax": "5.3", "STRIP_FAKRA_RA": "5.2",
                "STRIP_HFM": "5.2", "SDR_FAKRA_BH_PIN": "5.5", "INS_FAKRA_ST_SEAL": "5.6", "INS_HFM_PREP": "5.6"}
    assert {code: SCRIPT.coax_section(code) for code in expected} == expected
    assert not any(SCRIPT.is_coax(code) for code in ("CUT_WIRE+1crimp", "INS_CAP", "HEAT_TYT_short", "CTRL_VSWR_coax"))


# ── the transform on text ──

def _rewrite(text, operation="SDR_DB"):
    notes = SCRIPT.Notes()
    return SCRIPT.rewrite_defects(text, operation, SCRIPT.load_codes(), notes), notes


def test_merged_rows_take_their_target_once_and_the_retired_row_goes():
    text = ("ТИПОВЫЕ ДЕФЕКТЫ — по СТО ФРАК-001-2026, ред. 3, разд. 4.4.2 «Пайка: общие дефекты (все паяные соединения)»:\n"
            "1. Значительные — не допускаются:\n4.4.2.2 Недолив припоя; 4.4.2.9 Оголённая жила между изоляцией и пайкой "
            "сверх нормы.\n2. Малозначительные — допускаются только перечисленные:\n4.6.9 Маркировка: смещение.\n"
            "Критерии, метод контроля и действие — по СТО ФРАК-001-2026, ред. 3; при расхождении приоритет у КД.")
    result, notes = _rewrite(text)
    assert result == ("ТИПОВЫЕ ДЕФЕКТЫ — по СТО ФРАК-001-2026, разд. 4.4.2 «Пайка: общие дефекты (все паяные соединения)»:\n"
                      "1. Значительные — не допускаются:\n4.4.2.2 Недолив припоя; 4.4.2.8 Зазор изоляции до пайки вне нормы.\n"
                      "Критерии, метод контроля и действие — по СТО ФРАК-001-2026; при расхождении приоритет у КД.")
    assert (notes.remapped, notes.refreshed, notes.dropped, notes.check) == (1, 1, 1, [])
    both = text.replace("4.4.2.2 Недолив припоя", "4.4.2.8 Изоляция в припое, зазор до пайки меньше нормы")
    assert _rewrite(both)[0].count("4.4.2.8 ") == 1 and "4.4.2.9" not in _rewrite(both)[0]


def test_a_persons_wording_keeps_its_text_under_the_new_code_and_is_flagged():
    text = ("ТИПОВЫЕ ДЕФЕКТЫ — по СТО ФРАК-001-2026, ред. 3, разд. 4.1 «Резка»:\n1. Значительные — не допускаются:\n"
            "4.1.2 Надрезы, царапины, потёртости изоляции без оголения жилы; 4.1.6 Распушение оплётки (лупа ×4).")
    result, notes = _rewrite(text, "CUT_COAX_auto")
    assert result.endswith("ТИПОВЫЕ ДЕФЕКТЫ — по СТО ФРАК-003-2026, разд. 5.1 «Резка коаксиального кабеля»:\n"
                           "1. Значительные — не допускаются:\n5.1.2 Распушение оплётки (лупа ×4).")
    assert len(notes.check) == 1 and "ручная правка — проверить" in notes.check[0] and "4.1.6 → 5.1.2" in notes.check[0]
    # a wire card drops the coax row copied with its whole 001 section — nothing to check there
    wire, wire_notes = _rewrite(text, "CUT_WIRE_auto")
    assert "СТО ФРАК-003" not in wire and "4.1.6" not in wire
    # ...but a person's own wording of that row is never dropped silently: it goes to the «check» list
    assert len(wire_notes.check) == 1 and "4.1.6" in wire_notes.check[0] and "ручная правка — проверить" in wire_notes.check[0]
    ours = text.replace("Распушение оплётки (лупа ×4)", SCRIPT.load_codes().rev4["4.1.6"])
    assert _rewrite(ours, "CUT_WIRE_auto")[1].check == []


def test_a_coax_card_left_with_free_text_only_keeps_a_parsable_001_header():
    name = SCRIPT.load_codes().rev4["4.1.6"]
    text = ("ТИПОВЫЕ ДЕФЕКТЫ — по СТО ФРАК-001-2026, ред. 3, разд. 4.1 «Резка»:\n1. Значительные — не допускаются:\n"
            f"4.1.6 {name}\nДополнительно: проверять длину по ЭТК.")
    first, _ = _rewrite(text, "CUT_COAX_auto")
    header = first.split("\n")[0]
    assert header == "ТИПОВЫЕ ДЕФЕКТЫ — по СТО ФРАК-001-2026, разд. 4.1 «Резка»:" and not header.endswith(", :")
    assert "Дополнительно: проверять длину по ЭТК." in first and "по СТО ФРАК-003-2026, разд. 5.1" in first
    second, notes = _rewrite(first, "CUT_COAX_auto")
    assert second == first and (notes.remapped, notes.dropped, notes.check) == (0, 0, [])


def test_free_text_references_follow_the_code_and_lose_the_revision():
    codes, notes = SCRIPT.load_codes(), SCRIPT.Notes()
    rewrite = lambda text: SCRIPT.rewrite_references(text, codes, notes, "шаг 1")  # noqa: E731
    assert rewrite("положение контакта — по СТО ФРАК-001-2026, 4.8.1") == "положение контакта — по СТО ФРАК-003-2026, 5.6.1"
    assert rewrite("(СТО ФРАК-001-2026, 4.4.2.12).") == "(СТО ФРАК-001-2026, 4.4.2.12)."
    assert rewrite("по СТО ФРАК-001-2026, 4.4.2.12, 4.4.5.3") == "по СТО ФРАК-001-2026, 4.4.2.12; СТО ФРАК-003-2026, 5.5.3"
    assert rewrite("по СТО ФРАК-001-2026, ред. 3, раздел 4.6") == "по СТО ФРАК-001-2026, раздел 4.6"
    assert notes.check == []
    assert rewrite("по СТО ФРАК-001-2026, раздел 4.8") == "по СТО ФРАК-001-2026, раздел 4.8"
    assert len(notes.check) == 1 and "раздел перенесён" in notes.check[0]


# ── the guarded script on the production seed ──

@pytest.fixture()
def sessions():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    engine.dispose()


def _uow(sessions):
    return NewOperationUnitOfWork(SqlAlchemyTechcardsUnitOfWork(sessions))


def _production(sessions, records=RECORDS):
    with _uow(sessions) as uow:
        for code, record in records.items():
            create_operation_templates_in(new_operation(code, record["name"]), ACTOR, NOW, uow)
            uow.operation_cards.edit(code, normalize_record_edit(record), changed_at=NOW,
                                     changed_by="Аудит ГОСТ Р 23.10.2026")
        uow.commit()


def _run(sessions, *, expect=None, commit=True):
    with _uow(sessions) as uow:
        result, plan, rollback = SCRIPT.apply_sto_r4(uow, who=SCRIPT.actor(), now=NOW, expect=expect, lock=commit)
        if commit:
            uow.commit()
    return result, plan, rollback


def _cards(sessions) -> dict:
    with _uow(sessions) as uow:
        return {card.code: SCRIPT.card_record(card) for card in uow.operation_cards.list()}


def _hashes(sessions) -> dict:
    return {code: SCRIPT.record_hash(record) for code, record in _cards(sessions).items()}


def _texts(record) -> list[str]:
    return [record["name"], record["safety"], record["defects"], record["revision"],
            *(step[field] for step in record["steps"] for field in ("text", "tolerance"))]


def _cited(defects: str) -> list[tuple[str, str]]:
    """(document, code) of every defect row, by the header above it."""
    found, doc = [], None
    for line in defects.split("\n"):
        header = re.match(r"^ТИПОВЫЕ ДЕФЕКТЫ — по (СТО ФРАК-00\d-2026)", line)
        if header:
            doc = header.group(1)
        elif re.match(rf"^{CODE} ", line):
            found += [(doc, code) for code in re.findall(rf"(?:^|; )({CODE}) ", line)]
    return found


def test_dry_run_then_apply_rewrites_every_card_to_the_current_standards(sessions):
    _production(sessions)
    before = _hashes(sessions)
    result, plan, _ = _run(sessions, commit=False)
    assert _hashes(sessions) == before  # the dry run rolled everything back
    digest = SCRIPT.plan_hash(plan)

    result, plan, rollback = _run(sessions, expect=digest)
    assert SCRIPT.plan_hash(plan) == rollback["plan_hash"] == digest
    # The historical seed (123 codes): 121 cite ред. 3; CTRL_VSWR_coax, MARK_CONN_PAINT cite no revision or row.
    assert {key: len(values) for key, values in result.items()} == {"changed": 121, "unchanged": 2, "seed": 0, "error": 0}
    assert plan["totals"] == {"templates": 121, "remapped": 108, "refreshed": 159, "dropped": 59, "check": 0}
    assert len(rollback["templates"]) == 121

    cards = _cards(sessions)
    moved, retired = CODES["moved_codes"], CODES["retired_codes"]
    rows = {"СТО ФРАК-001-2026": CODES["sto001_rows"], "СТО ФРАК-003-2026": CODES["sto003_rows"]}
    for code, record in cards.items():
        for text in _texts(record):
            assert not re.search(r"СТО ФРАК-00\d-2026, ред\.", text), code
            for ref in re.findall(rf"СТО ФРАК-001-2026, ({CODE})", text):
                assert ref in rows["СТО ФРАК-001-2026"], (code, ref)
        for doc, cited in _cited(record["defects"]):
            assert cited not in moved and cited not in retired and cited in rows[doc], (code, doc, cited)
            name = re.search(rf"(?:^|; ){re.escape(cited)} ([^;\n]+?)(?=;|\.$)", record["defects"], re.M).group(1)
            assert name == rows[doc][cited]["defect"], (code, cited)  # ред. 3 names refreshed
        assert len(_cited(record["defects"])) == len(set(_cited(record["defects"]))), code
        section = SCRIPT.coax_section(code)
        if section:
            assert f"по СТО ФРАК-003-2026, разд. {section} «" in record["defects"] or \
                   f"; разд. {section} «" in record["defects"], code
        else:
            assert "СТО ФРАК-003" not in record["defects"], code
    assert "по СТО ФРАК-003-2026, 5.6.1" in cards["SDR_COAX_pin"]["steps"][6]["tolerance"]
    assert cards["CUT_COAX+1strip"]["defects"].endswith(
        "по СТО ФРАК-001-2026 и СТО ФРАК-003-2026; при расхождении приоритет у КД и ДИ изготовителя.")
    with sessions() as session:
        events = session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == "techcards.operation_template_sto_r4")).all()
        assert len(events) == 121
        assert session.scalar(select(RefreshRequestRow).where(RefreshRequestRow.reason == "template")) is not None
        signed = {row.code: row.edited_by for row in session.scalars(select(OperationCardTemplateRow))}
        assert {code for code, name in signed.items() if name != SCRIPT.AUTHOR} == {"CTRL_VSWR_coax", "MARK_CONN_PAINT"}

    again, plan, rollback = _run(sessions)  # idempotent
    assert len(again["changed"]) == 0 and len(again["unchanged"]) == 123 and rollback["templates"] == []
    assert _hashes(sessions) == {code: SCRIPT.record_hash(record) for code, record in cards.items()}


def test_a_hand_edited_line_is_kept_and_listed_for_review(sessions):
    _production(sessions)
    record = json.loads(json.dumps(RECORDS["CUT_COAX_auto"], ensure_ascii=False))
    record["defects"] = record["defects"].replace("4.1.7 Коаксиал: смещение центральной жилы",
                                                  "4.1.7 Смещение центральной жилы от оси (лупа ×4)")
    with _uow(sessions) as uow:
        uow.operation_cards.edit("CUT_COAX_auto", normalize_record_edit(record), changed_at=NOW, changed_by="Иванов И. И.")
        uow.commit()
    _, plan, rollback = _run(sessions)
    [entry] = [entry for entry in plan["templates"] if entry["code"] == "CUT_COAX_auto"]
    assert entry["check"] == ["дефекты: 4.1.7 → 5.1.3 «Смещение центральной жилы от оси (лупа ×4)» — "
                              "ручная правка — проверить"]
    assert plan["totals"]["check"] == 1
    defects = _cards(sessions)["CUT_COAX_auto"]["defects"]
    assert "5.1.3 Смещение центральной жилы от оси (лупа ×4)" in defects and "4.1.7" not in defects
    [saved] = [item for item in rollback["templates"] if item["code"] == "CUT_COAX_auto"]
    assert saved["columns"]["edited_by"] == "Иванов И. И."


def test_a_stale_plan_hash_writes_nothing(sessions):
    _production(sessions)
    _, plan, _ = _run(sessions, commit=False)
    with _uow(sessions) as uow:
        record = json.loads(json.dumps(RECORDS["INS_CAP"], ensure_ascii=False))
        record["steps"][0]["text"] += " Сверить с КД."
        uow.operation_cards.edit("INS_CAP", normalize_record_edit(record), changed_at=NOW, changed_by="Иванов И. И.")
        uow.commit()
    before = _hashes(sessions)
    with pytest.raises(ValueError, match="изменились после пробного прогона"):
        _run(sessions, expect=SCRIPT.plan_hash(plan))
    assert _hashes(sessions) == before
    with sessions() as session:
        assert not session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == "techcards.operation_template_sto_r4")).all()


def test_rollback_restores_the_exact_before_texts_and_refuses_after_a_later_edit(sessions):
    subset = {code: RECORDS[code] for code in ("CUT_COAX+1strip", "INS_housing_COAX", "SDR_COAX_pin", "SDR_DB", "INS_CAP")}
    _production(sessions, subset)
    before = _cards(sessions)
    with sessions() as session:
        columns = {row.code: (row.edited, row.edited_by, row.document) for row in session.scalars(select(OperationCardTemplateRow))}
    _, _, rollback = _run(sessions)
    rollback = json.loads(json.dumps(rollback, ensure_ascii=False))  # as the file round-trips it
    with _uow(sessions) as uow:
        restored = SCRIPT.rollback_sto_r4(rollback, uow, who=SCRIPT.actor(SCRIPT.ROLLBACK_AUTHOR), now=NOW)
        uow.commit()
    assert sorted(restored) == sorted(subset)
    assert _cards(sessions) == before
    with sessions() as session:
        assert {row.code: (row.edited, row.edited_by, row.document)
                for row in session.scalars(select(OperationCardTemplateRow))} == columns

    _, _, rollback = _run(sessions)
    with _uow(sessions) as uow:
        uow.operation_cards.edit("SDR_DB", normalize_record_edit(subset["SDR_DB"]), changed_at=NOW, changed_by="Иванов И. И.")
        uow.commit()
    with _uow(sessions) as uow, pytest.raises(ValueError, match="изменился после записи"):
        SCRIPT.rollback_sto_r4(rollback, uow, who=SCRIPT.actor(SCRIPT.ROLLBACK_AUTHOR), now=NOW)


def test_an_erp_seed_sheet_is_reported_not_overwritten(sessions):
    [sheet] = [item for item in ERP if item["title"].startswith("MARK_CONN_PAINT |")]
    rows = json.loads(json.dumps(sheet["rows"], ensure_ascii=False).replace(
        "СТО ФРАК-001-2026, раздел 4.6", "СТО ФРАК-001-2026, ред. 3, раздел 4.6"))
    card = parse_operation_template(source_id=sheet["id"], title=sheet["title"], category=sheet["category"], rows=rows)
    with _uow(sessions) as uow:
        uow.operation_cards.save_sheet(card, description="Шаблон ERP", saved_at=NOW, saved_by=ERP_TEMPLATE_AUTHOR)
        uow.commit()
    before = _hashes(sessions)
    result, plan, rollback = _run(sessions)
    assert [entry["outcome"] for entry in plan["templates"]] == ["seed"] and len(result["seed"]) == 1
    assert rollback["templates"] == [] and _hashes(sessions) == before
    # the release's own ERP seed carries no revision and no moved code
    assert not re.search(r"СТО ФРАК-00\d-2026, ред\.", json.dumps(ERP, ensure_ascii=False))


def test_artifacts_have_lf_line_endings():
    for path in (FOLDER / "apply_sto_r4.py", FOLDER / "README.md", FOLDER / "sto-codes.json"):
        assert b"\r\n" not in path.read_bytes(), path.name


def test_coax_operations_of_the_script_match_the_td_sto_rules():
    """Скрипт держит свою копию таблицы коаксиальных операций; она обязана совпадать с td_sto (разделы СТО-003)."""
    from app.modules.techcards.td_sto import _section_codes

    def script_section(code: str) -> str | None:
        return next((section for pattern, section in SCRIPT.COAX_OPERATIONS if pattern.search(code)), None)

    families = ("PRS_FAKRA_BH_SHIELD", "PRS_FAKRA_RA_CAP", "PRS_FAKRA_ST_PIN", "PRS_HFM_PIN", "PRS_HFM_SUPPORT", "PRS_PIN_coax",
                "STRIP_FAKRA_BH", "STRIP_FAKRA_RA", "STRIP_FAKRA_ST", "STRIP_HFM", "SDR_FAKRA_BH_PIN",
                "INS_FAKRA_BH_CONTACT", "INS_FAKRA_RA_HOUSING", "INS_FAKRA_ST_PREP", "INS_HFM_CONTACT", "INS_HFM_HOUSING")
    for code in (*RECORDS, *families):
        base = [section for section in _section_codes(code) if section.startswith("5.")]
        expected = script_section(code)
        assert (base[0] if base else None) == expected, code
