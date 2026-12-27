"""Ручная смена этапа проекта/КБ (владелец 10.10.2026): единый путь записи, история «было → стало», предпросмотр."""

from __future__ import annotations

import argparse
import importlib.util
import shutil
import sqlite3
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.modules.fulfillment.application import (
    CreateFulfillmentCommand,
    HoldKitReserveCommand,
    create_fulfillment,
    hold_kit_reserve,
)
from app.modules.fulfillment.domain import FulfillmentKind, FulfillmentLine, FulfillmentStatus
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
from app.modules.production.domain import (
    ProductionOperation,
    ProductionStatus,
    ProductionTask,
    ProductionValidationError,
)
from app.modules.production.traceability import WorkSession
from app.modules.warehouse.domain import StockLot
from app.modules.shipping.domain import GoodsRegister
from app.modules.production.infrastructure import (
    PLAN_EVENT_CHECKS,
    PROGRESS_CHECKS,
    ProductionBoxRow,
    ProductionOutputRow,
    ProductionPlanEventRow,
    ProductionSerialRow,
    SqlAlchemyPlanEventRepository,
    SqlAlchemyProductionUnitOfWork,
)
from app.modules.production.plan import (
    KIT_STAGES,
    PLAN_BLOCKERS,
    PLAN_KINDS,
    PROJECT_TERMINALS,
    KitMark,
    KitStageNow,
    PlanEvent,
    kit_stage_key,
    plan_stage_change,
    project_stage,
    project_stage_now,
    summarize_kit_marks,
)
from app.modules.production.plan_application import ChangeStageCommand, StageChangeConflict, change_stage
from app.shared.persistence import AuditEventRow, create_schema
from app.workflows import project_kitset as flow
from app.workflows import stage_cascade
from tests.factories import Actor

ACTOR = Actor(name="Мастер", department="Производство")
NOW = datetime(2026, 10, 10, 12, 0)
BACKEND = Path(__file__).resolve().parents[2]
MIGRATION = BACKEND / "migrations" / "versions" / "0101_production_stage_history.py"
LADDER_MIGRATION = BACKEND / "migrations" / "versions" / "0107_stage_ladder.py"
ACCEPTED_MIGRATION = BACKEND / "migrations" / "versions" / "0110_stage_warehouse_accepted.py"
MARKERS_MIGRATION = BACKEND / "migrations" / "versions" / "0161_ladder_markers_blockers.py"
READY_MIGRATION = BACKEND / "migrations" / "versions" / "0164_stage_ready_qc_passed.py"
PROGRESS_MIGRATION = BACKEND / "migrations" / "versions" / "0166_kb_progress.py"
# The blocker check came with 0161: an older revision has the other ones.
BLOCKER_CHECK = "ck_production_plan_events_blocker"


def _kit(index, status, *, manual=False, auto=None, shipped=False):
    return KitStageNow(index, status, manual, auto or status, shipped)


# ── Правила (plan.py) ───────────────────────────────────────────────────


def test_project_forward_raises_only_the_kbs_below_and_lists_the_skipped_stages():
    kits = (_kit("КБ1", "Новый"), _kit("КБ2", "В работе"), _kit("КБ3", "Отгружено", shipped=True))

    plan = plan_stage_change(kits, "Принято складом")

    assert plan.direction == "forward" and not plan.reason_required and plan.error == ""
    assert [(c.item_index, c.from_stage, c.to_stage, c.skipped) for c in plan.changes] == [
        ("КБ1", "Новый", "Принято складом", ("В работе", "Готово", "ОТК", "ОТК пройден")),
        ("КБ2", "В работе", "Принято складом", ("Готово", "ОТК", "ОТК пройден")),
    ]
    # Ушедшая вперёд КБ не понижается.
    assert [(k.item_index, k.stage, k.note) for k in plan.kept] == [
        ("КБ3", "Отгружено", "Выше выбранного этапа — не понижаем."),
    ]


def test_project_pick_at_its_own_stage_changes_nothing():
    plan = plan_stage_change((_kit("КБ1", "В работе"), _kit("КБ2", "Принято складом")), "В работе")

    assert plan.direction == "none" and plan.changes == ()


def test_backward_needs_a_reason_and_never_goes_below_a_shipment():
    kits = (_kit("КБ1", "Принято складом"), _kit("КБ2", "Отгружено", shipped=True))

    project = plan_stage_change(kits, "В работе")
    assert project.direction == "back" and project.reason_required
    assert [(c.item_index, c.to_stage, c.skipped) for c in project.changes] == [("КБ1", "В работе", ())]
    assert [(k.item_index, k.note) for k in project.kept] == [("КБ2", "Отгружено по факту — ниже не опускаем.")]

    single = plan_stage_change(kits, "В работе", "кб2")
    assert single.error == "КБ2 отгружена по факту — этап ниже «Отгружено» не ставится." and single.changes == ()

    all_shipped = plan_stage_change((_kit("КБ1", "Отгружено", shipped=True),), "Новый")
    assert all_shipped.error.startswith("Все КБ проекта отгружены по факту")


def test_kb_pick_moves_only_that_kb_and_auto_clears_manual_marks():
    kits = (_kit("КБ1", "В работе", manual=True, auto="Новый"), _kit("КБ2", "Новый"))

    forward = plan_stage_change(kits, "Отгружено", "КБ2")
    assert [(c.item_index, c.skipped) for c in forward.changes] == [
        ("КБ2", ("В работе", "Готово", "ОТК", "ОТК пройден", "Принято складом", "Упаковано")),
    ]
    auto = plan_stage_change(kits, "авто")
    assert auto.direction == "auto" and not auto.reason_required
    assert [(c.item_index, c.from_stage, c.to_stage, c.value) for c in auto.changes] == [
        ("КБ1", "В работе", "Новый", "авто"),
    ]


def test_unknown_stage_and_bad_kb_are_refused_in_russian():
    with pytest.raises(ProductionValidationError, match="Неизвестный этап"):
        plan_stage_change((_kit("КБ1", "Новый"),), "Готов")
    with pytest.raises(ProductionValidationError, match="Укажи КБ"):
        plan_stage_change((_kit("КБ1", "Новый"),), "В работе", "корпус")
    with pytest.raises(ProductionValidationError, match="В проекте нет КБ7"):
        plan_stage_change((_kit("КБ1", "Новый"),), "В работе", "КБ7")


def test_shipped_fact_beats_a_manual_stage_and_the_card_shows_what_was_skipped():
    key = kit_stage_key("708К.4", "КБ1")
    events = (
        PlanEvent("708К.4", NOW, "Мастер", PLAN_KINDS["stage"], item_index="КБ1", value="ОТК", from_value="Новый"),
        PlanEvent("708К.4", NOW, "Мастер", PLAN_KINDS["stage"], item_index="КБ1", value="Упаковано", from_value="ОТК"),
    )
    marks = summarize_kit_marks(events)
    assert marks[key].skipped == ("В работе", "Готово", "ОТК пройден", "Принято складом")

    stage = project_stage("708К.4", ("КБ1",), {"work": {key}}, marks=marks).kits[0]
    # «В работе» случилась по факту (смена по заданию) — пропущенным остаётся «Принято складом».
    assert (stage.status, stage.manual, stage.skipped) == ("Упаковано", True, ("Готово", "ОТК пройден", "Принято складом"))

    shipped = project_stage("708К.4", ("КБ1",), {"shipped": {key}}, marks=marks).kits[0]
    assert (shipped.status, shipped.manual, shipped.skipped) == ("Отгружено", False, ())

    back = summarize_kit_marks((*events, PlanEvent(
        "708К.4", NOW, "Мастер", PLAN_KINDS["stage"], item_index="КБ1", value="ОТК", from_value="Упаковано",
    )))
    assert back[key].skipped == ("В работе", "Готово")


# ── Запись (plan_application.change_stage) ─────────────────────────────


@pytest.fixture()
def production():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    yield (lambda: SqlAlchemyProductionUnitOfWork(sessions)), sessions
    engine.dispose()


def _rows(sessions):
    with sessions() as session:
        return session.scalars(select(ProductionPlanEventRow).order_by(ProductionPlanEventRow.sequence)).all()


def _audit(sessions):
    with sessions() as session:
        return session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == "production.stage_changed")).all()


def test_change_writes_every_row_with_from_and_reason_in_one_transaction(production):
    factory, sessions = production
    plan = plan_stage_change((_kit("КБ1", "Новый"), _kit("КБ2", "В работе")), "Принято складом")

    events = change_stage(ChangeStageCommand("708К.4", plan, ACTOR, NOW, expected_sequence=0), factory())

    assert [(e.sequence, e.item_index, e.from_value, e.value) for e in events] == [
        (1, "КБ1", "Новый", "Принято складом"), (2, "КБ2", "В работе", "Принято складом"),
    ]
    rows = _rows(sessions)
    assert [(row.kind, row.from_value, row.value, row.text) for row in rows] == [
        ("Этап КБ", "Новый", "Принято складом",
         "Новый → Принято складом · пропущены: В работе, Готово, ОТК, ОТК пройден"),
        ("Этап КБ", "В работе", "Принято складом", "В работе → Принято складом · пропущены: Готово, ОТК, ОТК пройден"),
    ]
    [audit] = _audit(sessions)
    assert audit.actor_name == "Мастер"
    assert audit.details == {
        "project": "708К.4", "value": "Принято складом", "direction": "forward", "kbs": ["КБ1", "КБ2"],
        "changes": ["КБ1: Новый → Принято складом", "КБ2: В работе → Принято складом"],
        "skipped": ["В работе", "Готово", "ОТК", "ОТК пройден"], "reason": "",
    }


def test_backward_without_reason_is_refused_and_with_reason_is_stored(production):
    factory, sessions = production
    plan = plan_stage_change((_kit("КБ1", "Принято складом"),), "В работе", "КБ1")

    with pytest.raises(ProductionValidationError, match="Этап назад — напишите причину"):
        change_stage(ChangeStageCommand("708К.4", plan, ACTOR, NOW, reason="  "), factory())
    assert _rows(sessions) == []

    change_stage(ChangeStageCommand("708К.4", plan, ACTOR, NOW, reason="брак на ОТК"), factory())
    [row] = _rows(sessions)
    assert (row.from_value, row.value, row.reason) == ("Принято складом", "В работе", "брак на ОТК")
    assert row.text == "Принято складом → В работе · причина: брак на ОТК"


def test_a_failure_mid_way_writes_nothing(production, monkeypatch):
    factory, sessions = production
    original = SqlAlchemyPlanEventRepository.add
    calls = []

    def failing_add(self, event):
        calls.append(event.item_index)
        if len(calls) == 2:
            raise RuntimeError("сбой на второй строке")
        return original(self, event)

    monkeypatch.setattr(SqlAlchemyPlanEventRepository, "add", failing_add)
    plan = plan_stage_change((_kit("КБ1", "Новый"), _kit("КБ2", "Новый"), _kit("КБ3", "Новый")), "В работе")

    with pytest.raises(RuntimeError):
        change_stage(ChangeStageCommand("708К.4", plan, ACTOR, NOW), factory())

    assert calls == ["КБ1", "КБ2"]
    assert _rows(sessions) == [] and _audit(sessions) == []


def test_a_journal_moved_since_reading_refuses_the_change(production):
    factory, sessions = production
    plan = plan_stage_change((_kit("КБ1", "Новый"),), "В работе")
    change_stage(ChangeStageCommand("708К.4", plan, ACTOR, NOW, expected_sequence=0), factory())

    with pytest.raises(StageChangeConflict, match="обновите"):
        change_stage(ChangeStageCommand("708К.4", plan, ACTOR, NOW, expected_sequence=0), factory())
    assert len(_rows(sessions)) == 1


def test_a_closed_project_is_returned_to_work_first(production):
    factory, sessions = production
    plan = plan_stage_change((_kit("КБ1", "Новый"),), "В работе")

    change_stage(ChangeStageCommand("708К.4", plan, ACTOR, NOW, reopen_from="Отменён"), factory())

    assert [(row.kind, row.from_value, row.value) for row in _rows(sessions)] == [
        ("Статус проекта", "Отменён", "авто"), ("Этап КБ", "Новый", "В работе"),
    ]


def test_the_database_refuses_a_bad_stage_row(production):
    _factory, sessions = production
    with sessions() as session:
        session.add(ProductionPlanEventRow(
            id=uuid4(), project="708К.4", sequence=1, occurred_at=NOW, who="x", kind="Этап КБ", blocker="", text="",
            item_index="КБ1", value="Готов", field="", from_value="", reason="",
        ))
        with pytest.raises(Exception, match="CHECK"):
            session.commit()


# ── Служба и предпросмотр (workflows.project_kitset) ───────────────────


def _facts(**extra) -> flow.KitsetFacts:
    return flow.KitsetFacts(**extra)


def _task_fact(status, number="П-1"):
    return SimpleNamespace(id=uuid4(), version=1, number=number, name="Жгут", quantity=10, status=status,
                           project="708К.4", item="КБ1", handed_to="",
                           operations=(SimpleNamespace(planned_start=None, shares=()),))


def _request_fact(status, number="К-1"):
    return SimpleNamespace(id=uuid4(), version=1, number=number, kind=FulfillmentKind.MAIN, lines=(), status=status,
                           purpose="708К.4 · КБ1 · Жгут")


def test_preview_lists_from_to_skipped_what_closes_and_what_stays():
    facts = _facts(
        tasks=(_task_fact(ProductionStatus.RUNNING), _task_fact(ProductionStatus.DONE, "П-2")),
        fulfillment=(_request_fact(FulfillmentStatus.NEW), _request_fact(FulfillmentStatus.CANCELLED, "К-2")),
        goods=(SimpleNamespace(project="708К.4", item_index="КБ1", ordered=Decimal("10"), accepted=Decimal("4"),
                               shipped=Decimal("1"), sent=Decimal("1"), unit="шт", name="Жгут", article="708К.4.01",
                               register=GoodsRegister(needed=Decimal("10"), accepted_total=Decimal("4"),
                                                      packed_total=Decimal("1"), shipped_total=Decimal("1"))),),
        # Старый ХОЛД (журнал неизменяем) — это «СТОП».
        events=(PlanEvent("708К.4", NOW, "РП", PLAN_KINDS["block"], blocker="ХОЛД", text="ждём оплату"),),
        runs={kit_stage_key("708К.4", "КБ1"): 10},
    )
    state = flow.project_stage_state("708К.4", ("КБ1", "КБ2"), facts, sequence=1)

    preview = flow.preview_project_stage(state, "Отгружено")

    # Выполненное задание цеха сделало весь тираж КБ (10 шт) — производство закончено: КБ1 «Готово» (ОТК не трогал).
    assert preview["direction"] == "forward" and preview["reason_required"] is False and preview["error"] == ""
    kb1, kb2 = preview["kbs"]
    assert {key: kb1[key] for key in ("kb", "from", "to", "skipped", "change", "note")} == {
        "kb": "КБ1", "from": "Готово", "to": "Отгружено",
        "skipped": ["ОТК", "ОТК пройден", "Принято складом", "Упаковано"], "change": True,
        "note": "",
    }
    # Пропущенное закрывается, готовая продукция остаётся — с причиной.
    assert [(item["kind"], item["label"], item["qty"], item["unit"]) for item in kb1["close"]] == [
        ("kit_request", "Заявка на комплектацию К-1", "0", "поз."), ("task", "Задание П-1 · Жгут", "10", "шт"),
    ]
    assert kb1["keep"] == [
        {"kind": "goods", "label": "Готовая продукция Жгут",
         "reason": "Принято на склад ГП, не отгружено: 3 шт — этап не отгружает, переносу не мешает."},
        {"kind": "goods", "label": "Готовая продукция Жгут", "reason": "Отгружено 1 шт — отгрузки остаются, переносу не мешают."},
    ]
    assert kb1["warnings"] == [
        "Закроется (пропущено вручную: Готово → Отгружено): заданий цеха — 1, заявок на комплектацию — 1.",
        "Готовая продукция Жгут: Принято на склад ГП, не отгружено: 3 шт — этап не отгружает, переносу не мешает.",
        "Готовая продукция Жгут: Отгружено 1 шт — отгрузки остаются, переносу не мешают.",
    ]
    assert (kb2["skipped"], kb2["close"], kb2["keep"], kb2["warnings"]) == (
        ["В работе", "Готово", "ОТК", "ОТК пройден", "Принято складом", "Упаковано"], [], [], [],
    )
    assert preview["totals"] == {"tasks": 1, "kit_requests": 1, "reserves": 0, "close": 2, "keep": 2}
    assert len(preview["preview_token"]) == 32
    assert preview["warnings"] == ["Активный блокер «СТОП»: ждём оплату — смена этапа его не снимает."]
    assert preview["message"].startswith(
        "КБ1: Готово → Отгружено (пропущены: ОТК, ОТК пройден, Принято складом, Упаковано); КБ2: Новый → Отгружено",
    )


def test_preview_of_a_backward_pick_says_a_reason_is_needed():
    facts = _facts(events=(
        PlanEvent("708К.4", NOW, "РП", PLAN_KINDS["stage"], item_index="КБ1", value="Принято складом", sequence=1),
    ))
    preview = flow.preview_project_stage(flow.project_stage_state("708К.4", ("КБ1",), facts), "В работе", "КБ1")

    assert (preview["direction"], preview["reason_required"]) == ("back", True)
    assert [(kb["from"], kb["to"], kb["skipped"]) for kb in preview["kbs"]] == [("Принято складом", "В работе", [])]
    assert (preview["close"], preview["keep"], preview["cascade_note"]) == ([], [], "Назад ничего не открывается")
    assert preview["warnings"] == ["Назад ничего не открывается"]


def test_project_without_kbs_changes_its_own_stage(production):
    factory, sessions = production
    with factory() as uow:
        uow.plan_projects.replace((flow.PlanProjectSnapshot(project="70К.26.13", customer="—", imported_at=NOW),))
        uow.commit()
    state = flow.load_project_stage_state("70К.26.13", production=factory, item_indexes=())

    change = flow.change_project_stage(flow.ChangeProjectStageCommand(
        project="70К.26.13", value="Отгружено", actor=ACTOR, now=NOW,
    ), state, factory)

    assert [(e.item_index, e.from_value, e.value) for e in change.events] == [("", "Новый", "Отгружено")]
    assert change.payload()["kbs"][0]["label"] == "Проект"


# ── Вперёд закрывает пропущенное (workflows.stage_cascade, владелец 12.10.2026) ─────────────────────────────────


PROJECT = "708К.4"
KBS = ("КБ1", "КБ2", "КБ3")


def _lot(sessions, grn: str, article: str, quantity: str = "20") -> StockLot:
    lot = StockLot.create(
        warehouse="ЦАР", grn=grn, package="", name=f"Деталь {article}", item_type="Комплектующие", purpose="Склад",
        unit="шт", quantity=Decimal(quantity), storage_location="1F4", source_receiving_ids=(f"r-{grn}",),
        article=article,
    )
    with SqlAlchemyFulfillmentUnitOfWork(sessions) as uow:
        uow.warehouse.add(lot)
        uow.commit()
    return lot


def _request(sessions, kb: str, lot: StockLot, quantity: str, *, status=None, kind=FulfillmentKind.MAIN,
             picked: bool = True):
    """picked=False — the line waits, nothing is reserved on the lot."""
    request = create_fulfillment(CreateFulfillmentCommand(
        idempotency_key=f"{kb}-{kind.value}-{uuid4()}", purpose=f"{PROJECT} · {kb} · Жгут", deadline=NOW.date(),
        lines=(FulfillmentLine.create(article=lot.article, name=lot.name, unit="шт", requirement=Decimal(quantity)),),
        actor=ACTOR, now=NOW, lot_ids=(lot.id,) if picked else (), kind=kind,
    ), SqlAlchemyFulfillmentUnitOfWork(sessions))
    if status is not None:
        with SqlAlchemyFulfillmentUnitOfWork(sessions) as uow:
            request = replace(request, status=status, version=request.version + 1)
            uow.fulfillment.add(request)
            uow.commit()
    return request


def _reserve(sessions, kb: str, lot: StockLot, quantity: str):
    with SqlAlchemyFulfillmentUnitOfWork(sessions) as uow:
        reserve = hold_kit_reserve(HoldKitReserveCommand(
            project=PROJECT, item_index=kb, article=lot.article, lot_id=lot.id, quantity=Decimal(quantity), unit="шт",
            actor=ACTOR, now=NOW,
        ), uow)
        uow.commit()
    return reserve


def _task(factory, kb: str, number: str, *, working: bool = False) -> ProductionTask:
    task = ProductionTask.create(
        number=number, source_idempotency_key=f"task-{number}", source_fingerprint="fp", project=PROJECT, item=kb,
        name="Жгут", quantity=10, fulfillment_request_id=None, deadline=None, launched_by="Мастер",
        operations=(ProductionOperation.create(
            position=1, code="OP-01", stage="Разделка", description="Кабель", seconds_per_unit=Decimal("60"),
            setup_seconds=Decimal("0"), quantity=10,
        ),),
        created_at=NOW,
    )
    with factory() as uow:
        uow.production.add(task)
        if working:
            uow.work.save(WorkSession.start(task.id, task.operations[0].id, uuid4(), NOW))
        uow.commit()
    return task


def _state(factory, sessions, kb: str = "", value: str = ""):
    return flow.load_project_stage_state(
        PROJECT, production=factory, fulfillment=lambda: SqlAlchemyFulfillmentUnitOfWork(sessions),
        item_indexes=KBS, kb=kb, value=value,
    )


def _move(factory, sessions, value: str, *, kb: str = "", token: str = "", reason: str = "", confirm: bool = False,
          confirm_not_ready: bool = False):
    return flow.change_project_stage(flow.ChangeProjectStageCommand(
        project=PROJECT, value=value, kb=kb, reason=reason, actor=ACTOR, now=NOW, preview_token=token,
        confirm_cancel=confirm, confirm_not_ready=confirm_not_ready,
    ), _state(factory, sessions, kb, value), factory)


def _work(sessions, task: ProductionTask, *, good: str = "12", serial: int = 0, corrected_to: str | None = None,
          box_status: str = "Закрыта оператором"):
    """Work done on ``task``: a box with ``good`` pcs and its output; ``serial`` — an item with a factory number;
    ``corrected_to`` — the output corrected to that many pcs (the first one drops out of every sum)."""
    operation, operator = task.operations[0], uuid4()
    with sessions() as session:
        box = ProductionBoxRow(
            id=uuid4(), version=1, task_id=task.id, operation_id=operation.id, item=task.item, operation_position=1,
            operator_id=operator, quantity=Decimal(corrected_to if corrected_to is not None else good),
            consumed=Decimal(0), reserved=Decimal(0), status=box_status, created_at=NOW, return_reason="",
            rejected=Decimal(0),
        )
        session.add(box)
        session.flush()
        output = ProductionOutputRow(
            id=uuid4(), task_id=task.id, operation_id=operation.id, operator_id=operator, started_at=NOW,
            finished_at=NOW, pause_seconds=0, good_quantity=Decimal(good), defect_quantity=Decimal(0),
            output_box_id=box.id,
        )
        session.add(output)
        session.flush()
        if corrected_to is not None:
            session.add(ProductionOutputRow(
                id=uuid4(), task_id=task.id, operation_id=operation.id, operator_id=operator, started_at=NOW,
                finished_at=NOW, pause_seconds=0, good_quantity=Decimal(corrected_to), defect_quantity=Decimal(0),
                output_box_id=box.id, correction_of_id=output.id,
            ))
        for position in range(1, serial + 1):
            session.add(ProductionSerialRow(
                id=uuid4(), serial_number=f"{task.number}-{position}", task_id=task.id, position=position,
                status="В работе", item_serial=position, product_designation="КБ1",
                factory_number=f"FRX.708К.4.КБ1.{position}",
            ))
        session.commit()


def _world(sessions):
    """Everything the cascade may touch: request statuses, lots (balance, reserve), techcard reserves, tasks."""
    with SqlAlchemyFulfillmentUnitOfWork(sessions) as uow:
        requests = {item.number: item.status.value for item in uow.fulfillment.list(limit=100)}
        lots = {lot.grn: (lot.balance, lot.reserved) for lot in uow.warehouse.list(limit=100, include_zero=True)}
        reserves = {(item.item_index, item.article): item.quantity for item in uow.kit_reserves.for_project(PROJECT)}
    with SqlAlchemyProductionUnitOfWork(sessions) as uow:
        tasks = {task.number: task.status.value for task in uow.production.list(limit=100)}
    return requests, lots, reserves, tasks


KIT_NEEDED = "Этап ниже «Готово» — комплект нужен для работы, заявка остаётся."
KIT_PICKED = "В заявке уже набрано — отмените вручную, если не нужна."


def test_forward_to_work_keeps_every_kit_and_its_techcard_reserves(production):
    # Владелец 17.11 (663К.1: запустили 20 из 300 шт, «Новый → В работе» отменил набранные комплекты): комплект нужен
    # для работы — перенос в «В работе» заявки на комплектацию не трогает.
    factory, sessions = production
    lot, other, picked_lot = _lot(sessions, "G-1", "A-1"), _lot(sessions, "G-2", "B-2"), _lot(sessions, "G-3", "C-3")
    new = _request(sessions, "КБ1", lot, "5")
    extra = _request(sessions, "КБ1", lot, "2", kind=FulfillmentKind.EXTRA)
    under = _request(sessions, "КБ2", lot, "4", status=FulfillmentStatus.UNDERFILLED)
    picked = _request(sessions, "КБ3", picked_lot, "3", status=FulfillmentStatus.COMPLETE)
    _reserve(sessions, "КБ1", other, "3")
    requests, lots, _reserves, _tasks = _world(sessions)
    assert lots == {"G-1": (20, 11), "G-2": (20, 3), "G-3": (20, 3)}

    preview = flow.preview_project_stage(_state(factory, sessions), "В работе")

    kb1, kb2, kb3 = preview["kbs"]
    # Резерв техкарты держит то, что комплект ещё возьмёт, — пока комплект нужен (ниже «Готово»), он остаётся.
    assert kb1["close"] == [] and kb1["keep"] == [
        {"kind": "kit_request", "label": f"Заявка на комплектацию {new.number}", "reason": KIT_NEEDED},
        {"kind": "kit_request", "label": f"Заявка на комплектацию {extra.number} (довыдача)", "reason": KIT_NEEDED},
        {"kind": "reserve", "label": "Резерв техкарты B-2 · G-2", "reason": KIT_NEEDED},
    ]
    assert kb2["close"] == [] and kb2["keep"] == [
        {"kind": "kit_request", "label": f"Заявка на комплектацию {under.number}", "reason": KIT_NEEDED},
    ]
    assert kb3["close"] == [] and kb3["keep"] == [{
        "kind": "kit_request", "label": f"Заявка на комплектацию {picked.number}",
        "reason": "Комплект собран («К выдаче») — остаётся, не мешает переносу.",
    }]
    assert preview["totals"] == {"tasks": 0, "kit_requests": 0, "reserves": 0, "close": 0, "keep": 5}
    assert _world(sessions)[:2] == (requests, lots)  # предпросмотр ничего не пишет

    change = _move(factory, sessions, "В работе", token=preview["preview_token"])

    after, lots, reserves, _tasks = _world(sessions)
    # Заявки, их РЕЗЕРВ на партиях и резерв техкарты — как были.
    assert after == requests == {new.number: "Новая", extra.number: "Новая", under.number: "Недоукомплектован",
                                 picked.number: "Укомплектован"}
    assert lots == {"G-1": (20, 11), "G-2": (20, 3), "G-3": (20, 3)}
    assert reserves == {("КБ1", "B-2"): 3}
    assert change.payload()["close"] == []
    rows = {row.item_index: row for row in _rows(sessions)}
    assert "закрыто" not in rows["КБ1"].text
    assert "пропущено вручную" not in rows["КБ2"].text
    with sessions() as session:
        written = session.scalars(select(AuditEventRow).where(AuditEventRow.event_type.in_((
            "fulfillment.cancelled", "fulfillment.kit_reserve_released", "warehouse.kit_reserve_released",
        )))).all()
    assert written == []


def test_forward_to_ready_cancels_only_kits_with_nothing_picked(production):
    factory, sessions = production
    lot = _lot(sessions, "G-1", "A-1")
    idle = _request(sessions, "КБ1", lot, "5", picked=False)
    under = _request(sessions, "КБ2", lot, "4", status=FulfillmentStatus.UNDERFILLED)
    shelf = _request(sessions, "КБ3", lot, "3", picked=False)
    with SqlAlchemyFulfillmentUnitOfWork(sessions) as uow:  # «есть, но не заведено» — тоже набрано
        uow.fulfillment.add(shelf.mark_off_book(shelf.lines[0].id, touch=False))
        uow.commit()
    requests, lots, _reserves, _tasks = _world(sessions)
    assert lots == {"G-1": (20, 4)}

    preview = flow.preview_project_stage(_state(factory, sessions), "Готово")

    kb1, kb2, kb3 = preview["kbs"]
    assert [(item["kind"], item["label"], item["qty"]) for item in kb1["close"]] == [
        ("kit_request", f"Заявка на комплектацию {idle.number}", "1"),
    ]
    assert kb2["close"] == [] and kb2["keep"] == [
        {"kind": "kit_request", "label": f"Заявка на комплектацию {under.number}", "reason": KIT_PICKED},
    ]
    assert kb3["close"] == [] and kb3["keep"] == [
        {"kind": "kit_request", "label": f"Заявка на комплектацию {shelf.number}", "reason": KIT_PICKED},
    ]
    assert kb2["warnings"] == [f"Заявка на комплектацию {under.number}: {KIT_PICKED}"]

    _move(factory, sessions, "Готово", token=preview["preview_token"])

    after, lots, _reserves, _tasks = _world(sessions)
    assert after == {**requests, idle.number: "Отменена"}
    assert lots == {"G-1": (20, 4)}  # набранное осталось на партии
    with sessions() as session:
        [cancelled] = session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == "fulfillment.cancelled")).all()
    assert cancelled.details == {"project": PROJECT, "kb": "КБ1", "stage": "Готово",
                                 "reason": "пропущено вручную: Новый → Готово"}


def test_forward_to_qc_cancels_idle_running_tasks_and_keeps_the_one_being_worked_on(production):
    factory, sessions = production
    idle = _task(factory, "КБ1", "П-1")
    busy = _task(factory, "КБ1", "П-2", working=True)
    other_kb = _task(factory, "КБ2", "П-3")

    # Порог заданий цеха — «ОТК» (производство закончено); ниже — test_stage_ladder.
    preview = flow.preview_project_stage(_state(factory, sessions, "КБ1", "ОТК"), "ОТК", "КБ1")
    [kb1] = [kb for kb in preview["kbs"] if kb["kb"] == "КБ1"]
    assert [(item["kind"], item["label"], item["qty"]) for item in kb1["close"]] == [("task", "Задание П-1 · Жгут", "10")]
    # Кто работает и на каком этапе — мастер видит до подтверждения (ревью #1325); исполнитель без карточки — «монтажник».
    assert kb1["keep"] == [{"kind": "task", "label": "Задание П-2 · Жгут",
                            "reason": "Идёт работа: монтажник — этап 1 — задание остаётся, не мешает переносу; "
                                      "закрыть его можно после сдачи или отмены работы."}]

    _move(factory, sessions, "ОТК", kb="КБ1", token=preview["preview_token"], reason="собрали на ЖУК",
          confirm_not_ready=True)

    tasks = _world(sessions)[3]
    assert tasks == {idle.number: "Отменено", busy.number: "Запущено", other_kb.number: "Запущено"}
    with sessions() as session:
        [cancelled] = session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == "production.cancelled")).all()
    assert cancelled.details == {"project": PROJECT, "kb": "КБ1", "stage": "ОТК",
                                 "reason": "пропущено вручную: собрали на ЖУК"}


def test_a_former_stage_is_refused_with_its_replacement_and_closes_nothing(production):
    factory, sessions = production
    lot = _lot(sessions, "G-1", "A-1")
    _request(sessions, "КБ1", lot, "5")
    _task(factory, "КБ2", "П-1", working=True)
    before = _world(sessions)

    # 29.10: «КБ набрана» / «ТК готова» — отметки, «Распланировано» убрано: этапом их не поставить.
    with pytest.raises(ProductionValidationError, match="это отметка «КБ набрана» рядом с этапом"):
        flow.preview_project_stage(_state(factory, sessions), "КБ набрана")
    with pytest.raises(ProductionValidationError, match="Этапа «Распланировано» больше нет — до начала работы этап «Новый»"):
        flow.preview_project_stage(_state(factory, sessions), "Распланировано")
    assert _world(sessions) == before


def test_a_second_identical_apply_changes_nothing(production):
    factory, sessions = production
    lot = _lot(sessions, "G-1", "A-1")
    _request(sessions, "КБ1", lot, "5")
    preview = flow.preview_project_stage(_state(factory, sessions), "В работе")
    _move(factory, sessions, "В работе", token=preview["preview_token"])
    after, rows, audit = _world(sessions), len(_rows(sessions)), len(_audit(sessions))

    again = _move(factory, sessions, "В работе", token=preview["preview_token"])  # двойной клик тем же токеном
    fresh = _move(factory, sessions, "В работе")

    assert again.events == () and fresh.events == ()
    assert again.payload()["close"] == [] and fresh.payload()["close"] == []
    assert (_world(sessions), len(_rows(sessions)), len(_audit(sessions))) == (after, rows, audit)


def test_a_stale_token_is_refused_and_writes_nothing(production):
    factory, sessions = production
    lot = _lot(sessions, "G-1", "A-1")
    _request(sessions, "КБ1", lot, "5")
    task = _task(factory, "КБ1", "П-1")
    preview = flow.preview_project_stage(_state(factory, sessions), "Принято складом")
    # Пока окно открыто, по заданию начали работу: закрываемое изменилось.
    with factory() as uow:
        uow.work.save(WorkSession.start(task.id, task.operations[0].id, uuid4(), NOW))
        uow.commit()
    before = _world(sessions)

    with pytest.raises(StageChangeConflict) as refused:
        _move(factory, sessions, "Принято складом", token=preview["preview_token"])

    assert str(refused.value) == "Этапы проекта или связанные задания изменились — обновите и повторите"
    assert _world(sessions) == before and _rows(sessions) == [] and _audit(sessions) == []


def test_a_failure_mid_cascade_writes_nothing(production, monkeypatch):
    factory, sessions = production
    lot, other = _lot(sessions, "G-1", "A-1"), _lot(sessions, "G-2", "B-2")
    _request(sessions, "КБ1", lot, "5")
    _reserve(sessions, "КБ1", other, "3")
    _task(factory, "КБ1", "П-1")
    before = _world(sessions)

    def broken(*_args, **_kwargs):
        raise RuntimeError("сбой на отмене задания")

    monkeypatch.setattr(stage_cascade, "cancel_task_in", broken)
    with pytest.raises(RuntimeError, match="сбой на отмене задания"):
        _move(factory, sessions, "Принято складом")

    # Заявка уже была отменена и резервы сняты в этой транзакции — откатилось всё, вместе со строками журнала.
    assert _world(sessions) == before and _rows(sessions) == [] and _audit(sessions) == []
    with sessions() as session:
        written = set(session.scalars(select(AuditEventRow.event_type)))
    assert not written & {"fulfillment.cancelled", "fulfillment.kit_reserve_released", "production.cancelled"}


def test_work_started_after_the_facts_were_read_refuses_the_cascade_and_rolls_everything_back(production, monkeypatch):
    """Задание с открытой работой каскад не закрывает (оно в «остаётся»). Если работа всё же видна только при закрытии
    (`cancel_task_in` проверяет её сам, ревью #1325), — 422 «Не удалось закрыть пропущенное: …», и откатывается всё:
    строки этапа, отмена заявки, снятые резервы."""
    factory, sessions = production
    lot, other = _lot(sessions, "G-1", "A-1"), _lot(sessions, "G-2", "B-2")
    _request(sessions, "КБ1", lot, "5")
    _reserve(sessions, "КБ1", other, "3")
    _task(factory, "КБ1", "П-1", working=True)
    before = _world(sessions)
    # Чтение фактов «не увидело» работу — как если бы её начали между чтением и закрытием.
    monkeypatch.setattr(stage_cascade.SqlAlchemyStageCascadeUnitOfWork, "busy_tasks", lambda self, ids: frozenset())

    with pytest.raises(stage_cascade.StageCascadeError,
                       match="^Не удалось закрыть пропущенное: Сначала завершите или отмените начатую работу: "
                             "монтажник — этап 1$"):
        _move(factory, sessions, "Принято складом")

    assert _world(sessions) == before and _rows(sessions) == [] and _audit(sessions) == []
    with sessions() as session:
        written = set(session.scalars(select(AuditEventRow.event_type)))
    assert not written & {"fulfillment.cancelled", "fulfillment.kit_reserve_released", "production.cancelled"}


def test_backward_and_auto_close_nothing_and_reopen_nothing(production):
    factory, sessions = production
    lot = _lot(sessions, "G-1", "A-1")
    _request(sessions, "КБ1", lot, "5")
    _move(factory, sessions, "Принято складом", kb="КБ1")
    _task(factory, "КБ1", "П-1")
    lot2 = _lot(sessions, "G-2", "B-2")
    fresh = _request(sessions, "КБ1", lot2, "2", kind=FulfillmentKind.EXTRA)
    before = _world(sessions)

    back_preview = flow.preview_project_stage(_state(factory, sessions, "КБ1"), "Новый", "КБ1")
    assert (back_preview["direction"], back_preview["close"], back_preview["cascade_note"]) == (
        "back", [], "Назад ничего не открывается",
    )
    back = _move(factory, sessions, "Новый", kb="КБ1", reason="ошиблись проектом")
    auto_preview = flow.preview_project_stage(_state(factory, sessions, "КБ1"), "авто", "КБ1")
    auto = _move(factory, sessions, "авто", kb="КБ1")

    assert back.events and auto.events
    assert (auto_preview["close"], auto_preview["cascade_note"]) == ([], "Назад ничего не открывается")
    # Набранная заявка осталась как была (не воскресла и не отменилась), новая довыдача и задание не тронуты.
    assert _world(sessions) == before
    assert before[0][fresh.number] == "Новая"


# ── Задание с выполненной работой не отменяется молча (владелец 02.12.2026: 831К.1 «Готово → ОТК» отменил ПЗ-0083/0084) ──


def test_to_qc_a_task_with_work_done_stays_and_an_idle_one_is_still_cancelled(production):
    factory, sessions = production
    idle = _task(factory, "КБ1", "П-1")
    worked = _task(factory, "КБ1", "П-2")
    _work(sessions, worked, good="12")

    preview = flow.preview_project_stage(_state(factory, sessions, "КБ1", "ОТК"), "ОТК", "КБ1")
    [kb1] = [kb for kb in preview["kbs"] if kb["kb"] == "КБ1"]
    assert [(item["label"], item["worked"]) for item in kb1["close"]] == [("Задание П-1 · Жгут", False)]
    assert kb1["keep"] == [{"kind": "task", "label": "Задание П-2 · Жгут",
                            "reason": "Изделия идут в ОТК — задание остаётся (сделано: операции: 12 шт сдано, коробки: 1)."}]

    # Отмена заданий подтверждать нечего; сделано 12 из 20 — «не готово» подтверждается отдельно.
    _move(factory, sessions, "ОТК", kb="КБ1", token=preview["preview_token"], confirm_not_ready=True)

    assert _world(sessions)[3] == {idle.number: "Отменено", worked.number: "Запущено"}


def test_past_qc_a_task_with_work_done_is_cancelled_only_after_confirmation(production):
    factory, sessions = production
    idle = _task(factory, "КБ1", "П-1")
    worked = _task(factory, "КБ1", "П-2")
    _work(sessions, worked, good="12", serial=2)

    preview = flow.preview_project_stage(_state(factory, sessions, "КБ1"), "Принято складом", "КБ1")
    [kb1] = [kb for kb in preview["kbs"] if kb["kb"] == "КБ1"]
    assert sorted((item["label"], item["worked"], item["work"]) for item in kb1["close"]) == [
        ("Задание П-1 · Жгут", False, ""),
        ("Задание П-2 · Жгут", True, "операции: 12 шт сдано, заводские номера: 2, коробки: 1"),
    ]
    assert sorted(item["worked"] for item in preview["close"]) == [False, True]
    before = _world(sessions)

    with pytest.raises(stage_cascade.WorkedTasksConflict) as refused:
        _move(factory, sessions, "Принято складом", kb="КБ1", token=preview["preview_token"])

    assert isinstance(refused.value, StageChangeConflict)
    assert refused.value.detail() == {
        "message": "Будут отменены задания с выполненной работой: П-2 (операции: 12 шт сдано, заводские номера: 2, "
                   "коробки: 1). Подтвердите отмену или выберите «ОТК».",
        "code": "worked_tasks",
        "tasks": [{"id": str(worked.id), "number": "П-2", "name": "Жгут",
                   "work": "операции: 12 шт сдано, заводские номера: 2, коробки: 1"}],
        "preview_token": preview["preview_token"],
    }
    assert _world(sessions) == before and _rows(sessions) == [] and _audit(sessions) == []

    _move(factory, sessions, "Принято складом", kb="КБ1", token=preview["preview_token"], confirm=True)

    assert _world(sessions)[3] == {idle.number: "Отменено", worked.number: "Отменено"}


def test_work_gained_after_the_preview_refuses_the_old_token(production):
    factory, sessions = production
    task = _task(factory, "КБ1", "П-1")
    preview = flow.preview_project_stage(_state(factory, sessions, "КБ1"), "Готово", "КБ1")
    assert [item["worked"] for item in preview["close"]] == [False]
    _work(sessions, task, good="3")  # пока окно открыто, сдали коробку

    with pytest.raises(StageChangeConflict) as refused:
        _move(factory, sessions, "Готово", kb="КБ1", token=preview["preview_token"], confirm=True)

    assert not isinstance(refused.value, stage_cascade.WorkedTasksConflict)
    assert _world(sessions)[3] == {task.number: "Запущено"}


def test_an_output_corrected_to_nothing_is_no_work():
    task = ProductionTask.create(
        number="П-1", source_idempotency_key="k", source_fingerprint="fp", project=PROJECT, item="КБ1", name="Жгут",
        quantity=10, fulfillment_request_id=None, deadline=None, launched_by="Мастер", created_at=NOW,
        operations=(ProductionOperation.create(
            position=1, code="OP-01", stage="Разделка", description="Кабель", seconds_per_unit=Decimal("60"),
            setup_seconds=Decimal("0"), quantity=10,
        ),),
    )
    plan = plan_stage_change(
        (KitStageNow(item_index="КБ1", status="Готово", manual=True, auto_status="Новый"),), "Упаковано", "КБ1",
    )
    plain = stage_cascade.plan_cascade(PROJECT, plan, stage_cascade.CascadeFacts(tasks=(task,)))
    flagged = stage_cascade.plan_cascade(PROJECT, plan, stage_cascade.CascadeFacts(
        tasks=(task,), work={task.id: stage_cascade.TaskWork(good=Decimal("4"), defect=Decimal("1"), outputs=2)},
    ))

    assert plain.worked == () and [item.work for item in plain.close] == [""]
    assert [item.work for item in flagged.worked] == ["операции: 4 шт сдано, брак 1 шт"]


def test_the_cascade_session_reads_work_without_superseded_outputs(production):
    factory, sessions = production
    corrected = _task(factory, "КБ1", "П-1")
    _work(sessions, corrected, good="5", corrected_to="0")
    real = _task(factory, "КБ1", "П-2")
    _work(sessions, real, good="7", corrected_to="6")

    facts = stage_cascade.load_cascade_facts(stage_cascade.cascade_uow_factory(factory), PROJECT)

    assert corrected.id not in facts.work
    assert facts.work[real.id] == stage_cascade.TaskWork(good=Decimal("6"), defect=Decimal(0), outputs=1, boxes=1)


# ── Миграция 0100 ───────────────────────────────────────────────────────


def _config(path: Path, *x: str) -> Config:
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{path.as_posix()}")
    if x:
        config.cmd_opts = argparse.Namespace(x=list(x))
    return config


@pytest.fixture(scope="module")
def at_0099(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("stage-history") / "0099.db"
    with pytest.MonkeyPatch.context() as patch:
        patch.delenv("ERP_DATABASE_URL", raising=False)
        patch.delenv("ERP_MIGRATION_ON_VIOLATION", raising=False)
        command.upgrade(_config(path), "0100_identity_documents")
    return path


@pytest.fixture()
def database(at_0099, tmp_path, monkeypatch) -> Path:
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    monkeypatch.delenv("ERP_MIGRATION_ON_VIOLATION", raising=False)
    path = tmp_path / "erp.db"
    shutil.copyfile(at_0099, path)
    return path


def _insert(path: Path, kind: str, value: str, sequence: int = 1) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute(
            "INSERT INTO production_plan_events (id, project, sequence, occurred_at, who, kind, blocker, text,"
            " deadline, item_index, value, field) VALUES (?, '708К.4', ?, '2026-10-01 09:00:00', 'РП', ?, '', 'старая',"
            " NULL, 'КБ1', ?, '')",
            (uuid4().hex, sequence, kind, value),
        )


def _revision(path: Path) -> str:
    with sqlite3.connect(path) as connection:
        return connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]


def test_migration_checks_block_updates_and_downgrades_cleanly(database):
    _insert(database, "Этап КБ", "В работе")
    command.upgrade(_config(database), "0101_production_stage_history")

    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT from_value, reason, value FROM production_plan_events").fetchall() == [
            ("", "", "В работе"),
        ]
        sql = connection.execute("SELECT sql FROM sqlite_master WHERE name = 'production_plan_events'").fetchone()[0]
        assert all(name in sql for name in PLAN_EVENT_CHECKS if name != BLOCKER_CHECK)
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            connection.execute(
                "INSERT INTO production_plan_events (id, project, sequence, occurred_at, who, kind, blocker, text,"
                " item_index, value, field, from_value, reason) VALUES ('x', '708К.4', 2, '2026-10-01', 'РП',"
                " 'Этап КБ', '', '', 'КБ1', 'Готово', '', '', '')"
            )
        with pytest.raises(sqlite3.DatabaseError, match="только дополняется"):
            connection.execute("UPDATE production_plan_events SET text = 'правка'")
        connection.execute("DELETE FROM production_plan_events")  # удаление проекта сносит журнал — можно

    command.downgrade(_config(database), "0100_identity_documents")
    with sqlite3.connect(database) as connection:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(production_plan_events)")}
        assert not {"from_value", "reason"} & columns
        assert connection.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'").fetchall() == []


def test_violating_rows_stop_the_migration_on_request_and_are_kept_by_default(database, capsys):
    _insert(database, "comment", "", 1)
    _insert(database, "Этап КБ", "Готово", 2)

    with pytest.raises(RuntimeError, match="остановлена, данные не тронуты") as stopped:
        command.upgrade(_config(database, "on_violation=stop"), "0101_production_stage_history")
    assert "2 строк(и) нарушают" in str(stopped.value) and "«Готово»" in str(stopped.value)
    assert _revision(database) == "0100_identity_documents"

    command.upgrade(_config(database), "0101_production_stage_history")
    assert "2 строк(и) нарушают" in capsys.readouterr().out
    with sqlite3.connect(database) as connection:
        assert sorted(connection.execute("SELECT kind, value FROM production_plan_events").fetchall()) == [
            ("comment", ""), ("Этап КБ", "Готово"),
        ]
    command.downgrade(_config(database), "0100_identity_documents")


def _migration(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_checks_match_the_model():
    module = _migration(MIGRATION, "stage_history_migration")
    ladder = _migration(LADDER_MIGRATION, "stage_ladder_migration")
    accepted = _migration(ACCEPTED_MIGRATION, "stage_accepted_migration")
    markers = _migration(MARKERS_MIGRATION, "ladder_markers_migration")
    ready = _migration(READY_MIGRATION, "stage_ready_migration")
    progress = _migration(PROGRESS_MIGRATION, "kb_progress_migration")

    # 0101 поставил проверку вида, 0110 перевела три проверки (этап, статус проекта, «было») на лестницу из 8 этапов
    # и один способ закрыть проект, 0161 — этап и «было» на короткую лестницу и добавила проверку блокера, 0164 —
    # добавила «Готово» и «ОТК пройден».
    assert {**module.CHECKS, **accepted.CHECKS, **markers.CHECKS, **ready.CHECKS, **progress.CHECKS} == PLAN_EVENT_CHECKS
    assert {progress.PROGRESS_CHECK: progress.PROGRESS_SQL} == PROGRESS_CHECKS
    assert module.KINDS == progress.OLD_KINDS
    assert (*progress.OLD_KINDS, "Количество КБ") == tuple(PLAN_KINDS.values())
    assert accepted.OLD_STAGES == ladder.STAGES
    assert markers.OLD_STAGES == accepted.STAGES
    assert ready.STAGES == KIT_STAGES and ready.OLD_STAGES == markers.STAGES
    assert ready.OLD_CHECKS == {name: markers.CHECKS[name] for name in ready.OLD_CHECKS}
    assert ready.TERMINALS == PROJECT_TERMINALS
    assert markers.BLOCKERS == PLAN_BLOCKERS and markers.TERMINALS == PROJECT_TERMINALS
    assert accepted.TERMINALS == PROJECT_TERMINALS and accepted.OLD_TERMINALS == module.TERMINALS
    assert accepted.OLD_CHECKS == {name: ladder.CHECKS.get(name, module.CHECKS[name]) for name in accepted.CHECKS}
    assert markers.OLD_CHECKS == {name: accepted.CHECKS[name] for name in markers.OLD_CHECKS}


def test_stock_fact_beats_a_lower_manual_stage():
    """Owner 15.10.2026 (180К.11): КБ1 set to «ОТК» by hand, then accepted to the warehouse — the stage moves on."""
    key = kit_stage_key("180К.11", "КБ1")
    facts = {"kit": {key}, "stock": {key}}
    marks = {key: KitMark(stage="ОТК")}
    kit = project_stage("180К.11", ("КБ1",), facts, marks=marks).kits[0]
    assert (kit.status, kit.manual) == ("Принято складом", False)
    now = project_stage_now("180К.11", ("КБ1",), facts, marks)[0]
    assert (now.status, now.floor) == ("Принято складом", "Принято складом")
    # A manual pick above the warehouse fact still holds.
    ahead = project_stage("180К.11", ("КБ1",), facts, marks={key: KitMark(stage="Упаковано")}).kits[0]
    assert (ahead.status, ahead.manual) == ("Упаковано", True)


def test_a_manual_stage_does_not_go_below_the_warehouse_fact():
    kits = (KitStageNow("КБ1", "Принято складом", False, "Принято складом", False, "Принято складом"),)
    plan = plan_stage_change(kits, "ОТК", "КБ1")
    assert not plan.changes
    assert plan.error == "КБ1 по факту склада — «Принято складом»: этап ниже не ставится."
    assert plan_stage_change(kits, "Упаковано", "КБ1").changes


# ── Перевод в «ОТК», когда не всё сделано (владелец 03.12.2026: количества этапа предупреждают, не блокируют) ──


def _qc_preview(factory, sessions):
    preview = flow.preview_project_stage(_state(factory, sessions, "КБ1", "ОТК"), "ОТК", "КБ1")
    [kb1] = [kb for kb in preview["kbs"] if kb["kb"] == "КБ1"]
    return preview, kb1


def test_to_qc_lists_the_kb_that_is_not_made_and_asks_for_confirmation(production):
    factory, sessions = production
    task = _task(factory, "КБ1", "П-1")
    _work(sessions, task, good="4")

    preview, kb1 = _qc_preview(factory, sessions)
    row = {"item_index": "КБ1", "label": "КБ1", "name": "Жгут", "planned": "10", "made": "4", "boxed": "4",
           "text": "сделано 4 из 10, в коробках 4"}
    assert kb1["not_ready"] == [row] and preview["not_ready"] == [row]
    before = _world(sessions)

    with pytest.raises(stage_cascade.WorkedTasksConflict) as refused:
        _move(factory, sessions, "ОТК", kb="КБ1", token=preview["preview_token"])

    assert isinstance(refused.value, StageChangeConflict)
    assert refused.value.detail() == {
        "message": "Не всё сделано: КБ1 — сделано 4 из 10, в коробках 4. Подтвердите перевод в «ОТК».",
        "code": "not_ready", "tasks": [], "preview_token": preview["preview_token"], "not_ready": [row],
    }
    assert _world(sessions) == before and _rows(sessions) == [] and _audit(sessions) == []

    _move(factory, sessions, "ОТК", kb="КБ1", token=preview["preview_token"], confirm_not_ready=True)

    assert [row.value for row in _rows(sessions)] == ["ОТК"]
    assert _world(sessions)[3] == {task.number: "Запущено"}


def test_to_qc_with_the_whole_run_made_and_in_boxes_has_no_warning(production):
    factory, sessions = production
    _work(sessions, _task(factory, "КБ1", "П-1"), good="10")

    preview, kb1 = _qc_preview(factory, sessions)
    assert kb1["not_ready"] == [] and preview["not_ready"] == []

    # Лестница и так на «ОТК» (весь тираж в коробках ОТК): записывать нечего, но и спрашивать не о чем.
    _move(factory, sessions, "ОТК", kb="КБ1", token=preview["preview_token"])


def test_to_qc_made_but_nothing_in_boxes_is_not_ready(production):
    factory, sessions = production
    _work(sessions, _task(factory, "КБ1", "П-1"), good="10", box_status="Открыта")

    _preview, kb1 = _qc_preview(factory, sessions)

    assert [item["text"] for item in kb1["not_ready"]] == ["сделано 10 из 10, в коробках 0"]
    with pytest.raises(stage_cascade.WorkedTasksConflict) as refused:
        _move(factory, sessions, "ОТК", kb="КБ1")
    assert refused.value.code == "not_ready"


def test_the_not_ready_warning_is_only_for_a_move_to_qc(production):
    factory, sessions = production
    _work(sessions, _task(factory, "КБ1", "П-1"), good="4")

    preview = flow.preview_project_stage(_state(factory, sessions, "КБ1"), "В работе", "КБ1")

    assert preview["not_ready"] == []
    _move(factory, sessions, "В работе", kb="КБ1", token=preview["preview_token"])  # подтверждать нечего


def test_a_quantity_changed_after_the_preview_refuses_the_old_token(production):
    factory, sessions = production
    task = _task(factory, "КБ1", "П-1")
    _work(sessions, task, good="4")
    preview, _kb1 = _qc_preview(factory, sessions)
    _work(sessions, task, good="3")  # пока окно открыто, сдали ещё коробку

    with pytest.raises(StageChangeConflict) as refused:
        _move(factory, sessions, "ОТК", kb="КБ1", token=preview["preview_token"], confirm_not_ready=True)

    assert not isinstance(refused.value, stage_cascade.WorkedTasksConflict)


def test_one_409_carries_both_lists_when_both_confirmations_are_missing():
    task = _task_fact(ProductionStatus.RUNNING)
    cascade = stage_cascade.StageCascade((stage_cascade.KbCascade(
        "КБ1", "ОТК", "пропущено вручную: тест",
        close=(stage_cascade.CloseItem(stage_cascade.CLOSE_TASK, task.id, 1, "Задание П-1 · Жгут", Decimal(10), "шт",
                                       "коробки: 1"),),
        not_ready=(stage_cascade.KbReadiness(PROJECT, "КБ1", "Жгут", Decimal(10), Decimal(4), Decimal(0)),),
    ),))

    detail = stage_cascade.WorkedTasksConflict((task,), cascade, "tok", worked=True, not_ready=True).detail()

    assert detail["code"] == "worked_tasks" and detail["preview_token"] == "tok"
    assert [item["work"] for item in detail["tasks"]] == ["коробки: 1"]
    assert [item["text"] for item in detail["not_ready"]] == ["сделано 4 из 10, в коробках 0"]
    assert "Не всё сделано: КБ1" in detail["message"] and "Будут отменены задания" in detail["message"]


def test_the_run_of_the_kb_not_the_launched_tasks_is_the_planned_quantity():
    # Тираж КБ 100, запущено одно задание на 60, оно сделано и в коробках: до тиража далеко — предупреждение.
    plan = plan_stage_change(
        (KitStageNow(item_index="КБ1", status="Готово", manual=True, auto_status="Новый"),), "ОТК", "КБ1",
    )
    row = stage_cascade.KbReadiness(PROJECT, "КБ1", "Жгут", Decimal(60), Decimal(60), Decimal(60))
    facts = stage_cascade.CascadeFacts(readiness=(row,))

    assert stage_cascade.plan_cascade(PROJECT, plan, facts).not_ready == ()  # тиража нет — по запущенному
    runs = {kit_stage_key(PROJECT, "КБ1"): 100}
    [warned] = stage_cascade.plan_cascade(PROJECT, plan, facts, runs=runs).not_ready
    assert warned.text() == "сделано 60 из 100, в коробках 60"
    assert stage_cascade.plan_cascade(PROJECT, plan, replace(facts, readiness=None), runs=runs).not_ready == ()  # не читали


def test_a_kb_without_any_task_is_not_ready_for_qc(production):
    factory, sessions = production
    _task(factory, "КБ1", "П-1")

    preview = flow.preview_project_stage(_state(factory, sessions, "КБ2", "ОТК"), "ОТК", "КБ2")

    assert [(item["item_index"], item["text"]) for item in preview["not_ready"]] == [("КБ2", "сделано 0 из 0, в коробках 0")]
    with pytest.raises(stage_cascade.WorkedTasksConflict) as refused:
        _move(factory, sessions, "ОТК", kb="КБ2", token=preview["preview_token"])
    assert refused.value.code == "not_ready"


def test_confirm_not_ready_without_a_preview_token_is_refused(production):
    factory, sessions = production
    _work(sessions, _task(factory, "КБ1", "П-1"), good="4")
    before = _world(sessions)

    with pytest.raises(StageChangeConflict) as refused:
        _move(factory, sessions, "ОТК", kb="КБ1", confirm_not_ready=True)

    assert not isinstance(refused.value, stage_cascade.WorkedTasksConflict)
    assert "обновите предпросмотр" in str(refused.value)
    assert _world(sessions) == before and _rows(sessions) == []


# ── «Отменён»: что останется открытым (обход 26.12.2026, PRJ-07) ────────────────────────────────────────────────


def test_the_preview_of_a_cancellation_names_open_requests_reserves_and_tasks_and_writes_nothing(production):
    factory, sessions = production
    lot, other = _lot(sessions, "G-1", "A-1"), _lot(sessions, "G-2", "B-2")
    picking = _request(sessions, "КБ1", lot, "5", status=FulfillmentStatus.UNDERFILLED)
    waiting = _request(sessions, "КБ2", lot, "4", picked=False)
    _request(sessions, "КБ3", lot, "3", status=FulfillmentStatus.CANCELLED, picked=False)
    _request(sessions, "КБ3", lot, "3", status=FulfillmentStatus.DONE, picked=False, kind=FulfillmentKind.EXTRA)
    _reserve(sessions, "КБ2", other, "2.5")
    _task(factory, "КБ1", "ПЗ-0001", working=True)
    _work(sessions, _task(factory, "КБ2", "ПЗ-0002"))
    world, rows = _world(sessions), len(_rows(sessions))

    preview = flow.preview_project_stage(_state(factory, sessions, value="Отменён"), "Отменён")

    assert (preview["value"], preview["direction"], preview["error"], preview["kbs"], preview["close"]) == (
        "Отменён", "none", "", [], [])
    assert [(item["kind"], item["label"]) for item in preview["open"]] == [
        ("kit_request", f"{picking.number} · КБ1 · Набирается · в резерве 1 поз."),
        ("kit_request", f"{waiting.number} · КБ2 · Не начата"),
        ("reserve", "КБ2 · B-2 · G-2 · 2,5 шт"),
        ("task", "ПЗ-0001 · КБ1 · Жгут · идёт работа"),
        ("task", "ПЗ-0002 · КБ2 · Жгут · сделано: операции: 12 шт сдано, коробки: 1"),
    ]
    assert (_world(sessions), len(_rows(sessions))) == (world, rows)


def test_the_preview_of_a_cancellation_with_nothing_open(production):
    factory, sessions = production
    assert flow.preview_project_stage(_state(factory, sessions), "Отменён")["open"] == []
    with pytest.raises(ProductionValidationError):  # one КБ is not cancelled this way: «Снять с заказа…»
        flow.preview_project_stage(_state(factory, sessions, "КБ1"), "Отменён", "КБ1")


def test_the_preview_of_a_cancellation_names_the_shipments_that_have_not_left(production):
    from datetime import date

    from app.modules.shipping.application import (
        AcceptGoodCommand, CreateShipmentCommand, RegisterGoodCommand, RequestedGood, accept_good, create_shipment, register_good,
    )
    from app.modules.shipping.domain import ShipmentStatus
    from app.modules.shipping.infrastructure import SqlAlchemyShippingUnitOfWork

    factory, sessions = production

    def shipping():
        return SqlAlchemyShippingUnitOfWork(sessions)

    good = register_good(RegisterGoodCommand(
        project=PROJECT, item_index="КБ1", customer="ООО", article="A", name="Жгут", ordered=Decimal("50"), unit="шт",
        note="", actor=ACTOR, now=NOW), shipping())
    accept_good(AcceptGoodCommand(good_id=good.id, expected_version=good.version, quantity=Decimal("50"),
                                  received_at=date(2026, 10, 9), actor=ACTOR, now=NOW), shipping())
    made = {}
    for number, status in enumerate(ShipmentStatus, 1):
        shipment = create_shipment(CreateShipmentCommand(
            customer="ООО", receiver="ООО", shipping_point="Склад", contact="", phone="", terms=None, carrier="",
            deadline=None, upd_type=None, upd_number="", upd_date=None, upd_url="", note="",
            lines=(RequestedGood(good.id, Decimal("2")),), actor=ACTOR, now=NOW, grant_pack=True), shipping())
        with shipping() as uow:
            packed = status in (ShipmentStatus.PACKED, ShipmentStatus.SHIPPED, ShipmentStatus.CLOSED)
            uow.shipments.add(replace(shipment, status=status, pl_number=f"PL708К.4-{number}" if packed else ""))
            uow.commit()
        made[status] = str(shipment.id)

    state = flow.load_project_stage_state(
        PROJECT, production=factory, fulfillment=lambda: SqlAlchemyFulfillmentUnitOfWork(sessions), shipping=shipping,
        item_indexes=KBS, value="Отменён")

    assert sorted((item["id"], item["kind"], item["label"]) for item in flow.preview_project_stage(state, "Отменён")["open"]) == sorted([
        (made[ShipmentStatus.NEW], "shipment", "без PL · КБ1 · Новая"),
        (made[ShipmentStatus.ASSEMBLED], "shipment", "без PL · КБ1 · Собрана"),
        (made[ShipmentStatus.PACKED], "shipment", "PL708К.4-3 · КБ1 · Упакована"),
    ])
