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
from sqlalchemy import create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.application import ConcurrentProductionUpdate
from app.modules.production.domain import ProductionValidationError
from app.modules.production.infrastructure import (
    ProductionBoxRow,
    ProductionInstrumentRow,
    ProductionOperationRow,
    ProductionQcRejectedPieceRow,
    ProductionQcReviewRow,
    ProductionSerialRow,
    ProductionTaskRow,
    SqlAlchemyProductionUnitOfWork,
)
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
from app.modules.production.quality import DecideQcRejectionCommand, InspectBoxCommand, decide_qc_rejection, inspect_box
from app.modules.production.traceability import DefectDisposition, ProductionBox
from app.modules.production.vswr import VswrMeasurement, VswrVerdict, valid_now
from app.shared.identity import Actor
from app.shared.persistence import create_schema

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


def _seed(engine, *, pieces: int = 2, rework: bool = True) -> tuple[UUID, UUID, UUID]:
    """A task (one operation), its box B with `pieces` pieces all rejected by ОТК and decided «Доработка»."""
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
    _box, inspection, _serials = inspect_box(InspectBoxCommand(
        box_id=box.id, expected_version=1, accepted=0, rejected=pieces, defect_character="4.1.1 Длина провода",
        defect_description="короче", instrument_ids=(), actor=ACTOR, now=NOW), factory())
    if rework:
        decide_qc_rejection(DecideQcRejectionCommand(
            inspection_id=inspection.id, disposition=DefectDisposition.REWORK, act_reference="Акт 1", actor=ACTOR,
            now=NOW), factory())
    return task_id, box.id, inspection.id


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
