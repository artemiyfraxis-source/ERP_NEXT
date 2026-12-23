"""«Журнал проверок ВАЦ»: verdict rules, due dates, the program's idempotent records, CHECKs and the migration."""

import hashlib
import json
import sqlite3
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from alembic import command
from sqlalchemy import event, select
from sqlalchemy.exc import IntegrityError

from app.main import app
from app.modules.production.domain import ProductionValidationError
from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
from app.modules.production.vna_check_api import ANNULS, ONLY_BENCH, VnaCheckPayload
from app.modules.production.vna_check_infrastructure import ONLY_THE_STOP, VnaCheckRow
from app.modules.production.vna_checks import add_month, due_items, expected_verdict
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_box_luhn_migration import _config
from tests.production.test_instruments_api import MASTER_ID, PENDING, _as

SERIAL = "26030095"
REASON = "предел перемычки не учитывал её потерь"
NOW = datetime(2026, 9, 22, 8, tzinfo=UTC)  # the production_api fixture clock is 22.09.2026 09:00


def create_vna(client, serial=SERIAL):
    _as({"quality": "edit", "production": "view"})
    response = client.post("/api/production/instruments", json={
        "inventory_number": "СИ.002", "name": "ВАЦ Planar S50180", "kind": "Средство измерений", "serial_number": serial,
        "instrument_type": "Анализатор цепей векторный", "status": PENDING})
    assert response.status_code == 200, response.text
    return response.json()["instrument"]["id"]


def session_check(**overrides):
    body = {"source": f"vna-check-{uuid4()}", "vna_serial": SERIAL, "kind": "session", "passed": True,
            "performed_at": NOW.isoformat(), "operator": "otk", "calibration_id": "cal-1", "acm_serial": "26140008",
            "profile": "10 МГц – 18 ГГц, 1601 т., ПЧ 1 кГц, 0 дБм", "vna_temperature_c": 31.2, "acm_temperature_c": 29.0,
            "confidence_passed": True, "confidence_tx_dev_db": 0.03, "confidence_rx_dev_db": 0.12,
            "load_p1_vswr": 1.023, "load_p2_vswr": 1.021}
    return {**body, **overrides}


def periodic(kind, when, passed=True):
    if kind == "control_standard":
        return {"source": f"vna-check-{uuid4()}", "vna_serial": SERIAL, "kind": kind, "passed": passed, "performed_at": when.isoformat(),
                "standard_inventory": "СИ.009", "reference": "Замер ВАЦ S50180, калибровка АКМ, 16.11.2026, зав. N8B140",
                "vswr_dev": 0.004 if passed else 0.03, "vswr_limit": 0.0153, "s21_dev_db": 0.01, "s21_limit_db": 0.1}
    return {"source": f"vna-check-{uuid4()}", "vna_serial": SERIAL, "kind": kind, "passed": passed, "performed_at": when.isoformat(),
            "standard_inventory": "СИ.003", "kit_ratio": 0.4 if passed else 1.3}


def bench_row(body, vna, payload_hash="0" * 64):
    """The journal row of a posted body, as the bench would store it: a weekly one names the curve it was compared with
    (its own tables are tested in test_vna_control_infrastructure.py; SQLite does not check the key here)."""
    values = VnaCheckPayload(**body).model_dump(exclude={"vna_serial"})
    return VnaCheckRow(id=uuid4(), instrument_id=UUID(vna), recorded_at=values["performed_at"], payload_hash=payload_hash,
                       actor="Контролёр", reference_id=uuid4() if values["kind"] == "control_standard" else None, **values)


@pytest.mark.parametrize("kind,values,verdict", [
    ("session", {"confidence_passed": True, "confidence_tx_dev_db": 0.02, "load_p1_vswr": 1.06, "load_p2_vswr": 1.02}, True),
    ("session", {"confidence_passed": True, "confidence_tx_dev_db": 0.02, "load_p1_vswr": 1.0601, "load_p2_vswr": 1.02}, False),
    ("session", {"confidence_passed": False, "confidence_tx_dev_db": 0.3}, False),
    ("flex", {"s21_dev_db": 0.05, "vswr_dev": 0.01, "load_p1_vswr": 1.06, "load_p2_vswr": 1.03}, True),
    ("flex", {"s21_dev_db": 0.051, "vswr_dev": 0.01, "load_p1_vswr": 1.02, "load_p2_vswr": 1.03}, False),
    ("flex", {"s21_dev_db": 0.01, "vswr_dev": 0.01, "load_p1_vswr": 1.02, "load_p2_vswr": 1.0601}, False),
    ("control_standard", {"standard_inventory": "СИ.009", "vswr_dev": 0.02, "vswr_limit": 0.015, "s21_dev_db": 0.0, "s21_limit_db": 0.1}, False),
    ("kit_standards", {"standard_inventory": "СИ.003", "kit_ratio": 1.0}, True),
])
def test_verdict_follows_the_numbers(kind, values, verdict):
    assert expected_verdict(kind, values) is verdict


def test_flex_needs_the_load_on_both_cable_ends():
    """СТО ФРАК-002-2026 п. 10.6: LOAD on each cable end while bending, then the thru."""
    with pytest.raises(ProductionValidationError, match="load_p1_vswr"):
        expected_verdict("flex", {"s21_dev_db": 0.01, "vswr_dev": 0.0})


def test_passed_confidence_needs_loads_and_transmission_within_limit():
    with pytest.raises(ProductionValidationError, match="load_p1_vswr"):
        expected_verdict("session", {"confidence_passed": True, "confidence_tx_dev_db": 0.01})
    with pytest.raises(ProductionValidationError, match="0,1 дБ"):
        expected_verdict("session", {"confidence_passed": True, "confidence_tx_dev_db": 0.2, "load_p1_vswr": 1.01, "load_p2_vswr": 1.01})


def test_calibration_only_session_holds_no_check_values():
    """26.11.2026: confidence and LOAD dropped by the owner — the accepted ACM calibration itself is the record."""
    assert expected_verdict("session", {"calibration_only": True}) is True
    with pytest.raises(ProductionValidationError, match="load_p1_vswr"):
        expected_verdict("session", {"calibration_only": True, "load_p1_vswr": 1.01})
    with pytest.raises(ProductionValidationError, match="confidence_passed"):
        expected_verdict("session", {})   # without the flag a session row still needs its numbers


def test_weekly_and_monthly_due_dates():
    assert add_month(datetime(2026, 1, 31, tzinfo=UTC)) == datetime(2026, 2, 28, tzinfo=UTC)
    now = datetime(2026, 11, 18, 12, tzinfo=UTC)
    week_ago = now - timedelta(days=7, minutes=1)
    items = {item["kind"]: item for item in due_items(
        {"control_standard": (week_ago, True, week_ago), "kit_standards": (now, False, now - timedelta(days=3))}, now)}
    assert items["control_standard"]["status"] == "overdue"
    assert items["control_standard"]["status_label"] == "Контроль просрочен"
    assert items["kit_standards"]["status"] == "failed"
    assert {item["status"] for item in due_items({}, now)} == {"never"}


def test_program_records_session_once_and_card_shows_journal(production_api):
    client, _ = production_api
    vna = create_vna(client)
    body = session_check()
    first = client.post("/api/production/vna-checks", json=body)
    assert first.status_code == 200, first.text
    assert first.json()["replayed"] is False
    again = client.post("/api/production/vna-checks", json=body)
    assert again.json()["replayed"] is True
    changed = client.post("/api/production/vna-checks", json={**body, "load_p1_vswr": 1.05})
    assert changed.status_code == 422 and "другими результатами" in changed.json()["detail"]
    journal = client.get(f"/api/production/instruments/{vna}/vna-checks").json()
    assert journal["applicable"] is True
    assert len(journal["records"]) == 1 and journal["records"][0]["load_p2_vswr"] == 1.021
    assert {item["status"] for item in journal["due"]} == {"never"}


def test_wrong_verdict_unknown_vna_and_viewer_are_refused(production_api):
    client, _ = production_api
    create_vna(client)
    wrong = client.post("/api/production/vna-checks", json=session_check(load_p2_vswr=1.08))
    assert wrong.status_code == 422 and "не совпадает" in wrong.json()["detail"]
    failed = client.post("/api/production/vna-checks", json=session_check(load_p2_vswr=1.08, passed=False))
    assert failed.status_code == 200, failed.text
    unknown = client.post("/api/production/vna-checks", json=session_check(vna_serial="NOPE"))
    assert unknown.status_code == 404 and "зав. №" in unknown.json()["detail"]
    future = client.post("/api/production/vna-checks", json=session_check(performed_at=(NOW + timedelta(hours=2)).isoformat()))
    assert future.status_code == 422
    _as({"quality": "view", "production": "view"})
    assert client.post("/api/production/vna-checks", json=session_check()).status_code == 403


def test_due_status_by_serial_follows_last_record(production_api):
    client, _ = production_api
    vna = create_vna(client)
    now, factory = NOW, app.state.production_uow_factory().session_factory

    def due_after(*bodies):
        with factory() as session:
            session.add_all(bench_row(body, vna) for body in bodies)
            session.commit()
        listed = client.get(f"/api/production/vna-checks/by-serial/{SERIAL}").json()
        return {item["kind"]: item["status"] for item in listed["due"]}
    assert due_after(periodic("control_standard", now - timedelta(days=8)), periodic("kit_standards", now - timedelta(days=2))) == {
        "control_standard": "overdue", "kit_standards": "ok"}
    assert due_after(periodic("control_standard", now - timedelta(hours=1), passed=False))["control_standard"] == "failed"
    assert due_after(periodic("control_standard", now))["control_standard"] == "ok"


def sign_in(level, **changes):
    """A person of this level with every section open: only the level may tell them apart."""
    person = Principal(actor=Actor(id=MASTER_ID, name="Руководитель", department="Дирекция"), email="boss@example.test",
                       roles=frozenset({level}), permissions={"production": "edit", "quality": "edit"}, **changes)
    app.dependency_overrides[authenticated_principal] = lambda: person


@pytest.fixture()
def stopped(production_api):
    """A VNA stopped by its failed monthly check: (client, the journal's address, the check, what this person sees at its row)."""
    client, _ = production_api
    vna = create_vna(client)
    failed = bench_row(periodic("kit_standards", NOW - timedelta(days=1), passed=False), vna)
    with app.state.production_uow_factory().session_factory() as session:
        session.add(failed)
        session.commit()
    url = f"/api/production/instruments/{vna}/vna-checks"
    seen = lambda: next(record for record in client.get(url).json()["records"] if record["id"] == str(failed.id))   # noqa: E731
    return client, url, f"{url}/{failed.id}/annulment", seen


def test_the_superadministrator_annuls_the_check_that_stops_the_vna(stopped):
    client, url, command_url, seen = stopped
    sign_in("superadmin")
    assert (seen()["annul"], seen()["annulment"]) == ({"allowed": True, "refusal": "", "lifts": True}, None)
    answer = client.post(command_url, json={"reason": f"  {REASON} "})
    assert answer.status_code == 200, answer.text
    assert answer.json() == client.get(url).json()   # the card shows the answer without asking again
    record = seen()
    assert record["passed"] is False and record["annul"] is None
    assert (record["annulment"]["by"], record["annulment"]["reason"]) == ("Руководитель", REASON)
    monthly = answer.json()["due"][1]
    assert (monthly["status"], monthly["annulled"], monthly["status_label"]) == (
        "never", True, "Последняя проверка аннулирована — нужна новая")
    with app.state.production_uow_factory().session_factory() as session:
        [event] = session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == "production.vna_check_annulled"))
        assert (event.details["reason"], event.details["check_id"], event.details["kind"]) == (REASON, record["id"], "kit_standards")
        assert event.details["message"] == f"СИ.002: непройденная проверка «Меры 6650F27 (ежемесячно)» аннулирована — {REASON}"
    again = client.post(command_url, json={"reason": REASON})
    assert (again.status_code, again.json()["detail"]) == (409, "Эта проверка уже аннулирована (Руководитель) — обновите журнал")


def test_an_annulment_is_written_beside_the_check_and_never_into_it(stopped):
    """A row of its own and a line of the audit journal. The base would refuse to change the check (0274): the command does not ask."""
    client, _url, command_url, _seen = stopped
    sign_in("superadmin")
    factory = app.state.production_uow_factory().session_factory

    def journal():
        with factory() as session:
            return session.execute(select(*VnaCheckRow.__table__.columns)).all()
    was, written = journal(), []

    def listen(_connection, _cursor, statement, *_rest):
        verb, *words = statement.split()
        if verb in ("INSERT", "UPDATE", "DELETE"):
            written.append((verb, words[0] if verb == "UPDATE" else words[1]))
    event.listen(factory.kw["bind"], "before_cursor_execute", listen)
    try:
        assert client.post(command_url, json={"reason": REASON}).status_code == 200
    finally:
        event.remove(factory.kw["bind"], "before_cursor_execute", listen)
    assert sorted(written) == [("INSERT", "audit_events"), ("INSERT", "production_vna_check_annulments")]
    assert journal() == was != []


def test_an_administrator_sees_whom_to_ask_and_nobody_else_annuls(stopped):
    client, _url, command_url, seen = stopped
    for person, offer in ((lambda: sign_in("admin"), {"allowed": False, "refusal": ANNULS, "lifts": True}),
                          (lambda: sign_in("tech_lead"), None), (lambda: _as({"quality": "edit", "production": "view"}), None)):
        person()
        assert seen()["annul"] == offer
        refused = client.post(command_url, json={"reason": REASON})
        assert (refused.status_code, refused.json()["detail"]) == (403, ANNULS)
    for changes in (dict(service=True), dict(viewer=Actor(id=MASTER_ID, name="Руководитель", department=""))):   # a token, «смотреть как»
        sign_in("superadmin", **changes)
        assert client.post(command_url, json={"reason": REASON}).status_code == 403
    assert seen()["annulment"] is None and seen()["annul"] is None


def test_an_annulment_says_when_the_vna_stays_stopped(stopped):
    client, url, command_url, seen = stopped
    with app.state.production_uow_factory().session_factory() as session:
        weekly = bench_row(periodic("control_standard", NOW, passed=False), url.split("/")[4])
        session.add(weekly)
        session.commit()
        weekly_id = str(weekly.id)
    sign_in("superadmin")
    assert {record["id"]: record["annul"]["lifts"] for record in client.get(url).json()["records"]} == {
        weekly_id: False, seen()["id"]: False}   # each leaves the other one standing
    client.post(command_url, json={"reason": REASON})
    left = next(record for record in client.get(url).json()["records"] if record["id"] == weekly_id)
    assert left["annul"]["lifts"] is True


def test_a_refused_annulment_says_why_and_writes_nothing(stopped, monkeypatch):
    client, url, command_url, seen = stopped
    sign_in("superadmin")
    base = url.rsplit("/", 2)[0]
    for address, reason, status, words in (
            (command_url, "мало", 422, "Укажите причину — от 10 до 500 знаков"),
            (f"{url}/{uuid4()}/annulment", REASON, 404, "Проверка не найдена в журнале этого ВАЦ"),
            (f"{base}/{uuid4()}/vna-checks/{seen()['id']}/annulment", REASON, 404, "СИ не найдено")):
        refused = client.post(address, json={"reason": reason})
        assert (refused.status_code, refused.json()["detail"]) == (status, words)
    with monkeypatch.context() as patch:   # PostgreSQL asks the keys at COMMIT: a journal changed meanwhile answers there

        def broken(_uow):
            raise IntegrityError("COMMIT", {}, Exception("fk_vna_check_annulments_check"))
        patch.setattr(SqlAlchemyProductionUnitOfWork, "commit", broken)
        refused = client.post(command_url, json={"reason": REASON})
        assert refused.status_code == 409 and "изменён другим пользователем" in refused.json()["detail"]
    assert seen()["annulment"] is None and seen()["annul"]["allowed"]
    with app.state.production_uow_factory().session_factory() as session:   # a newer passed check: nothing stops the VNA any more
        session.add(bench_row(periodic("kit_standards", NOW), url.split("/")[4]))
        session.commit()
    refused = client.post(command_url, json={"reason": REASON})
    assert (refused.status_code, refused.json()["detail"]) == (422, ONLY_THE_STOP) and seen()["annul"] is None


@pytest.mark.parametrize("passed", [True, False])
@pytest.mark.parametrize("kind", ["control_standard", "kit_standards"])
def test_a_weekly_or_monthly_check_is_never_taken_from_outside_the_bench(production_api, kind, passed):
    """СТО разд. 14: these two decide whether the VNA may measure — a posted «passed» row would lift the stop."""
    client, _ = production_api
    vna = create_vna(client)
    refused = client.post("/api/production/vna-checks", json=periodic(kind, NOW, passed=passed))
    assert (refused.status_code, refused.json()["detail"]) == (422, ONLY_BENCH)
    journal = client.get(f"/api/production/instruments/{vna}/vna-checks").json()
    assert journal["records"] == [] and {item["status"] for item in journal["due"]} == {"never"}


def test_a_periodic_record_accepted_before_is_still_a_replay(production_api):
    """The program sends a record again when it lost the answer: one stored before the rule is confirmed, not refused."""
    client, _ = production_api
    vna = create_vna(client)
    body = periodic("kit_standards", NOW)
    stored = VnaCheckPayload(**body).model_dump()
    fingerprint = hashlib.sha256(json.dumps(stored, sort_keys=True, default=str, ensure_ascii=False).encode()).hexdigest()
    with app.state.production_uow_factory().session_factory() as session:
        session.add(bench_row(body, vna, fingerprint))
        session.commit()
    again = client.post("/api/production/vna-checks", json=body)
    assert again.status_code == 200 and again.json()["replayed"] is True
    assert again.json()["record"]["kind"] == "kit_standards" and again.json()["record"]["reference_id"] is None


def test_database_refuses_a_verdict_that_disagrees_with_numbers(production_api):
    client, _ = production_api
    vna = UUID(create_vna(client))
    now = datetime(2026, 11, 18, tzinfo=UTC)
    base = dict(instrument_id=vna, performed_at=now, recorded_at=now, payload_hash="0" * 64, operator="", actor="x",
                calibration_id="", acm_serial="", profile="", reference="", note="")
    rows = (dict(kind="session", passed=True, confidence_passed=True, confidence_tx_dev_db=0.01, load_p1_vswr=1.07, load_p2_vswr=1.01),
            dict(kind="session", passed=False, confidence_passed=True, confidence_tx_dev_db=0.01),
            dict(kind="flex", passed=True, s21_dev_db=0.2, vswr_dev=0.0, load_p1_vswr=1.01, load_p2_vswr=1.01),
            dict(kind="flex", passed=True, s21_dev_db=0.01, vswr_dev=0.0, load_p1_vswr=1.07, load_p2_vswr=1.01),
            dict(kind="kit_standards", passed=True, standard_inventory="СИ.003", kit_ratio=0.5, load_p1_vswr=1.01),
            dict(kind="control_standard", passed=True, standard_inventory="СИ.009", vswr_dev=0.1, vswr_limit=0.015,
                 s21_dev_db=0.0, s21_limit_db=0.1, reference_id=uuid4()),
            dict(kind="kit_standards", passed=True, standard_inventory="СИ.003", kit_ratio=1.5),
            dict(kind="flex", passed=True, s21_dev_db=0.01, vswr_dev=0.0, load_p1_vswr=1.01),
            # 0221 «только калибровка»: all five values NULL and passed — nothing half-filled.
            dict(kind="session", passed=True, load_p1_vswr=1.01, load_p2_vswr=1.01),
            dict(kind="session", passed=False),
            dict(kind="session", passed=True, confidence_rx_dev_db=0.1),
            # 0274: a weekly row names the curve it was compared with, no other row does.
            dict(kind="control_standard", passed=True, standard_inventory="СИ.009", vswr_dev=0.01, vswr_limit=0.015,
                 s21_dev_db=0.0, s21_limit_db=0.1),
            dict(kind="kit_standards", passed=True, standard_inventory="СИ.003", kit_ratio=0.5, reference_id=uuid4()))
    factory = app.state.production_uow_factory().session_factory
    for row in rows:
        with factory() as session:
            session.add(VnaCheckRow(id=uuid4(), source=f"s-{uuid4()}", **{**base, **row}))
            with pytest.raises(IntegrityError):
                session.flush()
    with factory() as session:   # the calibration-only row itself is stored
        session.add(VnaCheckRow(id=uuid4(), source=f"s-{uuid4()}", **{**base, "kind": "session", "passed": True}))
        session.flush()


def test_passport_reads_the_sweep_profile_of_the_passed_calibration_row_only(production_api):
    from app.modules.production.vna_check_infrastructure import VnaCheckRepository

    client, _ = production_api
    vna = UUID(create_vna(client))
    now = datetime(2026, 12, 4, 7, 8, tzinfo=UTC)
    profile = "ОТК — переход; 1 МГц – 18 ГГц, 1601 т., ПЧ 1000 Гц, -5 дБм"
    base = dict(instrument_id=vna, performed_at=now, recorded_at=now, payload_hash="0" * 64, operator="", actor="x",
                calibration_id="", acm_serial="", profile=profile, reference="", note="", kind="session")
    passed, failed = uuid4(), uuid4()
    factory = app.state.production_uow_factory().session_factory
    with factory() as session:
        session.add(VnaCheckRow(id=passed, source=f"s-{uuid4()}", passed=True, **base))
        session.add(VnaCheckRow(id=failed, source=f"s-{uuid4()}", passed=False, confidence_passed=False,
                                confidence_tx_dev_db=0.5, **base))
        session.flush()
        repository = VnaCheckRepository(session)
        assert repository.calibration_profile(str(passed)) == profile
        assert repository.calibration_profile(str(failed)) == ""     # a failed calibration measured nothing
        assert repository.calibration_profile(str(uuid4())) == ""
        assert repository.calibration_profile("") == "" and repository.calibration_profile("not-an-id") == ""


def test_migration_creates_the_journal_with_constraints(tmp_path):
    path = tmp_path / "checks.db"
    config = _config(path)
    command.upgrade(config, "0195_vna_check_journal")
    instrument = uuid4().hex
    with sqlite3.connect(path) as connection:
        connection.execute(
            "INSERT INTO production_instruments (id, version, inventory_number, name, instrument_type, status, kind, serial_number, "
            "manufacturer, doc_designation, quantity, storage_location, warehouse_grn) "
            "VALUES (?, 1, 'СИ.002', 'ВАЦ', 'ВАЦ', 'Не используется', 'Средство измерений', '1', '', '', 1, 'ОТК', '')", (instrument,))
        insert = ("INSERT INTO production_vna_checks (id, instrument_id, kind, passed, performed_at, recorded_at, source, payload_hash, "
                  "operator, actor, calibration_id, acm_serial, profile, reference, note, s21_dev_db, vswr_dev, load_p1_vswr, "
                  "load_p2_vswr) VALUES (?, ?, 'flex', ?, '2026-11-18', '2026-11-18', ?, ?, '', 'x', '', '', '', '', '', ?, 0, 1.02, 1.02)")
        connection.execute(insert, (uuid4().hex, instrument, 1, "a", "0" * 64, 0.05))
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(insert, (uuid4().hex, instrument, 1, "b", "0" * 64, 0.06))
    with pytest.raises(RuntimeError, match="есть записи"):
        command.downgrade(config, "0194_si_norm_assignment")
    with sqlite3.connect(path) as connection:
        connection.execute("DELETE FROM production_vna_checks")
    command.downgrade(config, "0194_si_norm_assignment")
