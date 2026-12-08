from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.main import app
from app.modules.production.cutting_infrastructure import CuttingGroupRow, CuttingMemberRow
from app.modules.production.domain import link_inputs
from app.modules.references.infrastructure import EquipmentMachineRow, EquipmentModelRow, EquipmentUnitRow
from app.modules.techcards.infrastructure import ProjectTechcardRow
from app.modules.warehouse.devices import PrinterRow, printer_heartbeat
from app.modules.warehouse.label_jobs import LabelAgentRow, LabelJobRow, claim_marking, report_marking, JobFinished, claim
from app.modules.warehouse.marking_profiles import MarkingBatchRow, MarkingBindingRow, MarkingProfileRow
from app.modules.warehouse.marking_render import presets
from app.modules.warehouse.scan_agents import ScanAgentRow
from app.shared.http_auth import authenticated_principal
from app.shared.persistence import AuditEventRow
from tests.production.test_api import production_api, issue_card  # noqa: F401
from tests.production.test_my_readiness import _as_operator, _launch
from tests.production.test_network_execution import _op

BASE = "/api/production/marking"
NOW = datetime(2026, 9, 22, 9)


@pytest.fixture
def marking(production_api):
    client, operator_id = production_api
    principal = app.dependency_overrides[authenticated_principal]()
    app.dependency_overrides[authenticated_principal] = lambda: replace(principal, permissions={**principal.permissions, "print": "edit"})
    factory = app.state.production_uow_factory
    task = _launch(factory, operator_id, "marking", link_inputs((_op(1, "Нарезка"), _op(2, "Маркировка")), {2: ((1, Decimal(1)),)}))
    card = issue_card("591K.3", "КБ1", [("OP-01", "Нарезка", "10", "0"), ("OP-02", "Маркировка", "10", "0")])
    equipment_id, model_id, profile_id = uuid4(), uuid4(), uuid4()
    with factory() as uow:
        stored = uow.session.get(ProjectTechcardRow, card.id)
        document = deepcopy(stored.document)
        document["operations"][0]["fields"] = {"marks": [{"text": "КБ-{№:3}", "qty": "1", "material": "Этикетка"},
            {"text": "АБВ", "qty": "2", "material": "Этикетка"}]}
        stored.document = document
        uow.session.add_all([
            EquipmentModelRow(id=model_id),
            EquipmentUnitRow(id=equipment_id, catalog="ob", model_id=model_id, ob_id=equipment_id),
            EquipmentMachineRow(id=equipment_id, tab="ob", equipment_model_id=model_id, display_text="ZCUT-RT430",
                normalized_search="", source_sheet="", sort_key="", fields={"Инв. номер": "ОБ.101"}),
            MarkingProfileRow(id=profile_id, equipment_id=equipment_id, inventory_number="ОБ.101", name="Флажок",
                version=1, calibrated=True, geometry=presets()[-1][2]),
            ScanAgentRow(machine_id="godex-pc", pc_name="Цех", version="2.11.0", first_seen=NOW, last_seen=NOW),
            PrinterRow(machine_id="godex-pc", name="Godex EZ2350i", driver="Godex", port="USB001", kind="gdi_png",
                present=True, last_seen=NOW),
            MarkingBindingRow(equipment_id=equipment_id, version=1, machine_id="godex-pc", printer="Godex EZ2350i"),
        ])
        uow.commit()
    payload = {"profile_id": str(profile_id), "profile_version": 1,
               "source": {"task_id": str(task.id), "operation_id": str(task.operations[0].id), "version": task.version}}
    return client, factory, payload, task, card, equipment_id, operator_id


def preview(marking, payload=None):
    response = marking[0].post(BASE + "/preview", json=payload or marking[2])
    assert response.status_code == 200, response.text
    return response.json()


def enqueue(marking, key="batch", payload=None):
    body = payload or marking[2]
    shown = preview(marking, body)
    request = {**body, "idempotency_key": key, "manifest_hash": shown["manifest_hash"]}
    response = marking[0].post(BASE + "/batches", json=request)
    assert response.status_code == 200, response.text
    return response.json(), request, shown


def test_preview_enqueue_idempotency_and_exact_png_snapshot(marking):
    client, factory, payload, task, *_ = marking
    batch, request, shown = enqueue(marking)
    assert shown["total"] == 15 and batch["total"] == 15
    assert [row["text"] for row in shown["labels"]] == ["КБ-001", "КБ-002", "КБ-003", "КБ-004", "КБ-005", "АБВ"]
    assert client.post(BASE + "/batches", json=request).json()["id"] == batch["id"]
    assert client.post(BASE + "/batches", json={**request, "reason": "Другое"}).status_code == 409
    with factory() as uow:
        assert len(list(uow.session.scalars(select(MarkingBatchRow)))) == 1
        assert task.id in uow.production.marks_issued([task.id])
        assert len(list(uow.session.scalars(select(LabelJobRow)))) == 15
    token = uuid4()
    job = claim_marking(factory(), machine_id="godex-pc", token_id=token, now=NOW)
    assert job["png_b64"] == shown["labels"][0]["png_b64"]
    assert job["sha256"] == shown["labels"][0]["sha256"]
    assert job["copies"] == 1 and job["printer"] == "Godex EZ2350i"


@pytest.mark.parametrize("change", ["profile", "document", "binding", "task"])
def test_enqueue_rejects_stale_preview_without_partial_jobs(marking, change):
    client, factory, payload, task, card, equipment_id, _ = marking
    shown = preview(marking)
    with factory() as uow:
        if change == "profile":
            uow.session.get(MarkingProfileRow, UUID(payload["profile_id"])).version += 1
        elif change == "document":
            row = uow.session.get(ProjectTechcardRow, card.id)
            doc = deepcopy(row.document)
            doc["operations"][0]["fields"]["marks"][0]["text"] = "NEW-{№:3}"
            row.document = doc
        elif change == "binding":
            uow.session.get(MarkingBindingRow, equipment_id).version += 1
        else:
            from app.modules.production.infrastructure import ProductionTaskRow
            uow.session.get(ProductionTaskRow, task.id).version += 1
        uow.commit()
    response = client.post(BASE + "/batches", json={**payload, "idempotency_key": "stale", "manifest_hash": shown["manifest_hash"]})
    assert response.status_code == 409, response.text
    with factory() as uow:
        assert uow.session.scalar(select(LabelJobRow.id)) is None


def test_uncalibrated_overflow_and_access_are_blocked(marking):
    client, factory, payload, task, card, _equipment_id, _operator = marking
    _as_operator(uuid4())
    assert client.post(BASE + "/preview", json=payload).status_code == 403
    _as_operator(task.operations[0].operator_ids[0])
    assigned = app.dependency_overrides[authenticated_principal]()
    app.dependency_overrides[authenticated_principal] = lambda: replace(assigned, permissions={**assigned.permissions, "print": "edit"})
    with factory() as uow:
        uow.session.get(MarkingProfileRow, UUID(payload["profile_id"])).calibrated = False
        uow.commit()
    assert client.post(BASE + "/preview", json=payload).status_code == 409
    with factory() as uow:
        uow.session.get(MarkingProfileRow, UUID(payload["profile_id"])).calibrated = True
        row = uow.session.get(ProjectTechcardRow, card.id)
        doc = deepcopy(row.document)
        doc["operations"][0]["fields"]["marks"][0]["text"] = "Ж" * 300 + "{№}"
        row.document = doc
        uow.commit()
    assert client.post(BASE + "/preview", json=payload).status_code == 422
    with factory() as uow:
        assert not uow.production.marks_issued([task.id])
        assert uow.session.scalar(select(LabelJobRow.id)) is None


def test_queue_unknown_pauses_only_its_target_and_rejects_wrong_attempts(marking):
    client, factory, *_ = marking
    batch, _, _ = enqueue(marking)
    token = uuid4()
    assert claim_marking(factory(), machine_id="wrong-pc", token_id=token, now=NOW) is None
    job = claim_marking(factory(), machine_id="godex-pc", token_id=token, now=NOW)
    assert claim_marking(factory(), machine_id="godex-pc", token_id=token, now=NOW) is None
    args = dict(machine_id="godex-pc", token_id=token, attempt=job["attempt"], outcome="unknown",
                message="Сбой при передаче", spool_job_id=None, now=NOW)
    with pytest.raises(PermissionError):
        report_marking(factory(), UUID(job["id"]), **{**args, "token_id": uuid4()})
    with pytest.raises(JobFinished):
        report_marking(factory(), UUID(job["id"]), **{**args, "attempt": str(uuid4())})
    report_marking(factory(), UUID(job["id"]), **args)
    report_marking(factory(), UUID(job["id"]), **args)
    assert claim_marking(factory(), machine_id="godex-pc", token_id=token, now=NOW) is None
    status = client.get(BASE + "/batches/" + batch["id"]).json()
    assert status["status"] == "unknown" and status["status_label"] == "Результат неизвестен"
    resolved = client.post(BASE + f"/batches/{batch['id']}/jobs/{job['id']}/resolve",
                           json={"outcome": "spooled", "reason": "Проверено на станке"})
    assert resolved.status_code == 200, resolved.text
    # The agent re-sends its unknown receipt and learns the operator's decision.
    assert report_marking(factory(), UUID(job["id"]), **args) == "spooled"
    next_job = claim_marking(factory(), machine_id="godex-pc", token_id=token, now=NOW)
    assert next_job["id"] == batch["jobs"][1]["id"]


def test_late_receipt_is_shown_to_the_operator_and_keeps_unknown(marking):
    client, factory, *_ = marking
    batch, _, _ = enqueue(marking)
    token = uuid4()
    job = claim_marking(factory(), machine_id="godex-pc", token_id=token, now=NOW)
    late = NOW + timedelta(seconds=121)
    assert report_marking(factory(), UUID(job["id"]), machine_id="godex-pc", token_id=token, attempt=job["attempt"],
                          outcome="spooled", message="Передано принтеру", spool_job_id=7, now=late) == "unknown"
    with factory() as uow:
        row = uow.session.get(LabelJobRow, UUID(job["id"]))
        assert row.status == "unknown" and row.receipt["spool_job_id"] == 7
    status = client.get(BASE + "/batches/" + batch["id"]).json()
    first = status["jobs"][0]
    assert first["status"] == "unknown" and "Агент сообщил позже — Передано принтеру" in first["message"]


def test_expired_marking_is_never_reclaimed_and_legacy_cannot_take_it(marking):
    _, factory, *_ = marking
    enqueue(marking)
    token = uuid4()
    job = claim_marking(factory(), machine_id="godex-pc", token_id=token, now=NOW)
    assert claim_marking(factory(), machine_id="godex-pc", token_id=token, now=NOW + timedelta(seconds=121)) is None
    assert claim(factory(), printer="TSC", host="Склад", now=NOW, token_id=uuid4()) is None
    with factory() as uow:
        assert uow.session.get(LabelJobRow, UUID(job["id"])).status == "unknown"
        assert uow.session.get(LabelAgentRow, 1).printer == "TSC"


def test_missing_printer_stops_claim_and_does_not_refresh_inventory(marking):
    _, factory, *_ = marking
    enqueue(marking)
    printer_heartbeat(factory(), "godex-pc", [], NOW)
    assert claim_marking(factory(), machine_id="godex-pc", token_id=uuid4(), now=NOW) is None


def test_explicit_reprint_keeps_serials_and_records_reason(marking):
    client, factory, *_ = marking
    first, request, _ = enqueue(marking)
    reprint = {**request, "idempotency_key": "repeat", "reprint_of": first["id"], "reason": "Повреждена этикетка"}
    response = client.post(BASE + "/batches", json=reprint)
    assert response.status_code == 200, response.text
    assert response.json()["id"] != first["id"] and response.json()["reprint_of"] == first["id"]
    with factory() as uow:
        batches = list(uow.session.scalars(select(MarkingBatchRow)))
        assert batches[0].manifest["labels"] == batches[1].manifest["labels"]


@pytest.mark.parametrize("excluded_state", ["split", "cancelled"])
def test_group_preserves_member_order_quantities_and_excludes_split(marking, excluded_state):
    client, factory, payload, task, card, _equipment, operator = marking
    second = _launch(factory, operator, "second", link_inputs((_op(1, "Нарезка"), _op(2, "Маркировка")), {2: ((1, Decimal(1)),)}))
    excluded = _launch(factory, operator, "excluded", link_inputs((_op(1, "Нарезка"), _op(2, "Маркировка")), {2: ((1, Decimal(1)),)}))
    group_id = uuid4()
    with factory() as uow:
        document = uow.session.get(ProjectTechcardRow, card.id).document
        uow.session.add(CuttingGroupRow(id=group_id, number="РЗ-ТЕСТ", idempotency_key="group",
            project_key=task.project, site="ЦАР", recipe_key="test", recipe_version=1, recipe={}, version=1,
            state="frozen", joinable=False, created_at=NOW))
        for position, entry, state in [(1, second, "active"), (2, excluded, excluded_state), (3, task, "active")]:
            uow.session.add(CuttingMemberRow(id=uuid4(), group_id=group_id, task_id=entry.id,
                operation_id=entry.operations[0].id, position=position, assembly_quantity=entry.quantity,
                blank_quantity=entry.quantity, row_snapshot={"document": document, "techcard_revision": entry.techcard_revision}, state=state))
        uow.commit()
    result = preview(marking, {**payload, "source": {"group_id": str(group_id), "version": 1}})
    assert result["total"] == 30
    assert result["labels"][0]["text"] == "КБ-006"
    assert [row["task_id"] for row in result["labels"]] == [str(second.id)] * 6 + [str(task.id)] * 6
    assert result["labels"][6]["text"] == "КБ-001"
    assert result["labels"][5]["quantity"] == result["labels"][11]["quantity"] == 10


def test_profile_calibration_permissions_and_geometry_revision(marking):
    client, factory, payload, *_ = marking
    path = BASE + "/profiles/" + payload["profile_id"]
    response = client.put(path, json={"version": 1, "calibrated": True, "geometry": presets()[-1][2]})
    assert response.status_code == 403
    principal = app.dependency_overrides[authenticated_principal]()
    app.dependency_overrides[authenticated_principal] = lambda: replace(principal, permissions={**principal.permissions, "erpref": "edit"})
    response = client.put(path, json={"version": 1, "calibrated": True, "geometry": {**presets()[-1][2], "offset_x_mm": 0.1}})
    assert response.status_code == 200, response.text
    assert response.json()["calibrated"] is False
    sample = client.post(path + "/calibration", json={"version": 2, "print": True, "idempotency_key": "sample"})
    assert sample.status_code == 200, sample.text
    with factory() as uow:
        assert not uow.production.marks_issued([marking[3].id])
        assert len(list(uow.session.scalars(select(LabelJobRow)))) == 1
        assert uow.session.scalar(select(AuditEventRow.id).where(AuditEventRow.event_type == "production.marking_queued"))


def test_cancelled_task_keeps_historical_status_and_unknown_reconciliation(marking):
    client, factory, _payload, task, *_ = marking
    batch, _, _ = enqueue(marking)
    token = uuid4()
    job = claim_marking(factory(), machine_id="godex-pc", token_id=token, now=NOW)
    report_marking(factory(), UUID(job["id"]), machine_id="godex-pc", token_id=token, attempt=job["attempt"],
                   outcome="unknown", message="Проверить", spool_job_id=None, now=NOW)
    with factory() as uow:
        from app.modules.production.infrastructure import ProductionTaskRow
        uow.session.get(ProductionTaskRow, task.id).status = "Отменено"
        uow.commit()
    assert client.get(BASE + "/batches/" + batch["id"]).status_code == 200
    response = client.post(BASE + f"/batches/{batch['id']}/jobs/{job['id']}/resolve",
                           json={"outcome": "failed", "reason": "Проверено"})
    assert response.status_code == 200, response.text


def test_equipment_bootstrap_keeps_stable_uuid_after_inventory_rename(marking):
    client, factory, payload, _task, _card, equipment_id, _operator = marking
    with factory() as uow:
        uow.session.get(MarkingProfileRow, UUID(payload["profile_id"])).equipment_id = None
        uow.commit()
    machine = client.get(BASE + "/machines").json()["machines"][0]
    assert machine["equipment_id"] == str(equipment_id)
    with factory() as uow:
        uow.session.get(EquipmentMachineRow, equipment_id).fields = {"Инв. номер": "ОБ.201"}
        uow.commit()
    machine = client.get(BASE + "/machines").json()["machines"][0]
    assert machine["inventory_number"] == "ОБ.201"
    assert machine["profiles"][0]["equipment_id"] == str(equipment_id)


def test_concurrent_enqueue_and_claim_have_one_winner_and_replay(marking, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    import sqlite3
    from threading import Barrier
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
    from app.workflows.marking_labels import BatchInput, enqueue as enqueue_direct

    _client, factory, payload, *_ = marking
    shown = preview(marking)
    principal = app.dependency_overrides[authenticated_principal]()
    request = BatchInput(**payload, idempotency_key="simultaneous", manifest_hash=shown["manifest_hash"])
    path = tmp_path / "concurrent.db"
    with factory().session_factory.kw["bind"].connect() as connection, sqlite3.connect(path) as target:
        connection.connection.driver_connection.backup(target)
    engine = create_engine(f"sqlite:///{path.as_posix()}", connect_args={"timeout": 15, "check_same_thread": False})
    sessions = sessionmaker(engine, expire_on_commit=False)
    concurrent_factory = lambda: SqlAlchemyProductionUnitOfWork(sessions)
    try:
        barrier = Barrier(2)
        def create():
            barrier.wait()
            return enqueue_direct(request, principal, concurrent_factory, NOW)
        with ThreadPoolExecutor(max_workers=2) as pool:
            a, b = [future.result() for future in [pool.submit(create), pool.submit(create)]]
        assert a["id"] == b["id"]
        barrier = Barrier(2)
        def take():
            barrier.wait()
            return claim_marking(concurrent_factory(), machine_id="godex-pc", token_id=uuid4(), now=NOW)
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = [future.result() for future in [pool.submit(take), pool.submit(take)]]
        assert sum(job is not None for job in outcomes) == 1
        with sessions() as session:
            assert len(list(session.scalars(select(LabelJobRow)))) == 15
    finally:
        engine.dispose()


def test_partial_batch_cannot_be_interrupted_by_new_batch_with_same_timestamp(marking):
    _client, factory, *_ = marking
    first, _, _ = enqueue(marking, "first")
    token = uuid4()
    job = claim_marking(factory(), machine_id="godex-pc", token_id=token, now=NOW)
    report_marking(factory(), UUID(job["id"]), machine_id="godex-pc", token_id=token, attempt=job["attempt"],
                   outcome="spooled", message="", spool_job_id=None, now=NOW)
    second, _, _ = enqueue(marking, "second")
    with factory() as uow:
        for row in uow.session.scalars(select(LabelJobRow).where(LabelJobRow.batch_id == UUID(second["id"]))):
            row.created_at = NOW - timedelta(seconds=1)
        uow.commit()
    following = claim_marking(factory(), machine_id="godex-pc", token_id=token, now=NOW)
    assert following["id"] == first["jobs"][1]["id"]


def test_print_permission_is_required_even_for_an_assigned_operator(marking):
    client, _factory, payload, task, *_ = marking
    _as_operator(task.operations[0].operator_ids[0])
    assert client.post(BASE + "/preview", json=payload).status_code == 403


def test_calibration_preview_can_be_used_before_binding_the_printer(marking):
    client, factory, payload, _task, _card, equipment_id, _operator = marking
    principal = app.dependency_overrides[authenticated_principal]()
    app.dependency_overrides[authenticated_principal] = lambda: replace(principal, permissions={**principal.permissions, "erpref": "edit"})
    with factory() as uow:
        uow.session.delete(uow.session.get(MarkingBindingRow, equipment_id))
        uow.commit()
    path = BASE + "/profiles/" + payload["profile_id"] + "/calibration"
    assert client.post(path, json={"version": 1, "print": False}).status_code == 200
    assert client.post(path, json={"version": 1, "print": True, "idempotency_key": "sample"}).status_code == 409


def test_flag_mark_prints_different_text_on_each_half(marking):
    client, factory, payload, task, card, *_ = marking
    with factory() as uow:
        stored = uow.session.get(ProjectTechcardRow, card.id)
        document = deepcopy(stored.document)
        document["operations"][0]["fields"] = {"marks": [{"text": "X1 | КБ-{№:3}", "qty": "1", "material": "Флажок"},
            {"text": "АБВ", "qty": "1", "material": "Флажок"}]}
        stored.document = document
        uow.commit()
    shown = preview(marking)
    assert [row["halves"] for row in shown["labels"]][:2] == [["X1", "КБ-001"], ["X1", "КБ-002"]]
    assert shown["labels"][-1]["halves"] == ["АБВ", "АБВ"]
    assert shown["labels"][0]["text"] == "X1 | КБ-001"


def test_profile_rename_keeps_calibration_and_is_unique_per_machine(marking):
    client, factory, payload, _task, _card, equipment_id, _ = marking
    principal = app.dependency_overrides[authenticated_principal]()
    app.dependency_overrides[authenticated_principal] = lambda: replace(principal, permissions={**principal.permissions, "erpref": "edit"})
    with factory() as uow:
        uow.session.add(MarkingProfileRow(id=uuid4(), equipment_id=equipment_id, inventory_number="ОБ.101", name="92,5×20",
                                          version=1, calibrated=False, geometry=presets()[-1][2]))
        uow.commit()
    path = BASE + "/profiles/" + payload["profile_id"]
    body = {"version": 1, "calibrated": True, "geometry": presets()[-1][2]}
    for name, error in (("  ", "Укажите название профиля"), ("92,5×20", "уже есть профиль"), ("Я" * 81, "80 знаков")):
        response = client.put(path, json={**body, "name": name})
        assert response.status_code == 422 and error in response.json()["detail"], response.text
    response = client.put(path, json={**body, "name": " Флажок  100×20 "})
    assert response.status_code == 200, response.text
    assert response.json()["name"] == "Флажок 100×20" and response.json()["calibrated"] is True
    assert client.put(path, json={**body, "version": 2}).json()["name"] == "Флажок 100×20"
    with factory() as uow:
        event = uow.session.scalar(select(AuditEventRow).where(AuditEventRow.event_type == "production.marking_profile_saved")
                                   .order_by(AuditEventRow.occurred_at))
        assert event.details["previous_name"] == "Флажок"


def test_profile_save_rejects_reversed_halves_and_a_raced_duplicate_name(marking, monkeypatch):
    client, factory, payload, _task, _card, equipment_id, _ = marking
    principal = app.dependency_overrides[authenticated_principal]()
    app.dependency_overrides[authenticated_principal] = lambda: replace(principal, permissions={**principal.permissions, "erpref": "edit"})
    with factory() as uow:
        uow.session.add(MarkingProfileRow(id=uuid4(), equipment_id=equipment_id, inventory_number="ОБ.101", name="92,5×20",
                                          version=1, calibrated=False, geometry=presets()[-1][2]))
        uow.commit()
    path = BASE + "/profiles/" + payload["profile_id"]
    raw = presets()[-1][2]
    response = client.put(path, json={"version": 1, "calibrated": True, "geometry": {**raw, "zones": list(reversed(raw["zones"]))}})
    assert response.status_code == 422 and "левая половина" in response.json()["detail"]
    # The other session commits the same name after our uniqueness check: the database constraint answers in Russian.
    import app.workflows.marking_labels as marking_labels
    monkeypatch.setattr(marking_labels, "profile_name", lambda _session, _profile, _requested: "92,5×20")
    response = client.put(path, json={"version": 1, "calibrated": True, "geometry": raw, "name": "92,5×20"})
    assert response.status_code == 422 and "уже есть профиль" in response.json()["detail"], response.text
    with factory() as uow:
        assert uow.session.get(MarkingProfileRow, UUID(payload["profile_id"])).name == "Флажок"


def test_new_profile_from_copy_is_uncalibrated_audited_and_unique_per_machine(marking):
    client, factory, payload, _task, _card, equipment_id, _ = marking
    path = f"{BASE}/machines/{equipment_id}/profiles"
    body = {"name": " 100×20 ", "copy_from": payload["profile_id"]}
    # Editing the catalog needs the reference-edit right, like saving a profile.
    assert client.post(path, json=body).status_code == 403
    principal = app.dependency_overrides[authenticated_principal]()
    app.dependency_overrides[authenticated_principal] = lambda: replace(principal, permissions={**principal.permissions, "erpref": "edit"})
    response = client.post(path, json=body)
    assert response.status_code == 200, response.text
    created = response.json()
    assert created["name"] == "100×20" and created["version"] == 1 and created["calibrated"] is False
    assert created["equipment_id"] == str(equipment_id) and created["geometry"] == presets()[-1][2] and created["geometry"]["peel"] is True
    with factory() as uow:
        row = uow.session.get(MarkingProfileRow, UUID(created["id"]))
        assert row.inventory_number == "ОБ.101" and row.calibrated is False
        assert uow.session.get(MarkingProfileRow, UUID(payload["profile_id"])).calibrated is True
        event = uow.session.scalar(select(AuditEventRow).where(AuditEventRow.event_type == "production.marking_profile_created"))
        assert event.details["name"] == "100×20" and event.details["copy_from"] == payload["profile_id"]
    machine = next(item for item in client.get(BASE + "/machines").json()["machines"] if item["equipment_id"] == str(equipment_id))
    assert created in machine["profiles"]
    clash = client.post(path, json={"name": "100×20", "geometry": presets()[-1][2]})
    assert clash.status_code == 409 and "уже есть профиль" in clash.json()["detail"]
    assert client.post(path, json={"name": "ЖУК"}).status_code == 422
    assert client.post(f"{BASE}/machines/{uuid4()}/profiles", json=body).status_code == 404


def test_new_profile_on_another_machine_starts_uncalibrated_from_zero_offsets_and_only_for_marking(marking):
    client, factory, payload, _task, _card, ob101, _ = marking
    principal = app.dependency_overrides[authenticated_principal]()
    app.dependency_overrides[authenticated_principal] = lambda: replace(principal, permissions={**principal.permissions, "erpref": "edit"})
    wrap, crimper, model = uuid4(), uuid4(), uuid4()
    shifted = {**presets()[-1][2], "offset_x_mm": 1.5, "offset_y_mm": -0.5}
    with factory() as uow:
        source = uow.session.get(MarkingProfileRow, UUID(payload["profile_id"]))
        source.geometry = shifted
        uow.session.add_all([EquipmentModelRow(id=model)] + [row for unit, name, inventory in
            ((wrap, "ZCUT-RT660", "ОБ.102"), (crimper, "Пресс", "ОБ.099")) for row in (
            EquipmentUnitRow(id=unit, catalog="ob", model_id=model, ob_id=unit),
            EquipmentMachineRow(id=unit, tab="ob", equipment_model_id=model, display_text=name, normalized_search="",
                                source_sheet="", sort_key="", fields={"Инв. номер": inventory}))])
        uow.session.add(MarkingBindingRow(equipment_id=wrap, version=1, machine_id="godex-pc", printer="Godex EZ2350i"))
        uow.commit()
    body = {"name": "100×20", "copy_from": payload["profile_id"]}
    # A crimper is not a marking machine: no profile, no bound printer.
    refused = client.post(f"{BASE}/machines/{crimper}/profiles", json=body)
    assert refused.status_code == 422 and "не станок маркировки" in refused.text
    created = client.post(f"{BASE}/machines/{wrap}/profiles", json=body)
    assert created.status_code == 200, created.text
    geometry = created.json()["geometry"]
    # The other printer's calibration offsets are not carried over; the layout is.
    assert geometry["offset_x_mm"] == 0 and geometry["offset_y_mm"] == 0 and geometry["zones"] == shifted["zones"]
    assert created.json()["calibrated"] is False
    # Same machine: its own printer, the offsets stay.
    same = client.post(f"{BASE}/machines/{ob101}/profiles", json={"name": "Копия", "copy_from": payload["profile_id"]})
    assert same.status_code == 200 and same.json()["geometry"]["offset_x_mm"] == 1.5


def test_a_zone_flush_with_the_edge_fits_despite_float_rounding():
    from app.modules.warehouse.marking_render import Geometry
    Geometry.model_validate({**presets()[0][2], "width_mm": 149.7, "zones": [{"x": 139.4, "y": 1, "width": 10.3, "height": 13}],
                             "blank_zones": []})


def test_new_profile_geometry_overrides_the_copy_and_is_validated(marking):
    client, factory, payload, _task, _card, equipment_id, _ = marking
    principal = app.dependency_overrides[authenticated_principal]()
    app.dependency_overrides[authenticated_principal] = lambda: replace(principal, permissions={**principal.permissions, "erpref": "edit"})
    path = f"{BASE}/machines/{equipment_id}/profiles"
    # 30 mm wide: the Godex queue of the fixture prints 30 − 4,32 mm, the 10 mm ОБ.102 presets would not fit it.
    raw = {key: value for key, value in {**presets()[0][2], "width_mm": 30, "zones": [{"x": 1, "y": 1, "width": 20, "height": 13}], "blank_zones": [{"x": 0, "y": 15, "width": 30, "height": 45}]}.items() if key != "peel"}
    response = client.post(path, json={"name": "30×60", "copy_from": payload["profile_id"], "geometry": raw})
    assert response.status_code == 200, response.text
    assert response.json()["geometry"]["width_mm"] == 30 and response.json()["geometry"]["peel"] is True and response.json()["calibrated"] is False
    bad = {**raw, "zones": [{"x": 1, "y": 1, "width": 50, "height": 13}]}
    assert client.post(path, json={"name": "Кривой", "geometry": bad}).status_code == 422


def test_preview_does_not_issue_serials_only_the_batch_does(marking):
    """Owner 20.11: «предпросмотр маркировки не должен выдавать серийные номера» — a preview (plain and «оставшиеся»)
    records nothing; the enqueue that persists the batch issues the numbers, and the manifest matches the preview."""
    client, factory, payload, task, *_ = marking
    shown = preview(marking)
    assert [row["text"] for row in shown["labels"]][:2] == ["КБ-001", "КБ-002"]
    preview(marking, {**payload, "remaining": True})
    with factory() as uow:
        assert task.id not in uow.production.marks_issued([task.id])
        assert not uow.session.scalars(select(AuditEventRow).where(
            AuditEventRow.aggregate_id == task.id, AuditEventRow.event_type == "production.marks_issued")).all()
        assert not uow.session.scalars(select(MarkingBatchRow)).all()
    batch, _request, again = enqueue(marking)
    assert again["manifest_hash"] == shown["manifest_hash"] and batch["total"] == shown["total"]
    with factory() as uow:
        assert task.id in uow.production.marks_issued([task.id])


# --- Пульт маркировки (plan 21.11): «Пробная» на задании, размер этикетки из ЭТК, причина отклонения ---------------

MISMATCH = "Размер этикетки не как в ЭТК — укажите причину"


def progress_of(marking):
    return {"task_id": marking[2]["source"]["task_id"], "operation_id": marking[2]["source"]["operation_id"]}


def set_material(marking, material):
    """Every mark of the fixture ETK on this material (the profile is the ОБ.101 flag 92,5×20)."""
    factory, card = marking[1], marking[4]
    with factory() as uow:
        row = uow.session.get(ProjectTechcardRow, card.id)
        document = deepcopy(row.document)
        for mark in document["operations"][0]["fields"]["marks"]:
            mark["material"] = material
        row.document = document
        uow.commit()


def audit_events(factory, kind):
    with factory() as uow:
        return [dict(row.details) for row in uow.session.scalars(
            select(AuditEventRow).where(AuditEventRow.event_type == f"production.marking_{kind}"))]


def test_trial_is_a_real_one_label_batch_that_spends_the_first_remaining_serial(marking):
    client, factory, payload, task, *_ = marking
    trial = {**payload, "limit": 1, "remaining": True}
    shown = preview(marking, trial)
    assert [(row["text"], row["serial"], row["quantity"]) for row in shown["labels"]] == [("КБ-001", 1, 1)]
    assert shown["total"] == 1
    with factory() as uow:
        assert task.id not in uow.production.marks_issued([task.id])  # the trial preview issues nothing either
    batch, request, _shown = enqueue(marking, key="trial", payload=trial)
    assert batch["total"] == 1 and batch["reason"] == "Пробная печать"
    assert [job["serial"] for job in batch["jobs"]] == [1]
    with factory() as uow:
        assert task.id in uow.production.marks_issued([task.id])
    # The same request replays the same batch; the trial label counts as printed.
    assert client.post(BASE + "/batches", json=request).json()["id"] == batch["id"]
    progress = client.get(BASE + "/progress", params=progress_of(marking)).json()
    row = progress["rows"][0]
    assert (row["printed"], row["printed_serials"], row["remaining_labels"]) == (1, [1], 3 * task.quantity - 1)
    # The next trial takes the next remaining label, the rest prints everything but the trial label.
    assert preview(marking, trial)["labels"][0]["text"] == "КБ-002"
    rest = preview(marking, {**payload, "remaining": True})
    assert rest["total"] == preview(marking)["total"] - 1 and rest["labels"][0]["text"] == "КБ-002"


def test_limit_cuts_label_pieces_and_a_trial_keeps_the_operator_reason(marking):
    client, _factory, payload, _task, *_ = marking
    six = preview(marking, {**payload, "limit": 6, "remaining": True})
    assert [(row["text"], row["quantity"]) for row in six["labels"]] == [
        ("КБ-001", 1), ("КБ-002", 1), ("КБ-003", 1), ("КБ-004", 1), ("КБ-005", 1), ("АБВ", 1)]
    assert six["total"] == 6
    trial = {**payload, "limit": 1, "remaining": True}
    response = client.post(BASE + "/batches", json={**trial, "idempotency_key": "trial-reason", "reason": "  проверка  ",
                                                     "manifest_hash": preview(marking, trial)["manifest_hash"]})
    assert response.status_code == 200 and response.json()["reason"] == "Пробная печать · проверка", response.text
    two, _request, _shown = enqueue(marking, key="two", payload={**payload, "limit": 2, "remaining": True})
    assert two["reason"] == "" and [job["text"] for job in two["jobs"]] == ["КБ-002", "КБ-003"]


@pytest.mark.parametrize("extra", [{"limit": 0}, {"limit": 501}, {"limit": 1.5}, {"limit": 1, "remaining": False}])
def test_limit_is_one_to_five_hundred_remaining_labels(marking, extra):
    """Without «оставшиеся» a limited print could repeat an already printed serial as «Пробная печать»."""
    response = marking[0].post(BASE + "/preview", json={**marking[2], "remaining": True, **extra})
    assert response.status_code == 422, response.text
    batch = {**marking[2], "remaining": True, **extra, "idempotency_key": "limit", "manifest_hash": "0" * 64}
    assert marking[0].post(BASE + "/batches", json=batch).status_code == 422


def test_a_trial_is_never_a_reprint(marking):
    client = marking[0]
    first, request, _ = enqueue(marking)
    response = client.post(BASE + "/batches", json={**request, "idempotency_key": "rp", "reprint_of": first["id"],
                                                     "reason": "Брак", "limit": 1, "remaining": True})
    assert response.status_code == 422, response.text


def test_a_trial_in_a_group_issues_serials_only_for_the_printed_task(marking):
    from tests.workflows.test_marking_outside import make_group

    _client, factory, payload, task, *_ = marking
    group_id, tasks = make_group(marking, "second")
    trial = {**payload, "source": {"group_id": group_id, "version": 1}, "limit": 1, "remaining": True}
    batch, _request, shown = enqueue(marking, key="group-trial", payload=trial)
    assert batch["total"] == 1 and shown["labels"][0]["task_id"] == str(task.id)
    with factory() as uow:
        assert set(uow.production.marks_issued([item.id for item in tasks])) == {task.id}


def test_released_serials_refuse_a_trial_too(marking, monkeypatch):
    import app.workflows.marking_labels as workflow

    client, factory, payload, *_ = marking
    monkeypatch.setattr(workflow, "issue_mark_serials_in", lambda *args, **kwargs: None)
    trial = {**payload, "limit": 1, "remaining": True}
    for path, body in (("/preview", trial), ("/batches", {**trial, "idempotency_key": "released", "manifest_hash": "0" * 64})):
        response = client.post(BASE + path, json=body)
        assert response.status_code == 422 and "освобождены" in response.json()["detail"], response.text
    with factory() as uow:
        assert uow.session.scalar(select(LabelJobRow.id)) is None


def test_label_size_off_the_etk_needs_a_reason_and_is_journaled(marking):
    client, factory, payload, task, *_ = marking
    set_material(marking, "Этикетка 25×9 мм")
    shown = preview(marking)
    assert shown["etk_size"] == {"width_mm": 25.0, "height_mm": 9.0, "material": "Этикетка 25×9 мм"}
    assert shown["profile_matches"] is False
    request = {**payload, "idempotency_key": "size", "manifest_hash": shown["manifest_hash"]}
    refused = client.post(BASE + "/batches", json={**request, "reason": "   "})
    assert refused.status_code == 422 and refused.json()["detail"] == MISMATCH, refused.text
    with factory() as uow:
        assert uow.session.scalar(select(LabelJobRow.id)) is None
        assert task.id not in uow.production.marks_issued([task.id])
    # A trial on the deviating profile asks the same reason and keeps it after «Пробная печать».
    trial = {**payload, "limit": 1, "remaining": True}
    trial_hash = preview(marking, trial)["manifest_hash"]
    no_reason = client.post(BASE + "/batches", json={**trial, "idempotency_key": "t", "manifest_hash": trial_hash})
    assert no_reason.status_code == 422 and no_reason.json()["detail"] == MISMATCH
    with_reason = client.post(BASE + "/batches", json={**trial, "idempotency_key": "t2", "manifest_hash": trial_hash,
                                                        "reason": "Нет ленты"})
    assert with_reason.status_code == 200 and with_reason.json()["reason"] == "Пробная печать · Нет ленты"
    accepted = client.post(BASE + "/batches", json={**request, "idempotency_key": "size-2", "reason": "Нет ленты 25×9"})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["reason"] == "Нет ленты 25×9"
    events = {event["batch_id"]: event for event in audit_events(factory, "size_deviation")}
    assert set(events) == {with_reason.json()["id"], accepted.json()["id"]}
    event = events[accepted.json()["id"]]
    assert event["reason"] == "Нет ленты 25×9" and events[with_reason.json()["id"]]["reason"] == "Нет ленты"
    assert event["etk_size"] == {"width_mm": 25.0, "height_mm": 9.0, "material": "Этикетка 25×9 мм"}
    assert (event["profile"]["width_mm"], event["profile"]["height_mm"]) == (92.5, 20)


@pytest.mark.parametrize("material, size", [
    ("Флажок 92,5×20 мм", {"width_mm": 92.5, "height_mm": 20.0}),
    ("Флажок 20 x 92.5мм", {"width_mm": 20.0, "height_mm": 92.5}),  # the other orientation, Latin x
    ("Флажок 93х19,6 мм", {"width_mm": 93.0, "height_mm": 19.6}),  # Cyrillic х, inside ±0,5 мм
    ("Этикетка", None),
    ("Лента Vell VL-S641, 18 мм", None),
])
def test_matching_or_unknown_etk_size_needs_no_reason(marking, material, size):
    set_material(marking, material)
    shown = preview(marking)
    assert shown["etk_size"] == (None if size is None else {**size, "material": material})
    assert shown["profile_matches"] is True
    batch, _request, _shown = enqueue(marking, key="no-reason")
    assert batch["reason"] == ""
    assert audit_events(marking[1], "size_deviation") == []


def test_a_reprint_of_a_deviating_batch_asks_only_its_own_reason(marking):
    from tests.workflows.test_marking_control import spool_all

    client, factory, payload, *_ = marking
    set_material(marking, "Этикетка 25×9 мм")
    shown = preview(marking)
    first = client.post(BASE + "/batches", json={**payload, "idempotency_key": "dev", "manifest_hash": shown["manifest_hash"],
                                                 "reason": "Нет ленты"})
    assert first.status_code == 200, first.text
    spool_all(factory, uuid4())
    again = client.post(BASE + f"/batches/{first.json()['id']}/reprint",
                        json={"sequences": [1], "reason": "Смялась", "idempotency_key": "dev-rp"})
    assert again.status_code == 200 and again.json()["reason"] == "Смялась", again.text
    whole = client.post(BASE + "/batches", json={**payload, "idempotency_key": "dev-rp2", "manifest_hash": shown["manifest_hash"],
                                                 "reprint_of": first.json()["id"], "reason": "Повтор"})
    assert whole.status_code == 200, whole.text
    assert len(audit_events(factory, "size_deviation")) == 1


def test_a_trial_reason_fits_the_stored_reason_and_says_its_real_limit(marking):
    client, _factory, payload, *_ = marking
    trial = {**payload, "limit": 1, "remaining": True, "idempotency_key": "long", "manifest_hash": "0" * 64}
    response = client.post(BASE + "/batches", json={**trial, "reason": "а" * 984})
    assert response.status_code == 422 and "983" in response.text, response.text
    shown = preview(marking, {**payload, "limit": 1, "remaining": True})
    fits = client.post(BASE + "/batches", json={**trial, "reason": "а" * 983, "manifest_hash": shown["manifest_hash"]})
    assert fits.status_code == 200 and len(fits.json()["reason"]) == 1000, fits.text


def test_print_errors_reach_the_operator_in_words_and_calibration_date_follows_the_save(marking):
    from app.workflows.marking_labels import UNKNOWN_PRINT_ERROR, operator_print_error
    raw = 'Исключение при вызове "Print" с "5" аргументами: "Raster ink outside printable bounds: принтер печатает по ширине 3,0–97,0 мм, краска по ширине 1,2–99,4 мм"'
    assert operator_print_error(raw) == "Надпись выходит за край печати: принтер печатает по ширине 3,0–97,0 мм, текст до 99,4 мм — уменьшите зону текста в «Наладке»"
    assert operator_print_error("Raster ink outside printable bounds") == "Надпись выходит за край печати — уменьшите зону текста в «Наладке»"
    assert operator_print_error("Printer not found: Godex") == "Принтер не найден или выключен — проверьте питание и кабель"
    assert operator_print_error("Paper out") == "В принтере закончились этикетки — вставьте рулон"
    assert operator_print_error("Peel sensor failed") .startswith("Этикетка не отделилась")
    assert operator_print_error("Driver substituted physical media or printable bounds").startswith("Драйвер принтера не принял размер")
    assert operator_print_error("Request timed out").startswith("Принтер не ответил")
    assert operator_print_error('Исключение при вызове "Print" с "5" аргументами: "Принтер занят"') == "Принтер занят"
    assert operator_print_error("0xC0000142 spooler") == UNKNOWN_PRINT_ERROR
    assert operator_print_error("") == ""

    client, *_ , = marking[:1]
    path = BASE + "/profiles/" + marking[2]["profile_id"]
    principal = app.dependency_overrides[authenticated_principal]()
    app.dependency_overrides[authenticated_principal] = lambda: replace(principal, permissions={**principal.permissions, "erpref": "edit"})
    row = [item for machine in client.get(BASE + "/machines").json()["machines"] for item in machine["profiles"] if item["id"] == marking[2]["profile_id"]][0]
    assert row["calibrated"] is True and row["calibrated_at"] is None  # seeded calibrated, nothing journaled
    saved = client.put(path, json={"version": 1, "calibrated": True, "geometry": presets()[-1][2], "name": "Новое имя"}).json()
    assert saved["calibrated"] is True and saved["calibrated_at"] is None  # calibrated before the journal: date unknown
    again = client.put(path, json={"version": 2, "calibrated": True, "geometry": presets()[-1][2], "name": "Ещё имя",
                                   "calibration_checked": True}).json()
    assert again["calibrated_at"]  # the ruler check dates it
    renamed = client.put(path, json={"version": 3, "calibrated": True, "geometry": presets()[-1][2], "name": "Третье имя"}).json()
    assert renamed["calibrated_at"] == again["calibrated_at"]  # a rename keeps the date
    dirty = client.put(path, json={"version": 4, "calibrated": True, "geometry": {**presets()[-1][2], "offset_x_mm": 0.1}}).json()
    assert dirty["calibrated"] is False and dirty["calibrated_at"] is None


@pytest.mark.parametrize(("raw", "shown"), [
    ("Win32 error 1801: printer name is invalid", "Принтер не напечатал — подробности в журнале"),
    ("Error: recovery failed", "Принтер не напечатал — подробности в журнале"),
    ("Label out of bounds", "Надпись выходит за край печати — уменьшите зону текста в «Наладке»"),
    ("Paper out", "В принтере закончились этикетки — вставьте рулон"),
    ("Printer is offline", "Принтер не найден или выключен — проверьте питание и кабель"),
    ("Print head open", "Крышка принтера открыта — закройте её"),
    ("Открыл крышку, этикетка помялась", "Открыл крышку, этикетка помялась"),
])
def test_print_error_rules_match_whole_words_and_keep_russian_text(raw, shown):
    """«invalid» is not a lid, «out of bounds» is not out of paper, and the operator's own Russian reason is not rewritten."""
    from app.workflows.marking_labels import operator_print_error
    assert operator_print_error(raw) == shown


def test_an_unknown_outcome_never_reads_as_not_printed_and_the_operators_reason_is_kept():
    """A label the agent could not confirm may be out: «не напечатал» would push a reprint and a duplicate serial."""
    from types import SimpleNamespace

    from app.workflows.marking_labels import UNKNOWN_OUTCOME, job_message, job_words
    wrapped = 'Исключение при вызове "Print" с "5" аргументами: "EndDoc failed; delivery unknown"'
    assert job_words(SimpleNamespace(status="unknown", error=wrapped, receipt={})) == UNKNOWN_OUTCOME
    assert job_words(SimpleNamespace(status="unknown", error="StartPage failed", receipt={})) == UNKNOWN_OUTCOME
    assert job_words(SimpleNamespace(status="unknown", error="0xC0000142 spooler", receipt={})) == UNKNOWN_OUTCOME
    resolved = SimpleNamespace(status="failed", error="label jammed, cut by hand", receipt={"outcome": "unknown"})
    assert job_words(resolved) == "label jammed, cut by hand"
    late = SimpleNamespace(status="unknown", error="Агент не ответил вовремя", receipt={"outcome": "failed", "message": "Paper out"})
    assert "закончились этикетки" in job_words(late) and "Paper out" in job_message(late, raw=True)


def test_a_ruler_check_moves_the_calibration_date_a_plain_save_does_not():
    from datetime import datetime
    from types import SimpleNamespace

    from app.workflows.marking_labels import calibration_times
    first, plain, checked = datetime(2026, 12, 1, 9), datetime(2026, 12, 5, 9), datetime(2026, 12, 8, 9)
    events = [SimpleNamespace(aggregate_id="p", occurred_at=first, details={"calibrated": True}),
              SimpleNamespace(aggregate_id="p", occurred_at=plain, details={"calibrated": True}),
              SimpleNamespace(aggregate_id="p", occurred_at=checked, details={"calibrated": True, "calibration_checked": True})]
    session = SimpleNamespace(scalars=lambda _query: iter(events))
    row = SimpleNamespace(id="p", calibrated=True)
    assert calibration_times(session, [row])["p"] == checked
    assert "p" not in calibration_times(SimpleNamespace(scalars=lambda _q: iter(events[:2])), [row])  # predates the journal
    run = [SimpleNamespace(aggregate_id="p", occurred_at=first, details={"calibrated": False}), *events[:2]]
    assert calibration_times(SimpleNamespace(scalars=lambda _q: iter(run)), [row])["p"] == first


def test_the_batch_shows_an_undelivered_label_as_unknown_with_the_printers_text_in_message_raw(marking):
    """The API wiring of the operator words: `message` for the face, `message_raw` the agent's own text."""
    from app.workflows.marking_labels import UNKNOWN_OUTCOME
    client, factory, *_ = marking
    batch, _, _ = enqueue(marking)
    token = uuid4()
    job = claim_marking(factory(), machine_id="godex-pc", token_id=token, now=NOW)
    raw = 'Исключение при вызове "Print" с "5" аргументами: "EndDoc failed; delivery unknown"'
    report_marking(factory(), UUID(job["id"]), machine_id="godex-pc", token_id=token, attempt=job["attempt"],
                   outcome="unknown", message=raw, spool_job_id=None, now=NOW)
    shown = next(item for item in client.get(BASE + "/batches/" + batch["id"]).json()["jobs"] if item["id"] == job["id"])
    assert shown["message"] == UNKNOWN_OUTCOME and shown["message_raw"] == raw


def test_a_job_resolved_as_printed_shows_no_message_and_an_overruled_late_failure_keeps_the_reason():
    from types import SimpleNamespace

    from app.workflows.marking_labels import job_words
    unknown = {"outcome": "unknown", "message": "EndDoc failed; delivery unknown"}
    assert job_words(SimpleNamespace(status="spooled", error=None, receipt=unknown)) == ""
    late_failed = {"outcome": "failed", "message": "Driver rejected DEVMODE"}
    assert job_words(SimpleNamespace(status="spooled", error=None, receipt=late_failed)) == ""
    assert job_words(SimpleNamespace(status="failed", error="paper jam, cut by hand", receipt=late_failed)) == "paper jam, cut by hand"
    assert job_words(SimpleNamespace(status="failed", error="Driver rejected DEVMODE", receipt=late_failed)).startswith("Драйвер принтера")
    errored = {"outcome": "spooled", "print_state": "error", "print_message": "Paper out"}
    assert job_words(SimpleNamespace(status="spooled", error=None, receipt=errored)).startswith("В принтере закончились")
