"""Opt-in real PostgreSQL races of the box-reject rework return (`qc_pieces`, шаг T2); isolated schema in loopback
erp_stock_test only (CI job migrations-pg — in its pytest list in check.yml).

Every command takes the task lock and checks the reject's version under it (READ COMMITTED: the second transaction
waits on the task row and then reads what the first committed). Each race runs in both orders — the first command
holds the lock a moment, the second starts while it is held — and exactly one wins; the other is refused (409 / 422)
and leaves nothing half-written:
  * two hand-ins of the same serial;
  * a hand-in against «Списать остаток доработки»;
  * ОТК accepting box R against «Исправить решение» (Доработка → Списание);
  * ОТК accepting box R against «Отменить сдачу после доработки».

The run a write-off frees (`launchable.launch_facts`): an item written off by its own check, «Вернуть в работу», and two
launches of the one replacement at once — the project lock is taken before the run is checked, so one of them is refused.

«Принять партию» twice (28.12.2026): two inspectors press the same window; one accepts the measured and leaves the rest
waiting, the other is refused whole, and the box stays open. And that press against «Вернуть…» of the same box: whichever is second is refused. A hand-in
against the acceptance of the piece it is for: both go through, and the second one closes the box. And the worker's
closing after a late measurement and its check of open boxes (`qc_box_sweep`) against each of them.

Order of inserts (28.12.2026): a box's inspection row is in the database before the rows that reference it (decision, instruments,
journal) — SQLite tests do not enforce the foreign key, PostgreSQL refused «Списание» that closes the box.

And one read: the marks every VSWR read puts on a measurement (`infrastructure.box_marks`) next to real journal and
review rows — `timestamptz` comparisons and correlated subqueries PostgreSQL runs, not SQLite.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
import os
import threading
import time
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.application import (
    ConcurrentProductionUpdate, KbRunExceeded, SetProductionCancelledCommand, check_kb_run, launch_production,
    set_production_cancelled,
)
from app.modules.production.domain import ProductionValidationError
from app.modules.production.infrastructure import (
    ProductionBoxRow,
    ProductionInstrumentRow,
    ProductionOperationRow,
    ProductionQcDecisionRow,
    ProductionQcInspectionRow,
    ProductionQcInstrumentRow,
    ProductionQcRejectedPieceRow,
    ProductionQcReviewRow,
    ProductionSerialRow,
    ProductionTaskRow,
    SqlAlchemyProductionUnitOfWork,
)
from app.modules.production.execution import (
    DecideDefectCommand, ReturnBoxCommand, ReworkHandInCommand, decide_defect, hand_in_rework, return_box,
)
from app.modules.production.plan import kit_stage_key
from app.modules.production.qc_pieces import (
    CancelHandInCommand,
    HandInBoxReworkCommand,
    ReplaceBoxDecisionCommand,
    ScrapBoxReworkRestCommand,
    cancel_box_rework_hand_in,
    hand_in_box_rework,
    pieces_version,
    replace_box_decision,
    scrap_box_rework_rest,
)
from app.modules.production.qc_items import (
    NO_VSWR, AcceptBatchCommand, DecideItemCommand, DisposeItemCommand, ReviewCheck, VswrRule, accept_batch, decide_item, dispose_item,
    full_box_closing, latest_reviews, rework_done,
)
from app.modules.production.quality import DecideQcRejectionCommand, InspectBoxCommand, decide_qc_rejection, inspect_box
from app.modules.production.traceability import DefectDisposition, DefectRecord, ProductionBox, ProductionOutput
from app.modules.production.vswr import VswrMeasurement, VswrVerdict, valid_now
from app.shared.identity import Actor
from app.shared.persistence import create_schema
from app.workflows.otk_sample import close_measured_boxes
from app.workflows.qc_box_sweep import candidates, close_task
from tests.production.test_kb_run_limit import _command

NOW = datetime(2026, 12, 22, 9, tzinfo=UTC)
USER = uuid4()
ACTOR = Actor(id=USER, name="Мастер", department="Производство")
REFUSED = (ConcurrentProductionUpdate, ProductionValidationError, KeyError)


@pytest.fixture
def engine():
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (box-reject rework races not verified on PostgreSQL)")
    url = make_url(raw)
    if url.drivername not in {"postgresql", "postgresql+psycopg"} or url.host not in {"localhost", "127.0.0.1", "::1"} \
            or url.database != "erp_stock_test" or url.query:
        pytest.fail("Rework race tests require PostgreSQL on loopback, database erp_stock_test, no URL options")
    url = url.set(drivername="postgresql+psycopg")
    schema = f"erp_rework_{uuid4().hex}"
    options = {"connect_timeout": 5, "hostaddr": "::1" if url.host == "::1" else "127.0.0.1",
               "options": "-cstatement_timeout=15000 -clock_timeout=10000 -cidle_in_transaction_session_timeout=30000"}
    admin = create_engine(url, poolclass=NullPool, connect_args=options)
    result = create_engine(url, poolclass=NullPool, isolation_level="READ COMMITTED",
                           connect_args={**options, "options": options["options"] + f" -csearch_path={schema}"})
    created = False
    try:
        with admin.begin() as connection:
            connection.execute(CreateSchema(schema))
        created = True
        create_schema(result)
        yield result
    finally:
        result.dispose()
        if created:
            with admin.begin() as connection:
                connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


class _HoldingUnitOfWork(SqlAlchemyProductionUnitOfWork):
    """The task lock is held a moment longer after it is taken: the other command starts while it is held."""

    def __init__(self, sessions, locked: threading.Event):
        super().__init__(sessions)
        self.locked = locked

    def _bind_repositories(self) -> None:
        super()._bind_repositories()
        original = self.production.lock

        def lock(task_id):
            original(task_id)
            self.locked.set()
            time.sleep(0.4)

        self.production.lock = lock


def _factory(engine):
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    return lambda: SqlAlchemyProductionUnitOfWork(sessions), sessions


def _handed(engine, pieces: int) -> tuple[UUID, UUID]:
    """A task (one operation) and its box with `pieces` pieces handed in to ОТК, nothing decided."""
    factory, _sessions = _factory(engine)
    task_id, operation_id = uuid4(), uuid4()
    with factory() as uow:
        if uow.session.get(IdentityUserRow, USER) is None:
            uow.session.add(IdentityUserRow(id=USER, login="master", email="master@example.test", name="Мастер",
                                            department="Производство", role="master", site="ЦАР", active=True))
        number = f"ПЗ-{uuid4().hex[:6]}"
        uow.session.add(ProductionTaskRow(
            id=task_id, number=number, source_idempotency_key=f"key-{task_id}", source_fingerprint="0" * 64,
            version=1, created_at=NOW, project="830К.", item="830К.КБ1", name="Сборка", quantity=pieces,
            status="Запущено", launched_by="Мастер"))
        uow.session.flush()
        uow.session.add(ProductionOperationRow(
            id=operation_id, task_id=task_id, position=1, code="OP-1", stage="Монтаж", description="Монтаж",
            seconds_per_unit=Decimal(60), setup_seconds=Decimal(0), norm_seconds=60))
        uow.session.flush()
        uow.serials.ensure_task(task_id, number, pieces)
        box = ProductionBox.submitted(task_id=task_id, operation_id=operation_id, item="830К.КБ1", operation_position=1,
                                      operator_id=USER, number=uow.boxes.reserve_number(), good=Decimal(pieces),
                                      actor="Мастер", now=NOW)
        uow.boxes.save(box)
        uow.commit()
    return task_id, box.id


def _seed(engine, *, pieces: int = 2, rework: bool = True) -> tuple[UUID, UUID, UUID]:
    """A task (one operation), its box B with `pieces` pieces all rejected by ОТК and decided «Доработка»."""
    factory, _sessions = _factory(engine)
    task_id, box_id = _handed(engine, pieces)
    _box, inspection, _serials = inspect_box(InspectBoxCommand(
        box_id=box_id, expected_version=1, accepted=0, rejected=pieces, defect_character="4.1.1 Длина провода",
        defect_description="короче", instrument_ids=(), actor=ACTOR, now=NOW), factory())
    if rework:
        decide_qc_rejection(DecideQcRejectionCommand(
            inspection_id=inspection.id, disposition=DefectDisposition.REWORK, act_reference="Акт 1", actor=ACTOR,
            now=NOW), factory())
    return task_id, box_id, inspection.id


def _version(engine, inspection_id) -> str:
    factory, _ = _factory(engine)
    with factory() as uow:
        return pieces_version(uow.qc.decision_for(inspection_id), uow.qc.rejected_pieces_of(inspection_id))


def _numbers(engine, task_id) -> list[str]:
    with Session(engine) as session:
        return [row.serial_number for row in session.scalars(select(ProductionSerialRow).where(
            ProductionSerialRow.task_id == task_id).order_by(ProductionSerialRow.position))]


def _race(engine, first, second):
    """`first(factory)` takes the task lock and holds it; `second(factory)` starts while it is held. → outcomes."""
    _plain, sessions = _factory(engine)
    locked = threading.Event()

    def run(job, factory, wait):
        if wait:
            assert locked.wait(10)
        try:
            return job(factory)
        except REFUSED as error:
            return error

    holding = lambda: _HoldingUnitOfWork(sessions, locked)  # noqa: E731
    with ThreadPoolExecutor(max_workers=2) as pool:
        one = pool.submit(run, first, holding, False)
        two = pool.submit(run, second, lambda: SqlAlchemyProductionUnitOfWork(sessions), True)
        return one.result(), two.result()


def _rows(engine, inspection_id):
    with Session(engine) as session:
        return {row.serial_id: (row.outcome, row.rework_box_id) for row in session.scalars(
            select(ProductionQcRejectedPieceRow).where(ProductionQcRejectedPieceRow.inspection_id == inspection_id))}


def _serials(engine, task_id):
    with Session(engine) as session:
        return {row.id: (row.status, row.current_box_id) for row in session.scalars(
            select(ProductionSerialRow).where(ProductionSerialRow.task_id == task_id))}


def _boxes(engine, task_id) -> set[UUID]:
    with Session(engine) as session:
        return set(session.scalars(select(ProductionBoxRow.id).where(ProductionBoxRow.task_id == task_id)))


def test_two_hand_ins_of_the_same_serial_one_wins(engine):
    task_id, box_b, inspection = _seed(engine)
    number = _numbers(engine, task_id)[0]
    version = _version(engine, inspection)

    def hand_in(factory):
        return hand_in_box_rework(HandInBoxReworkCommand(
            inspection_id=inspection, numbers=(number,), version=version, actor=ACTOR, now=NOW, privileged=True),
            factory())

    outcomes = _race(engine, hand_in, hand_in)
    won = [item for item in outcomes if not isinstance(item, Exception)]
    assert len(won) == 1 and isinstance(outcomes[1], ConcurrentProductionUpdate), outcomes
    (box_r,) = _boxes(engine, task_id) - {box_b}
    assert box_r == won[0].box.id
    serial = next(iter(won[0].serial_ids))
    assert _serials(engine, task_id)[serial] == ("В работе", box_r)
    assert _rows(engine, inspection)[serial] == (None, box_r)


def test_a_hand_in_against_scrapping_the_rest_one_wins_in_either_order(engine):
    for first_is_hand_in in (True, False):
        task_id, box_b, inspection = _seed(engine)
        number = _numbers(engine, task_id)[0]
        version = _version(engine, inspection)

        def hand_in(factory):
            return hand_in_box_rework(HandInBoxReworkCommand(
                inspection_id=inspection, numbers=(number,), version=version, actor=ACTOR, now=NOW, privileged=True),
                factory())

        def scrap(factory):
            return scrap_box_rework_rest(ScrapBoxReworkRestCommand(
                inspection_id=inspection, pieces=2, reason="Не восстанавливается", actor=ACTOR, now=NOW), factory())

        outcomes = _race(engine, *((hand_in, scrap) if first_is_hand_in else (scrap, hand_in)))
        assert not isinstance(outcomes[0], Exception) and isinstance(outcomes[1], ConcurrentProductionUpdate), outcomes
        rows, serials, boxes = _rows(engine, inspection), _serials(engine, task_id), _boxes(engine, task_id) - {box_b}
        if first_is_hand_in:
            (box_r,) = boxes
            assert sorted((outcome, str(box)) for outcome, box in rows.values()) == sorted(
                [(None, str(box_r)), (None, "None")])
            assert sorted(status for status, _box in serials.values()) == ["В работе", "На доработке"]
        else:
            assert not boxes   # ни коробки R, ни строки с ней
            assert {outcome for outcome, _box in rows.values()} == {"scrapped"}
            assert set(serials.values()) == {("Брак", box_b)}


def test_accepting_box_r_against_replacing_the_decision_one_wins_in_either_order(engine):
    for first_is_acceptance in (True, False):
        task_id, box_b, inspection = _seed(engine)
        first_number = _numbers(engine, task_id)[0]
        factory, _ = _factory(engine)
        handed = hand_in_box_rework(HandInBoxReworkCommand(
            inspection_id=inspection, numbers=(first_number,), version=_version(engine, inspection), actor=ACTOR,
            now=NOW, privileged=True), factory())
        version = _version(engine, inspection)

        def accept(factory):
            return inspect_box(InspectBoxCommand(
                box_id=handed.box.id, expected_version=handed.box.version, accepted=1, rejected=0,
                defect_character="", defect_description="", instrument_ids=(), actor=ACTOR, now=NOW), factory())

        def replace(factory):
            return replace_box_decision(ReplaceBoxDecisionCommand(
                inspection_id=inspection, disposition=DefectDisposition.SCRAP, act_reference="Акт 2", version=version,
                actor=ACTOR, now=NOW), factory())

        outcomes = _race(engine, *((accept, replace) if first_is_acceptance else (replace, accept)))
        assert not isinstance(outcomes[0], Exception) and isinstance(outcomes[1], REFUSED), outcomes
        rows, serials = _rows(engine, inspection), _serials(engine, task_id)
        reworked = handed.serial_ids[0]
        other = next(serial for serial in rows if serial != reworked)
        if first_is_acceptance:
            assert rows[reworked] == ("accepted", handed.box.id) and rows[other] == (None, None)
            assert serials[reworked] == ("Принято ОТК", handed.box.id) and serials[other] == ("На доработке", None)
        else:
            assert rows[reworked] == (None, handed.box.id) and rows[other] == ("scrapped", None)
            assert serials[reworked] == ("В работе", handed.box.id) and serials[other] == ("Брак", box_b)


def test_accepting_box_r_against_cancelling_the_hand_in_one_wins_in_either_order(engine):
    for first_is_acceptance in (True, False):
        task_id, box_b, inspection = _seed(engine)
        numbers = tuple(_numbers(engine, task_id))
        factory, _ = _factory(engine)
        handed = hand_in_box_rework(HandInBoxReworkCommand(
            inspection_id=inspection, numbers=numbers, version=_version(engine, inspection), actor=ACTOR, now=NOW,
            privileged=True), factory())

        def accept(factory):
            return inspect_box(InspectBoxCommand(
                box_id=handed.box.id, expected_version=handed.box.version, accepted=2, rejected=0,
                defect_character="", defect_description="", instrument_ids=(), actor=ACTOR, now=NOW), factory())

        def cancel(factory):
            return cancel_box_rework_hand_in(CancelHandInCommand(
                box_id=handed.box.id, expected_version=handed.box.version, reason="не те штуки", actor=ACTOR,
                now=NOW, privileged=True), factory())

        outcomes = _race(engine, *((accept, cancel) if first_is_acceptance else (cancel, accept)))
        assert not isinstance(outcomes[0], Exception) and isinstance(outcomes[1], REFUSED), outcomes
        rows, serials, boxes = _rows(engine, inspection), _serials(engine, task_id), _boxes(engine, task_id) - {box_b}
        if first_is_acceptance:
            assert boxes == {handed.box.id}
            assert set(rows.values()) == {("accepted", handed.box.id)}
            assert set(serials.values()) == {("Принято ОТК", handed.box.id)}
        else:
            assert not boxes   # коробка R удалена, строки и изделия — снова на доработке
            assert set(rows.values()) == {(None, None)}
            assert set(serials.values()) == {("На доработке", None)}


def test_a_measurement_reads_its_box_rejects_and_the_rework_after_it(engine):
    """A piece measured before the box reject, in box R and after the hand-in was cancelled; a conceded piece; a piece
    reworked by item. Moments come in different time zones — the comparison is of instants."""
    moscow = timezone(timedelta(hours=3))
    factory, _sessions = _factory(engine)
    task_id, _box, inspection_id = _seed(engine, rework=False)              # rejected at NOW, not decided
    instrument = uuid4()
    with factory() as uow:
        uow.session.add(ProductionInstrumentRow(
            id=instrument, version=1, inventory_number="СИ.901", name="ВАЦ", instrument_type="ВАЦ",
            kind="Принадлежность", category="ВО", status="Действует", article="A", serial_number="S"))
        reworked, conceded = [piece.serial_id for piece in uow.qc.rejected_pieces_of(inspection_id)]
        uow.commit()

    def measure(serial_id, minutes):
        with factory() as uow:
            uow.vswr.add(VswrMeasurement(
                id=uuid4(), serial_id=serial_id, attempt=uow.vswr.next_attempt(serial_id), instrument_id=instrument,
                band_from_mhz=Decimal(10), band_to_mhz=Decimal(3000), max_vswr=Decimal("1.1"), max_vswr_mhz=Decimal(1000),
                norm={}, norm_vswr_max=Decimal("1.35"), verdict=VswrVerdict.PASS, verdict_manual=False, verdict_reason="",
                inspector_id=USER, inspector_name="Мастер", measured_at=(NOW + timedelta(minutes=minutes)).astimezone(moscow),
                file_name="x.csv", points=2, remeasure_reason="проверка"), b"x")
            uow.commit()

    def marks(serial_id):
        with factory() as uow:
            light = [(item.box_rejects, item.before_rework) for item in sorted(
                uow.vswr.outcomes(serial_ids=[serial_id]), key=lambda item: item.attempt)]
            full = [(item.box_rejects, item.before_rework) for item in uow.vswr.list_for_serial(serial_id)]
            assert light == full
            standing = valid_now(uow.vswr.latest_for_serial(serial_id)) is not None
            assert (serial_id in uow.vswr.latest_verdicts([serial_id])) is standing
            return light

    for serial_id in (reworked, conceded):
        measure(serial_id, -30)
    assert marks(reworked) == marks(conceded) == [(0, False)]
    # «Как есть» пишет `released_at` той же минутой, что допуск: это не выдача в доработку.
    with factory() as uow:
        assert uow.qc.concede_pieces(inspection_id, [conceded], _box, NOW + timedelta(minutes=5), "Мастер") == 1
        assert uow.qc.release_pieces(inspection_id, [reworked], NOW + timedelta(minutes=10)) == 1
        uow.commit()
    assert (marks(conceded), marks(reworked)) == ([(0, False)], [(0, True)])
    measure(reworked, 20)
    assert marks(reworked) == [(0, True), (1, False)]
    with factory() as uow:                                                  # сдано в R и сдача отменена
        assert uow.qc.set_rework_box(inspection_id, [reworked], _box) == 1
        assert uow.qc.clear_rework_box(_box, [reworked], NOW + timedelta(minutes=30)) == 1
        uow.commit()
    assert marks(reworked) == [(0, True), (1, True)]
    # Доработка по изделию: попытка ОТК 2 открыта позже замера; решение «На доработку» — тоже.
    other_task, _other_box, _other = _seed(engine, pieces=1, rework=False)
    with factory() as uow:
        serial_id = uow.serials.by_position(other_task, 1).id
    measure(serial_id, -30)
    with factory() as uow:
        uow.session.add(ProductionQcReviewRow(
            id=uuid4(), serial_id=serial_id, attempt=1, state="rework", version=1, opened_at=NOW - timedelta(minutes=40),
            inspector_id=USER, inspector_name="Мастер", decided_at=NOW, reason="Перепаять"))
        uow.commit()
    assert marks(serial_id) == [(0, True)]
    measure(serial_id, 40)
    assert marks(serial_id) == [(0, True), (1, False)]
    with factory() as uow:
        uow.session.add(ProductionQcReviewRow(
            id=uuid4(), serial_id=serial_id, attempt=2, state="open", version=1, opened_at=NOW + timedelta(minutes=40)))
        uow.commit()
    assert marks(serial_id) == [(0, True), (1, True)]                       # та же минута — ещё до попытки


def test_the_board_reads_the_defects_of_box_r_and_the_scan_finds_a_box_by_its_code(engine):
    """Доска ОТК: браки коробки R одним `SELECT DISTINCT` с текстом дефекта; скан: код отбирается базой по цифрам."""
    task_id, box_b, inspection = _seed(engine)
    factory, _ = _factory(engine)
    handed = hand_in_box_rework(HandInBoxReworkCommand(
        inspection_id=inspection, numbers=tuple(_numbers(engine, task_id)), version=_version(engine, inspection),
        actor=ACTOR, now=NOW, privileged=True), factory())
    with factory() as uow:
        record = next(item["inspection"] for item in uow.qc.rejection_list() if item["inspection"].id == inspection)
        assert uow.qc.rework_box_defects([box_b, handed.box.id]) == {handed.box.id: [{
            "number": record.defect_number, "character": record.defect_character, "description": record.defect_description}]}
        uow.session.get(ProductionBoxRow, box_b).code = "614K.1·КБ2·26.12·С01·3"   # «K» в проекте — латинская
        uow.commit()
    with factory() as uow:
        for text in ("614K.1·КБ2·26.12·С01·3", "614к1 kb2 2612 с01 3"):
            assert [box.id for box in uow.boxes.by_code(text)] == [box_b]
        assert not any(uow.boxes.by_code(text) for text in ("614К.1·КБ2·26.12·С01·4", "FRX", "614К.1·КБ2·26.12·С013·3"))


# ── Списанное снова к запуску ────────────────────────────────────────────────────────────────────────────────────────

KB = ("830К.", "830К.КБ1")


def _left(engine, run) -> int:
    factory, _ = _factory(engine)
    with factory() as uow:
        for quantity in range(1, run + 2):
            try:
                check_kb_run(*KB, quantity, run, uow)
            except KbRunExceeded:
                return quantity - 1
    raise AssertionError("предел запуска не сработал")


def _scrap(engine, inspection_id) -> None:
    factory, _ = _factory(engine)
    decide_qc_rejection(DecideQcRejectionCommand(inspection_id=inspection_id, disposition=DefectDisposition.SCRAP,
                                                 act_reference="Акт 1", actor=ACTOR, now=NOW), factory())


def test_an_item_written_off_by_its_own_check_frees_the_run_until_a_later_attempt(engine):
    task_id, _box, _inspection = _seed(engine, rework=False)          # обе штуки — брак коробки без решения
    factory, sessions = _factory(engine)
    other = launch_production(_command(3, None, project=KB[0], item=KB[1]), factory())
    assert _left(engine, 5) == 0
    with factory() as uow:
        first, second = (uow.serials.by_position(other.id, position).id for position in (1, 2))
    def review(serial_id, attempt, state, disposition=None):
        done = {"disposed_by": "Мастер", "disposed_at": NOW, "act_reference": "Акт", "disposition": disposition} if disposition else {}
        rejected = {"defect_number": f"Б-{uuid4().int % 10**6}", "defect_character": "4.1 Обжим", "defect_description": "надрыв"}
        with sessions() as session, session.begin():
            session.add(ProductionQcReviewRow(
                id=uuid4(), serial_id=serial_id, attempt=attempt, state=state, version=1, opened_at=NOW, inspector_id=USER,
                inspector_name="Мастер", **({"decided_at": NOW, **rejected} if state == "rejected" else {}), **done))
    review(first, 1, "rejected", "Списание")
    review(second, 1, "rejected")                                     # без решения — ничего
    with factory() as uow:
        assert uow.qc_reviews.written_off_by_task([task_id, other.id]) == {other.id: 1}
    assert _left(engine, 5) == 1
    review(first, 2, "open")                                          # проверяют заново — уже не списано
    assert _left(engine, 5) == 0


def test_a_cancelled_task_comes_back_next_to_the_replacement_of_its_written_off_pieces(engine):
    task_id, _box, inspection = _seed(engine, pieces=3, rework=False)
    _scrap(engine, inspection)
    factory, _ = _factory(engine)
    runs = {kit_stage_key(*KB): 3}

    def cancel(cancelled):
        with factory() as uow:
            version = uow.production.get(task_id).version
        return set_production_cancelled(SetProductionCancelledCommand(task_id, version, cancelled, ACTOR, NOW, runs), factory())

    cancel(True)
    assert _left(engine, 3) == 3
    launch_production(_command(3, 3, project=KB[0], item=KB[1]), factory())
    assert cancel(False).status.value == "Запущено"                   # все три списаны: место занимает только замена
    assert _left(engine, 3) == 0


class _HoldingProject(SqlAlchemyProductionUnitOfWork):
    """The project lock of a launch is held a moment longer: the rival launch starts while it is held."""

    def __init__(self, sessions, locked: threading.Event):
        super().__init__(sessions)
        self.locked = locked

    def _bind_repositories(self) -> None:
        super()._bind_repositories()
        original = self.production.lock_projects

        def lock_projects(*args, **kwargs):
            original(*args, **kwargs)
            self.locked.set()
            time.sleep(0.5)

        self.production.lock_projects = lock_projects


def test_two_launches_of_the_one_replacement_at_once_one_wins(engine):
    _task, _box, inspection = _seed(engine, rework=False)
    _scrap(engine, inspection)
    assert _left(engine, 1) == 1                                      # тираж 1: две старые штуки списаны
    _plain, sessions = _factory(engine)
    locked = threading.Event()

    def launch(uow, wait):
        if wait:
            assert locked.wait(10)
        try:
            return launch_production(_command(1, 1, project=KB[0], item=KB[1]), uow)
        except KbRunExceeded as error:
            return error

    with ThreadPoolExecutor(max_workers=2) as pool:
        one = pool.submit(launch, _HoldingProject(sessions, locked), False)
        two = pool.submit(launch, SqlAlchemyProductionUnitOfWork(sessions), True)
        first, second = one.result(), two.result()
    assert first.quantity == 1 and isinstance(second, KbRunExceeded), (first, second)
    assert "списано ОТК 2 — запускать больше нечего" in str(second)
    assert _left(engine, 1) == 0


@pytest.mark.parametrize("launch_first", [True, False], ids=["запуск раньше", "исправление раньше"])
def test_a_correction_and_the_launch_of_a_replacement_at_once_never_miss_each_other(engine, launch_first):
    """Запуск замены и снятие «Списания» идут по очереди (замок проекта): запуск раньше — исправление говорит о превышении;
    исправление раньше — запуск получает отказ по тиражу. Молча оба не проходят."""
    _task, _box, inspection = _seed(engine, rework=False)
    _scrap(engine, inspection)
    version = _version(engine, inspection)
    _plain, sessions = _factory(engine)
    locked = threading.Event()

    def launch(uow):
        return launch_production(_command(2, 2, project=KB[0], item=KB[1]), uow)

    def correct(uow):
        return replace_box_decision(ReplaceBoxDecisionCommand(
            inspection_id=inspection, disposition=DefectDisposition.REWORK, act_reference="Акт 2", version=version, actor=ACTOR,
            now=NOW, kb_run=lambda _task: 2), uow)

    def run(job, uow, wait):
        if wait:
            assert locked.wait(10)
        try:
            return job(uow)
        except KbRunExceeded as error:
            return error

    first, second = (launch, correct) if launch_first else (correct, launch)
    held = _HoldingProject(sessions, locked) if launch_first else _HoldingUnitOfWork(sessions, locked)
    with ThreadPoolExecutor(max_workers=2) as pool:
        one = pool.submit(run, first, held, False)
        two = pool.submit(run, second, SqlAlchemyProductionUnitOfWork(sessions), True)
        done, late = one.result(), two.result()
    if launch_first:
        assert (late.overrun.launched, late.overrun.run, late.overrun.over) == (4, 2, 2), late
    else:
        assert done.overrun is None and isinstance(late, KbRunExceeded), (done, late)


def test_two_presses_of_the_same_batch_one_accepts_and_the_other_is_refused_whole(engine):
    task_id, box_id = _handed(engine, 3)
    factory, _ = _factory(engine)
    instrument = uuid4()
    with factory() as uow:
        uow.session.add(ProductionInstrumentRow(id=instrument, version=1, inventory_number="СИ.901", name="ВАЦ", instrument_type="ВАЦ",
                                                kind="Принадлежность", category="ВО", status="Действует", article="A", serial_number="S"))
        uow.session.flush()
        serials = sorted(uow.serials.list_for_task(task_id), key=lambda item: item.position)
        for serial in serials[:2]:
            uow.vswr.add(VswrMeasurement(
                id=uuid4(), serial_id=serial.id, attempt=1, instrument_id=instrument, band_from_mhz=Decimal(10),
                band_to_mhz=Decimal(3000), max_vswr=Decimal("1.1"), max_vswr_mhz=Decimal(1000), norm={},
                norm_vswr_max=Decimal("1.35"), verdict=VswrVerdict.PASS, verdict_manual=False, verdict_reason="",
                inspector_id=USER, inspector_name="Мастер", measured_at=NOW, file_name="x.csv", points=2), b"x")
        uow.commit()
    ids = [serial.id for serial in serials]
    own = lambda serial: serial.position  # noqa: E731
    check = ReviewCheck(position=1, kind="visual", title="Внешний осмотр", criterion="", source="", tools="", required=True)

    def press(factory):
        return accept_batch(AcceptBatchCommand(
            task_id=task_id, expected_version=1, sifted=(), checklist_of=lambda _serial: (check,), etk_revision=None,
            actor=ACTOR, now=NOW, expected_items=frozenset(ids), waiting=frozenset(ids[2:]),
            vswr=VswrRule(witness=own, planned=own)), factory())

    first, second = _race(engine, press, press)
    assert not isinstance(first, Exception) and (set(first.accepted), first.waiting) == (set(ids[:2]), (ids[2],)), first
    assert isinstance(second, ConcurrentProductionUpdate), second
    with Session(engine) as session:
        reviews = list(session.scalars(select(ProductionQcReviewRow)))
        assert sorted((str(row.serial_id), row.state, row.box_id) for row in reviews) == sorted((str(item), "accepted", None) for item in ids[:2])
        assert session.get(ProductionBoxRow, box_id).status == "Закрыта оператором"


def test_a_press_against_returning_the_box_one_wins_in_either_order(engine):
    check = ReviewCheck(position=1, kind="visual", title="Внешний осмотр", criterion="", source="", tools="", required=True)
    for first_is_press in (True, False):
        task_id, box_id = _handed(engine, 3)
        with Session(engine) as session:
            ids = list(session.scalars(select(ProductionSerialRow.id).where(ProductionSerialRow.task_id == task_id).order_by(ProductionSerialRow.position)))
        needs = lambda serial, last=ids[2]: serial.position if serial.id == last else None  # noqa: E731 — КСВН ждёт третье

        def press(factory):
            return accept_batch(AcceptBatchCommand(
                task_id=task_id, expected_version=1, sifted=(), checklist_of=lambda _serial: (check,), etk_revision=None,
                actor=ACTOR, now=NOW, expected_items=frozenset(ids), waiting=frozenset(ids[2:]),
                vswr=VswrRule(witness=needs, planned=needs)), factory())

        def give_back(factory):
            return return_box(ReturnBoxCommand(box_id, 1, ACTOR, NOW, "пересчитать"), factory())

        first, second = _race(engine, *((press, give_back) if first_is_press else (give_back, press)))
        assert not isinstance(first, Exception) and isinstance(second, REFUSED), (first, second)
        with Session(engine) as session:
            accepted = session.scalars(select(ProductionQcReviewRow).where(ProductionQcReviewRow.serial_id.in_(ids))).all()
            status = session.get(ProductionBoxRow, box_id).status
        if first_is_press:
            assert "ОТК уже принял изделий: 2" in str(second) and (len(accepted), status) == (2, "Закрыта оператором")
        else:
            assert (accepted, status) == ([], "Возвращена")


def _rework_defect(factory, task_id, box_id) -> DefectRecord:
    """Брак цеха 1 шт с решением «Доработка»: его сдача после доработки даст место в очереди ОТК."""
    with factory() as uow:
        operation = uow.production.get(task_id).final_operation
        made = ProductionOutput(id=uuid4(), session_id=None, task_id=task_id, operation_id=operation.id, operator_id=USER, started_at=NOW,
                                finished_at=NOW, pause_seconds=0, good_quantity=Decimal(0), defect_quantity=Decimal(1), output_box_id=box_id)
        uow.outputs.add(made)
        uow.session.flush()
        defect = DefectRecord.create(number=uow.defects.reserve_number(), output_id=made.id, source_box_id=box_id, task_id=task_id,
                                     operation_id=operation.id, operator_id=USER, quantity=Decimal(1), character="Обрыв", description="жила", created_at=NOW)
        uow.defects.save(defect)
        uow.commit()
    decide_defect(DecideDefectCommand(defect.id, defect.version, DefectDisposition.REWORK, "Акт 1", ACTOR, NOW), factory())
    return defect


def test_a_hand_in_against_the_last_acceptance_closes_the_box_in_either_order(engine):
    """Изделие вернулось с доработки, мест нет: ОТК принимает его, а мастер записывает сдачу одновременно. Кто бы ни был вторым, он
    видит первого под замком задания и закрывает коробку: открытой с решённым изделием она не остаётся."""
    check = ReviewCheck(position=1, kind="visual", title="Внешний осмотр", criterion="", source="", tools="", required=False)
    for first_is_decision in (True, False):
        factory, _ = _factory(engine)
        task_id, box_id = _handed(engine, 1)
        defect = _rework_defect(factory, task_id, box_id)
        with Session(engine) as session:
            serial_id = session.scalar(select(ProductionSerialRow.id).where(ProductionSerialRow.task_id == task_id))
        reject = lambda version, how, **extra: DecideItemCommand(serial_id, how, version, (check,), None, ACTOR, NOW, vswr=NO_VSWR, **extra)  # noqa: E731
        decide_item(reject(0, "rework", reason="Перепаять"), factory())
        return_box(ReturnBoxCommand(box_id, 1, ACTOR, NOW, "пересчитать"), factory())
        rework_done(serial_id, ACTOR, NOW, factory(), checklist=(check,), etk_revision=None, privileged=True)
        with factory() as uow:
            version = uow.defects.get(defect.id).version

        def accept(factory):
            return decide_item(reject(1, "accept"), factory())

        def hand_in(factory):
            return hand_in_rework(ReworkHandInCommand(defect.id, version, Decimal(1), ACTOR, NOW, master=True,
                                                      close_full_boxes=lambda uow, task: full_box_closing(uow, task, lambda: NO_VSWR)), factory())

        outcomes = _race(engine, *((accept, hand_in) if first_is_decision else (hand_in, accept)))
        assert not [item for item in outcomes if isinstance(item, Exception)], outcomes
        [(status, placed)] = _serials(engine, task_id).values()
        assert status == "Принято ОТК" and placed in _boxes(engine, task_id) - {box_id}, (first_is_decision, status)


@pytest.mark.parametrize("closer,other", [("measured", "accept"), ("measured", "press"), ("measured", "hand_in"), ("sweep", "accept"), ("sweep", "press"),
                                          ("sweep", "hand_in"), ("sweep", "measured")])
def test_the_worker_closing_against_a_decision_or_a_hand_in(engine, closer, other):
    """Воркер закрывает коробку по позднему замеру (`otk_sample.close_measured_boxes`) или проверкой (`qc_box_sweep.close_task`), а в это
    время ОТК решает второе изделие («Годен», «Принять партию»), мастер записывает сдачу или идёт другой проход воркера. Замок проекта —
    первым у всех, поэтому никто никого не ждёт по кругу; в обоих порядках коробки закрыты и каждая — один раз. Проверка занятое задание
    не ждёт, а пропускает."""
    own = VswrRule(witness=lambda serial: serial.position, planned=lambda serial: serial.position)
    old = VswrRule(planned=own.planned)   # решение до 09.12.2026: принято без замера, в коробку не идёт
    check = ReviewCheck(position=1, kind="visual", title="Внешний осмотр", criterion="", source="", tools="", required=False)
    factory, _ = _factory(engine)
    instrument = uuid4()
    with factory() as uow:
        uow.session.add(ProductionInstrumentRow(id=instrument, version=1, inventory_number="СИ.902", name="ВАЦ", instrument_type="ВАЦ",
                                                kind="Принадлежность", category="ВО", status="Действует", article="A", serial_number="S"))
        uow.commit()
    for worker_first in (True, False):
        pieces = 2
        task_id, box_id = _handed(engine, pieces)
        with Session(engine) as session:
            first, second = session.scalars(select(ProductionSerialRow.id).where(ProductionSerialRow.task_id == task_id).order_by(ProductionSerialRow.position))
        defect = _rework_defect(factory, task_id, box_id) if other == "hand_in" else None
        decide_item(DecideItemCommand(first, "accept", 0, (check,), None, ACTOR, NOW, vswr=old), factory())
        if other in ("hand_in", "measured"):   # оба решены
            decide_item(DecideItemCommand(second, "accept", 0, (check,), None, ACTOR, NOW, vswr=old), factory())
        if other == "hand_in":   # второе принято, а места ему нет: коробка стала на одну штуку меньше
            with factory() as uow:
                uow.session.get(ProductionBoxRow, box_id).quantity = Decimal(1)
                uow.commit()
        with factory() as uow:
            for serial_id in (first, second):
                uow.vswr.add(VswrMeasurement(
                    id=uuid4(), serial_id=serial_id, attempt=1, instrument_id=instrument, band_from_mhz=Decimal(10), band_to_mhz=Decimal(3000),
                    max_vswr=Decimal("1.1"), max_vswr_mhz=Decimal(1000), norm={}, norm_vswr_max=Decimal("1.35"), verdict=VswrVerdict.PASS,
                    verdict_manual=False, verdict_reason="", inspector_id=USER, inspector_name="Мастер", measured_at=NOW, file_name="x.csv", points=2), b"x")
            uow.commit()
            version = uow.defects.get(defect.id).version if defect is not None else 0

        def worker(factory):
            return (close_measured_boxes if closer == "measured" else close_task)(factory, None, task_id, NOW)

        def act(factory):
            if other == "measured":
                return close_measured_boxes(factory, None, task_id, NOW)
            if other == "accept":
                return decide_item(DecideItemCommand(second, "accept", 0, (check,), None, ACTOR, NOW, vswr=own), factory())
            if other == "press":
                return accept_batch(AcceptBatchCommand(task_id=task_id, expected_version=1, sifted=(), checklist_of=lambda _serial: (check,),
                                                       etk_revision=None, actor=ACTOR, now=NOW, waiting=frozenset(), vswr=own), factory())
            return hand_in_rework(ReworkHandInCommand(defect.id, version, Decimal(1), ACTOR, NOW, master=True,
                                                      close_full_boxes=lambda uow, task: full_box_closing(uow, task, lambda: own)), factory())

        outcomes = _race(engine, *((worker, act) if worker_first else (act, worker)))
        assert not [item for item in outcomes if isinstance(item, Exception)], outcomes
        if closer == "sweep" and not worker_first:
            assert outcomes[1] == 0   # задание занято — пропущено, а не дождались
        assert {status for status, _box in _serials(engine, task_id).values()} == {"Принято ОТК"}, (other, worker_first)
        assert close_measured_boxes(factory, None, task_id, NOW) == close_task(factory, None, task_id, NOW) == 0   # ещё раз — закрывать нечего
        with Session(engine) as session:
            inspected = list(session.scalars(select(ProductionQcInspectionRow.accepted).where(ProductionQcInspectionRow.box_id.in_(_boxes(engine, task_id)))))
        assert sorted(inspected) == ([1, 1] if other == "hand_in" else [2]), (other, worker_first)


@pytest.mark.parametrize("way", ["queue", "submit"])
@pytest.mark.parametrize("cut_first", [True, False], ids=["cut-first", "accept-first"])
def test_a_hand_in_of_the_cutting_queue_against_the_acceptance_of_its_piece(engine, monkeypatch, way, cut_first):
    """Резка — последняя операция: «Готово» очереди (или сдача группы) и «Годен» одновременно. Проект — первый замок обоих путей."""
    from app.main import app
    from tests.production import test_api, test_hand_in_holds as holds
    from tests.workflows.test_full_box_closing import _acceptances, _state, cut_task_without_place

    monkeypatch.setattr(test_api, "create_engine", lambda *_args, **_kwargs: engine)
    monkeypatch.setattr(holds, "NOW", datetime(2026, 9, 22, 8, tzinfo=UTC))
    generator = test_api.production_api.__wrapped__()
    client, _operator = next(generator)
    try:
        task_id, piece, hand_in = cut_task_without_place(client, way)
        plain = app.state.production_uow_factory

        def cut(factory):
            monkeypatch.setattr(app.state, "production_uow_factory", factory)
            response = hand_in()
            assert response.status_code == 200, response.text
            return response

        with plain() as uow:
            version = max(uow.qc_reviews.for_serial(piece), key=lambda item: item.attempt).version

        def accept(factory):   # версия прочитана до гонки, как в окне контролёра
            return decide_item(DecideItemCommand(piece, "accept", version, (holds.CHECK,), None, holds.ACTOR, holds.NOW, vswr=NO_VSWR), factory())

        outcomes = _race(engine, *((cut, accept) if cut_first else (accept, cut)))
        monkeypatch.setattr(app.state, "production_uow_factory", plain)
        assert not [item for item in outcomes if isinstance(item, Exception)], outcomes
        assert _state(task_id).boxes == [] and [good for _who, good, _note in _acceptances(task_id)] == [1]
    finally:
        next(generator, None)


@pytest.mark.parametrize("held", ["project", "row"])
def test_the_check_skips_a_task_whose_project_or_row_is_locked_now(engine, held):
    """Замок держит другая транзакция: проверка не ждёт и не шумит — 0, со следующим проходом закроет."""
    check = ReviewCheck(position=1, kind="visual", title="Внешний осмотр", criterion="", source="", tools="", required=False)
    factory, _ = _factory(engine)
    task_id, box_id = _handed(engine, 1)
    with Session(engine) as session:
        serial_id = session.scalar(select(ProductionSerialRow.id).where(ProductionSerialRow.task_id == task_id))
    old = VswrRule(planned=lambda serial: serial.position)   # принято, а в коробку не встало — как до 09.12.2026 без замера
    decide_item(DecideItemCommand(serial_id, "accept", 0, (check,), None, ACTOR, NOW, vswr=old), factory())
    with factory() as reader:
        assert candidates(reader.session, None, 10) == [task_id]
    with factory() as holder:
        (holder.production.lock_projects if held == "project" else lambda ids: holder.vswr.lock_task(ids[0]))((task_id,))
        started = time.perf_counter()
        assert close_task(factory, None, task_id, NOW) == 0
        assert time.perf_counter() - started < 5
    assert close_task(factory, None, task_id, NOW) == 1
    with Session(engine) as session:
        assert session.scalar(select(ProductionQcInspectionRow.accepted).where(ProductionQcInspectionRow.box_id == box_id)) == 1


@pytest.fixture
def ordered():
    """Без relationship SQLAlchemy вставляет строки одного flush в произвольном порядке, и верный может выпасть случайно. Поэтому
    приёмка коробки не делит flush ни со своей новой коробкой, ни со строками, которые на приёмку ссылаются."""
    def check(session, _context, _instances):
        new = {type(row): row for row in session.new}
        if ProductionQcInspectionRow in new:
            assert not {ProductionBoxRow, ProductionQcDecisionRow, ProductionQcInstrumentRow, ProductionQcRejectedPieceRow} & set(new)

    event.listen(Session, "before_flush", check)
    yield
    event.remove(Session, "before_flush", check)


@pytest.mark.parametrize("closer", ["scrap", "accept", "hand_in", "measured", "sweep"])
def test_a_box_with_a_written_off_item_closes_with_its_scrap_decision(engine, ordered, closer):
    """В коробке списанное изделие: кто бы её ни закрыл — само «Списание», «Годен» соседнего, сдача после доработки, поздний замер или
    проверка воркера — приёмка пишется раньше решения «Списание» и журнала брака, которые на неё ссылаются."""
    own = VswrRule(witness=lambda serial: serial.position, planned=lambda serial: serial.position)
    old = VswrRule(planned=own.planned)   # решение до 09.12.2026: принято без замера, в коробку не идёт
    check = ReviewCheck(position=1, kind="visual", title="Внешний осмотр", criterion="", source="", tools="", required=False)
    factory, _ = _factory(engine)
    pieces = 1 if closer == "hand_in" else 2
    task_id, box_id = _handed(engine, pieces)
    with Session(engine) as session:
        bad, *rest = session.scalars(select(ProductionSerialRow.id).where(ProductionSerialRow.task_id == task_id).order_by(ProductionSerialRow.position))

    def decide(serial_id, how, version=0, vswr=NO_VSWR, **extra):
        decide_item(DecideItemCommand(serial_id, how, version, (check,), None, ACTOR, NOW, vswr=vswr, **extra), factory())

    def scrap(version=0):
        decide(bad, "reject", version, defect_character="Обрыв", defect_description="жила")
        with factory() as uow:
            version = latest_reviews(uow.qc_reviews.for_serial(bad))[bad].version
        if closer == "scrap":   # второе уже принято: коробку закрывает само «Списание»
            decide(rest[0], "accept")
        assert _inspections(engine, task_id) == []
        dispose_item(DisposeItemCommand(bad, DefectDisposition.SCRAP, "Акт 7", version, ACTOR, NOW, vswr=NO_VSWR), factory())

    if closer == "hand_in":   # мест нет: коробку вернули, изделие списали без неё, а место даёт сдача
        defect = _rework_defect(factory, task_id, box_id)
        decide(bad, "rework", reason="Перепаять")
        return_box(ReturnBoxCommand(box_id, 1, ACTOR, NOW, "пересчитать"), factory())
        rework_done(bad, ACTOR, NOW, factory(), checklist=(check,), etk_revision=None, privileged=True)
        scrap(1)
        with factory() as uow:
            version = uow.defects.get(defect.id).version
        hand_in_rework(ReworkHandInCommand(defect.id, version, Decimal(1), ACTOR, NOW, master=True,
                                           close_full_boxes=lambda uow, task: full_box_closing(uow, task, lambda: NO_VSWR)), factory())
    else:
        scrap()
        if closer == "accept":
            decide(rest[0], "accept")
        elif closer != "scrap":   # принято без замера и в коробку не встало; замер пришёл позже
            decide(rest[0], "accept", vswr=old)
            assert _inspections(engine, task_id) == []
            _measured(factory, rest[0])
            assert (close_measured_boxes if closer == "measured" else close_task)(factory, None, task_id, NOW) == 1
    good = pieces - 1
    [(inspection, accepted, rejected)] = _inspections(engine, task_id)
    assert (accepted, rejected) == (good, 1)
    assert {key: outcome for key, (outcome, _box) in _rows(engine, inspection).items()} == {bad: "scrapped"}
    with Session(engine) as session:
        assert list(session.execute(select(ProductionQcDecisionRow.inspection_id, ProductionQcDecisionRow.disposition,
                                           ProductionQcDecisionRow.act_reference))) == [(inspection, "Списание", "Акт 7")]


def test_a_box_accepted_by_count_writes_its_instruments_and_rejects_after_the_inspection(engine, ordered):
    factory, _ = _factory(engine)
    task_id, box_id = _handed(engine, 2)
    instrument = _instrument(factory)
    _box, inspection, _serials_ = inspect_box(InspectBoxCommand(
        box_id=box_id, expected_version=1, accepted=1, rejected=1, defect_character="4.1.1 Длина провода", defect_description="короче",
        instrument_ids=(instrument,), actor=ACTOR, now=NOW), factory())
    with Session(engine) as session:
        assert list(session.scalars(select(ProductionQcInstrumentRow.instrument_id).where(
            ProductionQcInstrumentRow.inspection_id == inspection.id))) == [instrument]
    assert [outcome for outcome, _box in _rows(engine, inspection.id).values()] == [None]


def test_a_concession_writes_its_new_box_its_inspection_and_the_decision_in_order(engine, ordered):
    """«Использовать как есть» браку коробки: новая коробка C, её приёмка и решение — одной транзакцией."""
    factory, _ = _factory(engine)
    task_id, _box_id, inspection_id = _seed(engine, rework=False)
    decide_qc_rejection(DecideQcRejectionCommand(
        inspection_id=inspection_id, disposition=DefectDisposition.USE_AS_IS, act_reference="Акт 1", actor=ACTOR, now=NOW), factory())
    assert sorted(row[1:] for row in _inspections(engine, task_id)) == [(0, 2), (2, 0)]
    with Session(engine) as session:
        assert list(session.scalars(select(ProductionQcDecisionRow.inspection_id))) == [inspection_id]


def _inspections(engine, task_id):
    with Session(engine) as session:
        return [tuple(row) for row in session.execute(select(
            ProductionQcInspectionRow.id, ProductionQcInspectionRow.accepted, ProductionQcInspectionRow.rejected).where(
            ProductionQcInspectionRow.box_id.in_(_boxes(engine, task_id))))]


def _instrument(factory) -> UUID:
    with factory() as uow:
        row = ProductionInstrumentRow(id=uuid4(), version=1, inventory_number="СИ.902", name="ВАЦ", instrument_type="ВАЦ", kind="Средство измерений",
                                      category="СИ", status="Действует", article="A", serial_number="S", verification_number="С-1",
                                      verified_at=NOW, verification_due=NOW + timedelta(days=90))
        uow.session.add(row)
        uow.commit()
        return row.id


def _measured(factory, serial_id) -> None:
    instrument = _instrument(factory)
    with factory() as uow:
        uow.vswr.add(VswrMeasurement(
            id=uuid4(), serial_id=serial_id, attempt=1, instrument_id=instrument, band_from_mhz=Decimal(10), band_to_mhz=Decimal(3000),
            max_vswr=Decimal("1.1"), max_vswr_mhz=Decimal(1000), norm={}, norm_vswr_max=Decimal("1.35"), verdict=VswrVerdict.PASS,
            verdict_manual=False, verdict_reason="", inspector_id=USER, inspector_name="Мастер", measured_at=NOW, file_name="x.csv", points=2), b"x")
        uow.commit()
