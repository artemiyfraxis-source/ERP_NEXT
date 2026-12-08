from dataclasses import asdict, replace
from datetime import datetime
import base64
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.main import app
from app.shared.persistence import AuditEventRow
from app.modules.production.rf_infrastructure import RfRepository
from app.modules.production.infrastructure import ProductionInstrumentFileRow
from app.modules.production.rf_interfaces import propose_details
from app.workflows.coax_vswr_api import CoaxRefs
from app.workflows.rf_interfaces_fill import fill
from app.workflows.vna_plan_api import _available
from tests.production.test_api import MASTER_ID, production_api  # noqa: F401
from tests.production.test_instruments_api import create
from tests.production.test_vna_planner import fixture, one_port_fixture
from tests.workflows.test_coax_vswr_api import NORM, _as, _card, _launch


def _rf_url(item):
    return f"/api/production/instruments/{item['id']}/rf-interfaces"


def test_shared_accessory_availability_ignores_inactive_planar(production_api):
    from datetime import datetime
    from app.modules.production.traceability import InstrumentStatus

    client, _ = production_api
    _as({"quality": "edit", "production": "view"})
    planar = create(client, "СИ.002", name="Planar S50180")
    linked = create(client, "СИ.098", kind="Принадлежность", parent_id=planar["id"], status="Действует")
    shared = create(client, "СИ.099", kind="Принадлежность", parent_id=None, status="Действует")
    response = client.patch(f"/api/production/instruments/{planar['id']}", json={"version": 1, "status": "Не используется"})
    assert response.status_code == 200, response.text
    with app.state.production_uow_factory() as uow:
        registry = {item.id: item for item in uow.instruments.list()}
    now = datetime(2026, 11, 16)
    common = registry[UUID(shared["id"])]
    child = registry[UUID(linked["id"])]
    assert _available(common, registry, now)
    assert not _available(replace(common, status=InstrumentStatus.INACTIVE), registry, now)
    assert not _available(child, registry, now)
    assert not _available(replace(child, parent_id=uuid4()), registry, now)
    assert not _available(replace(child, parent_id=child.id), registry, now)
    parent = registry[UUID(planar["id"])]
    registry[parent.id] = replace(parent, status=InstrumentStatus.ACTIVE)
    assert _available(child, registry, now)


def _confirmed():
    proposal = propose_details("СИ.002", "Planar S50180")
    return asdict(replace(proposal, confirmed=True, max_points=100001,
                         interfaces=tuple(replace(p, f_confirmed=True) for p in proposal.interfaces)))


def test_rf_confirmation_version_and_permissions(production_api):
    client, _ = production_api
    _as({"quality": "edit", "production": "edit"})
    item = create(client, name="Planar S50180", number="СИ.002")
    assert client.get(_rf_url(item)).json()["rf"]["version"] == 0
    payload = _confirmed()
    response = client.put(_rf_url(item), json=payload)
    assert response.status_code == 200, response.text
    assert response.json()["rf"]["confirmed"] and response.json()["rf"]["version"] == 1
    assert client.put(_rf_url(item), json=payload).status_code == 409
    assert client.get(_rf_url(item)).json()["rf"]["version"] == 1
    with app.state.production_uow_factory() as uow:
        assert len(list(uow.session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == "production.rf_interfaces_updated")))) == 1
    _as({"quality": "view", "production": "view"})
    assert client.put(_rf_url(item), json={**payload, "version": 1}).status_code == 403
    assert client.get(_rf_url(item)).status_code == 200


@pytest.mark.parametrize("changes", [
    {"source": " "}, {"interfaces": []}, {"max_points": 1}, {"role": "guess"},
    {"interfaces": [{"series": "N", "body": "розетка", "center": "гнездо"}] * 3},
])
def test_invalid_confirmations_are_rejected(production_api, changes):
    client, _ = production_api
    _as({"quality": "edit", "production": "view"})
    item = create(client)
    response = client.put(_rf_url(item), json={**_confirmed(), **changes})
    assert response.status_code == 422, response.text
    assert client.get(_rf_url(item)).json()["rf"]["version"] == 0


def test_fill_dry_run_apply_and_existing_proposals_are_preserved(production_api):
    client, _ = production_api
    _as({"quality": "edit", "production": "view"})
    item = create(client, number="СИ.002", name="Planar S50180")
    log = []
    with app.state.production_uow_factory() as uow:
        assert fill(uow.session, emit=log.append) == 1
        assert not RfRepository(uow.session).list()
        assert fill(uow.session, apply=True, emit=log.append) == 1
        uow.commit()
    saved = client.get(_rf_url(item)).json()["rf"]
    assert not saved["confirmed"] and not any(p["f_confirmed"] for p in saved["interfaces"])
    with app.state.production_uow_factory() as uow:
        assert fill(uow.session, apply=True, emit=log.append) == 0
        uow.commit()
    assert client.get(_rf_url(item)).json()["rf"] == saved
    payload = {**_confirmed(), "version": saved["version"]}
    assert client.put(_rf_url(item), json=payload).status_code == 200
    with app.state.production_uow_factory() as uow:
        assert fill(uow.session, apply=True, emit=log.append) == 0
    assert client.get(_rf_url(item)).json()["rf"]["confirmed"]


def test_fill_finds_a_renumbered_item_through_its_previous_numbers(production_api):
    """04.12.2026: the owner's list keys the Planar as «СИ.002»; renumbered, it is found through the history seam."""
    client, _ = production_api
    _as({"quality": "edit", "production": "view"})
    item = create(client, number="ИО.001", name="Planar S50180")
    with app.state.production_uow_factory() as uow:
        assert fill(uow.session, emit=lambda line: None) == 0
        history = {UUID(item["id"]): ("СИ.002",)}
        assert fill(uow.session, emit=lambda line: None,
                    previous_numbers=lambda session, card: history.get(card.id, ())) == 1


def _plan_setup(client, monkeypatch, series=None, cables=2, split_adapters=False):
    _as({"quality": "edit", "production": "edit"})
    card = _card({"coaxVswrNorm": NORM}, config={"coax": {"sideA": {"article": "SMA-J-1"}, "sideB": {"article": "SMA-P-2"}}})
    task = _launch(client, card)
    vna, cable, kit = fixture()
    registry_assets = ((vna, "СИ.002"), (cable, "СИ.100"), (kit, "СИ.003"))
    if series:
        vna, cable, adapter, load, kit, acm = one_port_fixture(series, cables=cables)
        registry_assets = ((vna, "СИ.002"), (cable, "СИ.100"), (adapter, "СИ.020"), (load, "СИ.004"), (kit, "СИ.003"), (acm, "СИ.104"))
        if split_adapters:
            registry_assets = tuple((replace(a, quantity=1) if a is adapter else a, n) for a, n in registry_assets)
            registry_assets += ((replace(adapter, quantity=1, id=uuid4()), "СИ.021"),)
    instrument = create(client, number="СИ.002", name="Planar S50180", status="Действует",
                        verification_number="ПВ-2026", verified_at="2026-01-01T00:00:00", verification_due="2027-01-01T00:00:00")
    for rfasset, number in registry_assets:
        item = instrument if rfasset is vna else create(client, number=number, name=rfasset.label,
                    kind="Принадлежность", parent_id=instrument["id"], quantity=rfasset.quantity, status="Действует",
                    verification_number=None, verified_at=None, verification_due=None)
        payload = asdict(replace(rfasset.rf, max_points=100001 if rfasset is vna else None))
        response = client.put(_rf_url(item), json=payload)
        assert response.status_code == 200, response.text
    rows = tuple({"coaxArticle": article, "coaxType": f"{series or 'SMA'} male", "Волновое сопротивление, Ом": "50", "Частота до, ГГц": "18"}
                 for article in ("SMA-J-1", "SMA-P-2"))
    coax_card = SimpleNamespace(name="RG-316", name_key="RG316", aliases=(), params={"velocity_pct": 70, "impedance_ohm": 50})
    monkeypatch.setattr(CoaxRefs, "get", lambda self: (rows, (coax_card,), ()))
    # The exact-card lookup is exercised separately by the references suite; retain the workflow composition here.
    monkeypatch.setattr("app.workflows.vna_plan_api.cable_card", lambda cards, name: cards[0])
    params = dict(task_id=task["id"], operation_id=task["operations"][0]["id"], instrument_id=instrument["id"])
    return params


def test_plan_get_is_read_only_and_validates_task_operation(production_api, monkeypatch):
    client, _ = production_api
    params = _plan_setup(client, monkeypatch)
    with app.state.production_uow_factory() as uow:
        before = list(uow.session.scalars(select(AuditEventRow.id)))
    result = client.get("/api/production/vna-plan", params=params)
    assert result.status_code == 200, result.text
    plan = result.json()
    assert plan["status"] == "ready", plan
    assert plan["profile"]["limit_line"]["vswr_max"] == NORM["vswrMax"]
    assert len(plan["chains"]["measurement_connections"]) == 2
    with app.state.production_uow_factory() as uow:
        assert list(uow.session.scalars(select(AuditEventRow.id))) == before
    for field in params:
        assert client.get("/api/production/vna-plan", params={**params, field: str(uuid4())}).status_code == 404
    _as({})
    assert client.get("/api/production/vna-plan", params=params).status_code == 403


def test_other_vna_can_plan_with_shared_accessories_when_planar_is_inactive(production_api, monkeypatch):
    client, _ = production_api
    params = _plan_setup(client, monkeypatch)
    other = create(client, "СИ.050", name="Другой ВАЦ", status="Действует", verification_number="ПВ-2026",
                   verified_at="2026-01-01T00:00:00", verification_due="2027-01-01T00:00:00")
    rf = client.get(f"/api/production/instruments/{params['instrument_id']}/rf-interfaces").json()["rf"]
    response = client.put(_rf_url(other), json={**rf, "version": 0})
    assert response.status_code == 200, response.text
    response = client.patch(f"/api/production/instruments/{params['instrument_id']}", json={"version": 1, "status": "Не используется"})
    assert response.status_code == 200, response.text
    params["instrument_id"] = other["id"]
    assert client.get("/api/production/vna-plan", params=params).json()["status"] == "blocked"
    for item in client.get("/api/production/instruments").json()["instruments"]:
        if item["kind"] == "Принадлежность":
            response = client.patch(f"/api/production/instruments/{item['id']}", json={"version": item["version"], "parent_id": None})
            assert response.status_code == 200, response.text
    response = client.get("/api/production/vna-plan", params=params)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "ready", response.json()


def test_unknown_acm_and_missing_card_properties_never_claim_ready(production_api, monkeypatch):
    client, _ = production_api
    params = _plan_setup(client, monkeypatch)
    monkeypatch.setattr(CoaxRefs, "get", lambda self: ((), (), ()))
    monkeypatch.setattr("app.workflows.vna_plan_api.cable_card", lambda cards, name: None)
    response = client.get("/api/production/vna-plan", params=params)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["status"] == "blocked" and not result["automatic_acceptance"]
    assert result["profile"]["problems"] and result["chains"]["problems"]


def test_current_customer_norm_overrides_pinned_profile_without_replacing_assembly(production_api, monkeypatch):
    from tests.workflows.test_coax_vswr_customer_api import CUSTOMER_NORM, CUSTOMER, _issue_new_revision
    client, _ = production_api
    params = _plan_setup(client, monkeypatch)
    with app.state.production_uow_factory() as uow:
        task = uow.production.get(UUID(params["task_id"]))
    norm = {**CUSTOMER_NORM, "vswrMax": 1.25, "bandMhz": [1200, 2400],
            "customer": {**CUSTOMER, "vswrMax": 1.25, "fromMhz": 1200, "toMhz": 2400}}
    _issue_new_revision(task.techcard_id, {"coaxVswrNorm": norm})
    result = client.get("/api/production/vna-plan", params=params)
    assert result.status_code == 200, result.text
    profile = result.json()["profile"]
    assert profile["band_mhz"] == [1200, 2400] and profile["limit_line"]["vswr_max"] == 1.25
    assert profile["norm"]["lengthM"] == NORM["lengthM"]
    assert "ревизии 2" in profile["norm"]["basis"]


@pytest.mark.parametrize("cables,content,deembed", [
    (1, b"# GHz S RI R 50\n.001 .1 0 .9 0 .9 0 .1 0\n18 .1 0 .9 0 .9 0 .1 0", True),
    (2, b"# GHz S RI R 50\n.001 .1 0 .9 0 .9 0 .1 0\n18 .1 0 .9 0 .9 0 .1 0", True),
    (1, b"# GHz S RI R 50\n.001 .1 0\n18 .1 0", False),
    (1, b"# GHz S RI R 50\n.001 .1 0 .9 0 .9 0 .1 0\n1 .1 0 .9 0 .9 0 .1 0", False),
])
def test_characterization_file_is_checked_and_one_port_profile_requires_both_orientations(production_api, monkeypatch, cables, content, deembed):
    client, _ = production_api
    params = _plan_setup(client, monkeypatch, series="BNC", cables=cables, split_adapters=True)
    # The file's format is checked here; its validity (12 months / matings / applicability) has its own tests.
    monkeypatch.setattr("app.workflows.vna_plan_api.adapter_file_problem", lambda *args: "")
    for adapter in client.get("/api/production/instruments").json()["instruments"]:
        if adapter["inventory_number"] in ("СИ.020", "СИ.021"):
            response = client.post(f"/api/production/instruments/{adapter['id']}/files", json={
                "kind": "Прочее", "file_name": "Замер ВАЦ, adapter.s2p", "content_base64": base64.b64encode(content).decode()})
            assert response.status_code == 200, response.text
    result = client.get("/api/production/vna-plan", params=params)
    assert result.status_code == 200, result.text
    data = result.json()
    assert data["status"] == "qualified" and not data["automatic_acceptance"]
    assert ("де-эмбеддинг" in data["chains"]["method"]) == deembed
    if cables == 1:
        assert data["profile"]["traces"] == ["S11"]
        assert data["profile"]["required_orientations"] == ["А", "Б"]
        assert data["profile"]["one_attempt"]
        assert all(o["termination"]["load_label"] for o in data["chains"]["orientations"])


@pytest.mark.parametrize("replacement", ["valid", "broken", "narrow", "oversized", "synthetic"])
def test_planner_never_falls_back_to_older_measurement(production_api, monkeypatch, replacement):
    client, _ = production_api
    params = _plan_setup(client, monkeypatch, series="BNC", split_adapters=True)
    monkeypatch.setattr("app.workflows.vna_plan_api.adapter_file_problem", lambda *args: "")   # format only
    valid = b"# GHz S RI R 50\n.001 .1 0 .9 0 .9 0 .1 0\n18 .1 0 .9 0 .9 0 .1 0"
    contents = {"valid": valid, "broken": b"invalid", "narrow": valid.replace(b"18 .1", b"1 .1"),
                "oversized": b"!" + b"x" * (2 * 1024 * 1024) + b"\n" + valid,
                "synthetic": b"! SYNTHETIC OFFLINE DATA - NOT A MEASUREMENT\n" + valid}
    latest_ids = set()
    with app.state.production_uow_factory() as uow:
        for adapter in uow.instruments.list():
            if adapter.inventory_number not in ("СИ.020", "СИ.021"):
                continue
            latest_id = uuid4()
            latest_ids.add(str(latest_id))
            for file_id, filename, day, content in (
                (uuid4(), "Замер ВАЦ старый.s2p", 15, valid),
                (latest_id, "Замер ВАЦ, новый.s2p", 16, contents[replacement]),
                (uuid4(), "datasheet.s2p", 17, valid),
            ):
                uow.session.add(ProductionInstrumentFileRow(id=file_id, instrument_id=adapter.id, kind="Прочее",
                    file_name=filename, content=content, uploaded_at=datetime(2026, 11, day), uploaded_by=MASTER_ID))
        uow.session.commit()
    result = client.get("/api/production/vna-plan", params=params)
    assert result.status_code == 200, result.text
    selected = {entry["file_id"] for entry in result.json()["chains"].get("characterizations", ())}
    assert selected == (latest_ids if replacement == "valid" else set())


def test_owner_confirmed_acm_fill_keeps_unknown_band_explicit(production_api):
    client, _ = production_api
    _as({"quality": "edit", "production": "view"})
    item = create(client, number="СИ.104", name="АКМ ACM2520-111")
    with app.state.production_uow_factory() as uow:
        assert fill(uow.session, apply=True, emit=lambda line: None) == 1
        uow.commit()
    rf = client.get(_rf_url(item)).json()["rf"]
    assert rf["confirmed"] and rf["f_min_ghz"] is None
    assert all(p["series"] == "3.5mm" and p["body"] == "розетка" and not p["f_confirmed"] for p in rf["interfaces"])

def test_selected_analyser_is_checked_on_its_own(production_api, monkeypatch):
    client, _ = production_api
    params = _plan_setup(client, monkeypatch)
    vna = next(i for i in client.get("/api/production/instruments").json()["instruments"] if i["id"] == params["instrument_id"])
    expired = client.patch(f"/api/production/instruments/{vna['id']}", json={
        "version": vna["version"], "verified_at": "2025-01-01T00:00:00", "verification_due": "2025-06-01T00:00:00"})
    assert expired.status_code == 200, expired.text
    plan = client.get("/api/production/vna-plan", params=params).json()
    assert plan["status"] == "qualified" and not plan["automatic_acceptance"]
    assert any("поверки" in problem for problem in plan["chains"]["problems"])
    rf = client.get(_rf_url(vna)).json()
    rf_payload = {key: value for key, value in rf.items() if key != "version"}
    changed = client.put(_rf_url(vna), json={**rf_payload, "role": "adapter", "max_points": None, "version": rf.get("version")})
    if changed.status_code == 200:
        plan = client.get("/api/production/vna-plan", params=params).json()
        assert plan["status"] == "blocked" and not plan["automatic_acceptance"]
        assert any("как ВАЦ" in problem for problem in plan["chains"]["problems"])


def _activated_sma_mf06(client):
    """An activated SMA-MF06 characterization (solt_kit) on a measuring instrument without valid verification."""
    from app.modules.production.rf_infrastructure import RfDetailsRow, RfInterfaceRow
    kit = create(client, "СИ.004", name="SMA-MF06")  # «Поверка не подтверждена», shared (no parent)
    with app.state.production_uow_factory() as uow:
        uow.session.add(RfDetailsRow(instrument_id=UUID(kit["id"]), version=1, role="solt_kit", confirmed=True,
                                     source="Активация ревизий мер", f_min_ghz=0.0, max_points=None,
                                     kit_definition="SMA-MF06-characterized", mating_resource=None, norm_id="",
                                     characterization_generation=1, characterization_hash="0" * 64))
        uow.session.flush()
        for position, (body, center) in enumerate((("вилка", "штырь"), ("розетка", "гнездо")), 1):
            uow.session.add(RfInterfaceRow(instrument_id=UUID(kit["id"]), position=position, series="SMA", body=body,
                                           center=center, impedance_ohm=50, f_max_ghz=18, f_confirmed=True, f_source="тест"))
        uow.session.commit()
    return kit


def test_unused_activated_sma_kit_without_verification_keeps_plan_ready(production_api, monkeypatch):
    client, _ = production_api
    params = _plan_setup(client, monkeypatch)
    _activated_sma_mf06(client)
    plan = client.get("/api/production/vna-plan", params=params).json()
    assert plan["status"] == "ready" and plan["automatic_acceptance"], plan
    assert not any("СИ.004" in problem for problem in plan["chains"]["problems"])


def test_unverified_kit_used_by_the_chain_still_qualifies_the_plan(production_api, monkeypatch):
    client, _ = production_api
    params = _plan_setup(client, monkeypatch)
    _activated_sma_mf06(client)
    used = next(i for i in client.get("/api/production/instruments").json()["instruments"] if i["inventory_number"] == "СИ.003")
    response = client.patch(f"/api/production/instruments/{used['id']}", json={
        "version": used["version"], "kind": "Средство измерений", "status": "Поверка не подтверждена"})
    assert response.status_code == 200, response.text
    plan = client.get("/api/production/vna-plan", params=params).json()
    assert plan["chains"]["calibration_connections"]["kit_id"] == used["id"]
    assert plan["status"] == "qualified" and not plan["automatic_acceptance"]
    problems = plan["chains"]["problems"]
    assert any(problem.startswith("СИ.003 без действующей поверки") for problem in problems)
    assert not any("СИ.004" in problem for problem in problems)


def test_calibration_kits_are_read_from_both_plan_shapes():
    from app.workflows.vna_plan_api import _calibration_kit_ids
    a, b = uuid4(), uuid4()
    assert _calibration_kit_ids(dict(calibration_connections=dict(kit_id=str(a), chains=[]))) == [a]
    assert _calibration_kit_ids(dict(calibration_connections=[dict(kit_id=str(a)), dict(kit_id=str(b)), dict(kit_id=str(a))])) == [a, b]
    assert _calibration_kit_ids(dict(calibration_connections=[])) == []
    assert _calibration_kit_ids({}) == []


def test_permanent_port_adapters_of_the_vna_card_move_the_plane_and_stay_out_of_the_stand_adapters(production_api, monkeypatch):
    client, _ = production_api
    params = _plan_setup(client, monkeypatch)
    # The fixture cable ends in 3.5 mm female; give the ports a 3.5 mm male outer plane through СИ.006/СИ.007.
    for number in ("СИ.006", "СИ.007"):
        item = create(client, number=number, name=f"{number} ADP1A-35M-35F", kind="Принадлежность",
                      parent_id=params["instrument_id"], status="Действует", verification_number=None,
                      verified_at=None, verification_due=None)
        payload = asdict(replace(propose_details(number, "ADP1A-35M-35F"), confirmed=True,
                                 interfaces=tuple(replace(p, f_confirmed=True, f_source="Паспорт") for p in propose_details(number, "ADP1A-35M-35F").interfaces),
                                 source="Паспорт"))
        assert client.put(_rf_url(item), json=payload).status_code == 200
    plan = client.get("/api/production/vna-plan", params=params).json()
    # SMA DUT can no longer mate the precision end directly and the fixture has no СИ.008 + SMA adapter
    assert plan["status"] == "blocked", plan
    for item in client.get("/api/production/instruments").json()["instruments"]:
        if item["inventory_number"] in ("СИ.006", "СИ.007"):
            assert client.patch(f"/api/production/instruments/{item['id']}", json={"version": item["version"], "status": "Не используется"}).status_code == 200
    plan = client.get("/api/production/vna-plan", params=params).json()
    assert plan["status"] == "ready", plan  # retired adapters: the old cable-end behaviour


def test_gamma_basis_of_an_unconfirmed_adapter_needs_the_whole_band():
    """Review #1140: an unconfirmed adapter is planned only when its own file or its norm covers the WHOLE band."""
    from uuid import uuid4

    from app.modules.production.rf_interfaces import RfDetails, RfInterface
    from app.modules.production.vna_planner import RfAsset
    from app.workflows.vna_plan_api import _gamma_basis

    sides = (RfInterface("SMA", "вилка", "штырь", 50, None, False, ""),) * 2
    adapter = RfAsset(uuid4(), "СИ.054", RfDetails(sides, "adapter", False, norm_id="escc-3402-003-sma"))
    assert _gamma_basis(adapter, set(), (0.001, 6)) == "норма"
    assert _gamma_basis(adapter, set(), (0.001, 26.5)) == ""        # the norm stops at 18 ГГц
    assert _gamma_basis(adapter, {adapter.id}, (0.001, 26.5)) == "файл"
    bare = RfAsset(uuid4(), "СИ.030", RfDetails(sides, "adapter", False))
    assert _gamma_basis(bare, set(), (0.001, 6)) == ""


def test_gamma_basis_follows_the_bench_rule_and_never_takes_a_pooled_file():
    """`adapter_band`: file and norm together may bound the band; a pooled card's file is no piece's own."""
    from uuid import uuid4

    from app.modules.production.rf_interfaces import RfDetails, RfInterface
    from app.modules.production.vna_planner import RfAsset
    from app.workflows.vna_plan_api import _gamma_basis

    sides = (RfInterface("SMA", "вилка", "штырь", 50, None, False, ""),) * 2
    mil = RfAsset(uuid4(), "СИ.056", RfDetails(sides, "adapter", False, norm_id="mil-55339-55"), number="СИ.056",
                  file_band_ghz=(0.001, 1))
    assert _gamma_basis(mil, set(), (0.001, 6)) == "файл и норма"          # file below 1 ГГц, norm from 0,5 ГГц
    assert _gamma_basis(replace(mil, file_band_ghz=None), set(), (0.001, 6)) == ""
    own = replace(mil, rf=RfDetails(sides, "adapter", False), file_band_ghz=(0.001, 18))
    assert _gamma_basis(own, set(), (0.001, 6)) == "файл"
    assert _gamma_basis(replace(own, quantity=2), set(), (0.001, 6)) == ""


def test_the_stand_clip_needs_a_loss_norm_at_the_stand_top():
    """Координатор 08.12.2026 (ревью #1261): без таблицы потерь кабеля норма затухания на 18 ГГц не определена — замер до
    предела стенда не планируется (нельзя судить по норме верха полосы 26,5 ГГц); норма заказчика или таблица — можно."""
    from app.workflows.vna_plan_api import STAND_LOSS_UNDEFINED, stand_loss_defined

    curve = {"cable": {"attenuationMax": [[1000, 0.5], [18000, 2.0], [26500, 2.5]]}}
    assert stand_loss_defined(curve, 18000)
    assert not stand_loss_defined({"cable": {"lossDbM": 2.5}}, 18000)
    assert not stand_loss_defined({}, 18000)
    from app.modules.references.coax_vswr import SOURCE_CUSTOMER
    assert stand_loss_defined({"source": SOURCE_CUSTOMER, "customer": {"lossMaxDb": 3.0}}, 18000)
    assert STAND_LOSS_UNDEFINED == "Норма затухания на 18 ГГц не определена — перевыпустите ЭТК изделия"
