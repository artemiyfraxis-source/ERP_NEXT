"""План: просроченная работа, признак карточки, источник «Комплект на складе» (PLAN-SRV)."""

from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

from app.modules.production.plan import KitStage, PlanProjectSnapshot, PLAN_KINDS, PlanEvent, ProjectStage, SupplySummary
from app.modules.production.plan_sheet import calendar_span, sheet_calendar, sheet_cells
from app.modules.techcards.kitsets import KitAssembly, KitExclusion, Kitset
from app.workflows.production_plan import build_production_plan
from tests.production.test_plan_sheet import _operation, _task

TODAY = date(2026, 12, 18)
NOW = datetime(2026, 12, 1, 10, 0)


def _calendar(task, processed=None):
    first, last = calendar_span(TODAY)
    return sheet_calendar([task], {}, first, last, processed=processed or {}, today=TODAY)


def test_unfinished_window_that_ended_nine_days_ago_is_one_overdue_entry():
    operation = _operation(start=datetime(2026, 12, 8, 9), finish=datetime(2026, 12, 9, 12))
    calendar = _calendar(_task([operation]))

    assert calendar.work == ()  # before the calendar window: no bar, so only «overdue» keeps it visible
    assert len(calendar.overdue) == 1
    entry = calendar.overdue[0]
    assert (entry.task, entry.stage, entry.days_late) == ("ПЗ-1", "Резка", 9)
    assert (entry.planned_start, entry.planned_finish) == (datetime(2026, 12, 8, 9), datetime(2026, 12, 9, 12))


def test_finished_or_current_or_cancelled_work_is_not_overdue():
    from app.modules.production.domain import ProductionStatus

    past = _operation(start=datetime(2026, 12, 8, 9), finish=datetime(2026, 12, 9, 12))
    task = _task([past], quantity=10)
    assert _calendar(task, {past.id: Decimal(10)}).overdue == ()
    assert _calendar(_task([_operation(start=datetime(2026, 12, 17, 9), finish=datetime(2026, 12, 18, 12))])).overdue == ()
    assert _calendar(_task([past], status=ProductionStatus.CANCELLED)).overdue == ()
    # A window that ended at midnight of today ends yesterday: one day late.
    midnight = _calendar(_task([_operation(start=datetime(2026, 12, 17, 9), finish=datetime(2026, 12, 18, 0, 0))]))
    assert [item.days_late for item in midnight.overdue] == [1]


def _stage(*kits):
    return ProjectStage("В работе", tuple(kits), tc=all(kit.tc for kit in kits), kit=all(kit.kit for kit in kits))


def test_kit_cells_say_they_come_from_the_manual_mark_only_then():
    supply = SupplySummary(total=2, stock=1, buying=1, eta="2026-12-29")
    kwargs = dict(blocker="", supply=supply, assigned=0, ready="", today=TODAY)
    manual = sheet_cells(stage=_stage(KitStage("КБ1", "Новый")), marks={"kit_picked": "да"}, **kwargs)
    for name in ("kit_present", "kit_arrival"):
        # `manual` keeps its meaning (own resettable mark of the cell); the source is told by `source` alone.
        assert (manual[name].manual, manual[name].source) == (False, "mark")
    assert manual["kit_arrival"].value == "Набран частично · ждём 1"

    real = sheet_cells(stage=_stage(KitStage("КБ1", "В работе", kit=True)), marks={"kit_picked": "да"}, **kwargs)
    waiting = sheet_cells(stage=_stage(KitStage("КБ1", "Новый")), marks={}, **kwargs)
    for cells in (real, waiting):
        assert all((cells[name].manual, cells[name].source) == (False, "") for name in ("kit_present", "kit_arrival"))


def test_plan_row_says_whether_a_kitset_card_exists():
    kitset = Kitset(
        project="708К.2", customer="Заказчик", calc_source="", updated_at=NOW, updated_by="Технолог", created_at=NOW,
        assemblies=(KitAssembly(index="КБ1", name="Жгут", run=Decimal("10")),),
    )
    journal = (PlanEvent("708К.3", NOW, "план цеха", PLAN_KINDS["note"], text="Без карточки"),)
    rows = build_production_plan(
        cards=(), tasks=(), fulfillment=(), goods=(), requests=(), procurement=(),
        projects=(PlanProjectSnapshot("708К.2"), PlanProjectSnapshot("708К.3")),
        events=journal, kitsets=(kitset,), today=TODAY,
    )

    assert {row.project: row.has_card for row in rows} == {"708К.2": True, "708К.3": False}


def test_a_kit_cell_with_its_own_mark_stays_manual_without_a_source():
    supply = SupplySummary(total=2, stock=1, buying=1, eta="2026-12-29")
    cells = sheet_cells(
        stage=_stage(KitStage("КБ1", "Новый")), blocker="", supply=supply, assigned=0, ready="", today=TODAY,
        marks={"kit_picked": "да", "kit_arrival": "2026-12-01"},
    )
    assert (cells["kit_arrival"].manual, cells["kit_arrival"].source) == (True, "")
    assert (cells["kit_present"].manual, cells["kit_present"].source) == (False, "mark")


def test_work_without_a_required_quantity_is_never_overdue():
    from app.modules.production.domain import ProductionStatus

    old = dict(start=datetime(2026, 12, 8, 9), finish=datetime(2026, 12, 9, 12))
    done = _operation(**old)
    assert _calendar(_task([done], quantity=0), {}).overdue == ()
    assert _calendar(_task([done], status=ProductionStatus.DONE)).overdue == ()


def test_card_exists_even_when_all_its_kb_are_archived():
    kitset = Kitset(
        project="708К.2", customer="Заказчик", calc_source="", updated_at=NOW, updated_by="Технолог", created_at=NOW,
        assemblies=(KitAssembly(index="КБ1", name="Жгут", run=Decimal("10")),),
        exclusions=(KitExclusion(id=uuid4(), item_index="КБ1", reason="снята", excluded_by="Технолог", excluded_at=NOW),),
    )
    journal = (PlanEvent("708К.2", NOW, "план цеха", PLAN_KINDS["note"], text="Есть журнал"),)
    rows = build_production_plan(
        cards=(), tasks=(), fulfillment=(), goods=(), requests=(), procurement=(),
        projects=(PlanProjectSnapshot("708К.2"),), events=journal, kitsets=(kitset,), today=TODAY,
    )
    assert [(row.project, row.has_card) for row in rows] == [("708К.2", True)]
