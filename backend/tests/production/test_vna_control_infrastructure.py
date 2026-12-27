"""The repository of the VNA's control adapter and its reference curves, on SQLite and, opt-in (`ERP_TEST_POSTGRES_URL`, CI
job migrations-pg), on PostgreSQL: the same statements on both engines, and two sessions at once on the real one — for
every rule that a lock keeps and no key can."""

from concurrent.futures import ThreadPoolExecutor
from copy import copy
from datetime import UTC, datetime, timedelta
import hashlib
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic, sleep
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, delete, event, func, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool, StaticPool
from sqlalchemy.schema import CreateSchema, DropSchema

from app.modules.identity.infrastructure import IdentityUserRow, SqlAlchemyIdentityRepository
from app.modules.production.application import ConcurrentProductionUpdate
from app.modules.production.domain import ProductionValidationError
from app.modules.production.infrastructure import ProductionInstrumentFileRow, ProductionInstrumentRow
from app.modules.production.mating_infrastructure import MatingRepository
from app.modules.production.rf_infrastructure import RfRepository
from app.modules.production.rf_interfaces import RfDetails, RfInterface
from app.modules.production.vna_check_infrastructure import (BENCH_SOURCE, NO_REFERENCE, OLD_REFERENCE, ONLY_THE_STOP,
                                                             VnaCheckAnnulmentRow, VnaCheckRepository, VnaCheckRow)
from app.modules.production.vna_checks import ControlStandard
from app.modules.production.vna_control_infrastructure import (CHANGED, VnaControlRepository, VnaControlStandardRow,
                                                               VnaControlUseRow, VnaReferenceCurveRow)
from app.modules.production.vna_control_standard import FIRST_CURVE, OTHER_SESSION, Plane
from app.modules.production.vna_session_infrastructure import VnaCommandRow, VnaSessionRow
from app.shared.identity import Actor
from app.shared.persistence import create_schema
from tests.evidence_guards import evidence_unlocked

NOW = datetime(2026, 12, 22, 12, tzinfo=UTC)
AGREED = ControlStandard(vswr_dev=0.0041239, vswr_limit=0.0153, s21_dev_db=0.01, s21_limit_db=0.1, passed=True)
MALE_35 = "3.5mm вилка, штырь"


def _postgresql():
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (the repository not verified on PostgreSQL)")
    url = make_url(raw)
    if url.host not in {"localhost", "127.0.0.1", "::1"} or url.database != "erp_stock_test":
        pytest.fail("PostgreSQL tests require loopback database erp_stock_test")
    return url.set(drivername="postgresql+psycopg")


@pytest.fixture(scope="module", params=["sqlite", "postgresql"])
def engine(request):
    if request.param == "sqlite":
        result = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        event.listen(result, "connect", lambda connection, _record: connection.execute("PRAGMA foreign_keys = ON"))
        create_schema(result)
        yield result
        result.dispose()
        return
    url, schema = _postgresql(), f"erp_vna_repository_{uuid4().hex}"
    admin = create_engine(url, poolclass=NullPool)
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    result = create_engine(url, poolclass=NullPool, connect_args={
        "options": f"-csearch_path={schema} -capplication_name={schema} -clock_timeout=20000 -cstatement_timeout=30000"})
    try:
        create_schema(result)
        yield result
    finally:
        result.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


class Stand:
    """The shop's bench: the VNA with its port cables and permanent port adapters, and the two 3,5 мм розетка – розетка."""

    def __init__(self, session: Session):
        self.session, self.control, self.journal = session, VnaControlRepository(session), VnaCheckRepository(session)
        self.actor = self.person("Контролёр")
        self.vna = self.card("СИ.002", kind="Средство измерений", status="Поверка не подтверждена", vna_app="S2VNA")
        self.cables = [self.card(number, self.vna) for number in ("ВО.090", "ВО.091")]
        for cable in self.cables:
            self.connectors(cable, ("SMA", True), ("SMA", True), role="test_cable")
        self.port_adapters = [self.adapter(number, True, parent=cable)
                              for number, cable in zip(("ВО.001", "ВО.002"), self.cables)]
        self.spare, self.best = self.adapter("ВО.003"), self.adapter("ВО.004")
        command = uuid4()   # the journal names the command of a calibration, the command — its session
        self.calibration = self.check("session", source=f"{BENCH_SOURCE}{command}")
        self.bench = self.session_row()
        self.add(VnaCommandRow(id=command, session_id=self.bench, expected_version=1, expected_step=0, op="device_status", args={},
                               status="done", result={}, created_at=NOW))

    def person(self, name: str) -> Actor:
        user = IdentityUserRow(id=uuid4(), login=f"qc-{uuid4()}", email=f"{uuid4()}@example.test", name=name,
                               department="ОТК", role="staff", site="ЦАР", active=True)
        self.add(user)
        return Actor(id=user.id, name=user.name, department=user.department)

    def on(self, session: Session) -> "Stand":
        """The same stand as another person's session sees it."""
        other = copy(self)
        other.session, other.control, other.journal = session, VnaControlRepository(session), VnaCheckRepository(session)
        return other

    def add(self, row):
        self.session.add(row)
        self.session.flush()
        return row.id

    def card(self, number: str, parent: UUID | None = None, **changes) -> UUID:
        return self.add(ProductionInstrumentRow(**{**dict(
            id=uuid4(), version=1, inventory_number=number, name="Переход коаксиальный ADP1A", instrument_type="Оснастка",
            kind="Принадлежность", status="Действует", parent_id=parent, serial_number=f"A-{number}"), **changes}))

    def connectors(self, card: UUID, *ends, role="adapter", **changes) -> UUID:
        RfRepository(self.session).save(card, RfDetails(tuple(
            RfInterface(series, "вилка" if male else "розетка", "штырь" if male else "гнездо", 50, 20, True, "РЭ ADP1A")
            for series, male in ends), role, **{"confirmed": True, "source": "РЭ ADP1A", **changes}))
        return card

    def adapter(self, number: str, male: bool = False, **changes) -> UUID:
        """ADP1A: 3,5 мм розетка – розетка, or вилка – розетка when `male`; its norm states 3000 matings."""
        return self.connectors(self.card(number, **changes), ("3.5mm", male), ("3.5mm", False), norm_id="adp1a-35")

    def session_row(self, vna: UUID | None = None, calibration: UUID | None = None, **changes) -> UUID:
        return self.add(VnaSessionRow(**{**dict(
            id=uuid4(), state="recorded", version=1, step=0, operator_id=self.actor.id, machine_id="pc-1",
            instrument_id=vna or self.vna, instrument_serial="10000001", purpose="bench", snapshot={}, steps=[],
            calibrated_at=NOW, calibration_temps={}, profile_hash="a" * 64,
            calibration_check_id=calibration or self.calibration, created_at=NOW, updated_at=NOW), **changes}))

    def check_row(self, kind: str, *, passed: bool = True, at: datetime = NOW, vna: UUID | None = None,
                  **changes) -> VnaCheckRow:
        values = {"session": {}, "kit_standards": dict(standard_inventory="СИ.003", kit_ratio=0.5 if passed else 1.3),
                  "control_standard": dict(standard_inventory="ВО.004", vswr_dev=0.004 if passed else 0.03,
                                           vswr_limit=0.015, s21_dev_db=0.01, s21_limit_db=0.1)}[kind]
        return VnaCheckRow(**{**dict(
            id=uuid4(), instrument_id=vna or self.vna, kind=kind, passed=passed, performed_at=at, recorded_at=at,
            source=f"erp-vna-bench:{uuid4()}", payload_hash="0" * 64, operator="", actor="Контролёр", calibration_id="",
            acm_serial="", profile="", reference="", note=""), **values, **changes})

    def check(self, kind: str, **changes) -> UUID:
        return self.add(self.check_row(kind, **changes))

    def annul(self, check: UUID, reason: str = "мера была грязной", vna: UUID | None = None, by: Actor | None = None) -> VnaCheckRow:
        return self.journal.annul(vna or self.vna, check, reason=reason, actor=by or self.actor, now=NOW)

    def stops(self, vna: UUID | None = None) -> list[str]:
        """The kinds of checks that stop the measurements of the VNA now, as `_gates` of the bench asks it."""
        stops = [item["kind"] for item in self.journal.due(vna or self.vna, NOW) if item["status"] == "failed"]
        assert [check.kind for check in self.journal.stops(vna or self.vna)] == stops   # one rule for the gate and the command
        return stops

    def file(self, card: UUID | None = None, content: bytes = b"# HZ S RI R 50\n") -> UUID:
        return self.add(ProductionInstrumentFileRow(
            id=uuid4(), instrument_id=card or self.best, kind="Прочее", file_name="Замер ВАЦ S50180, АКМ, 22.12.2026.s2p",
            content=content, uploaded_at=NOW, uploaded_by=self.actor.id))

    def appoint(self, adapter: UUID | None = None, **changes) -> VnaControlStandardRow:
        return self.control.appoint(self.vna, adapter or self.best, **{**dict(
            stand_use="shared", reason="СТО ФРАК-002, табл. 3", actor=self.actor, now=NOW, current=None), **changes})

    def take(self, standard: VnaControlStandardRow, **changes) -> VnaReferenceCurveRow:
        return self.control.take_reference(standard.id, **{**dict(
            file_id=self.file(), ports=[Plane(MALE_35, card) for card in self.port_adapters], session_id=self.bench,
            calibration_check_id=self.calibration, measured_at=NOW, agreement=AGREED, reason="", actor=self.actor, now=NOW), **changes})

    def count(self, row, *where) -> int:
        return self.session.scalar(select(func.count()).select_from(row).where(*where))

    def uses(self, standard: VnaControlStandardRow) -> list[tuple]:
        row = VnaControlUseRow
        return list(map(tuple, self.session.execute(select(row.version, row.stand_use, row.set_by_name, row.reason).where(
            row.standard_id == standard.id).order_by(row.version))))


def stored_curve(session: Session, bench: VnaSessionRow, adapter_id: UUID, port_cards: tuple[UUID, UUID], now: datetime, *,
                 connectors: tuple[str, str] = (MALE_35, MALE_35), content: bytes = b"# HZ S RI R 50\n") -> UUID:
    """The curve in force of an appointed adapter, written straight into the tables with the passed kit check it rests on:
    for the tests of other modules that need a weekly check or its row. `content` — what the bench compares with."""
    who, kit, file = dict(vna_id=bench.instrument_id, adapter_id=adapter_id), uuid4(), uuid4()
    session.add(VnaCheckRow(
        id=kit, instrument_id=bench.instrument_id, kind="kit_standards", passed=True, performed_at=now, recorded_at=now,
        source=f"kit-{kit}", payload_hash="0" * 64, operator="", actor="Контролёр", calibration_id="", acm_serial="",
        profile="", reference="", note="", standard_inventory="СИ.003", kit_ratio=0.5))
    session.add(ProductionInstrumentFileRow(
        id=file, instrument_id=adapter_id, kind="Прочее", file_name="Эталонная кривая ВАЦ S50180, ВО.004.s2p",
        content=content, uploaded_at=now, uploaded_by=bench.operator_id))
    standard = VnaControlStandardRow(id=uuid4(), version=1, **who, stand_use="shared", appointed_at=now,
                                     appointed_by=bench.operator_id, appointed_by_name="Контролёр", reason="СТО, табл. 3")
    session.add(standard)
    session.flush()
    session.add(VnaControlUseRow(standard_id=standard.id, version=1, stand_use="shared", set_at=now,
                                 set_by=bench.operator_id, set_by_name="Контролёр", reason="СТО, табл. 3"))
    curve = VnaReferenceCurveRow(
        id=uuid4(), standard_id=standard.id, **who, file_id=file, file_sha256=hashlib.sha256(content).hexdigest(),
        port1_connector=connectors[0], port1_card_id=port_cards[0], port2_connector=connectors[1], port2_card_id=port_cards[1], session_id=bench.id,
        calibration_check_id=bench.calibration_check_id, kit_check_id=kit, vswr_dev=0.004, vswr_limit=0.015,
        s21_dev_db=0.01, s21_limit_db=0.1, reason=FIRST_CURVE, taken_at=now, taken_by=bench.operator_id,
        taken_by_name="Контролёр")
    session.add(curve)
    session.flush()
    return curve.id


@pytest.fixture()
def stand(engine):
    with Session(engine, expire_on_commit=False) as session:
        yield Stand(session)
        session.rollback()


def _seen(row: VnaControlStandardRow) -> tuple[UUID, int]:
    return row.id, row.version


def test_the_two_shop_adapters_are_offered_and_the_others_say_why(stand):
    worn = stand.adapter("ВО.005", quantity=1, serial_number="")
    MatingRepository(stand.session).append(worn, end="B", delta=3000, kind="initial", note="по журналу", source=None,
                                           actor="Контролёр", now=NOW)
    offered = [(card.inventory_number, problems) for card, problems in stand.control.candidates(stand.vna)]
    assert offered == [("ВО.003", ()), ("ВО.004", ()), ("ВО.005", ("нет зав. №", "ресурс исчерпан: 3000 из 3000"))]


def test_an_appointment_is_stored_and_saving_it_unchanged_writes_nothing(stand, engine):
    row = stand.appoint(stand_use="control_only")
    assert (row.vna_id, row.adapter_id, row.stand_use, row.version) == (stand.vna, stand.best, "control_only", 1)
    assert (row.appointed_by, row.appointed_by_name, row.reason) == (stand.actor.id, "Контролёр", "СТО ФРАК-002, табл. 3")
    assert stand.uses(row) == [(1, "control_only", "Контролёр", "СТО ФРАК-002, табл. 3")]
    writes = []

    def listen(_connection, _cursor, statement, *_rest):
        if statement.split(None, 1)[0] in ("INSERT", "UPDATE", "DELETE"):
            writes.append(statement)
    event.listen(engine, "before_cursor_execute", listen)
    try:
        assert stand.appoint(stand_use="control_only", current=_seen(row), reason="") is row
    finally:
        event.remove(engine, "before_cursor_execute", listen)
    assert writes == [] and row.version == 1
    assert stand.control.active(stand.vna) is row and stand.control.by_adapter(stand.best) is row


def test_another_use_keeps_the_appointment_and_its_curve_and_is_explained_in_the_history(stand):
    stand.check("kit_standards")
    row = stand.appoint()
    curve = stand.take(row)
    changed = stand.appoint(stand_use="control_only", reason=" куплен второй переход ", current=_seen(row),
                            actor=Actor(id=stand.actor.id, name="Технолог", department="Технический отдел"))
    assert (changed.id, changed.stand_use, changed.version, changed.retired_at) == (row.id, "control_only", 2, None)
    assert (changed.appointed_by_name, changed.reason) == ("Контролёр", "СТО ФРАК-002, табл. 3")   # the appointment as it was
    assert stand.control.reference(row.id) is curve
    stand.appoint(reason="второй переход в ремонте", current=_seen(changed))
    assert stand.count(VnaControlStandardRow) == 1 and stand.uses(row) == [
        (1, "shared", "Контролёр", "СТО ФРАК-002, табл. 3"), (2, "control_only", "Технолог", "куплен второй переход"),
        (3, "shared", "Контролёр", "второй переход в ремонте")]


def test_another_adapter_closes_the_appointment_together_with_its_curve(stand):
    stand.check("kit_standards")
    old = stand.appoint()
    curve = stand.take(old)
    new = stand.appoint(stand.spare, reason=" ВО.004 упал ", current=_seen(old))
    assert (new.adapter_id, new.version, new.reason) == (stand.spare, 1, "ВО.004 упал")
    assert (old.retired_by, old.retired_by_name, old.retired_reason) == (stand.actor.id, "Контролёр", "ВО.004 упал")
    assert old.retired_at is not None and (curve.superseded_by, curve.superseded_by_name) == (stand.actor.id, "Контролёр")
    assert (old.in_force, curve.in_force, new.in_force) == (None, None, True)
    assert stand.control.active(stand.vna) is new and stand.control.by_adapter(stand.best) is None
    assert stand.control.reference(old.id) is None and stand.control.reference(new.id) is None
    assert stand.count(VnaControlStandardRow) == 2 and stand.count(VnaReferenceCurveRow) == 1   # nothing is deleted


def test_a_screen_that_saw_another_appointment_is_refused(stand):
    first = stand.appoint()
    seen = _seen(first)
    for stale in (None, (uuid4(), 1), (first.id, 2)):
        with pytest.raises(ConcurrentProductionUpdate, match=CHANGED):
            stand.appoint(stand.spare, current=stale)
    stand.appoint(stand_use="control_only", current=seen)
    with pytest.raises(ConcurrentProductionUpdate, match=CHANGED):
        stand.appoint(stand.spare, current=seen)   # somebody changed the use meanwhile
    assert stand.control.active(stand.vna).adapter_id == stand.best


def test_an_unfit_card_a_busy_adapter_and_an_empty_reason_are_refused(stand):
    for number, problem in (("ВО.001", "ВО.001 нельзя назначить контрольным переходом: не переход 3,5 мм розетка – розетка"),
                            ("СИ.002", "разъёмы в карточке не подтверждены")):
        card = stand.session.scalar(select(ProductionInstrumentRow.id).where(ProductionInstrumentRow.inventory_number == number))
        with pytest.raises(ProductionValidationError, match=problem):
            stand.appoint(card)
    with pytest.raises(KeyError, match="СИ не найдено"):
        stand.appoint(uuid4())
    with pytest.raises(ProductionValidationError, match="на стенде"):
        stand.appoint(stand_use="stand")
    for reason in ("  ", "п" * 501):
        with pytest.raises(ProductionValidationError, match="Укажите причину — до 500 знаков"):
            stand.appoint(reason=reason)
    for name, program in (("СИ.003", ""), ("СИ.004", "Arinst VL")):
        card = stand.card(name, kind="Средство измерений", status="Поверка не подтверждена", vna_app=program)
        with pytest.raises(ProductionValidationError, match=f"{name}: контрольный переход назначают только ВАЦ с программой S2VNA"):
            stand.control.appoint(card, stand.best, stand_use="shared", reason="СТО", actor=stand.actor, now=NOW, current=None)
    with pytest.raises(KeyError, match="ВАЦ не найден"):
        stand.control.appoint(uuid4(), stand.best, stand_use="shared", reason="СТО", actor=stand.actor, now=NOW, current=None)
    second = stand.card("СИ.001", kind="Средство измерений", status="Поверка не подтверждена", vna_app="S2VNA")
    stand.appoint()
    with pytest.raises(ProductionValidationError, match="уже контрольный переход ВАЦ СИ.002"):
        stand.control.appoint(second, stand.best, stand_use="shared", reason="ещё один ВАЦ", actor=stand.actor, now=NOW,
                              current=None)
    assert stand.count(VnaControlStandardRow) == 1


def test_the_first_curve_rests_on_the_kit_check_and_the_next_one_needs_a_reason(stand):
    stand.check("kit_standards", at=NOW - timedelta(days=5))
    kit = stand.check("kit_standards", at=NOW - timedelta(hours=1))
    standard = stand.appoint()
    content = b"# HZ S RI R 50\n1000000 0 0 1 0 1 0 0 0\n"
    first = stand.take(standard, file_id=stand.file(content=content))
    assert (first.vna_id, first.adapter_id, first.kit_check_id, first.calibration_check_id, first.session_id) == (
        stand.vna, stand.best, kit, stand.calibration, stand.bench)
    assert (first.port1_connector, first.port1_card_id, first.port2_connector, first.port2_card_id) == (
        MALE_35, stand.port_adapters[0], MALE_35, stand.port_adapters[1])
    assert first.file_sha256 == hashlib.sha256(content).hexdigest() and first.reason == FIRST_CURVE
    assert (first.vswr_dev, first.vswr_limit, first.s21_dev_db, first.s21_limit_db) == (0.004124, 0.0153, 0.01, 0.1)
    with pytest.raises(ProductionValidationError, match="Укажите причину"):
        stand.take(standard)
    assert stand.control.reference(standard.id) is first
    second = stand.take(standard, reason="переход упал, мерами проверен")
    assert stand.control.reference(standard.id) is second and second.reason == "переход упал, мерами проверен"
    assert first.superseded_at is not None and first.superseded_by_name == "Контролёр"


def test_a_refused_curve_leaves_the_old_one_in_force(stand):
    stand.check("kit_standards", at=NOW - timedelta(days=3))
    standard = stand.appoint()
    curve = stand.take(standard)
    apart = ControlStandard(vswr_dev=0.02, vswr_limit=0.0153, s21_dev_db=0.01, s21_limit_db=0.1, passed=False)
    second = stand.card("СИ.001", kind="Средство измерений", status="Поверка не подтверждена", vna_app="S2VNA")
    refusals = [(dict(agreement=apart), "Подключения 1 и 2 расходятся больше погрешности ВАЦ"),
                (dict(session_id=stand.session_row(second)), "снимают в сеансе того же ВАЦ"),
                (dict(session_id=uuid4()), "снимают в сеансе того же ВАЦ"),
                (dict(calibration_check_id=stand.check("session")), f"утвердить нельзя: {OTHER_SESSION}"),
                (dict(session_id=stand.session_row()), f"утвердить нельзя: {OTHER_SESSION}"),   # it goes on under one kept from the first
                (dict(file_id=stand.file(stand.spare)), "не из карточки контрольного перехода"),
                (dict(file_id=uuid4()), "не из карточки контрольного перехода"),
                (dict(now=NOW + timedelta(days=40)), "мерами 6650F27 просрочена")]
    for changes, text in refusals:
        with pytest.raises(ProductionValidationError, match=text):
            stand.take(standard, **{"reason": "проверка", **changes})
    stand.check("control_standard", passed=False, at=NOW - timedelta(days=1), reference_id=curve.id)
    with pytest.raises(ProductionValidationError, match="утвердить нельзя: после непройденной еженедельной проверки"):
        stand.take(standard, reason="проверка")   # a failure is not «fixed» by taking the curve again
    stand.check("kit_standards", passed=False)
    with pytest.raises(ProductionValidationError, match="6650F27 не пройдена"):
        stand.take(standard, reason="проверка")
    assert stand.control.reference(standard.id) is curve and stand.count(VnaReferenceCurveRow) == 1


def test_a_session_calibrated_again_or_over_by_now_still_gives_the_curve_it_measured(stand):
    """Approved hours later: what was swept under the session's own calibration does not change with the next one."""
    stand.check("kit_standards")
    bench = stand.session.get(VnaSessionRow, stand.bench)
    bench.calibration_check_id = stand.check("session")
    stand.session.flush()
    curve = stand.take(stand.appoint())
    assert (curve.session_id, curve.calibration_check_id) == (stand.bench, stand.calibration)


def test_an_appointed_adapter_says_what_keeps_it_from_checking_the_vna_now(stand):
    standard = stand.appoint()
    assert stand.control.problems(standard) == ()
    stand.session.get(ProductionInstrumentRow, stand.best).status = "Не используется"
    stand.session.flush()
    assert stand.control.problems(standard) == ("статус «Не используется»",)
    assert stand.control.active(stand.vna) is standard   # the appointment stands until another one


def test_what_gave_way_is_listed_with_who_closed_it_and_why(stand):
    stand.check("kit_standards")
    first = stand.appoint()
    old, new = stand.take(first), stand.take(first, reason="переход упал", now=NOW + timedelta(hours=1))
    assert stand.control.closed(stand.vna) == ([], [old])
    stand.appoint(stand.spare, current=_seen(first), reason="куплен второй переход", now=NOW + timedelta(hours=2))
    standards, curves = stand.control.closed(stand.vna)
    assert (standards, curves) == ([first], [new, old]) and first.retired_reason == "куплен второй переход"


def test_no_curve_without_a_kit_check_or_for_a_replaced_adapter(stand):
    standard = stand.appoint()
    with pytest.raises(ProductionValidationError, match="6650F27 ещё не проводилась"):
        stand.take(standard)
    stand.check("kit_standards", vna=stand.card("СИ.001", kind="Средство измерений", status="Поверка не подтверждена"))
    with pytest.raises(ProductionValidationError, match="6650F27 ещё не проводилась"):   # another VNA's check
        stand.take(standard)
    stand.check("kit_standards")
    stand.appoint(stand.spare, current=_seen(standard))
    with pytest.raises(ProductionValidationError, match="Контрольный переход заменён, пока снимали кривую"):
        stand.take(standard)
    assert stand.count(VnaReferenceCurveRow) == 0


def test_the_journal_takes_a_weekly_row_only_with_the_curve_in_force_of_its_vna(stand):
    stand.check("kit_standards")
    standard = stand.appoint()
    old, curve = stand.take(standard), stand.take(standard, reason="переход упал, мерами проверен")
    second = stand.card("СИ.001", kind="Средство измерений", status="Поверка не подтверждена", vna_app="S2VNA")
    for changes, refusal in ((dict(reference_id=None), NO_REFERENCE), (dict(reference_id=old.id), OLD_REFERENCE),
                             (dict(reference_id=uuid4()), OLD_REFERENCE),
                             (dict(reference_id=curve.id, vna=second), OLD_REFERENCE)):
        with pytest.raises(ProductionValidationError, match=refusal):
            stand.journal.add(stand.check_row("control_standard", **changes))
    assert stand.count(VnaCheckRow, VnaCheckRow.kind == "control_standard") == 0
    weekly = stand.check_row("control_standard", reference_id=curve.id)
    assert stand.journal.add(weekly) is weekly
    assert {record["kind"]: record["reference_id"] for record in stand.journal.journal(stand.vna)} == {
        "session": None, "kit_standards": None, "control_standard": curve.id}
    assert {item["kind"]: item["status"] for item in stand.journal.due(stand.vna, NOW)} == {
        "control_standard": "ok", "kit_standards": "ok"}


def test_an_annulled_failure_no_longer_stops_the_vna_and_the_check_before_it_speaks_again(stand):
    passed_at = NOW - timedelta(days=20)
    stand.check("kit_standards", at=passed_at)
    first = stand.check("kit_standards", passed=False, at=NOW - timedelta(days=2))
    second = stand.check("kit_standards", passed=False, at=NOW - timedelta(days=1))
    stand.annul(second)
    assert stand.stops() == ["kit_standards"]   # the failure before it stands: each is decided on its own
    stand.annul(first)
    weekly, monthly = stand.journal.due(stand.vna, NOW)
    assert (monthly["status"], monthly["last_passed"], monthly["last_at"]) == ("ok", True, passed_at)
    assert monthly["due_at"] == datetime(2027, 1, 2, 12, tzinfo=UTC)   # the date of the next one did not move
    assert weekly["status"] == "never" and stand.stops() == []
    assert stand.count(VnaCheckRow, VnaCheckRow.kind == "kit_standards") == 3   # nothing left the journal
    later = stand.check("kit_standards", passed=False)
    assert stand.stops() == ["kit_standards"]   # an annulment is of one check, not of the next
    stand.annul(later)
    assert stand.stops() == []


def test_an_annulled_failure_with_nothing_before_it_only_warns_and_stays_with_its_vna(stand):
    second = stand.card("СИ.001", kind="Средство измерений", status="Поверка не подтверждена", vna_app="S2VNA")
    stand.annul(stand.check("kit_standards", passed=False))
    stand.check("kit_standards", passed=False, vna=second)
    assert [item["status"] for item in stand.journal.due(stand.vna, NOW)] == ["never", "never"]
    assert stand.stops(second) == ["kit_standards"]


def test_only_the_check_that_stops_the_vna_is_annulled_once_and_with_a_reason(stand):
    second = stand.card("СИ.001", kind="Средство измерений", status="Поверка не подтверждена", vna_app="S2VNA")
    settled = stand.check("kit_standards", passed=False, at=NOW - timedelta(days=9))
    passed = stand.check("kit_standards", at=NOW - timedelta(days=8))
    older = stand.check("kit_standards", passed=False, at=NOW - timedelta(days=2))
    stop = stand.check("kit_standards", passed=False, at=NOW - timedelta(days=1))
    for check in (settled, passed, older, stand.calibration, stand.check("session", passed=False, confidence_passed=False,
                                                                            confidence_tx_dev_db=0.5)):
        with pytest.raises(ProductionValidationError, match=ONLY_THE_STOP):   # settled by a passed one, passed, not yet its turn,
            stand.annul(check)                                               # a calibration: it stops nothing
    for wrong in (dict(check=uuid4()), dict(check=stop, vna=second)):
        with pytest.raises(KeyError, match="Проверка не найдена в журнале этого ВАЦ"):
            stand.annul(**wrong)
    for reason in ("", " " * 20, "слишком…", "к о р", "п" * 501):
        with pytest.raises(ProductionValidationError, match="Укажите причину — от 10 до 500 знаков"):
            stand.annul(stop, reason)
    assert stand.count(VnaCheckAnnulmentRow) == 0
    assert stand.annul(stop, "  предел перемычки\n не учитывал  её потерь ").id == stop
    row = stand.session.get(VnaCheckAnnulmentRow, stop)
    assert (row.reason, row.annulled_by, row.annulled_by_name, row.kind) == (
        "предел перемычки не учитывал её потерь", stand.actor.id, "Контролёр", "kit_standards")
    with pytest.raises(ConcurrentProductionUpdate, match=r"уже аннулирована \(Контролёр\)"):
        stand.annul(stop)
    assert stand.stops() == ["kit_standards"] and stand.annul(older).id == older   # its turn now
    assert stand.stops() == [] and stand.count(VnaCheckAnnulmentRow) == 2


def test_the_journal_says_who_annulled_a_check_and_never_calls_it_passed(stand):
    failed = stand.check("kit_standards", passed=False, at=NOW - timedelta(days=1))
    stand.annul(failed, "предел перемычки не учитывал её потерь")
    record = next(item for item in stand.journal.journal(stand.vna) if item["id"] == str(failed))
    assert record["passed"] is False and record["annulment"]["at"] is not None
    assert (record["annulment"]["by"], record["annulment"]["reason"]) == ("Контролёр", "предел перемычки не учитывал её потерь")
    assert [item["annulment"] for item in stand.journal.journal(stand.vna) if item["id"] != str(failed)] == [None]
    monthly = stand.journal.due(stand.vna, NOW)[1]
    assert (monthly["status"], monthly["annulled"], monthly["status_label"]) == (
        "never", True, "Последняя проверка аннулирована — нужна новая")   # not «ещё не выполнялся» above a failed row
    stand.check("kit_standards", at=NOW - timedelta(days=3))   # one that passed before it speaks again, and is not the last
    monthly = stand.journal.due(stand.vna, NOW)[1]
    assert (monthly["status"], monthly["annulled"], monthly["status_label"]) == ("ok", True, "В срок")
    stand.check("kit_standards")
    assert stand.journal.due(stand.vna, NOW)[1]["annulled"] is False


def test_the_check_that_stops_the_vna_is_in_the_journal_however_old(stand):
    """A failed weekly row from before the release under months of calibrations: it is annulled in its row, so the row is there."""
    curve = stored_curve(stand.session, stand.session.get(VnaSessionRow, stand.bench), stand.best, tuple(stand.port_adapters),
                         NOW - timedelta(days=300))
    weekly = stand.check("control_standard", passed=False, reference_id=curve, at=NOW - timedelta(days=200))
    monthly = stand.check("kit_standards", passed=False, at=NOW - timedelta(days=100))
    newer = [stand.check("session", at=NOW - timedelta(hours=hours)) for hours in (3, 2, 1)]

    def rows(limit: int) -> list[str]:
        return [item["id"] for item in stand.journal.journal(stand.vna, limit)]
    latest = [str(check) for check in (stand.calibration, *reversed(newer))]
    assert rows(4) == [*latest, str(monthly), str(weekly)] and rows(5) == rows(4)   # once, whether or not the limit reaches it
    stand.annul(monthly)
    assert rows(4) == [*latest, str(weekly)]
    stand.annul(weekly)
    assert rows(4) == latest


def test_an_annulment_lifts_the_stop_but_proves_nothing_for_a_new_curve(stand):
    """A curve rests on a passed check made after the failure: else a drifted VNA would become its own reference."""
    stand.check("kit_standards", at=NOW - timedelta(days=3))
    standard = stand.appoint()
    curve = stand.take(standard)
    weekly = stand.check("control_standard", passed=False, at=NOW - timedelta(days=2), reference_id=curve.id)
    stand.annul(weekly)
    with pytest.raises(ProductionValidationError, match="утвердить нельзя: после непройденной еженедельной проверки"):
        stand.take(standard, reason="проверка")
    stand.annul(stand.check("kit_standards", passed=False, at=NOW - timedelta(days=1)))
    assert stand.stops() == []
    with pytest.raises(ProductionValidationError, match="6650F27 не пройдена"):
        stand.take(standard, reason="проверка")
    stand.check("kit_standards")
    assert stand.take(standard, reason="проверка").in_force


def test_the_journal_takes_a_verdict_once_and_an_annulment_beside_it(stand):
    """The guards of 0274 are on the schemas of the tests as well (`tests/evidence_guards.py`): code that rewrites a check or
    takes it away fails here and not in the shop."""
    failed = stand.check("kit_standards", passed=False)
    was = {column.name: getattr(stand.session.get(VnaCheckRow, failed), column.name) for column in VnaCheckRow.__table__.columns}
    for by_hand in (update(VnaCheckRow).where(VnaCheckRow.id == failed).values(passed=True, kit_ratio=0.5),
                    delete(VnaCheckRow).where(VnaCheckRow.id == failed)):
        with pytest.raises(DBAPIError, match="Журнал проверок ВАЦ только дополняется"), stand.session.begin_nested():
            stand.session.execute(by_hand)
    stand.annul(failed)
    stand.session.expire_all()
    row = stand.session.get(VnaCheckRow, failed)
    assert {name: getattr(row, name) for name in was} == was and stand.count(VnaCheckAnnulmentRow) == 1
    with evidence_unlocked(stand.session, "production_vna_check_annulments"):   # how a test makes a row look old or damaged
        stand.session.execute(delete(VnaCheckAnnulmentRow))
    with pytest.raises(DBAPIError, match="Журнал проверок ВАЦ только дополняется"), stand.session.begin_nested():
        stand.session.execute(delete(VnaCheckRow))


def test_a_person_these_records_name_is_not_deleted(stand):
    """«Удалить» on «Сотрудники» first asks every key that points at a person (`user_history`) and only switches off whoever
    has an answer: an appointment, a use, a curve and an annulment are answers, each by itself."""
    history = SqlAlchemyIdentityRepository(stand.session).user_history

    def somebody() -> Actor:
        key = stand.add(IdentityUserRow(id=uuid4(), login=f"p-{uuid4()}", email=f"{uuid4()}@example.test", name="Начальник", department="Цех",
                                        role="staff", site="ЦАР", active=True))
        assert history(key) == 0
        return Actor(id=key, name="Начальник", department="Цех")
    stand.check("kit_standards")
    who = appointed, taken, replaced, annulled = [somebody() for _ in range(4)]
    standard = stand.appoint(actor=appointed)
    stand.take(standard, actor=taken)
    stand.appoint(stand.spare, reason="упал", current=_seen(standard), actor=replaced)
    failed = stand.check("kit_standards", passed=False)
    actor, stand.actor = stand.actor, annulled
    stand.annul(failed)
    stand.actor = actor
    assert all(history(one.id) > 0 for one in who)


# First in every child interpreter of these tests. Importing SQLAlchemy asks Windows (WMI) for the processor, and on a PC
# short of memory the child dies of it (0x8007000E in `platform._wmi_query`, exit code 0xC000070A). Without `_wmi` Python
# reads the name from the environment, as it does on Linux.
NO_WMI = 'import sys; sys.modules["_wmi"] = None\n'
PROBE = NO_WMI + """
import importlib
module = importlib.import_module("app.modules.production." + sys.argv[1])
from app.shared.persistence import Base
for name in ("production_vna_control_standards", "production_vna_control_uses", "production_vna_reference_curves",
             "production_vna_checks", "production_vna_check_annulments"):
    print(name, *sorted({key.column.table.name for key in Base.metadata.tables[name].foreign_keys}))
"""


@pytest.mark.parametrize("module", ["vna_control_infrastructure", "vna_check_infrastructure"])
def test_either_module_alone_knows_every_table_its_keys_point_at(module):
    """The two point at each other; a flush resolves every key of its table, so a script that imports one of them only
    (no `app.main`) must have the other's table registered."""
    done = subprocess.run([sys.executable, "-c", PROBE, module], cwd=Path(__file__).parents[2], capture_output=True,
                          text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    assert done.stdout.split("\n")[:5] == [
        "production_vna_control_standards identity_users production_instruments production_vna_control_uses",
        "production_vna_control_uses identity_users production_vna_control_standards",
        "production_vna_reference_curves identity_users production_instrument_files production_instruments "
        "production_vna_checks production_vna_control_standards production_vna_sessions",
        "production_vna_checks production_instruments production_vna_reference_curves",
        "production_vna_check_annulments identity_users production_vna_checks"]


@pytest.fixture()
def committed(engine):
    """The stand as two sessions can work on it; the other tests of this schema start from nothing."""
    if engine.dialect.name != "postgresql":
        pytest.skip("one SQLite connection cannot race")
    try:
        with Session(engine, expire_on_commit=False) as session:
            stand = Stand(session)
            session.commit()
            yield stand
    finally:
        with engine.begin() as connection:
            connection.exec_driver_sql("SET LOCAL session_replication_role = replica")   # 0273 and 0274 guard what CASCADE reaches
            connection.exec_driver_sql("TRUNCATE production_instruments, identity_users CASCADE")


def _answer(engine, stand: Stand, act) -> str:
    """What one person gets: «записано», the sentence of a refusal, or the key that stopped the row."""
    with Session(engine, expire_on_commit=False) as session:
        try:
            act(stand.on(session))
            session.commit()
            return "записано"
        except (ProductionValidationError, ConcurrentProductionUpdate) as refusal:
            return str(refusal)
        except IntegrityError as broken:
            return broken.orig.diag.constraint_name


# a connection of this test (the engine names them all after its schema) waits for a lock that another one holds; a wait for
# anybody else — vacuum, a test of another file — is not the two sessions meeting
ONE_WAITS_FOR_ANOTHER = text(
    "SELECT count(*) FROM pg_stat_activity AS second JOIN pg_stat_activity AS first USING (application_name)"
    " WHERE application_name = current_setting('application_name') AND first.pid = ANY (pg_blocking_pids(second.pid))")


def _second_waits(engine, stand: Stand, first, second) -> str:
    """`first` has written but not committed when `second` starts: it must wait, and answers after `first` commits. The
    session closes before the pool: a failure here must release the lock `second` waits for."""
    with ThreadPoolExecutor(1) as pool, Session(engine, expire_on_commit=False) as session:
        first(stand.on(session))
        later = pool.submit(_answer, engine, stand, second)
        deadline = monotonic() + 15
        while True:
            assert not later.done(), f"did not wait: {later.result()}"
            with engine.connect() as connection:
                if connection.scalar(ONE_WAITS_FOR_ANOTHER):
                    break
            assert monotonic() < deadline, "the second session neither waits for the first nor answers"
            sleep(0.05)
        session.commit()
        return later.result(timeout=20)


@pytest.fixture()
def in_use(committed):
    """An appointment with its curve in force: (stand, appointment, curve)."""
    committed.check("kit_standards")
    standard = committed.appoint()
    curve = committed.take(standard)
    committed.session.commit()
    return committed, standard, curve


def _in_force(stand: Stand) -> tuple[int, int]:
    """Appointments and curves in force now."""
    stand.session.rollback()   # a new transaction: what the others committed
    return (stand.count(VnaControlStandardRow, VnaControlStandardRow.in_force.is_(True)),
            stand.count(VnaReferenceCurveRow, VnaReferenceCurveRow.in_force.is_(True)))


def test_no_curve_is_taken_for_an_adapter_being_replaced(engine, in_use):
    stand, standard, _curve = in_use
    answer = _second_waits(engine, stand, lambda one: one.appoint(one.spare, current=_seen(standard)),
                           lambda two: two.take(standard, reason="переход упал"))
    assert answer == "Контрольный переход заменён, пока снимали кривую, — начните съёмку заново"
    assert _in_force(stand) == (1, 0) and stand.count(VnaReferenceCurveRow) == 1


def test_a_curve_just_taken_is_closed_with_the_adapter_that_gives_way(engine, in_use):
    stand, standard, _curve = in_use
    answer = _second_waits(engine, stand, lambda one: one.take(standard, reason="переход упал"),
                           lambda two: two.appoint(two.spare, current=_seen(standard)))
    assert answer == "записано"
    assert _in_force(stand) == (1, 0) and stand.count(VnaReferenceCurveRow) == 2


def test_no_weekly_row_names_a_curve_being_replaced(engine, in_use):
    stand, standard, curve = in_use
    answer = _second_waits(engine, stand, lambda one: one.take(standard, reason="переход упал"),
                           lambda two: two.journal.add(two.check_row("control_standard", reference_id=curve.id)))
    assert answer == OLD_REFERENCE
    assert _in_force(stand) == (1, 1) and stand.count(VnaCheckRow, VnaCheckRow.kind == "control_standard") == 0


def test_a_weekly_row_written_first_keeps_the_curve_it_was_compared_with(engine, in_use):
    stand, standard, curve = in_use
    answer = _second_waits(engine, stand,
                           lambda one: one.journal.add(one.check_row("control_standard", reference_id=curve.id)),
                           lambda two: two.take(standard, reason="переход упал"))
    assert answer == "записано" and _in_force(stand) == (1, 1)
    assert stand.session.scalar(select(VnaCheckRow.reference_id).where(VnaCheckRow.kind == "control_standard")) == curve.id


def test_without_any_lock_the_key_still_stops_a_curve_over_a_closed_appointment(engine, in_use):
    """The same race past the repository: whoever writes the rows, the database keeps «in force only under in force»."""
    stand, standard, curve = in_use
    closed = dict(superseded_at=NOW, superseded_by=stand.actor.id, superseded_by_name="Контролёр", in_force=None)
    values = {column.name: getattr(curve, column.name) for column in VnaReferenceCurveRow.__table__.columns}

    def close(one: Stand) -> None:
        one.session.execute(update(VnaReferenceCurveRow).values(**closed))
        one.session.execute(update(VnaControlStandardRow).values(
            retired_at=NOW, retired_by=stand.actor.id, retired_by_name="Контролёр", retired_reason="упал", in_force=None,
            vna_app=None))
    answer = _second_waits(engine, stand, close, lambda two: two.add(VnaReferenceCurveRow(**{**values, "id": uuid4()})))
    assert answer == "fk_vna_reference_curves_in_force" and _in_force(stand) == (0, 0)


def test_two_people_annulling_at_once_leave_one_decision(engine, committed):
    stand = committed
    first, second = stand.person("Иванов И."), stand.person("Петров П.")
    failed = stand.check("kit_standards", passed=False)
    stand.session.commit()
    answer = _second_waits(engine, stand, lambda one: one.annul(failed, "первая причина, подробно", by=first),
                           lambda two: two.annul(failed, "вторая причина, подробно", by=second))
    assert answer == "Эта проверка уже аннулирована (Иванов И.) — обновите журнал"
    stand.session.rollback()
    assert stand.session.execute(select(VnaCheckAnnulmentRow.annulled_by, VnaCheckAnnulmentRow.reason)).all() == [
        (first.id, "первая причина, подробно")]


def test_a_key_broken_at_commit_is_refused_in_words_and_nothing_is_written(engine, committed, monkeypatch):
    """The keys of the application wait for COMMIT in PostgreSQL (`migrations/env.py`), and a schema made from the models has them
    immediate: this one is made to wait too. The rule of the journal is switched off, so a passed check reaches its key."""
    from fastapi.testclient import TestClient
    from app.main import app
    from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
    from app.shared.clock import shop_now
    from app.shared.http_auth import Principal, authenticated_principal
    from app.shared.persistence import AuditEventRow

    stand = committed
    passed = stand.check("kit_standards")
    stand.session.commit()
    key = "ALTER TABLE production_vna_check_annulments ALTER CONSTRAINT fk_vna_check_annulments_check"
    sessions = sessionmaker(engine, expire_on_commit=False, class_=Session)
    monkeypatch.setattr(app.state, "production_uow_factory", lambda: SqlAlchemyProductionUnitOfWork(sessions), raising=False)
    monkeypatch.setitem(app.dependency_overrides, shop_now, lambda: NOW)
    monkeypatch.setitem(app.dependency_overrides, authenticated_principal, lambda: Principal(
        actor=stand.actor, email="boss@example.test", roles=frozenset({"superadmin"}), permissions={}))
    monkeypatch.setattr(VnaCheckRepository, "stops", lambda journal, _vna, without=None: [journal.session.get(VnaCheckRow, passed)])
    commits = []

    def count(_connection):
        commits.append(1)
    with engine.begin() as connection:
        connection.execute(text(f"{key} DEFERRABLE INITIALLY DEFERRED"))
    event.listen(engine, "commit", count)
    try:
        answer = TestClient(app).post(f"/api/production/instruments/{stand.vna}/vna-checks/{passed}/annulment",
                                      json={"reason": "предел перемычки не учитывал её потерь"})
    finally:
        event.remove(engine, "commit", count)
        with engine.begin() as connection:
            connection.execute(text(f"{key} NOT DEFERRABLE"))
    assert (answer.status_code, answer.json()["detail"]) == (
        409, "Журнал проверок ВАЦ изменён другим пользователем — обновите его")
    assert len(commits) == 1   # the flush went through: the key spoke at COMMIT
    assert (stand.count(VnaCheckAnnulmentRow), stand.count(AuditEventRow)) == (0, 0)


def test_a_curve_is_approved_over_the_one_on_the_screen_and_not_over_one_approved_meanwhile(engine, in_use):
    """The command of the card (`vna_control_api`) waits for the decision being made and then finds another curve in force."""
    from fastapi import HTTPException
    from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
    from app.shared.http_auth import Principal
    from app.workflows import vna_control_api as card

    stand, standard, curve = in_use
    boss = Principal(actor=stand.actor, email="boss@example.test", roles=frozenset({"superadmin"}), permissions={})
    sessions = sessionmaker(engine, expire_on_commit=False, class_=Session)

    def approve(_two: Stand) -> None:
        seen = card.ApprovalInput(series=uuid4(), reason="новая кривая перехода", current=curve.id)
        try:
            card.approve_reference_curve(stand.vna, seen, boss, lambda: SqlAlchemyProductionUnitOfWork(sessions), NOW)
        except HTTPException as refusal:
            assert refusal.status_code == 409
            raise ConcurrentProductionUpdate(refusal.detail) from refusal
    answer = _second_waits(engine, stand, lambda one: one.take(standard, reason="переход упал"), approve)
    assert answer == card.CURVE_CHANGED and _in_force(stand) == (1, 1)


def test_two_people_appointing_at_once_leave_one_control_adapter(engine, committed):
    stand = committed
    answer = _second_waits(engine, stand, lambda one: one.appoint(one.spare), lambda two: two.appoint(two.best))
    assert answer == CHANGED and _in_force(stand) == (1, 0)
    assert stand.control.active(stand.vna).adapter_id == stand.spare
