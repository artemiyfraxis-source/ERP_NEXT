"""Проекты доски ОТК (владелец 07.12.2026): `projects`, `today`, `batch_history` в `GET /qc/board`."""

from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import update

from app.main import app
from app.modules.production.infrastructure import ProductionBoxRow
from app.modules.production.infrastructure import BoxInspectionRecord, ProductionTaskRow
from app.modules.production.domain import ProductionStatus
from app.modules.production.plan import PlanProjectSnapshot
from app.modules.production.qc_items import QcReview, ReviewState
from app.modules.production.api import shipped_task_ids
from app.modules.production.traceability import BoxStatus, SerialStatus
from app.modules.shipping.infrastructure import FinishedGoodRow
from app.modules.techcards.project_cards import ProjectTechcard
from app.shared.clock import SHOP_TZ, shop_now
from app.workflows import qc_board_projects as projects_module
from app.workflows.qc_board_projects import (
    counts_for_batch,
    counts_from_states,
    history_rows,
    is_done,
    kb_label,
    project_deadline,
    project_row,
    serial_state,
    shipped_without_qc,
    sort_projects,
    today_counts,
)
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_qc_items import COAX, QUALITY, _board, _card, _caliper, _decide, _hand, _pass_manual_checks
from tests.production.test_stage_after_defects import _decide as _decide_shop_defect, _work
from tests.production.test_walk_execution_facts import _chain
from tests.workflows.test_coax_vswr_api import GOOD, NOW, _as, _body, _instrument, _launch
from tests.workflows.test_qc_plan_api import NORM, OPERATIONS

SHOP = SHOP_TZ  # время цеха (Берлин)


def _etk(project, index, vswr="all", otk=None, deadline=None, run=10):
    config = {"coax": {**COAX["coax"], "vswrControl": {"mode": vswr}}, **({"otkControl": otk} if otk else {})}
    card = ProjectTechcard.create(project=project, item_index=index, product_name="Кабель ВЧ", source_calculation="",
                                  deadline=deadline, now=NOW).rebuild({
        "operations": OPERATIONS,
        "build_config": {"ops": [{"type": op["type"], "stage": op["title"] or "Пайка", "opNumber": op["code"], "tOp": 60,
                                  "tPrep": 0} for op in OPERATIONS], **config},
        "kit": {"part_quantity": str(run)}, "coaxVswrNorm": NORM}, NOW).issue(NOW)
    with app.state.techcards_uow_factory() as uow:
        uow.techcards.save(card)
        uow.commit()
    return card


def _task(client, project, index, quantity=3, **kwargs):
    _as(QUALITY)
    return _launch(client, _etk(project, index, **kwargs), key=f"b-{abs(hash((project, index)))}", quantity=quantity)


def _set_deadline(task, value):
    with app.state.production_uow_factory() as uow:
        uow.session.execute(update(ProductionTaskRow).where(ProductionTaskRow.id == UUID(task["id"])).values(deadline=value))
        uow.commit()


def _snapshot(*items):
    with app.state.production_uow_factory() as uow:
        uow.plan_projects.replace(tuple(items))
        uow.commit()


def _project(board, code):
    return next(item for item in board["projects"] if item["project"] == code)


def _kb(project, index):
    return next(item for item in project["kbs"] if item["kb"] == index)


# --- свёртка (чистые функции) ----------------------------------------------------------------------------------------


def _review(state, decided_at, rid=None):
    return QcReview(id=rid or uuid4(), serial_id=uuid4(), attempt=1, state=state, version=1, etk_revision=1,
                    opened_at=decided_at or NOW, checks=(), decided_at=decided_at)


def _inspection(at, accepted, rejected):
    return BoxInspectionRecord(id=uuid4(), task_id=uuid4(), box="Б-1", accepted=accepted, rejected=rejected,
                               inspector="Иванов", inspected_at=at)


def test_today_counts_cut_at_the_shop_midnight():
    now = datetime(2026, 12, 7, 0, 30, tzinfo=SHOP)
    reviews = [
        _review(ReviewState.ACCEPTED, datetime(2026, 12, 6, 23, 59, tzinfo=SHOP)),   # вчера
        _review(ReviewState.ACCEPTED, datetime(2026, 12, 7, 0, 0, tzinfo=SHOP)),     # ровно полночь — сегодня
        _review(ReviewState.REJECTED, datetime(2026, 12, 7, 0, 10, tzinfo=SHOP)),
        _review(ReviewState.REWORK, datetime(2026, 12, 7, 0, 20, tzinfo=SHOP)),
        _review(ReviewState.OPEN, None),
    ]
    boxes = [_inspection(datetime(2026, 12, 6, 23, 0, tzinfo=SHOP), 5, 1), _inspection(datetime(2026, 12, 7, 0, 5, tzinfo=SHOP), 4, 2)]
    assert today_counts(now, reviews, boxes) == {"checked": 3 + 6, "rejected": 1 + 2}
    # Конец дня: 23:59 ещё «сегодня», 00:00 следующих суток — уже нет; UTC-время тех же моментов даёт тот же день цеха.
    late = datetime(2026, 12, 7, 22, 59, tzinfo=ZoneInfo("UTC"))  # 23:59 по Берлину (зимой UTC+1)
    assert today_counts(late, [_review(ReviewState.ACCEPTED, datetime(2026, 12, 7, 23, 59, tzinfo=SHOP))], []) == {"checked": 1, "rejected": 0}
    next_day = datetime(2026, 12, 8, 0, 0, tzinfo=SHOP)
    assert today_counts(next_day, [_review(ReviewState.ACCEPTED, datetime(2026, 12, 7, 23, 59, tzinfo=SHOP))], []) == {"checked": 0, "rejected": 0}


def test_today_counts_an_item_once_by_its_decision_and_a_box_closing_never():
    now = datetime(2026, 12, 7, 15, 0, tzinfo=SHOP)
    morning, noon = datetime(2026, 12, 7, 9, 0, tzinfo=SHOP), datetime(2026, 12, 7, 12, 0, tzinfo=SHOP)
    closed = replace(_inspection(noon, 1, 0), decided_at=morning)          # коробка изделий, решённых по номерам
    assert today_counts(now, [_review(ReviewState.ACCEPTED, morning)], [closed]) == {"checked": 1, "rejected": 0}
    # Решили позавчера, закрыли сегодня (проверка воркера) — сегодня ничего не решали.
    late = replace(_inspection(noon, 2, 1), decided_at=morning - timedelta(days=2))
    assert today_counts(now, [_review(ReviewState.ACCEPTED, morning - timedelta(days=2))], [late]) == {"checked": 0, "rejected": 0}
    # Коробка, принятая числом, — её штуки; брак в ней — один раз.
    assert today_counts(now, [], [_inspection(noon, 4, 1)]) == {"checked": 5, "rejected": 1}
    # Одно изделие, два решения за день: проверено один раз, а найденный брак из счёта дня не пропадает.
    first = _review(ReviewState.REJECTED, morning)
    again = replace(first, id=uuid4(), attempt=2, state=ReviewState.ACCEPTED, decided_at=noon)
    assert today_counts(now, [again, first], []) == {"checked": 1, "rejected": 1}
    assert today_counts(now, [replace(first, state=ReviewState.REWORK), again], []) == {"checked": 1, "rejected": 0}   # доработка — не брак
    assert today_counts(now, [first, replace(again, state=ReviewState.REJECTED)], []) == {"checked": 1, "rejected": 1}


def test_counts_and_done_flag():
    assert counts_from_states(["waiting", "rework", "rejected", "accepted", "scrapped", "accepted"], 6) == {
        "items": 6, "idle": 0, "waiting": 1, "rework": 1, "rejected": 1, "accepted": 2, "scrapped": 1, "without_qc": 0}
    # Изделий без номера меньше тиража — недостающие «не сдано»; готово — когда всё принято или списано.
    counts = counts_from_states(["accepted", "accepted"], 5)
    assert (counts["items"], counts["idle"]) == (5, 3) and not is_done(counts)
    assert is_done(counts_from_states(["accepted", "scrapped"], 2))
    assert not is_done(counts_from_states(["accepted", "waiting"], 2)) and not is_done(counts_from_states([], 0))
    batch = counts_for_batch(10, waiting=3, accepted=4, scrapped=1, rejected=1)
    assert batch["idle"] == 1 and batch["items"] == 10 and not is_done(batch)
    assert is_done(counts_for_batch(5, 0, 4, 1, 0))
    # Отгружено: «не сдано» становится «без ОТК», а не «принято»; решать по КБ нечего, пока не висит брак или доработка.
    gone = shipped_without_qc(counts_for_batch(10, waiting=0, accepted=4, scrapped=1, rejected=0))
    assert (gone["accepted"], gone["without_qc"], gone["idle"], gone["items"]) == (4, 5, 0, 10) and is_done(gone)
    assert not is_done(shipped_without_qc(counts_for_batch(10, waiting=0, accepted=4, scrapped=0, rejected=1)))


def test_serial_state_follows_the_board_and_marks_unhanded_serials_idle():
    def item_state(serial, review):
        return "waiting" if review is None else review.state.value

    fresh = SimpleNamespace(status=SimpleNamespace(value="В работе"), current_box_id=None)
    assert serial_state(fresh, None, False, item_state) == "idle"
    assert serial_state(fresh, None, True, item_state) == "waiting"


def test_deadline_prefers_the_snapshot_then_the_earliest_task_deadline():
    tasks = [SimpleNamespace(deadline=date(2026, 12, 20)), SimpleNamespace(deadline=None), SimpleNamespace(deadline=date(2026, 12, 15))]
    assert project_deadline(date(2026, 12, 31), tasks) == date(2026, 12, 31)
    assert project_deadline(None, tasks) == date(2026, 12, 15)
    assert project_deadline(None, [SimpleNamespace(deadline=None)]) is None


def test_projects_sort_active_first_then_deadline_then_code_and_empty_project_is_kept():
    def row(code, active, deadline):
        return {"project": code, "active": active, "deadline": deadline}

    ordered = sort_projects([row("Б2", False, "2026-12-01"), row("Б10", True, None), row("А1", True, "2026-12-09"),
                             row("Б2", True, "2026-12-09"), row("", True, "2026-12-09"), row("Б9", True, "2026-12-02")])
    assert [(item["project"], item["deadline"]) for item in ordered] == [
        ("Б9", "2026-12-02"), ("", "2026-12-09"), ("А1", "2026-12-09"), ("Б2", "2026-12-09"), ("Б10", None), ("Б2", "2026-12-01")]
    assert kb_label("831К.КБ4") == "КБ4" and kb_label("КБ7") == "КБ7"
    empty = project_row("", "", None, [])
    assert empty["project"] == "" and empty["customer"] == "" and empty["deadline"] is None and empty["active"] is False


def test_history_rows_are_newest_first_with_the_box_quantity():
    older, newer = _inspection(NOW, 3, 1), _inspection(NOW + timedelta(hours=1), 2, 0)
    rows = history_rows([older, newer])
    assert [(row["quantity"], row["accepted"], row["rejected"], row["inspector"]) for row in rows] == [(2, 2, 0, "Иванов"), (4, 3, 1, "Иванов")]


# --- доска по HTTP ---------------------------------------------------------------------------------------------------


def test_board_adds_projects_with_snapshot_deadline_customer_and_idle_sibling_kb(production_api):  # noqa: F811
    client, _ = production_api
    first = _task(client, "701К.1", "КБ1", quantity=3)
    _task(client, "701К.1", "КБ2", quantity=4)  # сестра: ещё не сдана в ОТК
    other = _task(client, "702К.2", "КБ1", quantity=2)
    _set_deadline(other, date(2026, 12, 20))
    _snapshot(PlanProjectSnapshot(project="701К.1", customer="ООО Заказчик", deadline=date(2026, 12, 12), imported_at=NOW))
    _hand(first, 2)

    board = _board(client)

    assert set(board) >= {"groups", "workshop_defects", "expired_instruments", "accepted_days", "projects", "today", "batch_history"}
    # В доске только проект с работой для ОТК: 702К.2 ничего не сдал.
    assert [item["project"] for item in board["projects"]] == ["701К.1"]
    project = _project(board, "701К.1")
    assert (project["customer"], project["deadline"], project["active"]) == ("ООО Заказчик", "2026-12-12", True)
    assert project["counts"] == {"items": 7, "idle": 5, "waiting": 2, "rework": 0, "rejected": 0, "accepted": 0, "scrapped": 0, "without_qc": 0}
    assert [kb["kb"] for kb in project["kbs"]] == ["КБ1", "КБ2"]  # работа первой, сданная сестра — позже
    one, two = project["kbs"]
    assert one["handed_at"] is not None and one["counts"]["waiting"] == 2 and one["counts"]["idle"] == 1
    assert (one["vswr_mode"], one["vswr_norm"], one["batch"], one["escalated"], one["done"]) == ("all", 1.35, False, False, False)
    assert one["control"] == "КСВН каждое" and one["task_number"] and one["quantity"] == 3
    assert two["handed_at"] is None and two["counts"] == {"items": 4, "idle": 4, "waiting": 0, "rework": 0, "rejected": 0,
                                                          "accepted": 0, "scrapped": 0, "without_qc": 0}
    assert project["last_handed_at"] == one["handed_at"]


def test_deadline_falls_back_to_the_earliest_task_and_customer_is_empty_without_a_snapshot(production_api):  # noqa: F811
    client, _ = production_api
    early = _task(client, "703К.3", "КБ1", quantity=2)
    late = _task(client, "703К.3", "КБ2", quantity=2)
    _set_deadline(early, date(2026, 12, 18))
    _set_deadline(late, date(2026, 12, 25))
    _hand(early, 1)
    project = _project(_board(client), "703К.3")
    assert project["deadline"] == "2026-12-18" and project["customer"] == ""


def test_counts_waiting_rework_rejected_accepted_scrapped_and_done(production_api):  # noqa: F811
    client, _ = production_api
    task = _task(client, "704К.4", "КБ1", quantity=5)
    _hand(task, 5)
    caliper, analyser = _caliper(client), _instrument(client)
    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1)).status_code == 200
    # Принято: полный чек-лист и годный замер (изделие 1 — по порядку номеров).
    serials = {item["position"]: item["serial_id"] for group in _board(client)["groups"] for item in group["items"]}
    version = _pass_manual_checks(client, serials[1], caliper)
    assert _decide(client, serials[1], version, "accept").status_code == 200
    for position in (2, 3):
        assert _decide(client, serials[position], 0, "reject", defect_character="4.1 Обжим", defect_description="надрыв").status_code == 200
    assert _decide(client, serials[4], 0, "rework", reason="усадка").status_code == 200
    _as({"production": "edit"}, name="Мастер")
    rejected_item = next(item for group in _board(client)["groups"] for item in group["items"] if item["serial_id"] == serials[2])
    disposed = client.post(f"/api/production/qc/items/{serials[2]}/disposition", json={
        "version": rejected_item["review_version"], "disposition": "Списание", "act_reference": "Акт 1"})
    assert disposed.status_code == 200, disposed.text
    _as(QUALITY)

    project = _project(_board(client), "704К.4")
    counts = project["counts"]
    assert counts == {"items": 5, "idle": 0, "waiting": 1, "rework": 1, "rejected": 1, "accepted": 1, "scrapped": 1, "without_qc": 0}
    kb = project["kbs"][0]
    assert kb["done"] is False and kb["last_accepted_at"] is not None and project["active"] is True


def test_a_failed_sample_escalates_and_vswr_none_has_no_norm(production_api):  # noqa: F811
    client, _ = production_api
    sample = _task(client, "705К.5", "КБ1", quantity=3, otk={"mode": "batch"})
    plain = _task(client, "705К.5", "КБ2", quantity=2, vswr="none")
    _hand(sample, 3)
    _hand(plain, 2, minutes=1)
    first = next(item for group in _board(client)["groups"] if group["task"]["id"] == sample["id"] for item in group["items"])
    assert _decide(client, first["serial_id"], 0, "reject", defect_character="4.1 Обжим", defect_description="надрыв").status_code == 200

    project = _project(_board(client), "705К.5")
    escalated, none = _kb(project, "КБ1"), _kb(project, "КБ2")
    assert escalated["escalated"] is True and "сплошной" in escalated["control"] and escalated["vswr_mode"] == "all"
    assert none["vswr_mode"] == "none" and none["vswr_norm"] is None and none["escalated"] is False


def test_batch_kb_counts_boxes_keeps_history_and_today(production_api):  # noqa: F811
    client, _ = production_api
    task = _task(client, "706К.6", "КБ1", quantity=4, vswr="none")
    box = _hand(task, 4)
    before = _kb(_project(_board(client), "706К.6"), "КБ1")
    assert before["batch"] is True and before["counts"]["waiting"] == 4 and before["counts"]["idle"] == 0

    _as(QUALITY)
    accepted = client.post(f"/api/production/boxes/{box.id}/qc", json={
        "version": 1, "accepted": 3, "rejected": 1, "defect_character": "4.1 Обжим", "defect_description": "надрыв",
        "instrument_ids": []})
    assert accepted.status_code == 200, accepted.text
    app.dependency_overrides[shop_now] = lambda: NOW + timedelta(minutes=5)
    board = _board(client)
    kb = _kb(_project(board, "706К.6"), "КБ1")
    assert kb["counts"] == {"items": 4, "idle": 0, "waiting": 0, "rework": 0, "rejected": 1, "accepted": 3, "scrapped": 0, "without_qc": 0}
    assert kb["last_accepted_at"] is not None and kb["done"] is False
    [entry] = board["batch_history"]
    assert (entry["task_id"], entry["quantity"], entry["accepted"], entry["rejected"]) == (task["id"], 4, 3, 1)
    assert entry["box"] and entry["inspector"] and entry["inspected_at"]
    assert board["today"] == {"checked": 4, "rejected": 1}
    # Через двое суток решения уже не «сегодня», а история партий остаётся в окне.
    app.dependency_overrides[shop_now] = lambda: NOW + timedelta(days=2)
    later = _board(client)
    assert later["today"] == {"checked": 0, "rejected": 0} and len(later["batch_history"]) == 1


def test_old_groups_are_unchanged_and_a_user_without_rights_is_refused(production_api, monkeypatch):  # noqa: F811
    client, _ = production_api
    task = _task(client, "707К.7", "КБ1", quantity=2)
    _hand(task, 2)
    with_projects = _board(client)
    monkeypatch.setattr("app.workflows.qc_items_api.board_projects", lambda *args, **kwargs: {})
    legacy = _board(client)
    assert set(legacy) == {"groups", "workshop_defects", "expired_instruments", "accepted_days"}
    for key in legacy:
        assert with_projects[key] == legacy[key]
    assert with_projects["projects"] and with_projects["groups"]
    _as({})
    assert client.get("/api/production/qc/board").status_code == 403


def test_a_project_with_nothing_for_otk_and_no_recent_accept_is_hidden(production_api):  # noqa: F811
    client, _ = production_api
    _task(client, "708К.8", "КБ1", quantity=2)
    assert _board(client)["projects"] == []
    assert projects_module.keep_project({"active": False, "kbs": [{"last_accepted_at": None}]}, NOW) is False


def test_project_rows_carry_the_normalized_key(production_api):  # noqa: F811
    client, _ = production_api
    task = _task(client, "709К.9", "КБ1", quantity=2)
    _hand(task, 1)
    project = _project(_board(client), "709К.9")
    assert project["key"] == projects_module.normalize_project_number("709K.9") == "709К.9"
    assert projects_module.project_row("", "", None, [])["key"] == ""


def _ship(monkeypatch, *tasks):
    """Склад отгрузил КБ этих заданий целиком (`shipped_task_ids`) — и доска, и проекты видят одно и то же."""
    ids = {UUID(task["id"]) for task in tasks}
    shipped = lambda uow, found, *_: {item.id for item in found if item.id in ids}  # noqa: E731
    monkeypatch.setattr("app.workflows.qc_items_api.shipped_task_ids", shipped)
    monkeypatch.setattr(projects_module, "shipped_task_ids", shipped)


def _counts(**values):
    return {key: values.get(key, 0) for key in projects_module.COUNT_KEYS}


def test_batch_kb_shipped_by_the_warehouse_without_inspections_is_without_qc_not_accepted(production_api, monkeypatch):  # noqa: F811
    client, _ = production_api
    task = _task(client, "710К.1", "КБ1", quantity=4, vswr="none")
    _hand(task, 4)
    other = _task(client, "710К.1", "КБ2", quantity=2)  # активная сестра держит проект на доске
    _hand(other, 2, minutes=7)
    _ship(monkeypatch, task)
    board = _board(client)
    project = _project(board, "710К.1")
    kb = _kb(project, "КБ1")
    assert kb["batch"] is True
    assert kb["counts"] == _counts(items=4, without_qc=4)
    assert kb["done"] is True and kb["last_accepted_at"] is None
    assert project["counts"] == _counts(items=6, waiting=2, without_qc=4)
    # Из очереди ОТК отгруженная КБ ушла (владелец 18.11): в группах доски её нет.
    assert [group["task"]["id"] for group in board["groups"]] == [other["id"]]


def test_batch_kb_partly_accepted_then_shipped_counts_only_the_inspected_pieces_as_accepted(production_api, monkeypatch):  # noqa: F811
    client, _ = production_api
    task = _task(client, "715К.5", "КБ1", quantity=10, vswr="none")
    box = _hand(task, 3)
    _as(QUALITY)
    assert client.post(f"/api/production/boxes/{box.id}/qc", json={"version": 1, "accepted": 3, "rejected": 0,
                                                                   "instrument_ids": []}).status_code == 200
    _ship(monkeypatch, task)
    project = _project(_board(client), "715К.5")  # на доске за свежую приёмку
    kb = _kb(project, "КБ1")
    assert kb["counts"] == _counts(items=10, accepted=3, without_qc=7)
    assert kb["done"] is True and project["active"] is False and project["counts"] == kb["counts"]


def test_items_kb_shipped_counts_queued_unhanded_and_unnumbered_pieces_as_without_qc(production_api, monkeypatch):  # noqa: F811
    client, _ = production_api
    task = _task(client, "716К.6", "КБ1", quantity=4)
    _hand(task, 3)  # изделия 1–3 ждут ОТК, изделие 4 не сдано
    caliper, analyser = _caliper(client), _instrument(client)
    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1)).status_code == 200
    serials = {item["position"]: item["serial_id"] for group in _board(client)["groups"] for item in group["items"]}
    version = _pass_manual_checks(client, serials[1], caliper)
    assert _decide(client, serials[1], version, "accept").status_code == 200
    before = _kb(_project(_board(client), "716К.6"), "КБ1")
    assert before["counts"] == _counts(items=4, accepted=1, waiting=2, idle=1) and before["done"] is False

    _ship(monkeypatch, task)
    kb = _kb(_project(_board(client), "716К.6"), "КБ1")
    assert kb["batch"] is False
    assert kb["counts"] == _counts(items=4, accepted=1, without_qc=3)
    assert kb["done"] is True and kb["last_accepted_at"] == before["last_accepted_at"]


def _goods(project, index, ordered, sent, before_erp=0):
    """Строка ГП «проект + КБ»: отгружено `sent` из заказанных `ordered`."""
    with app.state.production_uow_factory() as uow:
        uow.session.add(FinishedGoodRow(id=uuid4(), version=1, project=project, item_index=index, customer="ООО Заказчик",
                                        article="", name="Кабель ВЧ", ordered=ordered, unit="шт", accepted=sent, shipped=sent,
                                        sent=sent, before_erp=before_erp, note=""))
        uow.commit()


def _ordered(project):
    with app.state.production_uow_factory() as uow:
        return [(good.ordered, good.sent) for good in uow.goods.for_project(project)]


def test_a_second_task_of_a_shipped_kb_stays_in_the_otk_queue(production_api):  # noqa: F811
    """Ревью #1653: `ordered=10, sent=10`; задание A (10 шт) уехало, задание B той же КБ (2 шт) сдано и физически ждёт ОТК."""
    client, _ = production_api
    _as(QUALITY)
    card = _etk("717К.7", "КБ1", vswr="none", run=12)
    first = _launch(client, card, key="a", quantity=10)
    _hand(first, 10)
    _goods("717К.7", "КБ1", 10, 10)
    second = _launch(client, card, key="b", quantity=2)
    _hand(second, 2, minutes=30)
    assert _ordered("717К.7") == [(10, 10)]   # запуск второго задания заказ не меняет

    board = _board(client)
    project = _project(board, "717К.7")
    counts = {kb["task_id"]: (kb["counts"], kb["done"]) for kb in project["kbs"]}
    assert counts[first["id"]] == (_counts(items=10, without_qc=10), True)
    assert counts[second["id"]] == (_counts(items=2, waiting=2), False)
    assert project["active"] is True and project["counts"] == _counts(items=12, waiting=2, without_qc=10)
    assert [group["task"]["id"] for group in board["groups"]] == [second["id"]]
    kb_shipped = {box["task_id"]: box["kb_shipped"] for box in client.get("/api/production/boxes").json()["boxes"]}
    assert kb_shipped == {first["id"]: True, second["id"]: False}


def test_a_task_closed_by_the_shipment_itself_does_not_jump_behind_the_one_lying_here(production_api):  # noqa: F811
    """Ревью #1653: у A (10 шт) коробок нет — склад принял; B (2 шт, запущено позже) сдано коробкой до отгрузки; отгружено
    10, и автозакрытие ставит A «Выполнено» моментом отгрузки. По нему B встала бы первой и «уехала», лёжа здесь."""
    client, _ = production_api
    _as(QUALITY)
    card = _etk("720К.1", "КБ1", vswr="none", run=12)
    first = _launch(client, card, key="a", quantity=10)
    second = _launch(client, card, key="b", quantity=2)
    _hand(second, 2, minutes=30)
    _goods("720К.1", "КБ1", 10, 10)
    with app.state.production_uow_factory() as uow:
        for item in (first, second):   # отгрузка закрывает все «Запущено» задания КБ (`shipped_tasks`)
            uow.production.add(uow.production.get(UUID(item["id"])).close_by_shipment(at=NOW + timedelta(hours=5), by="Склад"))
        uow.commit()
    with app.state.production_uow_factory() as uow:
        tasks = uow.production.get_many([UUID(first["id"]), UUID(second["id"])])
        assert shipped_task_ids(uow, list(tasks.values())) == {UUID(first["id"])}
    counts = {kb["task_id"]: kb["counts"] for kb in _project(_board(client), "720К.1")["kbs"]}
    assert counts == {first["id"]: _counts(items=10, without_qc=10), second["id"]: _counts(items=2, waiting=2)}


def test_known_limit_pieces_sent_from_before_the_erp_free_room_for_a_task(production_api):  # noqa: F811
    """Известный предел (так и по прежнему правилу): 4 из 10 отгружены до ERP, A (6 шт) отгружено, B (2 шт) сдано и ждёт —
    6 + 2 ≤ 10, и B считается уехавшим. `before_erp` не вычитается: иначе вернулись бы задания, запущенные на весь тираж."""
    client, _ = production_api
    _as(QUALITY)
    card = _etk("721К.2", "КБ1", vswr="none", run=12)
    first = _launch(client, card, key="a", quantity=6)
    _hand(first, 6)
    _goods("721К.2", "КБ1", 10, 10, before_erp=4)
    second = _launch(client, card, key="b", quantity=2)
    _hand(second, 2, minutes=30)
    with app.state.production_uow_factory() as uow:
        tasks = uow.production.get_many([UUID(first["id"]), UUID(second["id"])])
        assert shipped_task_ids(uow, list(tasks.values())) == set(tasks)


def test_the_board_allocates_what_was_sent_once_per_kb_in_a_request(production_api, monkeypatch):  # noqa: F811
    from app.modules.production import api as production_module

    client, _ = production_api
    _as(QUALITY)
    card = _etk("722К.3", "КБ1", vswr="none", run=12)
    first = _launch(client, card, key="a", quantity=10)
    _launch(client, card, key="b", quantity=2)          # не на доске: его читают проекты доски
    _hand(first, 10)                                    # на доске — только это
    _goods("722К.3", "КБ1", 10, 10)
    _hand(_task(client, "722К.3", "КБ2", quantity=2), 2, minutes=7)   # активная сестра
    calls = []
    real = production_module._covered_by_shipment
    monkeypatch.setattr(production_module, "_covered_by_shipment", lambda uow, tasks, sent: calls.append(sent) or real(uow, tasks, sent))
    project = _project(_board(client), "722К.3")
    assert len(project["kbs"]) == 3 and len(calls) == 1, calls


def _fake(tasks, boxes, *, ordered, sent):
    """Единица работы ровно с тем, что читает `shipped_task_ids`: ГП проекта, задания проекта, коробки задания."""
    good = SimpleNamespace(project="900К.", item_index="КБ1", ordered=Decimal(ordered), sent=Decimal(sent))
    return SimpleNamespace(goods=SimpleNamespace(for_project=lambda _project: [good]),
                           production=SimpleNamespace(for_project=lambda _project: list(tasks)),
                           boxes=SimpleNamespace(list=lambda task_id: boxes.get(task_id, [])))


def _job(quantity, launched=0, status=ProductionStatus.RUNNING, short=0, finished=None, basis=None):
    return SimpleNamespace(id=uuid4(), project="900К.", item="КБ1", quantity=quantity, status=status,
                           finished_short=short, finished_at=finished, finish_basis=basis, created_at=NOW + timedelta(hours=launched),
                           final_operation=SimpleNamespace(id="last"))


def _closed(hours, status=BoxStatus.OPERATOR_CLOSED, operation="last"):
    moment = NOW + timedelta(hours=hours)
    return SimpleNamespace(operation_id=operation, status=status, closed_at=moment, created_at=moment)


def test_what_was_sent_goes_to_tasks_in_the_order_they_were_handed_to_otk():
    old, young = _job(10), _job(10, launched=1)
    boxes = {old.id: [_closed(9)], young.id: [_closed(5)]}
    # Раньше сдано, а не раньше запущено.
    assert shipped_task_ids(_fake([old, young], boxes, ordered=10, sent=10), [old, young]) == {young.id}
    assert shipped_task_ids(_fake([old, young], boxes, ordered=10, sent=20), [old, young]) == {old.id, young.id}
    # Открытая и возвращённая коробки и коробка не последней операции — не сдача.
    boxes = {old.id: [_closed(9)], young.id: [_closed(5, BoxStatus.OPEN), _closed(6, BoxStatus.RETURNED),
                                              _closed(1, operation="first")]}
    assert shipped_task_ids(_fake([old, young], boxes, ordered=10, sent=10), [old, young]) == {old.id}
    # Не поместившееся задание не пропускает следующее мелкое вперёд.
    big, small = _job(8), _job(2, launched=1)
    boxes = {big.id: [_closed(1)], small.id: [_closed(2)]}
    assert shipped_task_ids(_fake([big, small], boxes, ordered=5, sent=5), [big, small]) == set()


def test_shipped_tasks_count_shortfalls_ignore_cancelled_ones_and_need_the_whole_order():
    short = _job(10, status=ProductionStatus.DONE, short=3, finished=NOW)
    replacement, cancelled = _job(3, launched=1), _job(5, launched=2, status=ProductionStatus.CANCELLED)
    tasks = [short, replacement, cancelled]
    # 7 сданных + 3 взамен недостающих = 10 отгруженных; отменённое штук не берёт и уезжает с КБ, как раньше.
    assert shipped_task_ids(_fake(tasks, {}, ordered=10, sent=10), tasks) == {short.id, replacement.id, cancelled.id}
    # Задание без коробок, но «Выполнено», идёт раньше запущенного, которое ничего не сдало.
    running, done = _job(10), _job(10, launched=1, status=ProductionStatus.DONE, finished=NOW)
    assert shipped_task_ids(_fake([running, done], {}, ordered=10, sent=10), [running, done]) == {done.id}
    # Отгружено меньше заказа — не уехало ни одно задание (как раньше), даже то, что поместилось бы.
    one = _job(4)
    assert shipped_task_ids(_fake([one], {}, ordered=10, sent=9), [one]) == set()


def test_a_shipped_kb_with_a_started_check_keeps_that_piece_waiting(production_api, monkeypatch):  # noqa: F811
    client, _ = production_api
    task = _task(client, "718К.8", "КБ1", quantity=3)
    _hand(task, 3)
    caliper = _caliper(client)
    serials = {item["position"]: item["serial_id"] for group in _board(client)["groups"] for item in group["items"]}
    first_check = next(check for check in _card(client, serials[1])["checks"] if check["kind"] == "visual")
    started = client.post(f"/api/production/qc/items/{serials[1]}/checks/{first_check['position']}",
                          json={"version": 0, "result": "ok"})
    assert started.status_code == 200, started.text
    _ship(monkeypatch, task)
    project = _project(_board(client), "718К.8")
    kb = _kb(project, "КБ1")
    assert kb["counts"] == _counts(items=3, waiting=1, without_qc=2)
    assert kb["done"] is False and project["active"] is True


def test_a_box_rejected_piece_without_a_journal_row_of_a_shipped_kb_counts_as_reject(production_api, monkeypatch):  # noqa: F811
    client, _ = production_api
    task = _task(client, "719К.9", "КБ1", quantity=2)
    _hand(task, 2)
    with app.state.production_uow_factory() as uow:
        serial = sorted(uow.serials.list_for_task(UUID(task["id"])), key=lambda item: item.position)[0]
        uow.qc_reviews.set_serial_status(serial.id, SerialStatus.DEFECT, serial.status)   # брак, записанный мимо журнала
        uow.commit()
    _ship(monkeypatch, task)
    kb = _kb(_project(_board(client), "719К.9"), "КБ1")
    assert kb["counts"] == _counts(items=2, rejected=1, without_qc=1) and kb["done"] is False
    assert [item["state"] for item in client.get(f"/api/production/qc/tasks/{task['id']}").json()["items"]][0] == "rejected_batch"


def _statements(client, path):
    from sqlalchemy import event

    with app.state.production_uow_factory() as uow:
        engine = uow.session.get_bind()
    seen: list[str] = []

    def capture(*args):
        seen.append(args[2])

    event.listen(engine, "before_cursor_execute", capture)
    try:
        assert client.get(path).status_code == 200
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    return len(seen)


def test_board_reads_each_task_etk_once_and_sibling_kbs_cost_a_bounded_number_of_statements(production_api, monkeypatch):  # noqa: F811
    from app.workflows import qc_items_api

    client, _ = production_api
    first = _task(client, "711К.1", "КБ1", quantity=2)
    _hand(first, 1)
    calls = []
    from app.workflows import coax_vswr_api

    real = coax_vswr_api._task_etk   # доска читает ЭТК через `otk_sample.read_task_etk`, как реестр и окно
    monkeypatch.setattr(coax_vswr_api, "_task_etk", lambda factory, task: calls.append(task.id) or real(factory, task))
    base = _statements(client, "/api/production/qc/board")
    assert calls == [UUID(first["id"])]  # задание доски: ЭТК читается один раз — группами и проектами
    for number in range(2, 5):
        _task(client, "711К.1", f"КБ{number}", quantity=2)  # сёстры проекта, ещё не сданные в ОТК
    many = _statements(client, "/api/production/qc/board")
    assert many - base <= 3 * 14, (base, many)  # на сестру — фиксированный набор чтений, без роста от истории


def _reject_box(client, task, accepted, rejected):
    box = _hand(task, accepted + rejected)
    _as(QUALITY)
    response = client.post(f"/api/production/boxes/{box.id}/qc", json={
        "version": 1, "accepted": accepted, "rejected": rejected, "defect_character": "4.1.1 Длина провода",
        "defect_description": "короче на 5 мм", "instrument_ids": []})
    assert response.status_code == 200, response.text
    return response.json()["inspection_id"]


def _decide_box(client, inspection_id, disposition):
    response = client.post(f"/api/production/qc/rejections/{inspection_id}/decide",
                           json={"disposition": disposition, "act_reference": "Акт 21.12-1"})
    assert response.status_code == 200, response.text


def _decide_box_directly(inspection_id, disposition):
    from app.modules.production.quality import DecideQcRejectionCommand, decide_qc_rejection
    from app.modules.production.traceability import DefectDisposition
    from tests.factories import Actor
    from tests.production.test_api import MASTER_ID

    # Мастер — пользователь ERP: «как есть» (шаг T2) принимает штуки новой коробкой C, её контролёр — он.
    decide_qc_rejection(DecideQcRejectionCommand(
        inspection_id=UUID(inspection_id), disposition=DefectDisposition(disposition), act_reference="Акт 21.12-2",
        actor=Actor(id=MASTER_ID, name="Мастер", department="Производство"), now=NOW), app.state.production_uow_factory())


@pytest.mark.parametrize(("disposition", "rejected", "rework", "scrapped", "accepted", "done"), [
    (None, 1, 0, 0, 3, False),
    ("Доработка", 0, 1, 0, 3, False),               # 0269: на доработке — не списано, КБ не готов
    ("Списание", 0, 0, 1, 3, True),
    ("Использовать как есть", 0, 0, 0, 4, True),    # шаг T2: допущено и принято новой коробкой C — не брак
])
def test_board_and_project_card_show_the_same_reject_count_for_a_batch_kb(production_api, disposition, rejected,  # noqa: F811
                                                                         rework, scrapped, accepted, done):
    """Ревью #1554, п. 4: «Брак» карточки проекта (`project_now.read_defects`) и доски (ждёт решения + выбыл) по одному
    КБ — одно число; оба читают журнал брака коробки (0269, `qc_pieces.box_reject_counts`). Штуки на доработке — не брак
    карточки и не списание доски."""
    from app.workflows.project_now import read_defects

    client, _ = production_api
    task = _task(client, "712К.2", "КБ1", quantity=4, vswr="none")
    inspection = _reject_box(client, task, 3, 1)
    if disposition == "Использовать как есть":   # правило класса дефекта СТО — не предмет этого теста
        _decide_box_directly(inspection, disposition)
    elif disposition:
        _decide_box(client, inspection, disposition)
    kb = _kb(_project(_board(client), "712К.2"), "КБ1")
    with app.state.production_uow_factory() as uow:
        tasks = [uow.production.get(UUID(task["id"]))]
    card = read_defects(app.state.production_uow_factory, tasks)
    counts = kb["counts"]
    assert (counts["rejected"], counts["rework"], counts["scrapped"], counts["accepted"]) == (rejected, rework, scrapped,
                                                                                             accepted)
    assert counts["rejected"] + counts["scrapped"] == sum(card.values()) == rejected + scrapped
    assert kb["done"] is done


def test_a_pending_shop_defect_keeps_the_project_on_the_board_without_changing_the_kb_counts(production_api):  # noqa: F811
    client, operator_id = production_api
    task = _chain(client, operator_id, "shop-q11", quantity=5, stages=("Монтаж",))
    defect = _work(client, operator_id, task, 1, 3, 2)["defect"]
    _as(QUALITY)
    project = next(item for item in _board(client)["projects"] if any(kb["task_id"] == task["id"] for kb in item["kbs"]))
    kb = next(item for item in project["kbs"] if item["task_id"] == task["id"])
    # Ревью #1554, п. 2: брак цеха — отдельной строкой; штуки КБ не трогает (тираж 5 — изделий 5, «Брак» 0).
    assert (kb["shop"], project["shop"], project["active"]) == (2, 2, True)
    assert (kb["counts"]["rejected"], kb["counts"]["items"]) == (0, 5)
    _decide_shop_defect(client, defect, "Списание")
    _as(QUALITY)
    after = [kb for item in _board(client)["projects"] for kb in item["kbs"] if kb["task_id"] == task["id"]]
    assert all(kb["shop"] == 0 for kb in after)


@pytest.fixture()
def file_api(tmp_path, monkeypatch):
    """`production_api` на файловой SQLite с отдельными соединениями, как на сервере: у `production_api` все фабрики
    делят одно соединение StaticPool, и откат чтения техкарт посреди приёмки коробки (`box_vswr_guard`) откатывает и
    уже записанный номер брака — второй брак получает тот же Б-номер (только в тестовой обвязке)."""
    from sqlalchemy import create_engine
    from tests.production import test_api

    url = f"sqlite+pysqlite:///{(tmp_path / 'qc.db').as_posix()}"
    monkeypatch.setattr(test_api, "create_engine", lambda *_args, **_kwargs: create_engine(url))
    generator = test_api.production_api.__wrapped__()
    yield next(generator)
    # `close()` would only raise GeneratorExit at the yield and skip `production_api`'s teardown (it left three
    # dependency overrides on the app for the next test on the worker); run the teardown to its end instead.
    next(generator, None)


def test_two_box_rejects_in_a_row_get_different_defect_numbers(file_api):
    client, _ = file_api
    task = _task(client, "714К.4", "КБ1", quantity=4, vswr="none")
    numbers = []
    for minutes in (0, 1):
        box = _hand(task, 2, minutes=minutes)
        _as(QUALITY)
        response = client.post(f"/api/production/boxes/{box.id}/qc", json={
            "version": 1, "accepted": 1, "rejected": 1, "defect_character": "4.1.1 Длина провода",
            "defect_description": "короче на 5 мм", "instrument_ids": []})
        assert response.status_code == 200, response.text
        numbers.append(response.json()["defect_number"])
    assert numbers[0] and numbers[1] and numbers[0] != numbers[1], numbers


def test_scan_says_that_the_kb_of_the_box_is_shipped(production_api, monkeypatch):  # noqa: F811
    """Коробка отгруженной КБ на доске не стоит: скан не называет её ждущей, иначе окно предложит вместо неё другую."""
    client, _ = production_api
    task = _task(client, "710К.9", "КБ1", quantity=4, vswr="none")
    box = _hand(task, 4)
    with app.state.production_uow_factory() as uow:
        uow.session.get(ProductionBoxRow, box.id).code = "710К.9·КБ1·26.12·С01·1"
        uow.commit()
    scan = lambda: [item["state"] for item in client.get("/api/production/qc/scan", params={"q": "710К9 КБ1 2612 С01 1"}).json()["boxes"]]  # noqa: E731
    assert scan() == ["waiting"]
    _ship(monkeypatch, task)
    assert scan() == ["shipped"]
