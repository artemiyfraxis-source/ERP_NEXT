"""Second half of test_vna_bench_api.py (split for the CI shard balance, 04.12.2026); see that file for context."""

import hashlib
import re
from datetime import datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.main import app
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.infrastructure import (ProductionInstrumentFileRow, ProductionInstrumentRow,
                                                   SqlAlchemyProductionUnitOfWork)
from app.modules.production.rf_infrastructure import RfRepository
from app.modules.production.rf_interfaces import RfDetails, RfInterface
from app.modules.production.vna_check_infrastructure import VnaCheckRow
from app.modules.production.vna_session_infrastructure import VnaBenchItemRow, VnaSessionRow
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow
from app.workflows.vna_bench_checks import KIT_AGENT
from tests.identity.test_api_tokens import _csrf, tokens_api  # noqa: F401 — fixtures `env` depends on
from tests.production.test_api import production_api  # noqa: F401
from tests.warehouse.test_vna_jobs import S2_INSTRUMENT, capture  # noqa: F401
from tests.workflows.test_vna_bench_api import (  # noqa: F401 — helpers and fixtures shared with the first half
    ADHOC_ROWS,
    KIT,
    SERIAL,
    URL,
    assert_calibrated,
    calibrate,
    calibrate_from_waiting,
    control_heartbeat,
    deepcopy,
    env,
    grid,
    matings,
    measure,
    port,
    post,
    retry,
    session_path,
    start_old_flex,
    state,
    straight,
    touchstone,
)


def test_refused_phases_are_retaken_in_flex_and_monthly_checks(env):
    view = calibrate(env)
    stub = env["stub"]
    start_old_flex(env)
    check = state(env)["session"]["checks"][0]
    for connected, corrupt in ((("load",), 1), (("load",), 0), (("load",), 0), (("thru",), 1), (("thru",), 0),
                               (("thru",), 0)):
        stub.connected, stub.corrupt = connected, corrupt
        view = state(env)
        post(env, session_path(view, f"/checks/{check['id']}/next"), {"version": view["session"]["version"]})
        stub.drive()
    assert state(env)["session"]["checks"][0]["status"] == "passed"
    control_heartbeat(env["agent"], version=KIT_AGENT)
    view = state(env)
    post(env, session_path(view, "/checks"), {"version": view["session"]["version"], "kind": "monthly"})
    stub.drive()
    check = state(env)["session"]["checks"][1]
    corrupted, sweeps = False, 0
    while (pending := [p for p in state(env)["session"]["checks"][1]["phases"] if p["status"] == "pending"]):
        phase = pending[0]
        stub.connected = ("kit", next(s for s in KIT if s["type"] == phase["key"].split("_")[0].upper()))
        if (phase["key"], phase["connection_no"]) == ("open_p1", 2) and not corrupted:
            stub.corrupt, corrupted = 1, True   # refused once: OPEN, connection 2 is taken again
        view = state(env)
        post(env, session_path(view, f"/checks/{check['id']}/next"), {"version": view["session"]["version"]})
        stub.drive()
        sweeps += 1
    assert corrupted and sweeps == 22
    phases = state(env)["session"]["checks"][1]["phases"]
    assert all(p["result_text"] and "годен" in p["result_text"] for p in phases), phases
    assert phases[6]["result_text"].startswith("|Г| ") and phases[0]["result_text"].startswith("Δ отражения")
    assert all(p["result_text"] for p in state(env)["session"]["checks"][0]["phases"])
    assert state(env)["session"]["checks"][1]["status"] == "passed"


def test_a_bench_session_idle_for_twelve_hours_frees_the_instrument(env):
    calibrate(env)
    env["clock"].now += timedelta(hours=12, minutes=1)
    control_heartbeat(env["agent"])
    assert state(env)["session"] is None
    with env["sessions"]() as session:
        assert session.scalar(select(VnaSessionRow.state)) == "aborted"
    assert post(env, "/sessions")["session"]["status"] == "open"


def test_bench_gets_never_open_the_writing_unit_of_work_unless_a_recovery_is_due(env, monkeypatch):
    """The 2 s poll of /state, the journal, the target list and a passport read on the read-only unit of work: the
    writer (production write lock) opens only for a session that really is due for recovery."""
    calibrate(env)
    opened = []
    real = app.state.production_uow_factory
    monkeypatch.setattr(app.state, "production_uow_factory", lambda: opened.append(1) or real())
    for _ in range(3):
        assert state(env)["session"] is not None
    for tail in ("/history", "/targets"):
        response = env["admin"].get(URL + tail)
        assert response.status_code == 200, response.text
    assert opened == []
    env["clock"].now += timedelta(hours=12, minutes=1)
    control_heartbeat(env["agent"])
    assert state(env)["session"] is None   # the idle session was closed by the lazy watchdog, on the writer
    assert opened
    opened.clear()
    assert state(env)["session"] is None
    assert opened == []


def run_monthly(env, check_id, standard_for=lambda kind: kind, stop=None):
    """Sweep pending monthly phases; `standard_for` says which standard is really connected; `stop(phase)` pauses."""
    stub = env["stub"]
    while (pending := [p for c in state(env)["session"]["checks"] if c["id"] == check_id
                       for p in c["phases"] if p["status"] == "pending"]):
        phase = pending[0]
        if stop and stop(phase):
            return phase
        kind = standard_for(phase["key"].split("_")[0].upper())
        stub.connected = ("kit", next(s for s in KIT if s["type"] == kind))
        view = state(env)
        post(env, session_path(view, f"/checks/{check_id}/next"), {"version": view["session"]["version"]})
        stub.drive()
    return None


def start_monthly(env):
    control_heartbeat(env["agent"], version=KIT_AGENT)
    view = state(env)
    post(env, session_path(view, "/checks"), {"version": view["session"]["version"], "kind": "monthly"})
    env["stub"].drive()
    return state(env)["session"]["checks"][-1]["id"]


def test_monthly_check_restarts_whole_after_a_recalibration_and_journals_every_standard(env):
    calibrate(env)
    check_id = start_monthly(env)
    phase = run_monthly(env, check_id, stop=lambda p: p["key"] == "short_p1")
    assert phase is not None
    view = state(env)
    post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
    env["stub"].drive()
    assert_calibrated(env, state(env))
    check = next(c for c in state(env)["session"]["checks"] if c["id"] == check_id)
    assert [p["status"] for p in check["phases"]][:3] == ["pending"] * 3   # OPEN p1 is measured again
    assert run_monthly(env, check_id) is None
    with env["sessions"]() as session:
        steps = session.scalar(select(VnaSessionRow.steps))
        assert any("проверка начата заново" in s.get("label", "") for s in steps)
        note = session.scalar(select(VnaCheckRow.note).where(VnaCheckRow.kind == "kit_standards"))
        assert note.count(";") == 6 and "ХХ п.1" in note and "перемычка" in note   # all seven standards


def test_monthly_check_fails_when_only_open_fails(env):
    calibrate(env)
    check_id = start_monthly(env)
    run_monthly(env, check_id, standard_for=lambda kind: "LOAD" if kind == "OPEN" else kind)
    check = next(c for c in state(env)["session"]["checks"] if c["id"] == check_id)
    assert check["status"] == "failed"
    assert check["phases"][-1]["status"] == "passed"   # the last phase (the thru) itself is good
    with env["sessions"]() as session:
        assert session.scalar(select(VnaCheckRow.passed).where(VnaCheckRow.kind == "kit_standards")) is False


def test_a_direct_open_after_twelve_idle_hours_is_not_blocked(env):
    calibrate(env)
    env["clock"].now += timedelta(hours=12, minutes=1)
    control_heartbeat(env["agent"])
    assert post(env, "/sessions")["session"]["status"] == "open"   # no state read in between


def _history_row(env, task, position, factory_number, measured_at, verdict, max_vswr, inspector, attempt=1, instrument=None, **extra):
    from decimal import Decimal

    from app.modules.production.infrastructure import ProductionSerialRow, ProductionVswrMeasurementRow
    serial_id = uuid4()
    with env["sessions"]() as session:
        session.add(ProductionSerialRow(id=serial_id, serial_number=f"{task}-{position:04d}", task_id=env["task"][task],
                    position=position, status="В работе", item_serial=position if factory_number else None, factory_number=factory_number,
                    product_designation=factory_number.rsplit(".", 2)[1] if factory_number else None))
        session.flush()
        session.add(ProductionVswrMeasurementRow(
            id=uuid4(), serial_id=serial_id, attempt=attempt, instrument_id=instrument or UUID(S2_INSTRUMENT),
            band_from_mhz=Decimal(1), band_to_mhz=Decimal(6000), max_vswr=Decimal(str(max_vswr)), max_vswr_mhz=Decimal(1200),
            norm={}, norm_vswr_max=Decimal("1.5"), verdict=verdict, verdict_manual=False, verdict_reason="",
            inspector_id=uuid4(), inspector_name=inspector, measured_at=measured_at, file_name="a.s2p", content=b"x",
            points=2, file_meta={}, trace=[], **extra))
        session.commit()


def test_history_lists_the_bench_measurements_newest_first_and_filters_by_moscow_day(env):
    from app.modules.production.infrastructure import ProductionTaskRow
    env["task"] = {}
    with env["sessions"]() as session:
        for number, item, project in (("ИС-1", "КБ1", "831К."), ("ИС-2", "КБ2", "708К.")):
            task_id = uuid4()
            env["task"][number] = task_id
            session.add(ProductionTaskRow(id=task_id, number=number, source_idempotency_key=number, source_fingerprint="x",
                        version=1, created_at=env["clock"].now, project=project, item=item, name=f"Кабель {item}", quantity=3,
                        status="Запущено", launched_by="Admin"))
        session.commit()
    day = datetime(2026, 11, 27, 9, 0, tzinfo=__import__("datetime").timezone.utc)
    _history_row(env, "ИС-1", 1, "FRX.831К.КБ1.1", day, "pass", 1.27, "Иванов")
    _history_row(env, "ИС-1", 2, "FRX.831К.КБ1.2", day + timedelta(hours=1), "fail", 2.4, "Петров")
    _history_row(env, "ИС-2", 1, None, day + timedelta(days=2), "pass", 1.1, "Иванов")
    _history_row(env, "ИС-2", 2, "FRX.708К.1.2", day + timedelta(days=3), "pass", 1.2, "Иванов", instrument=env["ids"]["dut"])
    rows = env["admin"].get(URL + "/history").json()["rows"]
    assert [r["serial_number"] for r in rows] == ["ИС-2-0001", "ИС-1-0002", "ИС-1-0001"]   # other instrument's row is absent
    assert rows[1]["factory_number"] == "FRX.831К.КБ1.2" and rows[1]["verdict"] == "fail"
    assert rows[1]["max_vswr"] == 2.4 and rows[1]["operator"] == "Петров" and rows[1]["project"] == "831К." and rows[1]["item"] == "КБ1"
    assert rows[0]["factory_number"] is None
    assert set(rows[1]) == {"id", "measured_at", "factory_number", "serial_number", "product", "item", "project", "task_number",
                            "position", "attempt", "verdict", "max_vswr", "max_vswr_mhz", "norm_vswr_max", "operator",
                            "remeasure_reason"}
    assert rows[1]["task_number"] == "ИС-1" and rows[1]["position"] == 2 and rows[1]["norm_vswr_max"] == 1.5
    one_day = env["admin"].get(URL + "/history", params={"date_from": "2026-11-27", "date_to": "2026-11-27"}).json()
    assert len(one_day["rows"]) == 2 and not one_day["truncated"]
    assert env["admin"].get(URL + "/history", params={"date_from": "2026-11-28"}).json()["rows"][0]["serial_number"] == "ИС-2-0001"
    assert env["admin"].get(URL + "/history", params={"date_from": "2026-12-01", "date_to": "2026-11-01"}).status_code == 422
    # A sweep that did not cover the band is no reject of the item: the journal says so; a proven reject has no such key (`set` above).
    _history_row(env, "ИС-1", 3, "FRX.831К.КБ1.3", day + timedelta(days=4), "fail", 1.21, "Иванов", complete=False,
                 evidence_key="0" * 64, port_mapping={"1": "A", "2": "B"}, required_ends=["A", "B"], end_results=[{"end": "A"}, {"end": "B"}])
    newest = env["admin"].get(URL + "/history").json()["rows"][0]
    assert (newest["factory_number"], newest["verdict"], newest["incomplete"]) == ("FRX.831К.КБ1.3", "fail", True)


def test_resolve_finds_the_item_by_factory_number_in_latin_and_reports_unknown(env):
    from app.modules.production.infrastructure import ProductionSerialRow, ProductionTaskRow
    task_id = uuid4()
    with env["sessions"]() as session:
        session.add(ProductionTaskRow(id=task_id, number="ИС-9", source_idempotency_key="r", source_fingerprint="x", version=1,
                    created_at=env["clock"].now, project="831К.", item="КБ1", name="Кабель", quantity=3, status="Запущено",
                    launched_by="Admin"))
        session.flush()
        session.add(ProductionSerialRow(id=uuid4(), serial_number="ИС-9-0003", task_id=task_id, position=3, status="В работе",
                    item_serial=3, factory_number="FRX.831К.КБ1.3", product_designation="КБ1"))
        session.commit()
    for query in ("FRX.831К.КБ1.3", "frx.831k.kb1.3"):
        found = post(env, "/resolve", {"query": query})["candidates"]
        assert [(c["kind"], c["position"], c["serial"]) for c in found] == [("assembly", 3, "FRX.831К.КБ1.3")]
    assert post(env, "/resolve", {"query": "FRX.831К.КБ1.9"})["candidates"] == []


def test_resolve_finds_an_instrument_of_any_category_and_refuses_an_ambiguous_bare_number(env):
    """Renumbering 04.12.2026: СИ, ИО and ВО number their own sequences. A bare number finds whichever card has it, a
    prefix (typed in any case or with Latin «C/B/O») finds that card, two cards under one bare number are refused."""
    with env["sessions"]() as session:
        for number, kind, category in (("СИ.045", "Средство измерений", "СИ"), ("ВО.045", "Принадлежность", "ВО"),
                                       ("ИО.007", "Средство измерений", "ИО"), ("ВО.012", "Принадлежность", "ВО")):
            session.add(ProductionInstrumentRow(id=uuid4(), version=1, inventory_number=number, name=f"Запись {number}",
                        instrument_type="Оснастка", kind=kind, category=category, status="Не используется",
                        parent_id=None, serial_number=""))
        session.commit()

    def numbers(query):
        return [c["number"] for c in post(env, "/resolve", {"query": query})["candidates"] if c["kind"] == "instrument"]

    assert numbers("7") == ["ИО.007"] and numbers("12") == ["ВО.012"] and numbers("012") == ["ВО.012"]
    assert numbers("во.12") == ["ВО.012"] and numbers("BO.012") == ["ВО.012"] and numbers("CИ.45") == ["СИ.045"]
    assert numbers("ИО.7") == ["ИО.007"] and numbers("ВО.045") == ["ВО.045"] and numbers("99") == []
    refused = post(env, "/resolve", {"query": "45"}, expect=409)["detail"]
    assert refused["code"] == "ambiguous_number" and refused["message"] == "45: СИ.045 или ВО.045 — уточните номер с префиксом"


def test_a_bare_number_prefers_the_live_card_over_a_previous_number(env):
    """0241: СИ.055 стал ВО.001, а ВО.055 — другая живая запись. Пока этикетки не перепечатаны, «55» может значить и
    прежний СИ.055, поэтому любой голый номер, совпавший с прежним, — отказ, в котором названы все смыслы; молча
    берётся только одна живая запись без прежних совпадений. Номер с префиксом находит запись и по истории."""
    from app.modules.production.instrument_number_history import record_number_change
    when = datetime(2026, 12, 4)
    with env["sessions"]() as session:
        ids = {}
        for number in ("ВО.001", "ВО.055", "ВО.002", "СИ.060", "ВО.060"):
            ids[number] = uuid4()
            kind, category = ("Средство измерений", "СИ") if number.startswith("СИ") else ("Принадлежность", "ВО")
            session.add(ProductionInstrumentRow(id=ids[number], version=1, inventory_number=number, name=f"Запись {number}",
                        instrument_type="Оснастка", kind=kind, category=category, status="Не используется",
                        parent_id=None, serial_number=""))
        session.flush()
        record_number_change(session, ids["ВО.001"], "СИ.055", "ВО.001", renamed_at=when, actor="Перенумерация ИО/ВО")
        record_number_change(session, ids["ВО.002"], "СИ.056", "ВО.002", renamed_at=when, actor="Перенумерация ИО/ВО")
        record_number_change(session, ids["ВО.002"], "ИО.060", "СИ.056", renamed_at=when, actor="Перенумерация ИО/ВО")
        session.commit()

    def numbers(query):
        return [c["number"] for c in post(env, "/resolve", {"query": query})["candidates"] if c["kind"] == "instrument"]

    assert numbers("ВО.055") == ["ВО.055"] and numbers("СИ.055") == ["ВО.001"] and numbers("си.55") == ["ВО.001"]
    assert numbers("1") == ["ВО.001"]  # одна живая запись, прежних совпадений нет
    for query, message in (("55", "55: ВО.055 или прежний СИ.055 (теперь ВО.001) — уточните номер с префиксом"),
                           ("56", "56: прежний СИ.056 (теперь ВО.002) — уточните номер с префиксом")):
        refused = post(env, "/resolve", {"query": query}, expect=409)["detail"]
        assert (refused["code"], refused["message"]) == ("ambiguous_number", message)
    refused = post(env, "/resolve", {"query": "60"}, expect=409)["detail"]
    assert refused["code"] == "ambiguous_number"
    assert refused["message"] == "60: СИ.060 или ВО.060 или прежний ИО.060 (теперь ВО.002) — уточните номер с префиксом"


@pytest.mark.parametrize("permissions,status", [({"quality": "edit"}, 200), ({"quality": "view"}, 403), ({"production": "edit"}, 403), ({}, 403)])
def test_history_follows_the_bench_right(env, monkeypatch, permissions, status):
    monkeypatch.setitem(app.dependency_overrides, authenticated_principal, lambda: Principal(
        actor=Actor(id=uuid4(), name="Наблюдатель", department="ОТК"), email="viewer@example.test",
        roles=frozenset(), permissions=permissions))
    assert env["admin"].get(URL + "/history").status_code == status


def _adapter_assembly(env, monkeypatch, file_start_mhz=10.0, file_stop_mhz=18000.0):
    """A КБ whose side А (N розетка) goes to the cable of port 1 through stand adapter СИ.020 (3,5 мм розетка – N вилка),
    characterised on the old «ОТК — переход» grid (10 МГц, step 11,24375 МГц); side Б (SMA розетка) mates the cable end."""
    from dataclasses import replace

    from app.modules.production.infrastructure import ProductionOperationRow, ProductionTaskRow
    from app.modules.production.vna_planner import RfAsset, plan_connections
    from app.workflows import vna_bench_api as bench_api
    from tests.production.test_vna_planner import asset, fixture, port as plan_port
    from tests.production.test_vna_sessions import session_plan

    plan_data, _ = session_plan("acm")
    adapter_id, task_id, operation_id = uuid4(), uuid4(), uuid4()
    vna, cable, _ = fixture()
    cable = replace(cable, rf=replace(cable.rf, interfaces=(plan_port("N", True), plan_port("3.5mm", True))))
    acm = asset("auto_calibration", plan_port("3.5mm", False), plan_port("3.5mm", False))
    adapter = RfAsset(adapter_id, "СИ.020", RfDetails((plan_port("3.5mm", False), plan_port("N", True)), "adapter", True,
                                                      "Паспорт", 0), 1, characterization_file_id=uuid4())
    chains = plan_connections(vna, (plan_port("N", False), plan_port("SMA", False)), [cable, acm, adapter], (0.001, 6))
    assert chains["status"] == "qualified" and [len(c["after_calibration"]) for c in chains["measurement_connections"]] == [1, 0]
    plan_data = {**plan_data, "status": "qualified", "chains": chains}
    step = 11.24375
    frequencies = [(file_start_mhz + step * i) * 1e6 for i in range(int((file_stop_mhz - file_start_mhz) / step + 1e-9) + 1)]
    content = (f"! S2VNA Planar S50180 ВАЦ №{SERIAL} {env['clock'].now:%Y-%m-%d}\n".encode()
               + touchstone(frequencies, [complex(0.01)] * len(frequencies), [complex(0.999)] * len(frequencies)))
    file_name = f"Замер ВАЦ S50180, АКМ, {env['clock'].now:%d.%m.%Y}, СИ.020.s2p"
    with env["sessions"]() as session:
        session.add(ProductionInstrumentRow(id=adapter_id, version=1, inventory_number="СИ.020",
                    name="Переход коаксиальный 3,5 мм розетка – N вилка", instrument_type="Оснастка", kind="Принадлежность",
                    status="Действует", parent_id=None, serial_number="A20"))
        session.add(ProductionTaskRow(id=task_id, number="VNA-2", source_idempotency_key="vna-2", source_fingerprint="x",
                    version=1, created_at=env["clock"].now, project="Тест", item="КБ2", name="Кабель", quantity=1,
                    status="Запущено", launched_by="Admin"))
        session.flush()
        RfRepository(session).save(adapter_id, RfDetails((port(male=False), port("N")), "adapter", True, "Паспорт",
                                                         norm_id="adp1a-n-35"))
        session.add(ProductionInstrumentFileRow(id=uuid4(), instrument_id=adapter_id, kind="Прочее", file_name=file_name,
                    content=content, uploaded_at=env["clock"].now, uploaded_by=session.scalar(select(IdentityUserRow.id))))
        session.add(ProductionOperationRow(id=operation_id, task_id=task_id, position=1, code="VSWR", stage="Контроль",
                    description="Контроль КСВН", seconds_per_unit=1, setup_seconds=1, norm_seconds=2))
        session.commit()
    monkeypatch.setattr(bench_api, "vna_plan", lambda *args: deepcopy(plan_data))
    monkeypatch.setattr(bench_api, "_task_etk", lambda *args: (None, {"current_revision": 3}, None))
    monkeypatch.setattr(bench_api, "task_norm", lambda *args: plan_data["profile"]["norm"])
    return task_id, adapter_id, content, file_name, plan_data


def _measure_adapter_assembly(env, task_id):
    from app.modules.production.infrastructure import ProductionVswrMeasurementRow

    post(env, "/sessions", {"assembly": {"task_id": str(task_id)}})
    with env["sessions"]() as session:
        row = session.scalar(select(VnaSessionRow))
        profile, adapters = row.snapshot["profile"], row.snapshot["assembly"]["adapters"]
    env["stub"].drive()
    view = calibrate_from_waiting(env, state(env))
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    plan = post(env, session_path(view, "/plan"), {"target": target})
    measure(env, view, target)
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    with env["sessions"]() as session:
        record = session.scalar(select(ProductionVswrMeasurementRow))
        return profile, adapters, plan, item, record.file_name, record.file_meta["capture_settings"], bytes(record.content)


def test_an_assembly_through_a_stand_adapter_is_measured_without_it_and_keeps_its_file(env, monkeypatch):
    """СТО 6.3, 12.5 (изм. 1 к ред. 2): the КБ session keeps its А.2 grid (1…6000 МГц); the adapter file of the old
    10 МГц grid is interpolated phase-safe and held 10→1 МГц, the adapter removed by T-matrices, and the record carries
    the file, its SHA-256 and that evidence (12.5.4)."""
    import hashlib

    task_id, adapter_id, content, file_name, plan_data = _adapter_assembly(env, monkeypatch)
    profile, adapters, plan, item, record_name, settings, record = _measure_adapter_assembly(env, task_id)
    assert (profile["start_hz"], profile["stop_hz"], profile["points"]) == (1e6, 6000e6, plan_data["profile"]["points"])
    assert [(a["inventory_number"], a["side"], a["reversed"], a["file_name"], a["correction"]) for a in adapters] == [
        ("СИ.020", "left", False, file_name, True)]
    assert adapters[0]["sha256"] == hashlib.sha256(content).hexdigest()
    assert "интерполяция Re/Im" in adapters[0]["evidence"] and "удержание 10→1 МГц" in adapters[0]["evidence"]
    assert plan["refusal"] is None and "через переход СИ.020 — поправку вносит ERP" in plan["connection_hint"]
    assert item["verdict"]["code"] == "pass", item
    assert record_name.endswith("без переходов стенда.s2p") and settings["deembedding"] == "T-matrix"
    assert settings["adapter_notes"] == []
    assert [(a["inventory_number"], a["file_name"], a["sha256"], a["correction"]) for a in settings["adapters"]] == [
        ("СИ.020", file_name, hashlib.sha256(content).hexdigest(), True)]
    assert f"sha256={hashlib.sha256(content).hexdigest()}" in record.decode() and "удержание 10→1 МГц" in record.decode()
    # 10.7: the КБ mated the adapter's N side; the cable–adapter joint is counted with the first connection.
    assert matings(env, adapter_id) == 2


def test_an_adapter_file_that_misses_the_band_never_blocks_the_assembly(env, monkeypatch):
    """Coordinator 01.12.2026: an adapter file that cannot correct the КБ band never blocks the measurement — the КБ is
    measured with the adapter, conservatively, and the record and the screen say why the correction is missing."""
    task_id, adapter_id, content, file_name, _ = _adapter_assembly(env, monkeypatch, file_stop_mhz=3000)
    profile, adapters, plan, item, record_name, settings, record = _measure_adapter_assembly(env, task_id)
    note = "поправка на переход СИ.020 не внесена: переход СИ.020 пригоден до 2,99 ГГц, а полоса изделия — до 6 ГГц (СТО 12.5.3)"
    assert [(a["correction"], a["file_name"]) for a in adapters] == [(False, file_name)]
    assert note in plan["connection_hint"]
    assert item["verdict"]["code"] in ("pass", "border", "fail") and note in item["verdict"]["reason"]
    assert "deembedding" not in settings and settings["adapter_notes"][0] == note
    # Review #1082: the adapter left in the КБ widens U by its worst |Γ| — here from its norm (the file stops at 3 ГГц).
    assert settings["adapter_notes"][1].startswith("U расширена на ±") and "СИ.020 |Γ| ≤ 0,0476 (норма)" in settings["adapter_notes"][1]
    assert settings["uncertainty_extra"] > 0 and settings["uncertainty_extra_reason"] == settings["adapter_notes"][1]
    assert not record_name.endswith("без переходов стенда.s2p")
    assert matings(env, adapter_id) == 2


def _si_grid_session(env, start_hz=None):
    """A session opened without a КБ and calibrated on the СИ grid «ОТК — переход» (СТО ред. 3, прил. А.1): 1 МГц –
    18 ГГц, 2001 points, step 9,0 МГц; `start_hz` — an older grid (10 МГц, 1601 points, as on 01.12.2026)."""
    post(env, "/sessions")
    if start_hz is not None:
        with env["sessions"]() as session:
            row = session.scalar(select(VnaSessionRow))
            row.snapshot = {**row.snapshot, "profile": {**row.snapshot["profile"], "start_hz": start_hz, "points": 1601}}
            session.commit()
    env["stub"].drive()
    return calibrate_from_waiting(env, state(env))


def test_an_assembly_is_measured_in_a_session_calibrated_on_the_si_grid(env, monkeypatch):
    """СТО ред. 3 (owner 01.12.2026, Р-3): no new session for a КБ when the calibrated СИ grid covers its whole band
    (from 1 МГц — no «от 10 МГц» floor) and the grid step meets А.2; the adapter removed on the session grid (its
    10 МГц file interpolated and held 10→1 МГц)."""
    from app.modules.production.infrastructure import ProductionVswrMeasurementRow

    task_id, adapter_id, content, file_name, plan_data = _adapter_assembly(env, monkeypatch)
    plan_data["profile"]["target_step_mhz"] = 20.0   # a short КБ: А.2 allows 20 МГц, the grid steps 9,0 МГц
    straight(env)
    view = _si_grid_session(env)
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    plan = post(env, session_path(view, "/plan"), {"target": target})
    assert plan["refusal"] is None and plan["band_mhz"] == [1.0, 6000.0], plan
    assert "через переход СИ.020 — поправку вносит ERP" in plan["connection_hint"]
    assert "не измерялось" not in plan["connection_hint"]
    measure(env, view, target)
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    assert item["verdict"]["code"] == "pass" and "не измерялось" not in (item["verdict"]["reason"] or ""), item
    # The КБ's own screen went onto S2VNA before its sweep (owner 01.12.2026: not the adapter screen): the КБ norm line
    # over its whole band, scaled 1,00…norm + 0,30.
    def applied():
        with env["sessions"]() as session:
            return [s["args"]["screen"] for s in session.scalar(select(VnaSessionRow.steps)) if s["op"] == "apply_screen"][-1]
    screen = applied()
    swr = [t for t in screen["traces"] if t["format"] == "SWR"]
    assert screen["title"] == "КСВН сборки ≤ 1,5 по ЭТК"
    assert {(l["start_hz"], l["stop_hz"], l["start_value"]) for t in swr for l in t["limits"]} == {(1e6, 6000e6, 1.5)}
    assert {(t["scale"]["rlev"], t["scale"]["pdiv"]) for t in swr} == {(1.0, 0.08)}   # 1,00…1,80
    # Back to a СИ item: its own adapter screen is applied again (its norm, not the КБ's).
    measure(env, state(env))
    env["stub"].drive()
    screen = applied()
    assert screen["title"].startswith("СИ.035") and "ЭТК" not in screen["title"]
    assert all(l["start_value"] != 1.5 for t in screen["traces"] for l in t["limits"])
    with env["sessions"]() as session:
        record = session.scalar(select(ProductionVswrMeasurementRow))
        assert (float(record.band_from_mhz), float(record.band_to_mhz)) == (1.0, 6000.0)
        assert "bandNote" not in record.norm
        settings = record.file_meta["capture_settings"]
        assert "band_note" not in settings and settings["deembedding"] == "T-matrix"
        assert [(a["inventory_number"], a["correction"]) for a in settings["adapters"]] == [("СИ.020", True)]
        assert "удержание 10→1 МГц" in settings["adapters"][0]["evidence"]
    assert matings(env, adapter_id) == 2


@pytest.mark.parametrize("change,message,start_hz", [
    (dict(target_step_mhz=8.5), "Шаг калибровки сеанса 8,9995 МГц крупнее шага по прил. А.2 для этой КБ 8,5 МГц", None),
    (dict(target_step_mhz=20.0, band_mhz=[1.0, 18500.0]), "не покрывает полосу нормы КБ от 1 до 18500 МГц", None),
    # Р-3: no «от 10 МГц» floor — a grid from 10 МГц does not serve a КБ normed from 1 МГц.
    (dict(target_step_mhz=20.0), "Калибровка сеанса 10–18000 МГц не покрывает полосу нормы КБ от 1 до 6000 МГц", 10e6),
])
def test_an_assembly_in_a_si_grid_session_is_refused_when_the_grid_does_not_serve_it(env, monkeypatch, change, message,
                                                                                    start_hz):
    task_id, _, _, _, plan_data = _adapter_assembly(env, monkeypatch)
    plan_data["profile"].update(change)
    view = _si_grid_session(env, start_hz)
    plan = post(env, session_path(view, "/plan"), {"target": dict(kind="assembly", task_id=str(task_id), position=1)})
    assert plan["refusal"] and message in plan["refusal"]["message"], plan
    # Owner 02.12.2026: «другая калибровка» — the bench offers it; a too coarse step says which step it needs.
    assert plan["refusal"]["code"] == "other_calibration"
    assert plan.get("grid_step_mhz") == (change["target_step_mhz"] if "Шаг" in message else None)


def test_a_lost_screen_answer_is_retried_and_keeps_the_calibration(env):
    """Owner 01.12.2026: a lost answer on a harmless step (here the item's screen) does not end the session —
    «Повторить» re-reads the device and, with the calibration intact, runs the step again in the same session."""
    straight(env)
    view = calibrate(env)
    with env["sessions"]() as session:
        check_id = session.scalar(select(VnaSessionRow.calibration_check_id))
    env["stub"].errors["apply_screen"] = "ВАЦ не ответил за 45 с на «apply_screen»; результат неизвестен"
    measure(env, view)
    env["stub"].drive()
    view = state(env)
    assert view["session"]["state"] == "recovery_required" and view["session"]["can_retry"]
    del env["stub"].errors["apply_screen"]
    retry(env, view)
    env["stub"].drive()
    view = state(env)
    assert view["session"]["state"] == "ready" and view["calibration"]["valid"], view["session"]
    assert view["session"]["items"][0]["verdict"]["code"] == "pass"
    with env["sessions"]() as session:
        row = session.scalar(select(VnaSessionRow))
        assert row.calibration_check_id == check_id   # the same calibration, no new one
        assert [s["item"]["kind"] for s in row.steps if s["op"] == "device_status"].count("retry_check") == 1
    # The calibration gone meanwhile («Кор» lost): the re-read says so, and the session waits for a new one (22.12.2026: it
    # used to leave nothing but the stop).
    env["stub"].errors["apply_screen"] = "ВАЦ не ответил"
    measure(env, view)
    env["stub"].drive()
    view = state(env)
    del env["stub"].errors["apply_screen"]
    env["stub"].lost_correction = ("S21",)
    retry(env, view)
    env["stub"].drive()
    view = state(env)
    assert view["session"]["state"] == "ready" and not view["calibration"]["valid"]
    assert "Статус коррекции не «Кор» на S21" in view["session"]["error"] and "откалибруйте заново" in view["session"]["error"]


def test_a_lost_answer_during_calibration_still_recovers_strictly(env):
    post(env, "/sessions")
    env["stub"].drive()
    view = state(env)
    env["stub"].errors["acm_calibrate"] = "ВАЦ не ответил за 120 с на «acm_calibrate»; результат неизвестен"
    post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
    env["stub"].drive()
    view = state(env)
    assert view["session"]["state"] == "recovery_required" and not view["session"]["can_retry"]
    refused = retry(env, view, 409)["detail"]
    assert refused["code"] == "stale" and "«Прервать сеанс" in refused["message"]


def test_stand_adapters_are_judged_again_before_every_assembly_sweep(env, monkeypatch):
    """Review #1082: the adapter's validity (12 months / 100 matings / 13.1) is checked before every КБ sweep, not only
    at session opening: an adapter that lost its validity meanwhile stays in the КБ, uncorrected, with U widened."""
    from app.workflows import vna_bench_api as bench_api

    task_id, adapter_id, content, file_name, plan_data = _adapter_assembly(env, monkeypatch)
    post(env, "/sessions", {"assembly": {"task_id": str(task_id)}})
    env["stub"].drive()
    view = calibrate_from_waiting(env, state(env))
    monkeypatch.setattr(bench_api, "_adapter_file_problem",
                        lambda *args: "после замера перехода СИ.020 — 100 сочленений, контроль — каждые 100 (СТО 15.3)")
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    measure(env, view, target)
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    assert "поправка на переход СИ.020 не внесена: после замера перехода СИ.020 — 100 сочленений" in item["verdict"]["reason"]
    with env["sessions"]() as session:
        from app.modules.production.infrastructure import ProductionVswrMeasurementRow
        settings = session.scalar(select(ProductionVswrMeasurementRow)).file_meta["capture_settings"]
    assert [a["correction"] for a in settings["adapters"]] == [False] and settings["uncertainty_extra"] > 0


def test_a_lost_capture_still_counts_its_matings(env):
    straight(env)
    view = calibrate(env)
    env["stub"].errors["capture"] = "ВАЦ не ответил за 120 с на «capture»"
    measure(env, view)
    env["stub"].drive()
    view = state(env)
    assert view["session"]["state"] == "recovery_required" and view["session"]["can_retry"]
    del env["stub"].errors["capture"]
    retry(env, view)
    env["stub"].drive()
    assert state(env)["session"]["items"][0]["verdict"]["code"] == "pass"
    # 10.7, decision of 22.12.2026: the calibration and one connection — «Повторить» sweeps the same one, counted once.
    assert matings(env, env["ids"]["cable1"]) == 1 + 1


def test_selecting_an_item_puts_its_screen_on_the_vna_before_measuring(env, monkeypatch):
    """Owner 01.12.2026: the item's screen goes onto S2VNA as soon as it is selected — the КБ's norm line and
    1,00…norm + 0,30, then a СИ's adapter screen — screen only, no sweep; nothing when uncalibrated or already shown."""
    straight(env)
    task_id, _, _, _, plan_data = _adapter_assembly(env, monkeypatch)
    plan_data["profile"]["target_step_mhz"] = 20.0

    def steps():
        with env["sessions"]() as session:
            return session.scalar(select(VnaSessionRow.steps))

    kb = dict(kind="assembly", task_id=str(task_id), position=1)
    si = dict(kind="instrument", instrument_id=str(env["ids"]["dut"]))
    post(env, "/sessions")
    env["stub"].drive()
    view = state(env)   # not calibrated yet: nothing is queued
    before = len(steps())
    post(env, session_path(view, "/preview"), {"version": view["session"]["version"], "target": si})
    assert len(steps()) == before
    view = _si_grid_session_calibrate(env)
    before = len(steps())
    post(env, session_path(view, "/preview"), {"version": view["session"]["version"], "target": kb})
    env["stub"].drive()
    added = steps()[before:]
    assert [s["op"] for s in added] == ["apply_screen"]   # the screen only, no sweep
    screen = added[0]["args"]["screen"]
    assert screen["title"] == "КСВН сборки ≤ 1,5 по ЭТК"
    assert {(t["scale"]["pdiv"], l["start_value"]) for t in screen["traces"] if t["format"] == "SWR" for l in t["limits"]} == {(0.08, 1.5)}
    view = state(env)
    assert view["session"]["state"] == "ready" and view["calibration"]["valid"]
    post(env, session_path(view, "/preview"), {"version": view["session"]["version"], "target": kb})
    assert len(steps()) == before + 1   # the same screen is already there
    view = state(env)
    post(env, session_path(view, "/preview"), {"version": view["session"]["version"], "target": si})
    env["stub"].drive()
    screen = steps()[-1]["args"]["screen"]
    assert steps()[-1]["op"] == "apply_screen" and screen["title"].startswith("СИ.035")
    assert all(l["start_value"] != 1.5 for t in screen["traces"] for l in t["limits"])


def _si_grid_session_calibrate(env):
    return calibrate_from_waiting(env, state(env))


def test_an_assembly_with_a_loss_above_its_norm_is_rejected_on_the_bench(env, monkeypatch):
    """0226 (владелец 01.12.2026): затухание выше нормы — брак на стенде, как КСВН: КСВН 1,02 годен, |S21| 0,9
    (0,92 дБ) при норме затухания 0,6 дБ (кабель 0,1 дБ/м × 0,5 м + 2 × 0,1·√6) — результат изделия «Брак»."""
    from copy import deepcopy

    from app.modules.production.infrastructure import ProductionOperationRow, ProductionTaskRow, ProductionVswrMeasurementRow
    from app.workflows import vna_bench_api as bench_api
    from tests.production.test_vna_sessions import session_plan

    plan_data, _ = session_plan("acm")
    plan_data = deepcopy(plan_data)
    plan_data["profile"]["norm"].update(cable={"name": "RG-316", "lossDbM": 0.1}, lengthM=0.5,
                                        ends=[{"side": "A", "article": "SMA-1"}, {"side": "B", "article": "SMA-2"}])
    task_id, operation_id = uuid4(), uuid4()
    with env["sessions"]() as session:
        session.add(ProductionTaskRow(id=task_id, number="VNA-2", source_idempotency_key="vna-loss", source_fingerprint="x",
                    version=1, created_at=env["clock"].now, project="Тест", item="КБ1", name="Кабель", quantity=1,
                    status="Запущено", launched_by="Admin"))
        session.flush()
        session.add(ProductionOperationRow(id=operation_id, task_id=task_id, position=1, code="VSWR", stage="Контроль",
                    description="Контроль КСВН", seconds_per_unit=1, setup_seconds=1, norm_seconds=2))
        session.commit()
    monkeypatch.setattr(bench_api, "vna_plan", lambda *args: deepcopy(plan_data))
    monkeypatch.setattr(bench_api, "_task_etk", lambda *args: (None, {"current_revision": 3}, None))
    monkeypatch.setattr(bench_api, "task_norm", lambda *args: deepcopy(plan_data["profile"]["norm"]))
    post(env, "/sessions", {"assembly": {"task_id": str(task_id)}})
    env["stub"].drive()
    view = calibrate_from_waiting(env, state(env))
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    post(env, session_path(view, "/plan"), {"target": target})
    env["stub"].dut_s21 = 0.9
    measure(env, view, target)
    env["stub"].drive()
    item = state(env)["session"]["items"][-1]
    assert item["verdict"]["code"] == "fail"
    with env["sessions"]() as session:
        row = session.scalars(select(ProductionVswrMeasurementRow).order_by(ProductionVswrMeasurementRow.measured_at.desc())).first()
        assert (row.verdict, row.loss_verdict, float(row.loss_norm_db)) == ("pass", "fail", 0.6)
        assert float(row.loss_peak_db) == pytest.approx(0.915, abs=1e-3)


def test_the_full_grid_is_2001_points_and_finer_on_request_and_resolve_finds_an_adapter_by_its_serial(env, monkeypatch):
    """Owner 02.12.2026: 1601 points (11,25 МГц) refused a 1 m КБ by прил. А.2 — the full grid is 2001 points by default
    and as fine as the chosen КБ needs on request; the maker's serial on an adapter body finds its card."""
    _adapter_assembly(env, monkeypatch)
    view = post(env, "/sessions")
    assert view["session"]["profile"]["points"] == 2001 and view["session"]["profile"]["kind"] == "adapter"
    assert (view["session"]["profile"]["start_mhz"], view["session"]["profile"]["stop_mhz"]) == (1.0, 18000.0)
    env["stub"].drive()
    view = state(env)
    post(env, session_path(view, "/close"), {"version": view["session"]["version"]})
    env["stub"].drive()
    view = post(env, "/sessions", {"step_mhz": 8.0})
    assert view["session"]["profile"]["points"] == 2251   # 17 999 МГц / 8 МГц → 2250 steps
    found = post(env, "/resolve", {"query": "a20"})["candidates"]
    assert [(c["kind"], c["number"]) for c in found] == [("instrument", "СИ.020")]


def test_the_operator_puts_another_stand_adapter_of_the_same_kind_on_a_port(env, monkeypatch):
    """Owner 02.12.2026: the planner put one adapter on port 1, the operator had another (N8B140) there — the port picker
    takes any adapter of the same kind, the correction uses the chosen one; a port without an adapter or an adapter of
    another kind is refused in words."""
    task_id, adapter_id, content, file_name, _ = _adapter_assembly(env, monkeypatch)
    other = uuid4()
    with env["sessions"]() as session:
        session.add(ProductionInstrumentRow(id=other, version=1, inventory_number="СИ.021",
                    name="Переход коаксиальный 3,5 мм розетка – N вилка", instrument_type="Оснастка", kind="Принадлежность",
                    status="Действует", parent_id=None, serial_number="N8B999"))
        session.flush()
        RfRepository(session).save(other, RfDetails((port(male=False), port("N")), "adapter", True, "Паспорт", norm_id="adp1a-n-35"))
        session.add(ProductionInstrumentFileRow(id=uuid4(), instrument_id=other, kind="Прочее",
                    file_name=file_name.replace("СИ.020", "СИ.021"), content=content, uploaded_at=env["clock"].now,
                    uploaded_by=session.scalar(select(IdentityUserRow.id))))
        session.commit()
    post(env, "/sessions", {"assembly": {"task_id": str(task_id)}})
    env["stub"].drive()
    view = calibrate_from_waiting(env, state(env))
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    planned = post(env, session_path(view, "/plan"), {"target": target})
    assert [c["number"] for c in planned["adapter_choices"]["port1"]] == ["СИ.020", "СИ.021"]
    assert planned["adapter_choices"]["port2"] == [] and planned["adapters"][0]["number"] == "СИ.020"
    chosen = post(env, session_path(view, "/plan"), {"target": {**target, "port1": str(other)}})
    assert chosen["refusal"] is None and [a["number"] for a in chosen["adapters"]] == ["СИ.021"], chosen
    for wrong, words in (({"port2": str(other)}, "К порту 2 переход не ставится"),
                         ({"port1": str(uuid4())}, "Выбранный переход не подходит к порту 1")):
        refused = post(env, session_path(view, "/plan"), {"target": {**target, **wrong}})
        assert refused["refusal"] and words in refused["refusal"]["message"], refused
    measure(env, view, {**target, "port1": str(other)})
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    assert item["target"]["port1"] == str(other) and item["verdict"]["code"] == "pass", item
    from app.modules.production.infrastructure import ProductionVswrMeasurementRow
    with env["sessions"]() as session:
        settings = session.scalar(select(ProductionVswrMeasurementRow)).file_meta["capture_settings"]
    assert [(a["inventory_number"], a["correction"]) for a in settings["adapters"]] == [("СИ.021", True)]
    assert matings(env, other) == 2 and matings(env, adapter_id) == 0


def _second_adapter(env, content, file_name, *, reversed_faces=False, days_old=0):
    """СИ.021 of the same kind as СИ.020 (3,5 мм розетка – N вилка), optionally with its interfaces in the other order
    or with a file of an older day."""
    other = uuid4()
    day = env["clock"].now - timedelta(days=days_old)
    if days_old:
        content = content.replace(f"{env['clock'].now:%Y-%m-%d}".encode(), f"{day:%Y-%m-%d}".encode())
        file_name = file_name.replace(f"{env['clock'].now:%d.%m.%Y}", f"{day:%d.%m.%Y}")
    faces = (port("N"), port(male=False)) if reversed_faces else (port(male=False), port("N"))
    with env["sessions"]() as session:
        session.add(ProductionInstrumentRow(id=other, version=1, inventory_number="СИ.021",
                    name="Переход коаксиальный 3,5 мм розетка – N вилка", instrument_type="Оснастка", kind="Принадлежность",
                    status="Действует", parent_id=None, serial_number="N8B998"))
        session.flush()
        RfRepository(session).save(other, RfDetails(faces, "adapter", True, "Паспорт", norm_id="adp1a-n-35"))
        session.add(ProductionInstrumentFileRow(id=uuid4(), instrument_id=other, kind="Прочее",
                    file_name=file_name.replace("СИ.020", "СИ.021"), content=content, uploaded_at=env["clock"].now,
                    uploaded_by=session.scalar(select(IdentityUserRow.id))))
        session.commit()
    return other


def _kb_session(env, task_id):
    post(env, "/sessions", {"assembly": {"task_id": str(task_id)}})
    env["stub"].drive()
    return calibrate_from_waiting(env, state(env))


def _run_adapters(env):
    """The stand adapters of every КБ run, in the order the runs were added."""
    with env["sessions"]() as session:
        steps = session.scalar(select(VnaSessionRow.steps))
    runs, seen = [], set()
    for entry in steps:
        item = entry.get("item") or {}
        if item.get("kind") == "assembly" and item.get("run_id") not in seen and item.get("assembly"):
            seen.add(item["run_id"])
            runs.append([(a["inventory_number"], a["reversed"], a["correction"]) for a in item["assembly"]["adapters"]])
    return runs


def test_the_mounted_adapters_stay_for_the_session_and_the_next_unit_takes_them(env, monkeypatch):
    """Review #1093 (H1): the adapters the operator mounted are the session's — «Измерить следующее» (a new unit, no
    port in its target) takes them: correction, matings and the record by the mounted adapter, not the planner's."""
    from app.modules.production.infrastructure import ProductionTaskRow, ProductionVswrMeasurementRow
    task_id, adapter_id, content, file_name, _ = _adapter_assembly(env, monkeypatch)
    with env["sessions"]() as session:
        session.get(ProductionTaskRow, task_id).quantity = 2
        session.commit()
    other = _second_adapter(env, content, file_name)
    view = _kb_session(env, task_id)
    for wrong, code, words in (({"port1": str(uuid4())}, 404, "СИ не найдено"),
                               ({"port1": str(other), "port2": str(other)}, 422, "обоих портах")):
        refused = post(env, session_path(view, "/ports"), {"version": view["session"]["version"], **wrong}, expect=code)
        assert words in str(refused["detail"]), refused
    view = post(env, session_path(view, "/ports"), {"version": view["session"]["version"], "port1": str(other)})
    assert view["session"]["ports"] == {"port1": str(other)}
    for position in (1, 2):
        target = dict(kind="assembly", task_id=str(task_id), position=position)
        planned = post(env, session_path(view, "/plan"), {"target": target})
        assert [a["number"] for a in planned["adapters"]] == ["СИ.021"], planned
        measure(env, state(env), target)
        env["stub"].drive()
        view = state(env)
    assert [runs[0][0] for runs in _run_adapters(env)] == ["СИ.021", "СИ.021"]
    with env["sessions"]() as session:
        records = session.scalars(select(ProductionVswrMeasurementRow)).all()
        assert [[a["inventory_number"] for a in r.file_meta["capture_settings"]["adapters"]] for r in records] == [["СИ.021"]] * 2
    assert matings(env, other) == 4 and matings(env, adapter_id) == 0


def test_a_chosen_adapter_with_its_sides_the_other_way_round_is_turned_and_corrected(env, monkeypatch):
    """Review #1093: an adapter of the same kind whose card lists its interfaces in the other order is turned (its file
    read from the other side) — still corrected."""
    task_id, _, content, file_name, _ = _adapter_assembly(env, monkeypatch)
    other = _second_adapter(env, content, file_name, reversed_faces=True)
    view = _kb_session(env, task_id)
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    measure(env, view, {**target, "port1": str(other)})
    env["stub"].drive()
    planned = _run_adapters(env)[0][0]
    with env["sessions"]() as session:
        default = session.scalar(select(VnaSessionRow)).snapshot["assembly"]["adapters"][0]
    assert planned == ("СИ.021", not default["reversed"], True)
    verdict = state(env)["session"]["items"][0]["verdict"]
    assert verdict["code"] == "pass"
    # Owner 02.12.2026: the turned adapter is turned in the network S2VNA gets as well — the cross-check agrees.
    assert verdict["instrument_check"]["status"] == "ok", verdict["instrument_check"]


def test_a_chosen_adapter_with_an_expired_file_stays_in_the_assembly_without_correction(env, monkeypatch):
    """Review #1093: the operator's adapter is judged like the planner's — a file older than the 12-month control
    (СТО 15.3) gives no correction; the КБ is measured through it, U widened, the reason said."""
    task_id, _, content, file_name, _ = _adapter_assembly(env, monkeypatch)
    other = _second_adapter(env, content, file_name, days_old=400)
    view = _kb_session(env, task_id)
    planned = post(env, session_path(view, "/plan"), {"target": dict(kind="assembly", task_id=str(task_id), position=1,
                                                                    port1=str(other))})
    assert planned["refusal"] is None and planned["adapters"][0]["number"] == "СИ.021"
    assert planned["adapters"][0]["characterized"] is False and "старше 12 мес." in planned["adapter_note"], planned


def test_a_kb_whose_step_needs_more_than_4001_points_gets_its_own_session(env, monkeypatch):
    """Review #1093 (M1): the full grid stops at 4001 points — a КБ whose прил. А.2 step needs more is calibrated on
    its own ETK band (no `grid_step_mhz`, the bench opens the КБ session)."""
    task_id, _, _, _, plan_data = _adapter_assembly(env, monkeypatch)
    plan_data["profile"]["target_step_mhz"] = 4.0   # 17 999 МГц / 4 МГц → 4501 points
    view = _si_grid_session(env)
    plan = post(env, session_path(view, "/plan"), {"target": dict(kind="assembly", task_id=str(task_id), position=1)})
    assert plan["refusal"]["code"] == "other_calibration" and plan.get("grid_step_mhz") is None
    assert "больше 4001 точек" in plan["refusal"]["message"] and "нужна калибровка на полосе этой КБ" in plan["refusal"]["message"]
    env["stub"].drive()
    view = state(env)
    post(env, session_path(view, "/close"), {"version": view["session"]["version"]})
    env["stub"].drive()
    refused = post(env, "/sessions", {"step_mhz": 4.0}, expect=409)
    assert "больше 4001" in str(refused["detail"]), refused


# ---- permanent port adapters СИ.006 / СИ.007 (owner, 03.12.2026) ---------------------------------------------------------


def _stand_card(env, number, name, details, *, parent=None, thru_file=False, quantity=1):
    """A registry accessory with RF data; optionally with an ideal-thru «Замер ВАЦ» file valid today."""
    card_id = uuid4()
    with env["sessions"]() as session:
        session.add(ProductionInstrumentRow(id=card_id, version=1, inventory_number=number, name=name,
                    instrument_type="Оснастка", kind="Принадлежность", status="Действует", parent_id=parent, serial_number="",
                    quantity=quantity))
        session.flush()
        RfRepository(session).save(card_id, details)
        if thru_file:
            points = grid(dict(start_hz=10e6, stop_hz=18e9, points=1601))
            session.add(ProductionInstrumentFileRow(
                id=uuid4(), instrument_id=card_id, kind="Прочее",
                file_name=f"Замер ВАЦ S50180, АКМ, {env['clock'].now:%d.%m.%Y}, {number}.s2p",
                content=touchstone(points, [0j] * len(points), [1 + 0j] * len(points)), uploaded_at=env["clock"].now,
                uploaded_by=session.scalar(select(IdentityUserRow.id))))
        session.commit()
    return card_id


def _port_adapters(env, *, on_cable=False):
    """СИ.006 / СИ.007: 3,5 мм вилка – розетка; children of the VNA, or each of its own port cable."""
    details = RfDetails((port(), port(male=False)), "adapter", True, "Паспорт", norm_id="adp1a-35")
    parents = [env["ids"]["cable1"], env["ids"]["cable2"]] if on_cable else [UUID(S2_INSTRUMENT)] * 2
    return [_stand_card(env, number, "Переход ADP1A-35M-35F", details, parent=parent)
            for number, parent in zip(("СИ.006", "СИ.007"), parents)]


def test_port_adapters_are_kept_in_the_snapshot_and_take_the_matings_instead_of_the_cables(env):
    one, two = _port_adapters(env)
    view = calibrate(env)
    with env["sessions"]() as session:
        cables = session.scalar(select(VnaSessionRow)).snapshot["cables"]
    # the female side sits on the cable, the outer 3,5 мм male end (interface 1 = end A) is the calibration plane
    assert [c["port_adapter"] for c in cables] == [
        dict(instrument_id=str(one), inventory_number="СИ.006", end="A"),
        dict(instrument_id=str(two), inventory_number="СИ.007", end="A")]
    # Other lanes read these two: a reference curve is bound to `plane`, a kept calibration to `calibrated_part_hash`.
    assert [c["plane"] for c in cables] == [
        dict(instrument_id=str(one), inventory_number="СИ.006", end="A", series="3.5mm", body="вилка", center="штырь"),
        dict(instrument_id=str(two), inventory_number="СИ.007", end="A", series="3.5mm", body="вилка", center="штырь")]
    with env["sessions"]() as session:
        snapshot = session.scalar(select(VnaSessionRow)).snapshot
    assert re.fullmatch("[0-9a-f]{64}", snapshot["calibrated_part_hash"])
    ids = env["ids"]
    assert [matings(env, i) for i in (one, two, ids["cable1"], ids["cable2"])] == [1, 1, 0, 0]   # the АКМ on the plane
    ff = _stand_card(env, "СИ.008", "Переход ADP1A-35F-35F", RfDetails(
        (port(male=False), port(male=False)), "adapter", True, "Паспорт", norm_id="adp1a-35"), thru_file=True)
    measure(env, view, dict(kind="instrument", instrument_id=str(ids["dut"]), left=[dict(instrument_id=str(ff))]))
    env["stub"].drive()
    assert [matings(env, i) for i in (one, two, ids["cable1"], ids["cable2"])] == [2, 2, 0, 0]   # the item on the plane


def test_a_port_adapter_bound_to_its_cable_card_is_found_too(env):
    one, two = _port_adapters(env, on_cable=True)
    calibrate(env)
    with env["sessions"]() as session:
        assert [c["port_adapter"]["instrument_id"] for c in session.scalar(select(VnaSessionRow)).snapshot["cables"]] == [
            str(one), str(two)]


def test_a_single_port_adapter_refuses_the_session_and_no_adapters_keep_the_cable_plane(env):
    details = RfDetails((port(), port(male=False)), "adapter", True, "Паспорт", norm_id="adp1a-35")
    _stand_card(env, "СИ.006", "Переход ADP1A-35M-35F", details, parent=UUID(S2_INSTRUMENT))
    assert "один постоянный переход" in str(post(env, "/sessions", expect=409)["detail"])


def test_an_old_snapshot_without_port_adapters_still_counts_the_cable_ends(env):
    straight(env)
    one, two = _port_adapters(env)
    view = calibrate(env)
    with env["sessions"]() as session:   # a session opened before 03.12.2026 has no `port_adapter` keys
        row = session.scalar(select(VnaSessionRow))
        row.snapshot = {**row.snapshot, "cables": [{k: v for k, v in c.items() if k not in ("port_adapter", "plane")}
                                                   for c in row.snapshot["cables"]]}
        session.commit()
    measure(env, view)
    env["stub"].drive()
    ids = env["ids"]
    assert [matings(env, i) for i in (one, two, ids["cable1"], ids["cable2"])] == [1, 1, 1, 1]


def test_a_sma_assembly_goes_through_a_35_ff_and_a_simple_sma_adapter_both_corrected(env, monkeypatch):
    """A SMA КБ never mates the 3,5 мм plane directly: СИ.050/009 (3,5 F–F) + a simple SMA adapter on each port, all
    corrected by their files; СИ.006/007 are inside the calibration — not in `adapters`, never corrected."""
    from dataclasses import replace

    from app.modules.production.infrastructure import ProductionOperationRow, ProductionTaskRow
    from app.modules.production.vna_planner import RfAsset, plan_connections
    from app.workflows import vna_bench_api as bench_api
    from tests.production.test_vna_planner import asset, fixture, port as plan_port
    from tests.production.test_vna_sessions import session_plan

    permanent = _port_adapters(env)
    ff_details = RfDetails((port(male=False), port(male=False)), "adapter", True, "Паспорт", norm_id="adp1a-35")
    mm_details = RfDetails((port(), port()), "adapter", True, "Паспорт", norm_id="adp1a-35")
    stand = {number: _stand_card(env, number, "Переход", details, thru_file=True)
             for number, details in (("СИ.050", ff_details), ("СИ.051", ff_details), ("СИ.040", mm_details),
                                     ("СИ.041", mm_details))}
    plan_data, _ = session_plan("acm")
    vna, cable, _ = fixture()
    cable = replace(cable, rf=replace(cable.rf, interfaces=(plan_port("N", True), plan_port("3.5mm", True))))
    acm = asset("auto_calibration", plan_port("3.5mm", False), plan_port("3.5mm", False))
    assets = [cable, acm]
    for key, number in zip(permanent, ("СИ.006", "СИ.007")):
        assets.append(RfAsset(key, number, RfDetails((plan_port("3.5mm", True), plan_port("3.5mm", False)), "adapter",
                                                     True, "Паспорт", 0), 1, parent_id=vna.id, number=number))
    for number, card_id in stand.items():
        ports = (plan_port("3.5mm", False),) * 2 if number in ("СИ.050", "СИ.051") else (plan_port("SMA", True),) * 2
        assets.append(RfAsset(card_id, number, RfDetails(ports, "adapter", True, "Паспорт", 0), 1,
                              characterization_file_id=uuid4(), number=number))
    chains = plan_connections(vna, (plan_port("SMA", False), plan_port("SMA", False)), assets, (0.001, 6))
    assert chains["status"] == "qualified", chains
    task_id, operation_id = uuid4(), uuid4()
    with env["sessions"]() as session:
        session.add(ProductionTaskRow(id=task_id, number="VNA-P", source_idempotency_key="vna-p", source_fingerprint="x",
                    version=1, created_at=env["clock"].now, project="Тест", item="КБ", name="Кабель", quantity=1,
                    status="Запущено", launched_by="Admin"))
        session.flush()
        session.add(ProductionOperationRow(id=operation_id, task_id=task_id, position=1, code="VSWR", stage="Контроль",
                    description="Контроль КСВН", seconds_per_unit=1, setup_seconds=1, norm_seconds=2))
        session.commit()
    plan_data = {**plan_data, "status": "qualified", "chains": chains}
    monkeypatch.setattr(bench_api, "vna_plan", lambda *args: deepcopy(plan_data))
    monkeypatch.setattr(bench_api, "_task_etk", lambda *args: (None, {"current_revision": 3}, None))
    monkeypatch.setattr(bench_api, "task_norm", lambda *args: plan_data["profile"]["norm"])
    _, adapters, plan, item, *_ = _measure_adapter_assembly(env, task_id)
    assert [(a["side"], a["order"], a["inventory_number"], a["correction"]) for a in adapters] == [
        ("left", 0, adapters[0]["inventory_number"], True), ("left", 1, adapters[1]["inventory_number"], True),
        ("right", 0, adapters[2]["inventory_number"], True), ("right", 1, adapters[3]["inventory_number"], True)]
    assert {a["inventory_number"] for a in adapters} == {"СИ.050", "СИ.051", "СИ.040", "СИ.041"}
    assert not {str(k) for k in permanent} & {a["instrument_id"] for a in adapters}
    assert "СИ.006 на порту 1" in plan["connection_hint"] and "СИ.007 на порту 2" in plan["connection_hint"]
    # Coordinator (#1112): S2VNA gets a network per port of the corrected adapters only — never СИ.006/007, which sit
    # inside the calibration.
    with env["sessions"]() as session:
        specs = [s["args"]["deembed"] for s in session.scalar(select(VnaSessionRow.steps))
                 if s["op"] == "apply_screen" and (s["args"].get("deembed") or {}).get("ports")]
    assert specs, "the КБ screen carries the S2VNA de-embedding of its stand adapters"
    loaded = {a["instrument_id"] for p in specs[-1]["ports"] for a in p["adapters"]}
    assert loaded == {a["instrument_id"] for a in adapters} and not loaded & {str(k) for k in permanent}
    ids = env["ids"]
    # 10.7: the joint cable–СИ.006 is permanent and not counted; the ACM and the first connection mate its outer end
    assert [matings(env, k) for k in (*permanent, ids["cable1"], ids["cable2"])] == [2, 2, 0, 0]
    assert item["verdict"]["code"] in ("pass", "border")


def _unconfirmed_sma_assembly(env, monkeypatch, norm_id, vswr_max=None):
    """Prod 03.12.2026 (ПЗ-0084): every simple SMA adapter's maker data are unconfirmed (no f_max). The plan goes
    СИ.050/051 (3,5 F–F, with files) + an unconfirmed SMA m–m СИ.054/055 (no file, `norm_id`). → (task id, stand ids,
    port adapter ids, chains). `vswr_max`: another КБ norm (1,5 by default) — the widened U leaves room for a pass."""
    built = _sma_assembly(env, monkeypatch, norm_id, vswr_max=vswr_max)
    return built["task_id"], built["stand"], built["permanent"], built["chains"]


def _sma_assembly(env, monkeypatch, norm_id, *, confirmed=False, vswr_max=None):
    """As `_unconfirmed_sma_assembly`; `confirmed` — СИ.054/055 have confirmed maker data (18 ГГц). The plan is built
    without the band rule (as before it), the bench judges the adapters itself. → its parts and the planner input."""
    from dataclasses import replace

    from app.modules.production.infrastructure import ProductionOperationRow, ProductionTaskRow
    from app.modules.production.vna_planner import RfAsset, plan_connections
    from app.workflows import vna_bench_api as bench_api
    from tests.production.test_vna_planner import asset, fixture, port as plan_port
    from tests.production.test_vna_sessions import session_plan

    permanent = _port_adapters(env)
    ff_details = RfDetails((port(male=False), port(male=False)), "adapter", True, "Паспорт", norm_id="adp1a-35")
    loose_ports = ((RfInterface("SMA", "вилка", "штырь", 50, 18, True, "Паспорт"),) * 2 if confirmed else
                   (RfInterface("SMA", "вилка", "штырь", 50, None, False, ""),) * 2)
    mm_details = (RfDetails(loose_ports, "adapter", True, "Паспорт", 0, norm_id=norm_id) if confirmed
                  else RfDetails(loose_ports, "adapter", False, norm_id=norm_id))
    stand = {number: _stand_card(env, number, "Переходник SMA–SMA S-311", details, thru_file=number in ("СИ.050", "СИ.051"))
             for number, details in (("СИ.050", ff_details), ("СИ.051", ff_details), ("СИ.054", mm_details),
                                     ("СИ.055", mm_details))}
    plan_data, _ = session_plan("acm")
    if vswr_max is not None:
        from tests.production.test_vna_sessions import derive_profile
        plan_data["profile"] = derive_profile(dict(status="ok", bandMhz=[1, 6000], vswrMax=vswr_max), length_m=1,
                                              velocity_factor=.7, max_points=200001, instrument_band_ghz=(.0001, 18))
    vna, cable, _ = fixture()
    cable = replace(cable, rf=replace(cable.rf, interfaces=(plan_port("N", True), plan_port("3.5mm", True))))
    acm = asset("auto_calibration", plan_port("3.5mm", False), plan_port("3.5mm", False))
    assets = [cable, acm]
    for key, number in zip(permanent, ("СИ.006", "СИ.007")):
        assets.append(RfAsset(key, number, RfDetails((plan_port("3.5mm", True), plan_port("3.5mm", False)), "adapter",
                                                     True, "Паспорт", 0), 1, parent_id=vna.id, number=number))
    for number, card_id in stand.items():
        rf = (RfDetails((plan_port("3.5mm", False),) * 2, "adapter", True, "Паспорт", 0) if number in ("СИ.050", "СИ.051")
              else mm_details)
        # The plan is built as if the norm covered the band; the bench judges the norm itself.
        asset_ = RfAsset(card_id, number, rf, 1, number=number, gamma_basis="" if confirmed else "норма")
        if confirmed and number in ("СИ.050", "СИ.051"):
            # as `vna_plan` reads the cards: the thru file 10 МГц – 18 ГГц corrects them, the norm ADP1A is theirs
            asset_ = replace(asset_, rf=replace(rf, norm_id="adp1a-35"), file_band_ghz=(0.01, 18),
                             characterization_file_id=uuid4())
        assets.append(asset_)
    chains = plan_connections(vna, (plan_port("SMA", False), plan_port("SMA", False)), assets, (0.001, 6))
    assert chains["status"] == "qualified" and not chains["problems"], chains
    task_id, operation_id = uuid4(), uuid4()
    with env["sessions"]() as session:
        session.add(ProductionTaskRow(id=task_id, number="VNA-U", source_idempotency_key="vna-u", source_fingerprint="x",
                    version=1, created_at=env["clock"].now, project="Тест", item="КБ", name="Кабель", quantity=1,
                    status="Запущено", launched_by="Admin"))
        session.flush()
        session.add(ProductionOperationRow(id=operation_id, task_id=task_id, position=1, code="VSWR", stage="Контроль",
                    description="Контроль КСВН", seconds_per_unit=1, setup_seconds=1, norm_seconds=2))
        session.commit()
    plan_data = {**plan_data, "status": "qualified", "chains": chains}
    monkeypatch.setattr(bench_api, "vna_plan", lambda *args: deepcopy(plan_data))
    monkeypatch.setattr(bench_api, "_task_etk", lambda *args: (None, {"current_revision": 3}, None))
    monkeypatch.setattr(bench_api, "task_norm", lambda *args: plan_data["profile"]["norm"])
    return dict(task_id=task_id, stand=stand, permanent=permanent, chains=chains, vna=vna, assets=assets,
                plan_data=plan_data)


def test_a_sma_assembly_with_only_unconfirmed_simple_adapters_is_measured_without_their_correction(env, monkeypatch):
    """The unconfirmed SMA adapter is never corrected; its norm (ESCC 3402/003, up to 18 ГГц) widens U in the record."""
    task_id, stand, permanent, chains = _unconfirmed_sma_assembly(env, monkeypatch, "escc-3402-003-sma")
    assert sorted(chains["unconfirmed_adapters"]) == sorted(str(stand[n]) for n in ("СИ.054", "СИ.055"))
    assert any(w.startswith("Переход СИ.054 — данные производителя не подтверждены") for w in chains["warnings"])
    _, adapters, plan, item, _, settings, _ = _measure_adapter_assembly(env, task_id)
    by_number = {a["inventory_number"]: a for a in adapters}
    assert set(by_number) == {"СИ.050", "СИ.051", "СИ.054", "СИ.055"}
    assert by_number["СИ.050"]["correction"] and by_number["СИ.051"]["correction"]
    reason = "данные производителя не подтверждены — неопределённость расширена; предел частоты не указан"
    for number in ("СИ.054", "СИ.055"):
        simple = by_number[number]
        assert not simple["correction"] and simple["gamma_source"] == "норма" and simple["gamma_bound"] > 0
        assert simple["reason"] == reason
    note = f"поправка на переход СИ.054 не внесена: {reason}"
    assert note in settings["adapter_notes"] and note in plan["adapter_note"]
    assert settings["uncertainty_extra"] > 0 and settings["uncertainty_extra_reason"].startswith("U расширена на ±")
    assert "СИ.054 |Γ| ≤" in settings["uncertainty_extra_reason"] and "(норма)" in settings["uncertainty_extra_reason"]
    assert item["verdict"]["code"] in ("pass", "border", "fail") and note in item["verdict"]["reason"]
    assert not {str(k) for k in permanent} & {a["instrument_id"] for a in adapters}


def test_an_unconfirmed_adapter_whose_norm_misses_part_of_the_band_is_refused(env, monkeypatch):
    """Review #1140: a norm of MIL-PRF-55339/55 starts at 0,5 ГГц (and there is no file) — it cannot bound the adapter
    over a band from 1 МГц; the КБ session is refused instead of judging the rest of the band with no basis."""
    task_id, *_ = _unconfirmed_sma_assembly(env, monkeypatch, "mil-55339-55")
    refused = post(env, "/sessions", {"assembly": {"task_id": str(task_id)}}, expect=409)["detail"]
    assert refused["code"] == "adapter_uncharacterized"
    assert refused["message"].startswith(
        "Переход стенда СИ.054: ни файл, ни норма не покрывают полосу изделия 1 МГц–6 ГГц: файла замера нет, норма "
        "MIL-PRF-55339/55 — 0,5–27 ГГц; не покрыто 1 МГц–0,5 ГГц — вклад перехода в КСВН не оценить")


def test_the_plan_gives_the_bench_refusal_for_a_confirmed_mil_55339_adapter(env, monkeypatch):
    """Planner == bench: a CONFIRMED SMA m–m whose norm (MIL-PRF-55339/55) starts at 0,5 ГГц and with no file stays
    uncorrected and unbounded below 0,5 ГГц. The bench refused it while the plan said «готово»; with the shared rule
    (`adapter_band`) the plan refuses with the very text the bench gives, and the bench gives it from the plan."""
    from app.modules.production.vna_planner import plan_connections
    from app.workflows import vna_bench_api as bench_api
    from tests.production.test_vna_planner import port as plan_port

    built = _sma_assembly(env, monkeypatch, "mil-55339-55", confirmed=True)
    assert built["chains"]["status"] == "qualified" and not built["chains"].get("unconfirmed_adapters")
    bench_refusal = post(env, "/sessions", {"assembly": {"task_id": str(built["task_id"])}}, expect=409)["detail"]
    assert bench_refusal["code"] == "adapter_uncharacterized"
    planned = plan_connections(built["vna"], (plan_port("SMA", False), plan_port("SMA", False)), built["assets"],
                               (0.001, 6), band_rule=True)
    assert planned["status"] == "blocked" and planned["problems"][:2] == planned["band_refusals"]
    assert [r.split(":")[0] for r in planned["band_refusals"]] == ["Переход стенда СИ.054", "Переход стенда СИ.055"]
    assert bench_refusal["message"] == planned["band_refusals"][0]
    assert "не покрыто 1 МГц–0,5 ГГц" in bench_refusal["message"]
    # the bench opened from the plan that refuses: the same code, the plan's reasons
    plan_data = {**built["plan_data"], "status": "blocked", "chains": planned}
    monkeypatch.setattr(bench_api, "vna_plan", lambda *args: deepcopy(plan_data))
    refused = post(env, "/sessions", {"assembly": {"task_id": str(built["task_id"])}}, expect=409)["detail"]
    assert refused == dict(refused, code="adapter_uncharacterized", message="; ".join(planned["band_refusals"]))


def test_a_pooled_card_file_neither_corrects_nor_bounds_a_stand_adapter(monkeypatch):
    """The registry binds a file to a card, never to one of its pieces: on a card of 3 pieces the bench takes the file
    neither for the correction nor for the |Γ| bound — with no norm the adapter is refused, naming the card."""
    from datetime import date
    from types import SimpleNamespace

    from app.modules.production.adapter_band import pooled_file_text
    from app.workflows import vna_bench_api as bench_api

    points = grid(dict(start_hz=1e6, stop_hz=6e9, points=201))
    file = SimpleNamespace(id=uuid4(), file_name="Замер ВАЦ S50180, АКМ, 01.12.2026, СИ.060.s2p",
                           content=touchstone(points, [0.05 + 0j] * len(points), [1 + 0j] * len(points)))
    monkeypatch.setattr(bench_api, "_latest_file", lambda _uow, _card_id: file)
    rf = RfDetails((port(), port()), "adapter", False)          # unconfirmed: never corrected, bounded by its file

    def judged(quantity):
        adapter = {}
        card = SimpleNamespace(id=uuid4(), inventory_number="СИ.060", quantity=quantity, name="Переход",
                               doc_designation="")
        bench_api._judge_adapter(None, adapter, card, rf, date(2026, 12, 4), (1e6, 6e9), points, None, "S50180")
        return adapter

    one = judged(1)
    assert not one["correction"] and one["gamma_source"] == "файл" and one["gamma_bound"] > 0
    pooled = judged(3)
    assert not pooled["correction"] and pooled["reason"] == pooled_file_text(3) and pooled["gamma_bound"] is None
    assert "файл карточки на 3 шт. не привязан к экземпляру, норма не назначена; не покрыто 1 МГц–6 ГГц" in (
        bench_api._unbounded_text(pooled))
    # a pooled card WITHOUT a file is not told about a file it does not have
    monkeypatch.setattr(bench_api, "_latest_file", lambda _uow, _card_id: None)
    bare = judged(3)
    assert "не привязан к экземпляру" not in bare["reason"] + bench_api._unbounded_text(bare)


# ---- the REAL КБ plan (`vna_plan`) against the bench, mil-55339 simple adapters in the registry -------------------------


def _thru_file(env, card_id, number, start_hz, day):
    """An ideal-thru «Замер ВАЦ» file of the card from `start_hz` to 18 ГГц, measured on `day`."""
    points = grid(dict(start_hz=start_hz, stop_hz=18e9, points=1601))
    with env["sessions"]() as session:
        session.add(ProductionInstrumentFileRow(
            id=uuid4(), instrument_id=card_id, kind="Прочее", file_name=f"Замер ВАЦ S50180, АКМ, {day:%d.%m.%Y}, {number}.s2p",
            content=touchstone(points, [0j] * len(points), [1 + 0j] * len(points)), uploaded_at=env["clock"].now,
            uploaded_by=session.scalar(select(IdentityUserRow.id))))
        session.commit()


def _real_plan_setup(env, monkeypatch, simple):
    """The registry as `vna_plan` reads it: ACM and cables with f_min, permanent СИ.006/007 (3,5 M–F), СИ.050/051
    (3,5 F–F, valid thru files from 10 МГц, ADP1A norm) and the confirmed SMA m–m `simple` cards — (number, quantity) —
    with the norm MIL-PRF-55339/55 (from 0,5 ГГц). The КБ: SMA розетка on both sides, band 1–3000 МГц. → task id."""
    from dataclasses import replace
    from types import SimpleNamespace

    from app.modules.production.infrastructure import ProductionOperationRow, ProductionTaskRow
    from app.workflows import vna_bench_api as bench_api
    from app.workflows import vna_plan_api
    from app.workflows.coax_vswr_api import CoaxRefs
    from tests.workflows.test_coax_vswr_api import NORM

    with env["sessions"]() as session:
        rf = RfRepository(session)
        for key in ("acm", "cable1", "cable2"):
            current = rf.get(env["ids"][key])
            # the port cables end in 3,5 мм вилка: СИ.006/007 sit on them with their розетка, the plane is their вилка
            ends = (port("N"), port()) if key != "acm" else current.interfaces
            rf.save(env["ids"][key], replace(current, f_min_ghz=0.0, interfaces=ends))
        session.commit()
    precise = RfDetails((port(), port(male=False)), "adapter", True, "Паспорт", 0, norm_id="adp1a-35")
    for number in ("СИ.006", "СИ.007"):
        _stand_card(env, number, "Переход ADP1A-35M-35F", precise, parent=UUID(S2_INSTRUMENT))
    ff = RfDetails((port(male=False), port(male=False)), "adapter", True, "Паспорт", 0, norm_id="adp1a-35")
    for number in ("СИ.050", "СИ.051"):
        _thru_file(env, _stand_card(env, number, "Переход ADP1A-35F-35F", ff), number, 10e6, env["clock"].now)
    sma = RfInterface("SMA", "вилка", "штырь", 50, 18, True, "Паспорт")
    mil = RfDetails((sma, sma), "adapter", True, "Паспорт", 0, norm_id="mil-55339-55")
    cards = {number: _stand_card(env, number, "Переходник SMA–SMA", mil, quantity=quantity) for number, quantity in simple}
    task_id, operation_id = uuid4(), uuid4()
    with env["sessions"]() as session:
        session.add(ProductionTaskRow(id=task_id, number="VNA-R", source_idempotency_key="vna-r", source_fingerprint="x",
                    version=1, created_at=env["clock"].now, project="Тест", item="КБ", name="Кабель", quantity=1,
                    status="Запущено", launched_by="Admin"))
        session.flush()
        session.add(ProductionOperationRow(id=operation_id, task_id=task_id, position=1, code="VSWR", stage="Контроль",
                    description="Контроль КСВН", seconds_per_unit=1, setup_seconds=1, norm_seconds=2))
        session.commit()
    norm = {**NORM, "bandMhz": [1, 3000]}
    rows = tuple({"coaxArticle": article, "coaxType": "SMA female", "Волновое сопротивление, Ом": "50", "Частота до, ГГц": "18"}
                 for article in ("SMA-F-1", "SMA-F-2"))
    coax = SimpleNamespace(name="RG-316", name_key="RG316", aliases=(), params={"velocity_pct": 70, "impedance_ohm": 50})
    for module in (vna_plan_api, bench_api):
        monkeypatch.setattr(module, "_task_etk", lambda *args: ({}, {"current_revision": 3}, None))
        monkeypatch.setattr(module, "task_norm", lambda *args: norm)
    monkeypatch.setattr(vna_plan_api, "coax_config", lambda document: {"sideA": {"article": "SMA-F-1"},
                                                                      "sideB": {"article": "SMA-F-2"}})
    monkeypatch.setattr(vna_plan_api, "cable_card", lambda cards_, name: cards_[0])
    monkeypatch.setattr(CoaxRefs, "get", lambda self: (rows, (coax,), ()))
    return task_id, operation_id, cards


def _real_plan(env, task_id, operation_id):
    from app.workflows.vna_plan_api import vna_plan

    return vna_plan(task_id, operation_id, UUID(S2_INSTRUMENT), None, env["clock"].now, app.state.production_uow_factory,
                    None, None)


def _bench_judges(env, card_id, band_hz=(1e6, 3e9)):
    """What the bench itself says of this card standing first after СИ.050/051 (corrected) — `_judge_adapter`."""
    from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
    from app.shared.clock import SHOP_TZ, as_utc
    from app.workflows import vna_bench_api as bench_api

    with SqlAlchemyProductionUnitOfWork(env["sessions"]) as uow:
        card, rf = bench_api._card(uow, card_id)
        adapter = {}
        points = [band_hz[0] + (band_hz[1] - band_hz[0]) * i / 400 for i in range(401)]
        today = as_utc(env["clock"].now).astimezone(SHOP_TZ).date()
        bench_api._judge_adapter(uow, adapter, card, rf, today, band_hz, points, None, "S50180")
    return adapter, f"Переход стенда {card.inventory_number}: {bench_api._unbounded_text(adapter)}"


@pytest.mark.parametrize("variant", ["no_file", "pooled_file", "expired_file"])
def test_the_real_plan_refuses_a_mil_55339_adapter_with_the_bench_reason(env, monkeypatch, variant):
    """Review of f3f998c: the REAL `vna_plan` over the registry gives the very reason the bench gives for the same КБ."""
    simple = [("СИ.054", 2)] if variant == "pooled_file" else [("СИ.054", 1), ("СИ.055", 1)]
    task_id, operation_id, cards = _real_plan_setup(env, monkeypatch, simple)
    if variant == "pooled_file":
        _thru_file(env, cards["СИ.054"], "СИ.054", 1e6, env["clock"].now)
    if variant == "expired_file":
        for number, card_id in cards.items():   # from 10 МГц: it would correct (held down to 1 МГц) if it still held
            _thru_file(env, card_id, number, 10e6, env["clock"].now - timedelta(days=400))
    plan = _real_plan(env, task_id, operation_id)
    chains = plan["chains"]
    assert plan["status"] == "blocked" and chains["status"] == "blocked", chains
    adapter, bench_text = _bench_judges(env, cards["СИ.054"])
    assert not adapter["correction"] and chains["band_refusals"][0] == bench_text
    if variant == "no_file":
        assert "файла замера нет, норма MIL-PRF-55339/55 — 0,5–27 ГГц; не покрыто 1 МГц–0,5 ГГц" in bench_text
    if variant == "pooled_file":
        assert "файл карточки на 2 шт. не привязан к экземпляру" in bench_text and len(chains["band_refusals"]) == 1
    if variant == "expired_file":
        assert "старше 12 мес." in adapter["reason"] and f"(без поправки: {adapter['reason']})" in bench_text
        assert "не покрыто 1–10 МГц" in bench_text
    refused = post(env, "/sessions", {"assembly": {"task_id": str(task_id)}}, expect=409)["detail"]
    assert refused["code"] == "adapter_uncharacterized" and refused["message"] == "; ".join(chains["band_refusals"])
    assert refused["message"].startswith(bench_text)


def _passed_messages(env):
    from app.modules.production.vswr import VSWR_PASSED_TOPIC
    from app.shared.persistence import OutboxMessageRow

    with env["sessions"]() as session:
        return list(session.scalars(select(OutboxMessageRow).where(OutboxMessageRow.topic == VSWR_PASSED_TOPIC)))


def _measurements(env):
    from app.modules.production.infrastructure import ProductionVswrMeasurementRow

    with env["sessions"]() as session:
        return [(m.attempt, m.verdict, m.verdict_manual, m.verdict_reason, dict(m.file_meta)) for m in session.scalars(
            select(ProductionVswrMeasurementRow).order_by(ProductionVswrMeasurementRow.attempt))]


def _confirm(env, item, reason, client=None, expect=200):
    view = state(env)
    client = client or env["admin"]
    response = client.post(URL + session_path(view, f"/items/{item['id']}/confirm"),
                           json={"version": view["session"]["version"], "reason": reason}, headers=_csrf(client))
    assert response.status_code == expect, response.text
    return response.json()


def _with_loss_norm(monkeypatch):
    """A loss norm (1 дБ) so a good КБ is a full pass: only then `production.vswr_passed` goes to the outbox."""
    from decimal import Decimal

    from app.workflows import vna_bench_api as bench_api
    monkeypatch.setattr(bench_api, "measured_loss_norm", lambda norm, *_args, **_kw: Decimal("1.000"))


def _latest_ready(env, task_id):
    from app.modules.production.vswr import VswrVerdict

    with app.state.production_uow_factory() as uow:
        serial = uow.serials.by_position(task_id, 1)
        latest = uow.vswr.latest_for_serial(serial.id)
        verdicts = uow.vswr.latest_verdicts([serial.id])
        return latest.outcome is VswrVerdict.PASS, verdicts[serial.id]


def test_a_pass_through_an_unconfirmed_adapter_is_held_for_the_controller(env, monkeypatch):
    """СТО ФРАК-002 (#1151): a КБ through a simple adapter without confirmed maker data (plan «Требуется согласование
    метода») — the bench «Годно» is advisory: no `production.vswr_passed` (no auto-acceptance, no passport), the item is
    not ready for acceptance until the ОТК controller confirms it with a reason."""
    from app.modules.production.vswr import VswrVerdict

    task_id, *_ = _unconfirmed_sma_assembly(env, monkeypatch, "escc-3402-003-sma", vswr_max=2.0)
    _with_loss_norm(monkeypatch)
    env["stub"].dut_vswr = 1.0
    _, _, _, item, _, settings, _ = _measure_adapter_assembly(env, task_id)
    verdict = item["verdict"]
    assert verdict["code"] == "pass" and verdict["final"] and verdict["confirmation_needed"], verdict
    assert "СИ.054" in verdict["confirmation_text"] and "Требуется согласование метода" in verdict["confirmation_text"]
    assert settings["automatic_acceptance"] is False
    [(attempt, stored, manual, _, meta)] = _measurements(env)
    assert stored == "pass" and not manual and "СИ.054" in meta["confirmation_required"]
    assert _passed_messages(env) == []
    assert _latest_ready(env, task_id) == (False, VswrVerdict.HELD)   # neither auto-accept nor a box as good


def test_the_controller_confirms_a_held_pass_only_with_a_reason(env, monkeypatch):
    from app.modules.production.vswr import VswrVerdict

    task_id, *_ = _unconfirmed_sma_assembly(env, monkeypatch, "escc-3402-003-sma", vswr_max=2.0)
    _with_loss_norm(monkeypatch)
    env["stub"].dut_vswr = 1.0
    item = _measure_adapter_assembly(env, task_id)[3]
    assert _passed_messages(env) == []
    refused = _confirm(env, item, "   ", expect=422)["detail"]
    assert "Укажите причину" in refused["message"] and len(_measurements(env)) == 1
    done = _confirm(env, item, "Переход СИ.054 проверен по паспорту поставщика")
    confirmed = done["session"]["items"][0]["verdict"]
    assert not confirmed["confirmation_needed"] and confirmed["code"] == "pass"
    assert confirmed["confirmed_by"]["reason"].startswith("Подтверждение контролёра: Переход СИ.054 проверен")
    measurements = _measurements(env)
    assert [(a, v, m) for a, v, m, _, _ in measurements] == [(1, "pass", False), (2, "pass", True)]
    assert measurements[1][4]["confirmation_reason"] == "Переход СИ.054 проверен по паспорту поставщика"
    assert _latest_ready(env, task_id) == (True, VswrVerdict.PASS)
    with env["sessions"]() as session:
        events = list(session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == "production.vswr_pass_confirmed")))
    assert len(events) == 1 and events[0].details["reason"] == "Переход СИ.054 проверен по паспорту поставщика"
    # Only now the outbox carries the pass (auto-acceptance and the passport print of #1095), for the confirmed attempt.
    [message] = _passed_messages(env)
    with app.state.production_uow_factory() as uow:
        latest = uow.vswr.latest_for_serial(uow.serials.by_position(task_id, 1).id)
    assert message.payload["measurement_id"] == str(latest.id) and latest.verdict_manual
    assert _confirm(env, item, "ещё раз", expect=409)["detail"]["code"] == "stale"


@pytest.mark.parametrize("permissions", [{"quality": "view"}, {"production": "edit"}, {}])
def test_only_an_otk_controller_confirms_a_held_pass(env, monkeypatch, permissions):
    task_id, *_ = _unconfirmed_sma_assembly(env, monkeypatch, "escc-3402-003-sma", vswr_max=2.0)
    env["stub"].dut_vswr = 1.0
    item = _measure_adapter_assembly(env, task_id)[3]
    view = state(env)
    monkeypatch.setitem(app.dependency_overrides, authenticated_principal, lambda: Principal(
        actor=Actor(id=uuid4(), name="Наладчик", department="Цех"), email="fitter@example.test",
        roles=frozenset(), permissions=permissions))
    response = env["admin"].post(URL + session_path(view, f"/items/{item['id']}/confirm"),
                                 json={"version": view["session"]["version"], "reason": "годен"},
                                 headers=_csrf(env["admin"]))
    assert response.status_code == 403, response.text
    assert len(_measurements(env)) == 1 and _passed_messages(env) == []


def test_a_fail_through_an_unconfirmed_adapter_flows_as_before(env, monkeypatch):
    task_id, *_ = _unconfirmed_sma_assembly(env, monkeypatch, "escc-3402-003-sma", vswr_max=2.0)
    env["stub"].dut_vswr = 4.0
    item = _measure_adapter_assembly(env, task_id)[3]
    assert item["verdict"]["code"] == "fail" and not item["verdict"]["confirmation_needed"], item["verdict"]
    assert [(v, m) for _, v, m, _, _ in _measurements(env)] == [("fail", False)]
    assert _confirm(env, item, "годен", expect=409)["detail"]["code"] == "not_final"


def test_a_pass_within_norm_plus_u_through_an_unconfirmed_adapter_is_held(env, monkeypatch):
    """2,0 at the 2,0 norm (was «на границе» before 04.12.2026): годно by one measurement — through an unconfirmed
    adapter that pass waits for the controller's confirmation, as every pass does."""
    task_id, *_ = _unconfirmed_sma_assembly(env, monkeypatch, "escc-3402-003-sma", vswr_max=2.0)
    env["stub"].dut_vswr = 2.0
    item = _measure_adapter_assembly(env, task_id)[3]
    assert item["verdict"]["code"] == "pass" and item["verdict"]["confirmation_needed"], item["verdict"]
    assert [(v, m) for _, v, m, _, _ in _measurements(env)] == [("pass", False)]


def test_a_pass_through_confirmed_adapters_is_not_held(env, monkeypatch):
    task_id, *_ = _adapter_assembly(env, monkeypatch)
    _with_loss_norm(monkeypatch)
    item = _measure_adapter_assembly(env, task_id)[3]
    assert item["verdict"]["code"] == "pass" and not item["verdict"]["confirmation_needed"]
    assert item["verdict"]["confirmation_text"] is None
    [(_, _, _, _, meta)] = _measurements(env)
    assert "confirmation_required" not in meta and _latest_ready(env, task_id)[0]
    assert len(_passed_messages(env)) == 1


def test_an_adhoc_sma_assembly_needs_35_ff_first_and_never_offers_sma_ff(env, monkeypatch):
    from app.workflows import vna_bench_api as bench_api

    rows = ({**ADHOC_ROWS[0], "Тип/Серия": "SMA-female"}, {**ADHOC_ROWS[1], "Тип/Серия": "SMA-female"})
    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (rows, (), ()))
    _port_adapters(env)
    ff = RfDetails((port(male=False), port(male=False)), "adapter", True, "Паспорт", norm_id="adp1a-35")
    mm = RfDetails((port(), port()), "adapter", True, "Паспорт", norm_id="adp1a-35")
    sma_ff = RfDetails((RfInterface("SMA", "розетка", "гнездо", 50, 18, True, "Паспорт"),) * 2, "adapter", True, "Паспорт")
    _stand_card(env, "СИ.050", "3,5 мм F-F", ff, thru_file=True)
    _stand_card(env, "СИ.051", "3,5 мм F-F", ff, thru_file=True)
    junk = _stand_card(env, "СИ.099", "SMA f-f", sma_ff, thru_file=True)
    view = calibrate(env)
    target = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150)
    refused = post(env, session_path(view, "/plan"), {"target": target})["refusal"]
    # СИ.050/009 are there, but a female item behind them needs a male-male SMA adapter — none is registered
    assert refused["code"] == "no_adapter" and "простого SMA-перехода" in refused["message"], refused
    mm1 = _stand_card(env, "СИ.040", "SMA m-m", mm, thru_file=True)
    mm2 = _stand_card(env, "СИ.041", "SMA m-m", mm, thru_file=True)
    plan = post(env, session_path(view, "/plan"), {"target": target})
    assert plan["refusal"] is None, plan
    assert [(a["end"], a["number"]) for a in plan["adapters"]] == [
        ("A", "СИ.050"), ("A", "СИ.040"), ("B", "СИ.051"), ("B", "СИ.041")]
    offered = {c["instrument_id"] for side in plan["adapter_choices"].values() for c in side}
    assert str(junk) not in offered and {str(mm1), str(mm2)} <= offered
    # Review: one explicit choice per port applies to the stage offering it (here the SMA stage), the 3,5 F–F stays automatic.
    chosen = post(env, session_path(view, "/plan"), {"target": {**target, "port1": str(mm2)}})
    assert chosen["refusal"] is None, chosen
    assert [(a["end"], a["number"]) for a in chosen["adapters"] if a["end"] == "A"] == [("A", "СИ.050"), ("A", "СИ.041")]
    measure(env, view, target)
    env["stub"].drive()
    assert state(env)["session"]["items"][-1]["verdict"]["code"] == "pass"


def test_an_adhoc_sma_male_assembly_never_mates_the_35_ff_directly(env, monkeypatch):
    """Owner 03.12.2026: SMA never sits on a precision 3,5 мм end — a male SMA item behind СИ.008/009 still needs a
    simple SMA m–f adapter (the wear lands on the cheap adapter)."""
    from app.workflows import vna_bench_api as bench_api

    rows = ({**ADHOC_ROWS[0], "Тип/Серия": "SMA-male"}, {**ADHOC_ROWS[1], "Тип/Серия": "SMA-male"})
    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (rows, (), ()))
    _port_adapters(env)
    ff = RfDetails((port(male=False), port(male=False)), "adapter", True, "Паспорт", norm_id="adp1a-35")
    # m–f adapter (3,5 мм faces as in the sibling test; the bench keys 3,5 мм and SMA as one series)
    mf = RfDetails((port(), port(male=False)), "adapter", True, "Паспорт", norm_id="adp1a-35")
    _stand_card(env, "СИ.050", "3,5 мм F-F", ff, thru_file=True)
    _stand_card(env, "СИ.051", "3,5 мм F-F", ff, thru_file=True)
    _stand_card(env, "СИ.040", "SMA m-f", mf, thru_file=True)
    _stand_card(env, "СИ.041", "SMA m-f", mf, thru_file=True)
    view = calibrate(env)
    target = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150)
    plan = post(env, session_path(view, "/plan"), {"target": target})
    assert plan["refusal"] is None, plan
    assert [(a["end"], a["number"]) for a in plan["adapters"]] == [
        ("A", "СИ.050"), ("A", "СИ.040"), ("B", "СИ.051"), ("B", "СИ.041")]


def test_sma_ff_is_never_a_fixture_for_the_kit_characterization(env):
    sma_ff = RfDetails((RfInterface("SMA", "розетка", "гнездо", 50, 18, True, "Паспорт"),) * 2, "adapter", True, "Паспорт")
    ff35 = RfDetails((port(male=False), port(male=False)), "adapter", True, "Паспорт")
    bad = _stand_card(env, "СИ.098", "SMA f-f", sma_ff)
    good = _stand_card(env, "СИ.097", "3,5 мм F-F", ff35)
    from types import SimpleNamespace

    from app.workflows.vna_bench_api import _fixture_choices
    with env["sessions"]() as session:
        shown = {c["instrument_id"] for c in _fixture_choices(SimpleNamespace(session=session))}
    assert str(good) in shown and str(bad) not in shown


def test_a_long_kb_is_swept_on_its_own_band_with_time_outs_scaled_by_its_points(env, monkeypatch):
    """СТО ред. 3, прил. А.2 (Р-4, owner 03.12.2026): a КБ whose А.2 step needs 9000 points on its ETK band gets a
    9000-point session of its own (more than the full grid's 4001); the lost-answer fence and the agent's limit scale
    by 9000 / 4001 — a long sweep is not reported as a lost answer."""
    from app.modules.production.vna_profiles import derive_profile
    from app.modules.production.vna_session_infrastructure import agent_limit_s, command_timeout

    task_id, _, _, _, plan_data = _adapter_assembly(env, monkeypatch)
    norm = plan_data["profile"]["norm"]

    def kb(top_mhz):   # 10,492 м, k 0,7: Δf ≈ 1 МГц → 9000 points on 1…9000 МГц
        return derive_profile({**norm, "bandMhz": [1, top_mhz]}, length_m=10.492, velocity_factor=.7,
                              max_points=200001, instrument_band_ghz=(.0001, 18))

    plan_data["profile"] = kb(9000)
    view = post(env, "/sessions", {"assembly": {"task_id": str(task_id)}})
    profile = view["session"]["profile"]
    assert (profile["kind"], profile["start_mhz"], profile["stop_mhz"], profile["points"]) == ("assembly", 1.0, 9000.0, 9000)
    with env["sessions"]() as session:
        row = session.scalar(select(VnaSessionRow).where(VnaSessionRow.state.not_in(("aborted", "recorded", "failed"))))
        assert agent_limit_s(row) == 270 and command_timeout(row) == timedelta(seconds=180 * 9000 / 4001)


def test_adhoc_choices_unify_series_case(env, monkeypatch):
    """«FAKRA» и «Fakra» в БД.КОАКС — одна серия в списке выбора; одиночные серии не меняются."""
    from app.workflows import vna_bench_api as bench_api

    rows = [{"coaxArticle": "F-1", "coaxType": "FAKRA"}, {"coaxArticle": "F-2", "coaxType": "Fakra"},
            {"coaxArticle": "F-3", "coaxType": "FAKRA"}, {"coaxArticle": "S-1", "coaxType": "Sma"},
            {"coaxArticle": "S-2", "coaxType": "SMA"}, {"coaxArticle": "M-1", "coaxType": "Mini"}]
    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (rows, (), ()))
    body = env["admin"].get(URL + "/adhoc/choices").json()
    assert {c["article"]: c["series"] for c in body["connectors"]} == {
        "F-1": "FAKRA", "F-2": "FAKRA", "F-3": "FAKRA", "S-1": "SMA", "S-2": "SMA", "M-1": "Mini"}


def test_canonical_series_prefers_most_common_then_uppercase():
    from app.workflows.series_names import canonical_series

    assert canonical_series(["Fakra", "Fakra", "FAKRA"]) == {"Fakra": "Fakra", "FAKRA": "Fakra"}
    assert canonical_series(["Sma", "SMA"]) == {"Sma": "SMA", "SMA": "SMA"}


def test_a_held_pass_in_a_session_calibrated_on_the_si_grid_is_held_too(env, monkeypatch):
    """Review #1161: a КБ measured in a session opened without a КБ (СИ grid «ОТК — переход») through an unconfirmed
    adapter is held the same way — no outbox, not ready."""
    from app.modules.production.vswr import VswrVerdict
    from app.workflows import vna_bench_api as bench_api

    task_id, *_ = _unconfirmed_sma_assembly(env, monkeypatch, "escc-3402-003-sma", vswr_max=2.0)
    _with_loss_norm(monkeypatch)
    planned = bench_api.vna_plan

    def coarse(*args):   # a short КБ: А.2 allows 20 МГц, the grid steps 9,0 МГц
        data = planned(*args)
        return {**data, "profile": {**data["profile"], "target_step_mhz": 20.0}}
    monkeypatch.setattr(bench_api, "vna_plan", coarse)
    env["stub"].dut_vswr = 1.0
    view = _si_grid_session(env)
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    plan = post(env, session_path(view, "/plan"), {"target": target})
    assert plan["refusal"] is None, plan
    measure(env, view, target)
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    assert item["verdict"]["code"] == "pass" and item["verdict"]["confirmation_needed"], item["verdict"]
    assert "СИ.054" in item["verdict"]["confirmation_text"]
    assert _passed_messages(env) == [] and _latest_ready(env, task_id) == (False, VswrVerdict.HELD)


def test_an_admin_confirms_a_held_pass_on_someone_elses_session(env, monkeypatch):
    """Review #1161: the administrator may confirm too (journaled under his name), like he may stop the session."""
    task_id, *_ = _unconfirmed_sma_assembly(env, monkeypatch, "escc-3402-003-sma", vswr_max=2.0)
    _with_loss_norm(monkeypatch)
    env["stub"].dut_vswr = 1.0
    item = _measure_adapter_assembly(env, task_id)[3]
    with env["sessions"]() as session:
        session.scalar(select(VnaSessionRow)).operator_id = uuid4()   # the opener is someone else
        session.commit()
    done = _confirm(env, item, "Переход проверен по паспорту поставщика")
    assert not done["session"]["items"][0]["verdict"]["confirmation_needed"]
    assert len(_passed_messages(env)) == 1 and _latest_ready(env, task_id)[0]


def test_a_re_measure_of_a_held_bench_pass_is_held_again_and_the_old_confirmation_is_refused(env, monkeypatch):
    """A re-measure after a held pass is a new record (held again — the same adapters); confirming the item the
    controller saw before the re-measure is refused as changed (`expected_id`), the new one is confirmed."""
    task_id, *_ = _unconfirmed_sma_assembly(env, monkeypatch, "escc-3402-003-sma", vswr_max=2.0)
    _with_loss_norm(monkeypatch)
    env["stub"].dut_vswr = 1.0
    first = _measure_adapter_assembly(env, task_id)[3]
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    env["stub"].dut_vswr = 1.05
    measure(env, state(env), target)
    env["stub"].drive()
    second = state(env)["session"]["items"][-1]
    assert second["id"] != first["id"] and second["verdict"]["confirmation_needed"], second["verdict"]
    assert [(a, v, m) for a, v, m, _, _ in _measurements(env)] == [(1, "pass", False), (2, "pass", False)]
    stale = _confirm(env, first, "Переход проверен", expect=422)["detail"]
    assert "Замер изделия изменился" in stale["message"] and _passed_messages(env) == []
    _confirm(env, second, "Переход проверен")
    assert len(_passed_messages(env)) == 1


def _unconfirmed_adhoc(env, monkeypatch, dut_vswr=1.2):
    """«Своя сборка» through СИ.031 SMA m–m whose maker data are unconfirmed (no f_max) but has a good file (ideal
    thru, measured yesterday) — planned and corrected, the «Годно» held for the controller."""
    from app.workflows import vna_bench_api as bench_api

    rows = ({**ADHOC_ROWS[0], "Тип/Серия": "SMA-female"}, {**ADHOC_ROWS[1], "Тип/Серия": "SMA-male"})
    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (rows, (), ()))
    adapter = uuid4()
    loose = RfInterface("SMA", "вилка", "штырь", 50, None, False, "")
    with env["sessions"]() as session:
        session.add(ProductionInstrumentRow(id=adapter, version=1, inventory_number="СИ.031", name="Переходник SMA male–SMA male",
                    instrument_type="Оснастка", kind="Принадлежность", status="Действует", serial_number=""))
        session.flush()
        RfRepository(session).save(adapter, RfDetails((loose, loose), "adapter", False, norm_id="escc-3402-003-sma"))
        session.commit()
    view = calibrate(env)
    points = grid(dict(start_hz=10e6, stop_hz=18e9, points=1601))
    with env["sessions"]() as session:
        session.add(ProductionInstrumentFileRow(id=uuid4(), instrument_id=adapter, kind="Прочее",
                    file_name=f"Замер ВАЦ S50180, АКМ, {env['clock'].now.date() - timedelta(days=1):%d.%m.%Y}, СИ.031.s2p",
                    content=touchstone(points, [0j] * len(points), [1 + 0j] * len(points)), uploaded_at=env["clock"].now,
                    uploaded_by=session.scalar(select(VnaSessionRow.operator_id))))
        session.commit()
    target = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150)
    plan = post(env, session_path(view, "/plan"), {"target": target})
    assert plan["refusal"] is None, plan
    env["stub"].dut_vswr = dut_vswr
    measure(env, state(env), target)
    env["stub"].drive()
    return state(env)["session"]["items"][-1]


def _adhoc_passport(env, item):
    return env["admin"].get(URL + session_path(state(env), f"/items/{item['id']}/passport"))


def test_an_adhoc_pass_through_an_unconfirmed_adapter_gets_no_passport_until_the_controller_confirms(env, monkeypatch):
    """Review #1161: «Своя сборка» too — the «Годно» is held, the passport is refused (409) with the reason, the
    controller confirms with a reason (journaled); then the passport carries his confirmation."""
    item = _unconfirmed_adhoc(env, monkeypatch)
    verdict = item["verdict"]
    assert verdict["code"] == "pass" and verdict["final"] and verdict["confirmation_needed"], verdict
    assert "СИ.031" in verdict["confirmation_text"]
    refused = _adhoc_passport(env, item)
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "not_final"
    assert refused.json()["detail"]["message"].startswith("Паспорт — после подтверждения контролёра: замер через переход СИ.031")
    assert _confirm(env, item, "  ", expect=422)["detail"]["message"].startswith("Укажите причину")
    done = _confirm(env, item, "Переход СИ.031 сверен с паспортом")["session"]["items"][-1]["verdict"]
    assert not done["confirmation_needed"] and done["confirmed_by"]["reason"].startswith(
        "Подтверждение контролёра: Переход СИ.031 сверен с паспортом")
    with env["sessions"]() as session:
        [event] = session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == "production.vswr_pass_confirmed")).all()
        stored = session.scalar(select(VnaBenchItemRow).where(VnaBenchItemRow.kind == "adhoc"))
        assert stored.result["confirmation"]["reason"].startswith("Подтверждение контролёра:")
    assert event.details["reason"] == "Переход СИ.031 сверен с паспортом"
    passport = _adhoc_passport(env, item)
    assert passport.status_code == 200, passport.text
    assert passport.json()["verdict"] == "pass"
    # Координатор 17.12.2026: текст подтверждения — внутренняя запись ОТК, на лист паспорта не идёт (как у КБ).
    assert passport.json()["checks"][0]["measurement"]["verdict_reason"] == ""
    assert _confirm(env, item, "ещё раз", expect=409)["detail"]["code"] == "stale"


def test_an_adhoc_fail_through_an_unconfirmed_adapter_is_never_held(env, monkeypatch):
    """Only a pass waits for the controller; a fail is final as before and there is nothing to confirm."""
    item = _unconfirmed_adhoc(env, monkeypatch, dut_vswr=3.0)
    assert item["verdict"]["code"] == "fail" and item["verdict"]["final"] and not item["verdict"]["confirmation_needed"]
    assert _confirm(env, item, "годен", expect=409)["detail"]["code"] == "not_final"
    assert _adhoc_passport(env, item).status_code == 409   # владелец 17.12.2026: паспорт только годной сборке


# ---- the adapter chain is the same as before the display fix (PR «3,5 мм показан как 3,5 мм») ---------------------------
# EXPECTED_CHAINS were captured by running this very registry through `_adapter_chain` of `origin/main` (before the
# `_Face` change) in a throwaway script; they are constants here, not recomputed.

CHAIN_ROWS = (
    {"coaxArticle": "TST-SMA-M", "coaxType": "SMA-male"}, {"coaxArticle": "TST-SMA-F", "coaxType": "SMA-female"},
    {"coaxArticle": "TST-N-M", "coaxType": "N-male"}, {"coaxArticle": "TST-N-F", "coaxType": "N-female"})
CHAIN_SCENARIOS = {
    "sma_on_3_5_plane": (True, "TST-SMA-M", "TST-SMA-F"),
    "n_item_on_3_5_plane": (True, "TST-N-M", "TST-N-F"),
    "item_mates_the_cable": (False, "TST-SMA-M", "TST-SMA-M"),
}
EXPECTED_CHAINS = {
    "sma_on_3_5_plane": dict(chain=[("left", 0, "TST.911", False, "TST.911.s2p"), ("left", 1, "СИ.009", False, None)],
                             refused=True, first="СИ.009"),
    "n_item_on_3_5_plane": dict(chain=[("left", 0, "TST.911", False, "TST.911.s2p"), ("left", 1, "TST.913", False, "TST.913.s2p")],
                                refused=True, first=None),
    "item_mates_the_cable": dict(chain=[], refused=False, first=None),
}


def _chain_registry(env, port_adapters):
    if port_adapters:
        _port_adapters(env)
    faces = {"35ff": ((("3.5mm", False), ("3.5mm", False))), "35ff2": ((("3.5mm", False), ("3.5mm", False))),
             "sma_n": ((("SMA", True), ("N", False))), "sma_ff": ((("SMA", False), ("SMA", False)))}
    for number, key in (("TST.911", "35ff"), ("TST.912", "35ff2"), ("TST.913", "sma_n"), ("TST.914", "sma_ff")):
        details = RfDetails(tuple(port(series, male) for series, male in faces[key]), "adapter", True, "Паспорт",
                            norm_id="adp1a-35" if key.startswith("35") else "")
        _stand_card(env, number, f"Переход {number}", details, thru_file=key != "35ff2")


@pytest.mark.parametrize("scenario", sorted(CHAIN_SCENARIOS))
def test_the_adapter_chain_is_what_origin_main_built_for_the_same_registry(env, scenario):
    from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
    from app.workflows.vna_bench_api import _adapter_chain

    port_adapters, article_a, article_b = CHAIN_SCENARIOS[scenario]
    _chain_registry(env, port_adapters)
    calibrate(env)
    with SqlAlchemyProductionUnitOfWork(env["sessions"]) as uow:
        row = uow.session.scalar(select(VnaSessionRow))
        chain, refusal, first = _adapter_chain(uow, row, [("A", article_a), ("B", article_b)], CHAIN_ROWS)
        numbers = {c.id: c.inventory_number for c in uow.session.scalars(select(ProductionInstrumentRow))}
        names = {f.id: f.file_name for f in uow.session.scalars(select(ProductionInstrumentFileRow))}
        got = dict(
            chain=[(c["side"], c["order"], c["number"], c["reversed"],
                    (names.get(UUID(c["file_id"])) or "").rsplit(", ", 1)[-1] if c["file_id"] else None) for c in chain],
            refused=bool(refusal), first=first["number"] if first else None)
    assert got == EXPECTED_CHAINS[scenario]


def test_a_face_survives_deepcopy_pickle_and_a_json_round_trip():
    import copy
    import json
    import pickle

    from app.workflows.vna_bench_api import _face, _face_text, _mates

    face = _face(port("3.5mm", male=False))
    for clone in (copy.deepcopy(face), copy.copy(face), pickle.loads(pickle.dumps(face))):
        assert clone == face == ("SMA", "розетка") and _face_text(clone) == "3,5 мм розетка"
        assert _mates(clone, _face(port("SMA")))
    assert tuple(json.loads(json.dumps(face))) == ("SMA", "розетка")   # the JSON form is the plain pair


def test_the_article_fallback_never_prints_a_serial_number_or_a_size():
    from app.workflows.vna_bench_api import _adapter_model

    assert _adapter_model("Переход ZZ-0001 ADP1A-35F-35F", "ZZ-0001") == "ADP1A-35F-35F"      # the serial is skipped
    assert _adapter_model("Переход ZZ-0001", "zz-0001") == ""                                    # nothing else → empty
    assert _adapter_model("Переход 2.92mm 3.5mm 6GHz", "") == ""                                    # sizes are not articles
    assert _adapter_model("Переход 2.92mm ADP2-29F") == "ADP2-29F"
    assert _adapter_model("Переход N8B035", "N8B035") == ""
