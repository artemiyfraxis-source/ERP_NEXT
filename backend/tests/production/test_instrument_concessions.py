"""«Допущен с отклонением» (0227, owner 18.11 / 01.12.2026) and the applicability rule: only a clear excess over the
norm + U cuts «Применять до»; a small real excess (≤ +0,10 VSWR) may be admitted by the administrator up to fmax."""

import base64
from dataclasses import replace
from datetime import datetime
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.main import app
from app.modules.production.domain import ProductionValidationError
from app.modules.production.infrastructure import ProductionInstrumentFileRow
from app.modules.production.instrument_characterization import application, characterization, orientation
from app.modules.production.instrument_concessions import VSWR_MARGIN, Concession, bound
from app.modules.production.instrument_norms import loss_uncertainty_for, norm_by_id, uncertainty_for
from app.modules.production.rf_infrastructure import RfDetailsRow
from app.modules.production.rf_interfaces import RfDetails, RfInterface
from app.modules.production.traceability import InstrumentFile, InstrumentFileKind
from app.shared.clock import moscow_now
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow
from app.workflows.instrument_labels import _content
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_instrument_matings import create
from tests.production.test_instruments_api import MASTER_ID

ESCC = "escc-3402-003-sma"  # ESCC 3402/003: VSWR ≤ 1,1 + 0,008·f; loss ≤ 0,02 + 0,06·√f dB, 0–18 GHz
SMA_FF = [{"series": "SMA", "body": "розетка", "center": "гнездо"}, {"series": "SMA", "body": "розетка", "center": "гнездо"}]
ADMIN_ID = uuid4()


def s2p(points, name="Замер ВАЦ S50180, АКМ, 01.12.2026, СИ.034.s2p") -> InstrumentFile:
    """(GHz, VSWR, |S21|) on both ports, as the bench writes it (S50180 header for the VNA uncertainty)."""
    rows = "".join(f"{ghz} {(v - 1) / (v + 1):.6f} 0 {t} 0 {t} 0 {(v - 1) / (v + 1):.6f} 0\n" for ghz, v, t in points)
    content = ("! S2VNA Planar S50180 №123 2026-12-01T12:30:00\n! captured=2026-12-01T12:30:00\n# GHz S MA R 50\n"
               + rows).encode()
    return InstrumentFile(uuid4(), uuid4(), InstrumentFileKind.OTHER, name, len(content), datetime(2026, 12, 1), uuid4(),
                          "Оператор", content)


# СИ.034 (S-322, SMA розетка–розетка), 01.12.2026 at −5 dBm: 1,02 to 1 GHz, 1,06 to 3 GHz, 1,123 at 5,53 GHz (norm
# 1,144 ± 0,021), worst 1,141 at 7,16 GHz, within the norm to 12 GHz, then rising to 1,43 at 18 GHz.
SI034 = [(0.01, 1.01, 0.9999), (1, 1.02, 0.999), (3, 1.06, 0.997), (5.53, 1.123, 0.993), (6.66, 1.13, 0.9904),
         (7.16, 1.141, 0.991), (11.8, 1.18, 0.99), (12, 1.19, 0.989), (13.5, 1.30, 0.98), (18, 1.43, 0.95)]
# A real small excess: above the norm + U from 8 GHz (1,20 vs 1,164), +0,054 at 12 GHz, +0,156 at 18 GHz.
EXCESS = [(0.01, 1.01, 0.999), (1, 1.02, 0.998), (3, 1.05, 0.996), (6, 1.10, 0.994), (8, 1.20, 0.992),
          (12, 1.25, 0.99), (18, 1.40, 0.98)]


def judged(points):
    measured = characterization(s2p(points))
    return measured, application(measured, ("SMA", "SMA"), norm_by_id(ESCC), uncertainty=uncertainty_for("S50180"),
                                 loss_uncertainty=loss_uncertainty_for("S50180"))


def test_si034_points_within_the_uncertainty_do_not_cut_the_applicability():
    measured, usage = judged(SI034)
    # 1,123 at 5,53 GHz is «на границе» (within ±U of 1,144) — before 01.12 it cut the range to 3 GHz.
    assert usage.check.status == "fail"            # the verdict stays as measured: 1,30 at 13,5 GHz is a clear excess
    assert usage.check.excess_ghz == 13.5 and usage.check.within_ghz == 12
    assert usage.limit_ghz == 12 and usage.range_line == "Применять до 12 ГГц"
    border_only = [(ghz, min(v, 1.1 + 0.008 * ghz + 0.005), 0.995) for ghz, v, _ in SI034]
    assert judged(border_only)[1].range_line == "Применять до 18 ГГц"  # ±U alone never cuts the range


def test_bound_admits_a_small_excess_and_ignores_points_above_fmax():
    measured, usage = judged(EXCESS)
    assert usage.range_line == "Применять до 6 ГГц"
    result = bound((measured,), norm_by_id(ESCC), 12, top_ghz=18, applicable_ghz=usage.limit_ghz)
    assert result.allowed and result.worst_vswr == pytest.approx(1.25) and result.worst_vswr_ghz == 12
    assert result.excess == pytest.approx(0.054, abs=1e-4) and result.excess < VSWR_MARGIN and result.excess_ghz == 12
    line = result.concession().line
    assert line.startswith("Допущен к применению до 12 ГГц · КСВН ≤ 1,25 (на 12 ГГц) · потери ≤ ")


def test_bound_refuses_above_the_margin_naming_the_point():
    measured, usage = judged(EXCESS)
    result = bound((measured,), norm_by_id(ESCC), 18, top_ghz=18, applicable_ghz=usage.limit_ghz)
    assert not result.allowed
    assert result.refusal == "На 18 ГГц КСВН 1,4 при норме ≤ 1,244 — превышение 0,156, допускается не больше +0,1"
    with pytest.raises(ProductionValidationError, match="и так соответствует норме до 6 ГГц"):
        bound((measured,), norm_by_id(ESCC), 6, top_ghz=18, applicable_ghz=usage.limit_ghz)
    with pytest.raises(ProductionValidationError, match="Норма СИ не назначена"):
        bound((measured,), None, 12, top_ghz=18, applicable_ghz=None)


def test_concession_moves_the_range_but_keeps_the_verdict():
    _, usage = judged(EXCESS)
    admitted = replace(usage, concession=Concession(12, 1.25, 12, 0.084, 6.66))
    assert admitted.check == usage.check and admitted.check.status == "fail"
    assert admitted.limit_ghz == 12 and [band.stop_ghz for band in admitted.bands] == [1, 3, 6, 12]
    assert admitted.range_line == "Допущен к применению до 12 ГГц · КСВН ≤ 1,25 (на 12 ГГц) · потери ≤ 0,09 дБ (на 6,66 ГГц)"
    assert admitted.concession.label_line == "Допущен до 12 ГГц · КСВН ≤ 1,25 · ≤ 0,09 дБ"


def test_orientation_tells_alike_sides_to_be_marked():
    ff = RfDetails((RfInterface("SMA", "розетка", "гнездо"), RfInterface("SMA", "розетка", "гнездо")), "adapter")
    assert orientation("Переход", "", ff) == ("Сторона 1 (отмечена точкой) → к порту 1 ВАЦ, сторона 2 → к порту 2", True)
    mf = RfDetails((RfInterface("SMA", "вилка", "штырь"), RfInterface("SMA", "розетка", "гнездо")), "adapter")
    assert orientation("Переход", "", mf) == (
        "Сторона 1 (SMA вилка, отмечена точкой) → к порту 1 ВАЦ, сторона 2 (SMA розетка) → к порту 2", False)


# ---- API: rights, grant, label, withdraw, the measurement unchanged ------------------------------------------------

def _admin():
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=ADMIN_ID, name="Васильев А.", department="Руководство"), email="owner@example.test",
        roles=frozenset({"superadmin"}), permissions={})


def _quality():
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=MASTER_ID, name="Контролёр", department="ОТК"), email="qc@example.test",
        roles=frozenset({"tech_lead"}), permissions={"quality": "edit", "production": "edit"})


def _measured_card(client):
    item = create(client, number="СИ.034", name="Переход SMA розетка – SMA розетка S-322", interfaces=SMA_FF)
    factory = app.state.production_uow_factory().session_factory
    with factory.begin() as session:
        session.get(RfDetailsRow, __import__("uuid").UUID(item)).norm_id = ESCC
    file = s2p(EXCESS)
    response = client.post(f"/api/production/instruments/{item}/files", json={
        "kind": "Прочее", "file_name": file.file_name, "content_base64": base64.b64encode(file.content).decode()})
    assert response.status_code == 200, response.text
    return item, factory


def _label(factory, item):
    from uuid import UUID
    from app.modules.production.infrastructure import SqlAlchemyInstrumentRepository
    with factory() as session:
        return _content(SqlAlchemyInstrumentRepository(session).get(UUID(item)), session)


def test_only_the_administrator_grants_and_the_card_shows_the_preview(production_api):
    client, _ = production_api
    item, _ = _measured_card(client)
    _quality()
    state = client.get(f"/api/production/instruments/{item}/concession", params={"fmax_ghz": 12}).json()
    assert state["can_grant"] is False and state["measured"]["range_line"] == "Применять до 6 ГГц"
    assert state["preview"]["allowed"] and state["preview"]["excess_ghz"] == 12
    assert state["orientation_mark"] is True
    refused = client.post(f"/api/production/instruments/{item}/concession", json={"fmax_ghz": 12})
    assert refused.status_code == 403
    assert client.post(f"/api/production/instruments/{item}/concession/withdraw").status_code == 403



def test_the_card_reads_the_label_grid_and_takes_the_newest_measurement_as_reference(production_api):
    """The card's «Применение» table is the label's grid (bands within the range, round limits) with the norm at each
    edge; «Замеры на ВАЦ» list every `.s2p`; the reference is the newest unless one is marked (owner 04.12.2026)."""
    client, _ = production_api
    item, _ = _measured_card(client)
    _quality()
    state = client.get(f"/api/production/instruments/{item}/concession").json()
    assert [(b["stop_ghz"], b["vswr"], b["norm_vswr"]) for b in state["measured"]["bands"]] == [
        (1, 1.05, 1.108), (3, 1.05, 1.124), (6, 1.1, 1.148)]
    assert all(b["loss_db"] is not None for b in state["measured"]["bands"])
    first = state["measured"]["file_id"]
    assert state["measurements"] == [dict(file_id=first, vna="S50180", verdict=None, worst_vswr=None, worst_mhz=None)]
    assert state["reference"] == dict(file_id=first, auto=True)

    newer = s2p(EXCESS, name="Замер ВАЦ S50180, АКМ, 02.12.2026, СИ.034.s2p")
    app.dependency_overrides[moscow_now] = lambda: datetime(2026, 9, 23, 9, 0)
    assert client.post(f"/api/production/instruments/{item}/files", json={
        "kind": "Прочее", "file_name": newer.file_name,
        "content_base64": base64.b64encode(newer.content).decode()}).status_code == 200
    state = client.get(f"/api/production/instruments/{item}/concession").json()
    second = state["measured"]["file_id"]
    assert [m["file_id"] for m in state["measurements"]] == [second, first]
    assert state["reference"] == dict(file_id=second, auto=True)
    assert client.post(f"/api/production/instruments/{item}/files/{first}/reference").status_code == 200
    state = client.get(f"/api/production/instruments/{item}/concession").json()
    assert state["reference"] == dict(file_id=first, auto=False)

def test_grant_withdraw_and_the_measurement_stays_as_measured(production_api):
    client, _ = production_api
    item, factory = _measured_card(client)
    with factory() as session:
        before = [(row.id, row.content) for row in session.scalars(select(ProductionInstrumentFileRow))]
    assert _label(factory, item).value("dates_line").startswith("Контроль: до ")
    _admin()
    too_far = client.post(f"/api/production/instruments/{item}/concession", json={"fmax_ghz": 18})
    assert too_far.status_code == 422 and "На 18 ГГц КСВН 1,4" in too_far.json()["detail"]

    granted = client.post(f"/api/production/instruments/{item}/concession", json={"fmax_ghz": 12})
    assert granted.status_code == 200, granted.text
    active = granted.json()["active"]
    assert active["current"] and active["granted_by"] == "Васильев А." and active["fmax_ghz"] == 12
    assert granted.json()["measured"]["range_line"] == "Применять до 6 ГГц"  # the measurement as judged
    assert active["line"].startswith("Допущен к применению до 12 ГГц · КСВН ≤ 1,25 (на 12 ГГц)")
    label = _label(factory, item)
    assert label.value("dates_line") == "Допущен до 12 ГГц · КСВН ≤ 1,25 · ≤ 0,09 дБ"
    assert "ПОРТ" not in " ".join(label.values.values()).upper()  # the label never names a side or a port
    again = client.post(f"/api/production/instruments/{item}/concession", json={"fmax_ghz": 12})
    assert again.status_code == 422 and "уже есть действующий допуск" in again.json()["detail"]

    withdrawn = client.post(f"/api/production/instruments/{item}/concession/withdraw")
    assert withdrawn.status_code == 200 and withdrawn.json()["active"] is None
    assert withdrawn.json()["measured"]["range_line"] == "Применять до 6 ГГц"
    assert _label(factory, item).value("dates_line").startswith("Контроль: до ")
    with factory() as session:
        assert [(row.id, row.content) for row in session.scalars(select(ProductionInstrumentFileRow))] == before
        events = [row.event_type for row in session.scalars(select(AuditEventRow).order_by(AuditEventRow.occurred_at))]
    assert "production.instrument_concession_granted" in events and "production.instrument_concession_withdrawn" in events


def test_a_newer_measurement_is_judged_on_its_own(production_api):
    client, _ = production_api
    item, factory = _measured_card(client)
    _admin()
    assert client.post(f"/api/production/instruments/{item}/concession", json={"fmax_ghz": 12}).status_code == 200
    newer = s2p(EXCESS, name="Замер ВАЦ S50180, АКМ, 02.12.2026, СИ.034.s2p")
    _quality()
    app.dependency_overrides[moscow_now] = lambda: datetime(2026, 9, 23, 9, 0)  # uploaded a day later
    assert client.post(f"/api/production/instruments/{item}/files", json={
        "kind": "Прочее", "file_name": newer.file_name,
        "content_base64": base64.b64encode(newer.content).decode()}).status_code == 200
    state = client.get(f"/api/production/instruments/{item}/concession").json()
    assert state["active"]["current"] is False and state["measured"]["range_line"] == "Применять до 6 ГГц"


# ---- review of 7ad1e823: composite FK, deletion, empty band, concurrent grant, adapter band ------------------------

def test_deleting_a_measurement_with_a_decision_is_a_clear_422_even_after_withdrawal(production_api):
    client, _ = production_api
    item, factory = _measured_card(client)
    with factory() as session:
        file_id = session.scalar(select(ProductionInstrumentFileRow.id))
    _admin()
    assert client.post(f"/api/production/instruments/{item}/concession", json={"fmax_ghz": 12}).status_code == 200
    for _ in range(2):  # active, then revoked: the decision stays in the records
        _quality()
        refused = client.delete(f"/api/production/instruments/{item}/files/{file_id}")
        # A «Замер ВАЦ» file is a journal record (СТО-002 15.4): refused before the decision check is reached.
        assert refused.status_code == 422 and "запись журнала" in refused.json()["detail"]
        _admin()
        client.post(f"/api/production/instruments/{item}/concession/withdraw")


def test_no_measured_points_inside_the_band_is_refused_up_front():
    measured = characterization(s2p([(5, 1.05, 0.99), (12, 1.25, 0.99), (18, 1.4, 0.98)]))
    with pytest.raises(ProductionValidationError, match="нет измеренных точек"):
        bound((measured,), norm_by_id(ESCC), 1, top_ghz=18, applicable_ghz=0.0)


def test_a_concurrent_second_grant_is_a_409_not_a_500(production_api, monkeypatch):
    from app.workflows import instrument_concessions_api as api
    client, _ = production_api
    item, _ = _measured_card(client)
    _admin()
    monkeypatch.setattr(api, "active_row", lambda session, instrument_id: None)  # both requests saw «no active one»
    assert client.post(f"/api/production/instruments/{item}/concession", json={"fmax_ghz": 12}).status_code == 200
    again = client.post(f"/api/production/instruments/{item}/concession", json={"fmax_ghz": 12})
    assert again.status_code == 409 and "обновите" in again.json()["detail"]


def test_a_concession_cannot_point_at_another_instruments_file(production_api):
    from sqlalchemy.exc import IntegrityError
    from app.modules.production.instrument_concession_infrastructure import InstrumentConcessionRow
    client, _ = production_api
    item, factory = _measured_card(client)
    other = create(client, number="СИ.035", name="Переход SMA розетка – SMA розетка S-323", interfaces=SMA_FF)
    with factory() as session:
        file_id = session.scalar(select(ProductionInstrumentFileRow.id))
        from uuid import UUID
        from sqlalchemy import text
        session.connection().exec_driver_sql("PRAGMA foreign_keys=ON")  # SQLite checks FKs only when asked
        session.add(InstrumentConcessionRow(
            id=uuid4(), instrument_id=UUID(other), file_id=file_id, fmax_ghz=12, worst_vswr=1.25, worst_vswr_ghz=12,
            max_loss_db=0.1, max_loss_ghz=12, granted_at=datetime(2026, 12, 1), granted_by=ADMIN_ID, granted_by_name="А"))
        with pytest.raises(IntegrityError):
            session.flush()


def test_public_passport_and_pdf_carry_the_concession(production_api):
    from uuid import UUID
    from app.modules.production.infrastructure import SqlAlchemyInstrumentRepository
    from app.modules.production.instrument_passport import passport_pdf
    from app.modules.production.instrument_public import public_passport
    from app.modules.production.rf_infrastructure import RfRepository
    from app.workflows.instrument_labels import current_measurement
    client, _ = production_api
    item, factory = _measured_card(client)
    _admin()
    assert client.post(f"/api/production/instruments/{item}/concession", json={"fmax_ghz": 12}).status_code == 200
    with factory() as session:
        card = SqlAlchemyInstrumentRepository(session).get(UUID(item))
        rf = RfRepository(session).get(card.id)
        file_id, measured = current_measurement(session, card.id)
        from app.modules.production.instrument_concession_infrastructure import concession_for
        concession = concession_for(session, card.id, file_id)
        assert concession is not None
        plain = public_passport(card, rf, measured)
        admitted = public_passport(card, rf, measured, concession=concession)
        assert plain.usage.range_line == "Применять до 6 ГГц" and "Допущен" not in plain.usage.range_line
        assert admitted.usage.range_line.startswith("Допущен к применению до 12 ГГц")
        assert admitted.usage.check == plain.usage.check          # the verdict stays as measured
        assert passport_pdf(card, rf, measured, generated=datetime(2026, 12, 2, 9, 0), concession=concession).startswith(b"%PDF")
