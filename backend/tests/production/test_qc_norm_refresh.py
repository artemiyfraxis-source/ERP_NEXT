"""«Обновить норму ОТК» (владелец 02.12.2026): задание с начатой резкой остаётся на закреплённой ревизии ЭТК, но ОТК,
ВАЦ и паспорт судят изделия по норме новой выданной ревизии — когда она отличается от закреплённой только приёмкой."""

from copy import deepcopy
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update

from app.main import app
from app.modules.production.domain import ProductionOperation, ProductionTask, ProductionValidationError
from app.modules.production.infrastructure import ProductionSerialRow
from app.modules.production.qc_items import QcReview, ReviewState
from app.modules.techcards.project_cards import TechcardRevision
from app.shared.persistence import AuditEventRow
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_cutting_groups import NOW, batch, document, groups, issue
from tests.production.test_cutting_execution import action
from tests.production.test_cutting_kinds import _tasks
from tests.workflows.test_coax_vswr_api import NORM, WORSE, _as, _body, _instrument

NEW_NORM = {**NORM, "vswrMax": 1.7}


def _coax(doc: dict, norm: dict = NORM) -> dict:
    """The cutting test ETK as a coax assembly with its acceptance norm (document key and generator config)."""
    doc = deepcopy(doc)
    doc["build_config"]["coax"].update(sideA={"article": "SMA-J-1"}, sideB={"article": "SMA-P-2"}, vswrNorm=deepcopy(norm))
    doc["coaxVswrNorm"] = deepcopy(norm)
    return doc


def _new_revision(card, doc: dict) -> None:
    """The technologist re-issues the ETK: the old revision goes to history, the current one carries `doc`."""
    with app.state.techcards_uow_factory() as uow:
        current = uow.techcards.get(card.id)
        uow.techcards.add_revision(TechcardRevision(
            id=uuid4(), project_card_id=card.id, revision=current.revision, reason="Тест", actor_name="Технолог",
            occurred_at=NOW, document=current.document,
        ))
        uow.techcards.save(current.rebuild(doc, NOW))
        uow.commit()


def _started_task(client, operator, doc=None):
    """КБ1 launched in a cutting group whose cutting has started; its ETK then gets revision 2 with `doc`."""
    card = issue("КБ1", _coax(document()))
    batch(client, [card])
    group = groups(client)[0]
    group = client.post(f"/api/production/cutting-groups/{group['id']}/assign",
                        json={"version": group["version"], "operator_ids": [str(operator)]}).json()["group"]
    started = action(client, operator, group, "start")
    assert started.status_code == 200, started.text
    _new_revision(card, doc if doc is not None else _coax(document(), NEW_NORM))
    return card, _tasks()["КБ1"]


def _refresh(client, task, version=None):
    return client.post(f"/api/production/tasks/{task.id}/qc-norm/refresh",
                       json={"version": task.version if version is None else version})


def _serial_ids(task):
    with app.state.production_uow_factory() as uow:
        return [serial.id for serial in uow.serials.list_for_task(task.id)]


def _audit(task):
    with app.state.production_uow_factory() as uow:
        return [(row.actor_name, row.details) for row in uow.session.scalars(select(AuditEventRow).where(
            AuditEventRow.aggregate_id == task.id, AuditEventRow.event_type == "production.qc_norm_refreshed"))]


def test_norm_only_revision_moves_the_acceptance_of_a_started_task(production_api):  # noqa: F811
    client, operator = production_api
    card, task = _started_task(client, operator)
    _as({"quality": "edit", "production": "edit"})
    assert groups(client)[0]["rows"][0]["task_id"] == str(task.id)
    instrument = _instrument(client)
    before = client.post("/api/production/vswr", json=_body({"id": str(task.id)}, instrument, WORSE))
    assert before.json()["measurement"]["verdict"] == "fail" and before.json()["measurement"]["norm_vswr_max"] == 1.35

    repin = client.post(f"/api/production/tasks/{task.id}/norms/refresh", json={"version": task.version})
    assert repin.status_code == 422 and "Группа резки уже начата" in repin.json()["detail"], repin.text

    refreshed = _refresh(client, task)
    assert refreshed.status_code == 200, refreshed.text
    body = refreshed.json()["task"]
    assert (body["techcard_revision"], body["qc_norm_revision"], body["version"]) == (1, 2, task.version + 1)
    kept = _tasks()["КБ1"]
    assert kept.techcard_revision == 1 and kept.acceptance_revision == 2  # cutting stays on its pinned revision

    after = client.post("/api/production/vswr", json=_body({"id": str(task.id)}, instrument, WORSE, position=2,
                                                            name="sn2.csv"))
    assert after.status_code == 200, after.text
    assert after.json()["measurement"]["verdict"] == "pass" and after.json()["measurement"]["norm_vswr_max"] == 1.7
    stored = client.get(f"/api/production/vswr/tasks/{task.id}/serials/1").json()["measurements"][0]
    assert stored["norm_vswr_max"] == 1.35 and stored["verdict"] == "fail"  # a measurement keeps its own norm
    overview = client.get(f"/api/production/vswr/tasks/{task.id}").json()
    assert overview["norm"]["vswr_max"] == 1.7
    listed = {row["id"]: row for row in client.get("/api/production/vswr/tasks").json()["tasks"]}
    assert listed[str(task.id)]["norm"]["vswr_max"] == 1.7 and listed[str(task.id)]["etk_revision"] == 2

    item = client.get(f"/api/production/qc/items/{_serial_ids(task)[2]}")
    assert item.status_code == 200, item.text
    assert item.json()["item"]["etk"]["revision"] == 2
    [vswr] = [check for check in item.json()["checks"] if check["kind"] == "vswr"]
    assert vswr["criterion"].startswith("≤ 1,7") and "судили" not in vswr["criterion"], vswr

    # The item measured before the refresh: its verdict stays, and the card and passport say by which norm it was made.
    judged = client.get(f"/api/production/qc/items/{_serial_ids(task)[0]}").json()
    assert judged["vswr"]["verdict"] == "fail" and judged["vswr"]["norm_vswr_max"] == 1.35
    [row] = [check for check in judged["checks"] if check["kind"] == "vswr"]
    assert row["criterion"].startswith("≤ 1,7")
    assert "замер 1 судили по норме ≤ 1,35 (ревизия 1 ЭТК) — его вердикт остаётся" in row["criterion"], row
    old_passport = client.get(f"/api/production/vswr/tasks/{task.id}/serials/1/passport").json()
    assert old_passport["norm"]["vswr_max"] == 1.35 and old_passport["norm"]["from_snapshot"] is True
    assert old_passport["norm"]["basis"].startswith("ЭТК КБ1, ревизия 1") and old_passport["checks"][0]["verdict"] == "fail"
    new_passport = client.get(f"/api/production/vswr/tasks/{task.id}/serials/2/passport").json()
    assert new_passport["norm"]["vswr_max"] == 1.7 and new_passport["norm"]["basis"].startswith("ЭТК КБ1, ревизия 2")
    assert new_passport["checks"][0]["measurement"]["norm"]["etkRevision"] == 2
    unmeasured = client.get(f"/api/production/vswr/tasks/{task.id}/serials/3/passport").json()
    assert unmeasured["norm"]["vswr_max"] == 1.7 and unmeasured["norm"]["basis"].startswith("ЭТК КБ1, ревизия 2")

    assert _audit(task) == [("Контролёр", {"techcard_id": str(card.id), "pinned_revision": 1, "from_revision": 1,
                                           "revision": 2})]
    again = _refresh(client, kept)
    assert again.status_code == 422 and "уже по ревизии 2" in again.json()["detail"], again.text


def test_a_revision_that_changes_operations_is_still_refused(production_api):  # noqa: F811
    client, operator = production_api
    changed = _coax(document(strip=4), NEW_NORM)  # the strip program changes too
    _card, task = _started_task(client, operator, changed)

    refused = _refresh(client, task)

    assert refused.status_code == 422, refused.text
    assert "меняет не только норму ОТК" in refused.json()["detail"]
    assert _tasks()["КБ1"].qc_norm_revision is None and not _audit(task)


def test_a_stale_version_is_refused(production_api):  # noqa: F811
    client, operator = production_api
    _card, task = _started_task(client, operator)

    stale = _refresh(client, task, version=task.version - 1)

    assert stale.status_code == 409, stale.text
    assert _tasks()["КБ1"].qc_norm_revision is None


def test_items_already_judged_by_the_old_norm_refuse(production_api):  # noqa: F811
    client, operator = production_api
    _card, task = _started_task(client, operator)
    first, second, *_ = _serial_ids(task)
    with app.state.production_uow_factory() as uow:
        uow.session.execute(update(ProductionSerialRow).where(ProductionSerialRow.id == first).values(status="Принято ОТК"))
        uow.qc_reviews.add(QcReview(id=uuid4(), serial_id=second, attempt=1, state=ReviewState.OPEN, version=1,
                                    etk_revision=1, opened_at=NOW, checks=()))
        uow.commit()

    refused = _refresh(client, task)

    assert refused.status_code == 422, refused.text
    detail = refused.json()["detail"]
    assert "уже начат по прежней норме" in detail and "FRX.708К.КБ1.1, FRX.708К.КБ1.2)" in detail
    assert _tasks()["КБ1"].qc_norm_revision is None


def test_repinning_the_task_later_drops_the_acceptance_override():
    operation = ProductionOperation(id=uuid4(), position=1, code="OP", stage="Сборка", description="",
                                    seconds_per_unit=Decimal(1), setup_seconds=Decimal(0), norm_seconds=1)
    task = ProductionTask.create(number="ПЗ-1", source_idempotency_key="k", source_fingerprint="f", project="П",
                                 item="КБ1", name="", quantity=2, fulfillment_request_id=None, deadline=None,
                                 launched_by="Мастер", operations=(operation,), created_at=NOW,
                                 techcard_id=UUID(int=1), techcard_revision=1)
    moved = task.with_qc_norm(3)
    assert (moved.techcard_revision, moved.acceptance_revision) == (1, 3)
    with pytest.raises(ProductionValidationError):
        moved.with_qc_norm(3)
    norms = {1: ("OP", Decimal(1), Decimal(0))}
    assert moved.refresh_norms(norms, UUID(int=1), 2).qc_norm_revision == 3  # still newer than the new pin
    assert moved.refresh_norms(norms, UUID(int=1), 3).qc_norm_revision is None


def test_an_otk_attempt_built_on_the_old_norm_cannot_open_after_the_refresh(production_api):  # noqa: F811
    """Race: the item card's checklist was built before «Обновить норму ОТК»; the attempt opens under the same task lock
    and refuses, so an item is never judged by two norms."""
    from app.modules.production.application import ConcurrentProductionUpdate
    from app.modules.production.qc_items import RecordCheckCommand, record_check
    from tests.factories import Actor

    client, operator = production_api
    _card, task = _started_task(client, operator)
    _as({"quality": "edit", "production": "edit"})
    assert _refresh(client, task).status_code == 200
    serial = _serial_ids(task)[0]

    def attempt(revision):
        return record_check(RecordCheckCommand(
            serial_id=serial, position=1, result="ok", value="", instrument_id=None, expected_version=0, checklist=(),
            etk_revision=revision, actor=Actor(id=uuid4(), name="Контролёр", department="ОТК"), now=NOW,
        ), app.state.production_uow_factory())

    with pytest.raises(ConcurrentProductionUpdate, match="Норма ОТК задания обновлена"):
        attempt(1)
    with pytest.raises(ProductionValidationError):  # the current norm passes this check (the item is not handed yet)
        attempt(2)


def test_a_task_repinned_before_its_group_started_still_saves(production_api):  # noqa: F811
    """Prod 02.12 (ПЗ-0083 / ПЗ-0084): the task was re-pinned (rev 1 → 2) while its cutting row kept the rev-1 snapshot,
    then the group started. Saves that do not re-pin the task go through — «Обновить норму ОТК» to rev 3 among them;
    a real re-pin on the started group is still refused."""
    from app.modules.production.cutting_infrastructure import CuttingGroupRow

    client, operator = production_api
    card = issue("КБ1", _coax(document()))
    batch(client, [card])
    _new_revision(card, _coax(document()))  # revision 2: the same ETK
    task = _tasks()["КБ1"]
    repinned = client.post(f"/api/production/tasks/{task.id}/norms/refresh", json={"version": task.version})
    assert repinned.status_code == 200, repinned.text
    assert groups(client)[0]["rows"][0]["techcard_revision"] == 1  # the row keeps its rev-1 snapshot
    with app.state.production_uow_factory() as uow:  # the group started on that row (as on prod)
        uow.session.execute(update(CuttingGroupRow).values(state="frozen", started_at=NOW))
        uow.commit()
    _new_revision(card, _coax(document(), NEW_NORM))  # revision 3: only the acceptance norm
    task = _tasks()["КБ1"]
    assert task.techcard_revision == 2
    _as({"quality": "edit", "production": "edit"})

    refreshed = _refresh(client, task)

    assert refreshed.status_code == 200, refreshed.text
    assert (refreshed.json()["task"]["techcard_revision"], refreshed.json()["task"]["qc_norm_revision"]) == (2, 3)
    repin = client.post(f"/api/production/tasks/{task.id}/norms/refresh",
                        json={"version": refreshed.json()["task"]["version"]})
    assert repin.status_code == 422 and "Группа резки уже начата" in repin.json()["detail"], repin.text
    assert _tasks()["КБ1"].techcard_revision == 2
