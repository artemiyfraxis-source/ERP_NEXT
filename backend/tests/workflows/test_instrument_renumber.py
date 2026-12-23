"""Перенумерация ИО/ВО (workflows/instrument_renumber): сопоставление, применение, повтор, отчёт перепечатки."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, delete, event, select
from sqlalchemy.orm import Session

import app.main  # noqa: F401 — все таблицы приложения (задания печати и их внешние ключи)
from app.modules.production.application import ConcurrentProductionUpdate
from app.modules.production.infrastructure import ProductionInstrumentRow, SqlAlchemyInstrumentRepository
from app.modules.production.instrument_number_history import InstrumentNumberHistoryRow
from app.modules.production.quality import next_instrument_numbers
from app.modules.production.traceability import InstrumentCategory, InstrumentKind, InstrumentStatus, MeasurementInstrument
from app.modules.references.infrastructure import EquipmentRecordRow, EquipmentTemplateToolRow
from app.modules.techcards.infrastructure import (
    OperationCardTemplateRow, ProjectTechcardRow, RefreshRequestRow, TechcardRevisionRow,
)
from app.modules.techcards.operation_cards import parse_operation_template
from app.modules.techcards.project_cards import TechcardStatus
from app.modules.warehouse.label_jobs import LabelJobRow
from app.shared.persistence import AuditEventRow
from app.workflows.instrument_renumber import (
    ACTOR, AUDIT_EVENT, LABEL_EVENT, format_report, main, plan_renames, run,
)
from tests.evidence_guards import evidence_unlocked
from tests.workflows.test_applicator_inventory_fix import engine, snapshot, unit  # noqa: F401 — фикстура
from tests.workflows.test_machines_api import machines_api, tokens_api  # noqa: F401 — фикстуры

T0 = datetime(2026, 11, 1, 9, 0, tzinfo=timezone.utc)
KINDS = {"СИ": "Средство измерений", "ИО": "Средство измерений", "ВО": "Принадлежность"}


def _item(number, category="СИ", name="Прибор"):
    kind = InstrumentKind.MEASURING if category != "ВО" else InstrumentKind.ACCESSORY
    return MeasurementInstrument(id=uuid4(), version=1, inventory_number=number, name=name, instrument_type="Тип",
                                 verification_number=None, verified_at=None, verification_due=None,
                                 status=InstrumentStatus.INACTIVE, kind=kind, category=InstrumentCategory(category))


def _row(number, category="СИ", name="Прибор", version=2):
    return ProductionInstrumentRow(id=uuid4(), version=version, inventory_number=number, name=name,
                                   instrument_type="Тип", kind=KINDS[category], category=category,
                                   status="Не используется", verification_number=None, verified_at=None,
                                   verification_due=None)


def _seed(engine, *rows):
    ids = {row.inventory_number: row.id for row in rows}
    with Session(engine) as session, session.begin():
        session.add_all(rows)
    return ids


def _numbers(engine):
    with Session(engine) as session:
        return {row.id: (row.inventory_number, row.version) for row in session.scalars(select(ProductionInstrumentRow))}


# --- сопоставление -------------------------------------------------------------------------------------------------


def test_mapping_follows_old_number_order_and_category_prefix():
    items = [_item("СИ.113", "ИО"), _item("СИ.002"), _item("СИ.118", "ВО"), _item("СИ.035", "ВО"),
             _item("СИ.112", "ИО"), _item("СИ.1000", "ВО"), _item("ВО.007", "ИО")]
    renames, skipped = plan_renames(items, [])
    # По прежнему номеру: префикс, затем число (СИ.1000 после СИ.118). ВО.007 остаётся занятым и в серии ВО.
    assert [(item.old, item.new, item.category) for item in renames] == [
        ("ВО.007", "ИО.001", "ИО"),
        ("СИ.035", "ВО.008", "ВО"), ("СИ.112", "ИО.002", "ИО"), ("СИ.113", "ИО.003", "ИО"),
        ("СИ.118", "ВО.009", "ВО"), ("СИ.1000", "ВО.010", "ВО"),
    ]
    assert skipped == []


def test_mapping_skips_non_standard_numbers_and_continues_after_retired_ones():
    odd = _item("СИ-014", "ВО", name="Нагрузка")
    renames, skipped = plan_renames([odd, _item("СИ-015"), _item("СИ.050", "ВО"), _item("СИ.20")],
                                    ["ВО.004", "СИ.060"])
    assert [(item.old, item.new) for item in renames] == [("СИ.050", "ВО.005")]
    # «СИ-015» категории СИ и «СИ.20» — нестандартны, но префикс совпадает: не трогаются и не шумят в отчёте.
    assert [(item.number, item.category) for item in skipped] == [("СИ-014", "ВО")]
    assert "нестандартный номер" in skipped[0].reason


@pytest.mark.parametrize("numbers, retired, message", [
    (["СИ.035", "во.001 "], [], "ВО.001 для СИ.035 уже занят"),
    (["СИ.035"], ["СИ.035"], "СИ.035 уже записан в истории"),
])
def test_collision_guard_refuses_the_whole_plan(numbers, retired, message):
    items = [_item(numbers[0], "ВО")] + [_item(number, "СИ") for number in numbers[1:]]
    with pytest.raises(ValueError, match=message):
        plan_renames(items, retired)


# --- применение ----------------------------------------------------------------------------------------------------


def test_dry_run_writes_nothing_and_apply_renumbers_once(engine):
    ids = _seed(engine, _row("СИ.002"), _row("СИ.035", "ВО", "Переход SMA"), _row("СИ.112", "ИО", "Машина разрывная"),
                _row("СИ.113", "ИО", "Камера климатическая"), _row("СИ.118", "ВО", "Нагрузка"), _row("СИ-014", "ВО"))
    before = snapshot(engine)
    writes = []

    def record(_connection, _cursor, statement, _params, _context, _many):
        if statement.lstrip().split()[0].upper() in {"INSERT", "UPDATE", "DELETE"}:
            writes.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    planned = run(engine)
    event.remove(engine, "before_cursor_execute", record)
    assert writes == [] and snapshot(engine) == before
    plan = [(item.old, item.new) for item in planned.renames]
    assert plan == [("СИ.035", "ВО.001"), ("СИ.112", "ИО.001"), ("СИ.113", "ИО.002"), ("СИ.118", "ВО.002")]
    text = format_report(planned)
    assert "Проверка без записи" in text and "СИ.035 → ВО.001" in text and "Перенумеровать: 4 (СИ 0, ИО 2, ВО 2)" in text
    assert "Пропущено (нестандартный номер): 1" in text and "СИ-014" in text

    applied = run(engine, apply=True)
    assert [(item.old, item.new) for item in applied.renames] == plan
    numbers = _numbers(engine)
    assert numbers[ids["СИ.002"]] == ("СИ.002", 2)  # СИ не трогается
    assert numbers[ids["СИ.035"]] == ("ВО.001", 3) and numbers[ids["СИ.113"]] == ("ИО.002", 3)
    assert numbers[ids["СИ-014"]] == ("СИ-014", 2)
    with Session(engine) as session:
        history = {row.old_number: (row.instrument_id, row.new_number, row.actor)
                   for row in session.scalars(select(InstrumentNumberHistoryRow))}
        events = session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == AUDIT_EVENT)).all()
        repository = SqlAlchemyInstrumentRepository(session)
        assert repository.by_inventory_number("СИ.118").id == ids["СИ.118"]
        assert next_instrument_numbers(repository) == {"СИ": "СИ.119", "ИО": "ИО.003", "ВО": "ВО.003"}
    assert history == {old: (ids[old], new, ACTOR.name) for old, new in plan}
    assert sorted((item.details["old"], item.details["new"]) for item in events) == sorted(plan)
    assert {item.actor_id for item in events} == {ACTOR.id}
    assert all(item.details["version"] == [2, 3] for item in events)

    after = snapshot(engine)
    again = run(engine, apply=True)
    assert again.renames == [] and snapshot(engine) == after


# --- отчёт: этикетки и живой текст ---------------------------------------------------------------------------------


def _job(session, status, at):
    job = LabelJobRow(id=uuid4(), created_at=at, created_by="ОТК", kind="instrument", copies=1, tspl=b"TSPL",
                      status=status, taken_at=at if status != "pending" else None,
                      lease_until=at + timedelta(minutes=1) if status == "taken" else None,
                      finished_at=at if status == "printed" else None)
    session.add(job)
    return job.id


def _queued(session, instrument_id, number, at, *job_ids):
    session.add(AuditEventRow(id=uuid4(), aggregate_id=instrument_id, event_type=LABEL_EVENT, actor_id=uuid4(),
                              actor_name="ОТК", actor_department="ОТК", occurred_at=at,
                              details={"inventory_number": number, "copies": len(job_ids),
                                       "job_ids": [str(job) for job in job_ids]}))


def test_report_lists_printed_labels_doubtful_jobs_and_live_text(engine):
    ids = _seed(engine, _row("СИ.035", "ВО"), _row("СИ.036", "ВО"), _row("СИ.037", "ВО"), _row("СИ.002"))
    with Session(engine) as session, session.begin():
        printed = _job(session, "printed", T0)
        pending = _job(session, "pending", T0)
        _queued(session, ids["СИ.035"], "СИ.035", T0, printed)
        _queued(session, ids["СИ.036"], "СИ.036", T0, uuid4())  # задание уже удалено — сомнительно
        _queued(session, ids["СИ.037"], "СИ.037", T0, pending)
        _queued(session, ids["СИ.002"], "СИ.002", T0, _job(session, "printed", T0))  # СИ не перенумеровано
        session.add(unit(session, "ОБ.200", kind="Оборудование", **{"Примечание": "переход СИ.036 на стойке"}))

    report = run(engine)
    assert [(item.number, item.current, item.job_id) for item in report.reprint] == [("СИ.035", "ВО.001", printed)]
    assert [(item.number, item.status) for item in report.doubtful] == [("СИ.036", "не найдено")]
    assert [(item.number, item.job_id) for item in report.queued] == [("СИ.037", pending)]
    assert sum(counts.changed for counts in report.text.tables.values()) == 1
    text = format_report(report)
    assert "Перепечатать: " in text and "этикетка СИ.035 → сейчас ВО.001" in text
    assert "Живой текст со старыми номерами — будет переписан" in text and "ОБ.200" in text

    run(engine, apply=True)
    # После применения этикетку перепечатывают отдельно, а живой текст уже переписан той же транзакцией.
    later = run(engine)
    assert later.renames == [] and [item.number for item in later.reprint] == ["СИ.035"]
    assert sum(counts.changed for counts in later.text.tables.values()) == 0 and later.text_rows == []
    with Session(engine) as session:
        note = [row.fields.get("Примечание") for row in session.scalars(select(EquipmentRecordRow))]
        assert note == ["переход ВО.002 на стойке"]
    with Session(engine) as session, session.begin():
        _queued(session, ids["СИ.035"], "ВО.001", T0 + timedelta(days=1), _job(session, "printed", T0 + timedelta(days=1)))
    assert run(engine).reprint == []  # перепечатали с новым номером


def test_report_reads_an_updated_waiting_label_by_its_last_number(engine):
    ids = _seed(engine, _row("СИ.035", "ВО"), _row("СИ.002"))
    run(engine, apply=True)
    with Session(engine) as session, session.begin():
        updated, removed = _job(session, "pending", T0), uuid4()
        _queued(session, ids["СИ.035"], "СИ.035", T0, updated, removed)
        _queued(session, ids["СИ.035"], "ВО.001", T0 + timedelta(hours=1), updated)
        session.flush()
        event = session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == LABEL_EVENT)
                                .order_by(AuditEventRow.occurred_at.desc())).first()
        with evidence_unlocked(session, "audit_events"):
            event.details = {**event.details, "removed_job_ids": [str(removed)]}
    report = run(engine)
    assert (report.queued, report.doubtful, report.reprint) == ([], [], [])


def test_apply_rewrites_live_text_in_the_same_transaction_and_leaves_issued_documents_frozen(engine):
    """Прогон на копии прода: строка оборудования БД.ТК с составным ключом («us-weld-уз-сварка/1») и шаблоны операций
    со старыми номерами. Проверка без записи перечисляет их; --apply переписывает живой текст; документ выданной ЭТК и
    её ревизия не меняются, а запись шаблона ставит запрос автоматического обновления ЭТК (новая ревизия)."""
    ids = _seed(engine, _row("СИ.035", "ВО", "Переход SMA"), _row("СИ.002"))
    rows = [["Операция", "1", "Подключить переход СИ.035 к СИ.002"], ["Оборудование", "1", "Переход СИ.035", "", "", "СИ.035"]]
    template = parse_operation_template(source_id="us-weld", title="WELD | Сварка", category="Сварка", rows=rows)
    document = template.document()
    with Session(engine) as session, session.begin():
        session.add(EquipmentTemplateToolRow(template_id="us-weld-уз-сварка", position=1, tool_name="Переход СИ.035",
                                             inventory_number="СИ.035", candidates=0))
        session.add(OperationCardTemplateRow(id="us-weld", code="WELD", title=template.title, name=template.name,
            category=template.category, document=document, raw_rows=rows, images=[], source_commit="frozen-source",
            imported_at=T0, edited=deepcopy(document), edited_at=T0, edited_by="Технолог", description="Переход СИ.035"))
        issued = ProjectTechcardRow(id=uuid4(), version=4, project="ПР1", item_index="КБ1", product_name="Сборка",
            source_calculation="", status=TechcardStatus.ISSUED.value, revision=3,
            document={"operations": [{"card": document}]}, manual_operation_keys=[], created_at=T0, updated_at=T0,
            issued_at=T0, derived_hash="old-hash", inputs={"ops": []}, overrides={})
        draft = ProjectTechcardRow(id=uuid4(), version=1, project="ПР2", item_index="КБ1", product_name="Сборка",
            source_calculation="", status=TechcardStatus.DRAFT.value, revision=0,
            document={"operations": [{"card": document}]}, manual_operation_keys=[], created_at=T0, updated_at=T0,
            issued_at=None, derived_hash="", inputs={}, overrides={})
        session.add_all([issued, draft])
        session.flush()
        session.add(TechcardRevisionRow(id=uuid4(), project_card_id=issued.id, revision=3, reason="Выпуск",
            actor_name="Технолог", occurred_at=T0, document=issued.document, source="manual"))
        issued_id, draft_id = issued.id, draft.id
    with engine.begin() as connection:
        connection.execute(delete(RefreshRequestRow))
    before = snapshot(engine)

    planned = run(engine)
    assert snapshot(engine) == before
    listed = {(table, key) for table, key, _what in planned.text_rows}
    assert ("equipment_template_tools", "us-weld-уз-сварка/1") in listed
    assert ("techcard_operation_templates", "us-weld") in listed and ("techcard_projects", str(draft_id)) in listed
    assert all(key != str(issued_id) for _table, key in listed)
    assert planned.text.tables["equipment_template_tools"].changed == 1
    text = format_report(planned)
    assert "Текст: equipment_template_tools | us-weld-уз-сварка/1 | Переход СИ.035" in text
    assert "Итого строк: 3;" in text

    run(engine, apply=True)
    after = snapshot(engine)
    with Session(engine) as session:
        tool = session.get(EquipmentTemplateToolRow, ("us-weld-уз-сварка", 1))
        assert (tool.tool_name, tool.inventory_number) == ("Переход ВО.001", "ВО.001")
        stored = session.get(OperationCardTemplateRow, "us-weld")
        assert "СИ.035" not in str(stored.edited) + str(stored.raw_rows) + stored.description
        assert "ВО.001" in str(stored.edited) and "СИ.002" in str(stored.edited)
        assert "СИ.035" not in str(session.get(ProjectTechcardRow, draft_id).document)
        assert {row.reason for row in session.scalars(select(RefreshRequestRow))} >= {"template"}
    assert [row for row in after["techcard_projects"] if row["id"] == issued_id] == [
        row for row in before["techcard_projects"] if row["id"] == issued_id]
    assert after["techcard_revisions"] == before["techcard_revisions"]
    assert run(engine).text_rows == []
    assert _numbers(engine)[ids["СИ.035"]] == ("ВО.001", 3)


def test_an_old_number_spelled_like_a_live_one_refuses_the_whole_run(engine):
    ids = _seed(engine, _row("СИ.035", "ВО"), _row("ВО.010", "ВО"), _row("СИ.002"))
    with Session(engine) as session, session.begin():
        session.add(InstrumentNumberHistoryRow(id=uuid4(), instrument_id=ids["ВО.010"], old_number="си.2",
                                               new_number="ВО.010", renamed_at=T0, actor="Ручная правка"))
    before = snapshot(engine)
    for apply in (False, True):
        with pytest.raises(ValueError, match="прежний си.2 — живой СИ.002"):
            run(engine, apply=apply)
    assert snapshot(engine) == before


def test_apply_queues_the_etk_refresh_itself_and_once(engine):
    """Перенумерация без единой строки живого текста всё равно ставит запрос обновления ЭТК (номер виден в ЭТК через
    справочник); уже ожидающий запрос той же причины не дублируется; без перенумерации запроса нет."""
    _seed(engine, _row("СИ.035", "ВО"), _row("СИ.002"))
    run(engine, apply=True)
    with Session(engine) as session:
        requests = session.scalars(select(RefreshRequestRow)).all()
        assert [(row.reason, row.payload["tables"]) for row in requests] == [("reference", ["production_instruments"])]
    _seed(engine, _row("СИ.036", "ВО"))
    run(engine, apply=True)
    run(engine, apply=True)  # нечего перенумеровывать
    with Session(engine) as session:
        assert len(session.scalars(select(RefreshRequestRow)).all()) == 1


def test_issued_card_inputs_and_overrides_are_rewritten_but_its_document_is_not(engine):
    ids = _seed(engine, _row("СИ.035", "ВО", "Переход SMA"))
    document = {"operations": [{"card": {"rows": [["Оборудование", "Переход СИ.035"]]}}]}
    with Session(engine) as session, session.begin():
        card = ProjectTechcardRow(id=uuid4(), version=4, project="ПР1", item_index="КБ1", product_name="Сборка",
            source_calculation="", status=TechcardStatus.ISSUED.value, revision=3, document=document,
            manual_operation_keys=[], created_at=T0, updated_at=T0, issued_at=T0, derived_hash="old-hash",
            inputs={"ops": [{"tool": {"inventory": "СИ.035"}}]}, overrides={"steps": {"k": {"text": "Переход СИ.035"}}})
        session.add(card)
        session.flush()
        session.add(TechcardRevisionRow(id=uuid4(), project_card_id=card.id, revision=3, reason="Выпуск",
            actor_name="Технолог", occurred_at=T0, document=document, source="manual"))
        card_id = card.id
    revisions = snapshot(engine)["techcard_revisions"]
    planned = run(engine)
    assert planned.text.issued_documents_to_refresh == 1
    assert any(key == str(card_id) for _table, key, _what in planned.text_rows)
    run(engine, apply=True)
    with Session(engine) as session:
        stored = session.get(ProjectTechcardRow, card_id)
        assert stored.document == document and stored.revision == 3 and stored.status == TechcardStatus.ISSUED.value
        assert stored.inputs == {"ops": [{"tool": {"inventory": "ВО.001"}}]}
        assert "СИ.035" not in str(stored.overrides) and "ВО.001" in str(stored.overrides)
        assert stored.version == 5
    assert snapshot(engine)["techcard_revisions"] == revisions
    assert _numbers(engine)[ids["СИ.035"]][0] == "ВО.001"


def test_rewrite_boundaries_in_the_renumber_context(engine):
    """Меняется только целый номер: «СИ.0101» — не СИ.101, «СИ.035.1» — другой номер (без семейных суффиксов), а
    «СИ.035-1» — номер СИ.035 и дефис (общее правило `equipment_inventory_rewrite`: дефис — разделитель)."""
    _seed(engine, _row("СИ.035", "ВО"), _row("СИ.101", "ВО"))
    note = "СИ.0101; СИ.035.1; СИ.035-1; (СИ.035), СИ.101."
    with Session(engine) as session, session.begin():
        session.add(unit(session, "ОБ.200", kind="Оборудование", **{"Примечание": note}))
    run(engine, apply=True)
    with Session(engine) as session:
        fields = session.scalars(select(EquipmentRecordRow)).one().fields
        assert fields["Примечание"] == "СИ.0101; СИ.035.1; ВО.001-1; (ВО.001), ВО.002."


def test_cli_reports_a_concurrent_change_cleanly(monkeypatch, capsys):
    import app.database
    import app.workflows.instrument_renumber as script

    def refuse(*_args, **_kwargs):
        raise ConcurrentProductionUpdate("СИ изменилось после загрузки формы")

    monkeypatch.setenv("ERP_DATABASE_URL", "sqlite://")
    monkeypatch.setattr(app.database, "build_engine", lambda url: create_engine(url))
    monkeypatch.setattr(script, "run", refuse)
    assert main(["--apply"]) == 2
    assert "Не выполнено: СИ изменилось после загрузки формы" in capsys.readouterr().err


def test_cli_requires_the_database_url(monkeypatch, capsys):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    assert main([]) == 2
    assert "ERP_DATABASE_URL" in capsys.readouterr().err


# --- карточка по номеру (QR «?si=» со старой этикетки) -------------------------------------------------------------


def test_reference_card_opens_by_uuid_current_and_old_number(machines_api):
    from tests.workflows.test_machines_api import _instrument
    sessions, _clock, admin, _, _ = machines_api
    with sessions.begin() as session:
        _instrument(session, "СИ.035", "Переход SMA", "")
    engine = sessions.kw["bind"]
    with sessions.begin() as session:
        row = session.scalar(select(ProductionInstrumentRow).where(ProductionInstrumentRow.inventory_number == "СИ.035"))
        row.category = "ИО"  # средство измерений, ставшее ИО, — уходит в свою серию
        instrument_id = str(row.id)
    run(engine, apply=True)
    url = "/api/references/instruments/"
    for key in (instrument_id, "ИО.001", "СИ.035", " СИ.035 "):
        answer = admin.get(url + key)
        assert answer.status_code == 200, (key, answer.text)
        card = answer.json()["instrument"]
        assert (card["id"], card["inventory_number"], card["previous_numbers"]) == (instrument_id, "ИО.001", ["СИ.035"])
    assert admin.get(url + "СИ.036").status_code == 404
    assert admin.get(url + str(uuid4())).status_code == 404
