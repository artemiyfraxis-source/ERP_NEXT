"""«Маркировка» leaves the kits sent before #1604: what goes, what stays, the journal, the repeat and the undo."""

from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.modules.fulfillment.domain import (
    UNIT_FIX_HINT, FulfillmentKind, FulfillmentLine, FulfillmentRequest, FulfillmentStatus, LotSnapshot,
)
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentRepository, SqlAlchemyFulfillmentUnitOfWork
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.procurement.application import dispatch_next_procurement_requested
from app.modules.procurement.infrastructure import SqlAlchemyProcurementUnitOfWork
from app.modules.requests.application import CreateRequestsCommand, create_requests
from app.modules.requests.domain import DELIVERY_POINTS, RequestDraft
from app.modules.requests.infrastructure import SqlAlchemyUnitOfWork as SqlAlchemyRequestsUnitOfWork
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.kitsets import KitAssembly, KitComponent, KitLot
from app.shared.persistence import AuditEventRow, create_schema
from app.workflows import kit_marks_cleanup as cleanup
from tests.workflows.test_kitset_issue_once import ACTOR, DEADLINE, NOW, factory, kitset  # noqa: F401

MARK = "Маркировка 2/1мм"
LATER = datetime(2026, 12, 22, 12, 0)


def line(name: str, quantity: str = "40", **extra) -> FulfillmentLine:
    return replace(FulfillmentLine.create(article=name, name=name, unit="шт", requirement=Decimal(quantity)), **extra)


def picked(name: str, quantity: str = "20", **extra) -> FulfillmentLine:
    lot = LotSnapshot(lot_id=uuid4(), warehouse="ЦАР", grn="FRX.26.0000001", package="", storage_location="1A1")
    return line(name, quantity, lot=lot, reserved=Decimal(quantity), **extra)


def put(factory, number: int, *lines, status=FulfillmentStatus.NEW, purpose="", **extra) -> FulfillmentRequest:  # noqa: F811
    request = FulfillmentRequest.create(
        number=f"REQ.26.{number:07d}", source_idempotency_key=f"k{number}", source_fingerprint="f", requester="Т",
        purpose=purpose or f"820К.1 · КБ{number} · Жгут", deadline=DEADLINE, lines=(line("заготовка"),), created_at=NOW,
        kind=extra.pop("kind", FulfillmentKind.MAIN),
    )
    request = replace(request, status=status, lines=lines, **extra)
    with factory() as uow:
        uow.fulfillment.add(request)
        uow.commit()
    return stored(factory, request)


def stored(factory, request) -> FulfillmentRequest:  # noqa: F811
    with factory() as uow:
        return uow.fulfillment.get(request.id)


def events(factory) -> list[AuditEventRow]:  # noqa: F811
    with factory() as uow:
        rows = list(uow.session.scalars(select(AuditEventRow).order_by(AuditEventRow.event_type)))
        uow.session.expunge_all()  # read after the unit of work is closed
        return rows


def run(factory, **extra):  # noqa: F811
    return cleanup.run(factory, ACTOR, LATER, **extra)


def test_only_waiting_marks_leave_and_the_undo_puts_the_kit_back_as_it_was(factory):  # noqa: F811
    touched = [
        line("Маркировка кабеля", off_book=True), picked("Маркировка XS5"),
        line("Маркировка A3", "5", lot=None, issued=Decimal("5"), off_book=True),
    ]
    kit = put(
        factory, 1, line("DB-9M"), line(MARK, absent_at=NOW, absent_by="Склад"), *touched, line("Маркировка клемм WAGO"),
        status=FulfillmentStatus.UNDERFILLED,
        shortfall_note=f"{MARK} (ГРН не выбран): −40; DB-9M: есть партия FRX.26.0000002 в м — единица заявки шт; "
                       f"{MARK} (FRX.26.0000003): Партия в м, потребность в шт: {UNIT_FIX_HINT}; Гильза: нет на складе (−4)",
    )

    dry = run(factory)
    assert stored(factory, kit) == kit and events(factory) == [] and not dry.applied
    (plan,) = dry.plans
    assert (plan.number, plan.project, plan.kb, plan.status_before, plan.status_after, plan.lines, plan.to_complete) == (
        "REQ.26.0000001", "820К.1", "КБ1", "Недоукомплектован", "Недоукомплектован", ("[метка] Маркировка 2/1мм · 40 шт",), False,
    )
    text = cleanup.format_result(dry, apply=False)
    assert "REQ.26.0000001 · 820К.1 КБ1 · основная · Недоукомплектован → Недоукомплектован" in text and "--apply" in text

    applied = run(factory, apply=True)
    after = stored(factory, kit)
    assert applied.applied and applied.plans == dry.plans
    assert [item.name for item in after.lines] == ["DB-9M", *(item.name for item in touched), "Маркировка клемм WAGO"]
    assert (after.status, after.version) == (kit.status, kit.version + 1)
    # Only what was written about the removed line leaves НЕДОБОР.
    assert after.shortfall_note == (
        "DB-9M: есть партия FRX.26.0000002 в м — единица заявки шт; Гильза: нет на складе (−4)"
    )
    (event,) = events(factory)
    assert (event.event_type, event.aggregate_id, event.details["run_id"]) == (cleanup.REMOVED, kit.id, str(applied.run_id))
    assert (event.actor_name, event.actor_id) == (ACTOR.name, ACTOR.id)

    again = run(factory, apply=True)
    assert (again.plans, again.applied) == ([], False) and stored(factory, kit) == after and len(events(factory)) == 1

    preview = run(factory, undo=applied.run_id)
    assert [plan.lines for plan in preview.plans] == [plan.lines] and stored(factory, kit) == after
    undone = run(factory, apply=True, undo=applied.run_id)
    assert undone.applied and stored(factory, kit) == replace(kit, version=kit.version + 2)
    repeat = run(factory, apply=True, undo=applied.run_id)
    assert (repeat.plans, repeat.applied) == ([], False) and len(events(factory)) == 2


def test_the_status_never_rises_and_the_storekeeper_completes_the_kit(factory):  # noqa: F811
    kit = put(factory, 1, picked("DB-9M"), line(MARK), status=FulfillmentStatus.UNDERFILLED)
    dry = run(factory)
    assert dry.plans[0].to_complete and "нажать «Укомплектован»" in cleanup.format_result(dry, apply=False)
    applied = run(factory, apply=True)
    after = stored(factory, kit)
    assert after.status is FulfillmentStatus.UNDERFILLED
    with factory() as uow:
        uow.fulfillment.add(after.mark_complete())
        uow.commit()
    # Completed since: an open line is not put back.
    undone = run(factory, apply=True, undo=applied.run_id)
    assert not undone.applied and "меняли после снятия" in undone.plans[0].skipped
    assert [item.name for item in stored(factory, kit).lines] == ["DB-9M"]


@pytest.mark.parametrize("status", [
    FulfillmentStatus.DONE, FulfillmentStatus.ISSUED, FulfillmentStatus.RETURNED, FulfillmentStatus.CANCELLED,
])
def test_closed_and_issued_kits_are_never_read(factory, status):  # noqa: F811
    kit = put(factory, 1, picked("DB-9M"), line(MARK), status=status)
    assert run(factory, apply=True).plans == [] and stored(factory, kit) == kit


def test_partly_issued_and_marks_only_kits_are_reported_not_touched(factory):  # noqa: F811
    partly = put(factory, 1, line("DB-9M", "20", issued=Decimal("10"), off_book=True), line(MARK),
                 status=FulfillmentStatus.PARTLY_ISSUED, kb_quantity=2, pieces_issued=1)
    only = put(factory, 2, line(MARK))
    ready = put(factory, 3, picked("DB-9M"), line(MARK), status=FulfillmentStatus.READY)
    result = run(factory, apply=True)
    assert [(plan.kb, bool(plan.skipped)) for plan in result.plans] == [("КБ1", True), ("КБ2", True), ("КБ3", False)]
    assert "отмените её" in result.plans[1].skipped
    assert stored(factory, partly) == partly and stored(factory, only) == only
    assert (stored(factory, ready).status, len(stored(factory, ready).lines)) == (FulfillmentStatus.READY, 1)
    assert "не тронуто: 2" in cleanup.format_result(result, apply=True)


def test_a_mark_with_a_grn_in_the_specification_of_its_kb_stays(factory):  # noqa: F811
    bound = KitComponent(article=MARK, type="Др", name=MARK, lot=KitLot(None, "ЦАР", "FRX.26.0000009"))
    card = replace(kitset("820К.1", 2), assemblies=(
        KitAssembly("КБ1", "Жгут", Decimal("10"), (bound,)), KitAssembly("КБ2", "Жгут", Decimal("10"), (replace(bound, lot=None),)),
    ))
    with SqlAlchemyTechcardsUnitOfWork(factory().session_factory) as uow:
        uow.kitsets.save(card)
        uow.commit()
    for number in (1, 2):
        put(factory, number, line("DB-9M"), line(MARK))
    manual = put(factory, 3, line("DB-9M"), line(MARK), purpose="Для стенда")  # no project and КБ: not a kit
    assert [plan.kb for plan in run(factory, apply=True).plans] == ["КБ2"]
    assert len(stored(factory, manual).lines) == 2


def test_an_unknown_run_is_named_and_writes_nothing(factory):  # noqa: F811
    result = run(factory, apply=True, undo=uuid4())
    assert not result.applied and "в журнале нет" in result.error


def test_tape_and_an_extra_issue_wait_for_a_person_and_go_only_with_their_flags(factory):  # noqa: F811
    tape = "Лента Vell VL-S641"
    main = put(factory, 1, line("DB-9M"), line(MARK), line(tape, "3"))
    extra = put(factory, 2, line("DB-9M"), line(MARK), line(tape, "3"), kind=FulfillmentKind.EXTRA,
                purpose="820К.1 · КБ1 · Жгут · Довыдача: испортили метки")
    names = lambda kit: [item.name for item in stored(factory, kit).lines]  # noqa: E731

    dry = run(factory)
    assert [(plan.kind, plan.lines, plan.review) for plan in dry.plans] == [
        ("основная", (f"[метка] {MARK} · 40 шт",), (f"[лента] {tape} · 3 шт",)),
        ("Довыдача: испортили метки", (), (f"[метка] {MARK} · 40 шт", f"[лента] {tape} · 3 шт")),
    ]
    text = cleanup.format_result(dry, apply=False)
    assert "ПОСМОТРЕТЬ ГЛАЗАМИ" in text and "REQ.26.0000002 · 820К.1 КБ1 · Довыдача: испортили метки · Новая" in text
    assert text.endswith("Проверка без записи. Записать — та же команда с --apply --actor <логин>.")

    run(factory, apply=True)
    assert (names(main), names(extra)) == (["DB-9M", tape], ["DB-9M", MARK, tape])
    run(factory, apply=True, with_extra=True)
    assert (names(main), names(extra)) == (["DB-9M", tape], ["DB-9M", tape])
    run(factory, apply=True, with_tape=True)
    assert (names(main), names(extra)) == (["DB-9M"], ["DB-9M", tape])
    run(factory, apply=True, with_tape=True, with_extra=True)
    assert names(extra) == ["DB-9M"]


def test_the_undo_restores_only_kits_nobody_changed_since(factory):  # noqa: F811
    """A recount since (another run size, or the mark's ГРН bound and asked for again): the old line must not come back."""
    changed, same = put(factory, 1, line("DB-9M"), line(MARK)), put(factory, 2, line("DB-9M"), line(MARK))
    applied = run(factory, apply=True)
    recounted = stored(factory, changed)
    with factory() as uow:
        uow.fulfillment.add(replace(recounted, lines=(line("DB-9M", "80"), line(MARK, "80")), version=recounted.version + 1))
        uow.commit()
    undone = run(factory, apply=True, undo=applied.run_id)
    assert undone.applied and [(plan.kb, bool(plan.skipped)) for plan in undone.plans] == [("КБ1", True), ("КБ2", False)]
    assert [(item.name, item.requirement) for item in stored(factory, changed).lines] == [("DB-9M", 80), (MARK, 80)]
    assert [item.name for item in stored(factory, same).lines] == ["DB-9M", MARK]


def test_open_purchases_of_the_same_mark_are_named_and_left_alone(factory):  # noqa: F811
    sessions = factory().session_factory

    def buy(name: str, project: str, key: str):
        draft = RequestDraft(
            purpose="Обеспечение производства", delivery_point=DELIVERY_POINTS[0], name=name, item_type="Др", quantity=Decimal("40"),
            unit="шт", quality_document="Нет", procurement_deadline=DEADLINE, planned_date=DEADLINE, project_reference=project,
        )
        return create_requests(CreateRequestsCommand(key, (draft,), ACTOR, NOW, to_procurement=key == "line"),
                               SqlAlchemyRequestsUnitOfWork(sessions))

    buy(MARK, "820К.1", "line")
    assert dispatch_next_procurement_requested(LATER, SqlAlchemyProcurementUnitOfWork(sessions)) is not None
    buy(MARK, "820К.1", "request"), buy(MARK, "821К.1", "other project"), buy("DB-9M", "820К.1", "other part")
    put(factory, 1, line("DB-9M"), line(MARK))

    result = run(factory, apply=True)

    (plan,) = result.plans
    assert [text.split(" ")[0] for text in plan.purchases] == ["заявка", "закупка"]
    assert all(MARK in text and "40 шт" in text for text in plan.purchases)
    assert cleanup.format_result(result, apply=True).count("ЗАКУПКА ОТКРЫТА: ") == 2
    assert [event.event_type for event in events(factory) if event.event_type.startswith("fulfillment.")] == [cleanup.REMOVED]


def test_a_mark_with_a_grn_and_no_article_stays_too(factory):  # noqa: F811
    bound = KitComponent(article="", type="Др", name=MARK, lot=KitLot(None, "ЦАР", "FRX.26.0000009"))
    card = replace(kitset("820К.1", 1), assemblies=(KitAssembly("КБ1", "Жгут", Decimal("10"), (bound,)),))
    with SqlAlchemyTechcardsUnitOfWork(factory().session_factory) as uow:
        uow.kitsets.save(card)
        uow.commit()
    put(factory, 1, line("DB-9M"), replace(line(MARK), article=""))
    assert run(factory).plans == []


def test_a_request_deleted_meanwhile_is_a_line_not_a_traceback(factory, monkeypatch):  # noqa: F811
    put(factory, 1, line("DB-9M"), line(MARK))
    monkeypatch.setattr(SqlAlchemyFulfillmentRepository, "get", lambda *_args: None)
    result = run(factory, apply=True)
    assert not result.applied and "удалили" in result.plans[0].skipped and "удалили" in cleanup.format_result(result, apply=True)


class _Refused(Exception):
    def __init__(self, sqlstate: str):
        super().__init__(sqlstate)
        self.sqlstate = sqlstate


def test_a_deadlock_is_a_refusal_in_words_and_another_failure_stays_visible(factory, monkeypatch):  # noqa: F811
    kit = put(factory, 1, line("DB-9M"), line(MARK))

    def broken(state):
        def add(*_args):
            raise OperationalError("UPDATE", {}, _Refused(state))
        return add

    with monkeypatch.context() as patch:
        patch.setattr(SqlAlchemyFulfillmentRepository, "add", broken("40P01"))
        result = run(factory, apply=True)
        assert not result.applied and "повторите" in result.error
        patch.setattr(SqlAlchemyFulfillmentRepository, "add", broken("57P01"))
        with pytest.raises(OperationalError):
            run(factory, apply=True)
    assert stored(factory, kit) == kit


def test_the_command_line(tmp_path, monkeypatch, capsys):
    url = f"sqlite+pysqlite:///{(tmp_path / 'erp.db').as_posix()}"
    engine = create_engine(url)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    base = lambda: SqlAlchemyFulfillmentUnitOfWork(sessions)  # noqa: E731
    head = uuid4()
    with sessions.begin() as session:
        session.add(IdentityUserRow(id=head, login="head", email="head@example.test", name="Руководитель",
                                    department="ERP", role="admin", access_level="admin", active=True))
    kit = put(base, 1, line("DB-9M"), line(MARK), line("Лента Vell VL-S641", "3"))
    names = lambda: [item.name for item in stored(base, kit).lines]  # noqa: E731

    def command(*args) -> tuple[int, str, str]:
        code = cleanup.main(list(args))
        said = capsys.readouterr()
        return code, said.out, said.err

    try:
        monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
        assert command()[0] == 2
        monkeypatch.setenv("ERP_DATABASE_URL", url)
        code, out, _ = command()
        assert code == 0 and f"убрать: [метка] {MARK}" in out and "ПОСМОТРЕТЬ ГЛАЗАМИ" in out
        assert command("--dry-run")[1] == out
        for args, words in (
            (("--apply",), "укажите --actor"), (("--apply", "--actor", "nobody"), "не найден"),
            (("--undo", str(uuid4()), "--with-tape"), "не нужны"),
        ):
            code, _, err = command(*args)
            assert code == 2 and words in err
        assert len(names()) == 3 and events(base) == []

        code, out, _ = command("--apply", "--actor", "head", "--with-tape")
        assert code == 0 and names() == ["DB-9M"]
        (event,) = events(base)
        assert (event.actor_id, event.actor_name) == (head, "Руководитель")
        run_id = out.rsplit("--undo ", 1)[1].strip()
        assert "Менять нечего" in command("--apply", "--actor", "head", "--with-tape")[1]
        code, out, _ = command("--undo", run_id)
        assert code == 0 and "вернуть:" in out and "Проверка без записи" in out and names() == ["DB-9M"]
        assert command("--undo", run_id, "--apply")[0] == 2 and names() == ["DB-9M"]
        assert command("--undo", run_id, "--apply", "--actor", "head")[0] == 0 and len(names()) == 3
        code, out, _ = command("--undo", str(uuid4()))
        assert code == 1 and "в журнале нет" in out
    finally:
        engine.dispose()
