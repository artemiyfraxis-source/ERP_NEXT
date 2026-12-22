"""Журнал брака коробки ОТК (0269, `qc_pieces.py`, план «ОТК: возврат доработки по коробке», шаг T1): строки пишутся с
приёмкой коробки, «Списание» их закрывает, «Доработка» — нет (КБ не готов), «Списать остаток доработки» закрывает
остаток; доска, карточка проекта и правила базы держат одно и то же."""

import re
from datetime import timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.main import app
from app.modules.production.infrastructure import (
    ProductionQcDecisionRow,
    ProductionQcRejectedPieceRow,
    ProductionSerialRow,
)
from app.modules.production.qc_pieces import (
    BOX_REJECT_REFUSALS,
    SCRAPPED_BY_BOX,
    BoxRejectCounts,
    PieceOutcome,
    RejectedPiece,
    box_reject_counts,
    count_pieces,
)
from app.modules.production.quality import InspectBoxCommand, inspect_box_in_transaction
from app.modules.production.traceability import DefectDisposition, QcDecision
from app.shared.persistence import AuditEventRow
from tests.factories import Actor
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_qc_board_projects import (  # noqa: F401
    _decide_box,
    _decide_box_directly,
    _kb,
    _project,
    _reject_box,
    _task,
    file_api,
)
from tests.production.test_qc_items import (
    QUALITY,
    _board,
    _caliper,
    _coax_task,
    _decide,
    _hand,
    _items,
    _pass_manual_checks,
)
from tests.workflows.test_coax_vswr_api import BAD, NOW, _as, _body, _instrument

MASTER = {"production": "edit"}


def _pieces(inspection_id) -> list[SimpleNamespace]:
    columns = ("serial_id", "released_at", "rework_box_id", "outcome", "closed_at", "closed_by")
    with app.state.production_uow_factory() as uow:
        return [SimpleNamespace(**{name: getattr(row, name) for name in columns})
                for row in uow.session.scalars(select(ProductionQcRejectedPieceRow).where(
                    ProductionQcRejectedPieceRow.inspection_id == UUID(inspection_id)))]


def _defect_serials(task) -> set[UUID]:
    with app.state.production_uow_factory() as uow:
        return set(uow.session.scalars(select(ProductionSerialRow.id).where(
            ProductionSerialRow.task_id == UUID(task["id"]), ProductionSerialRow.status == "Брак")))


def _scrap_rest(client, inspection_id, pieces, reason="Не восстанавливается: оплавлен диэлектрик"):
    return client.post(f"/api/production/qc/rejections/{inspection_id}/scrap-rework-rest",
                       json={"pieces": pieces, "reason": reason})


def _card_defects(task) -> int:
    from app.workflows.project_now import read_defects

    with app.state.production_uow_factory() as uow:
        tasks = [uow.production.get(UUID(task["id"]))]
    return sum(read_defects(app.state.production_uow_factory, tasks).values())


# --- свёртка ----------------------------------------------------------------------------------------------------------


def test_each_piece_counts_once_by_its_open_row_else_by_its_terminal_outcome():
    task, other = uuid4(), uuid4()
    first, second, third, fourth, fifth = (uuid4() for _ in range(5))
    rework = DefectDisposition.REWORK

    def piece(serial, disposition=None, outcome=None, box=None, task_id=task):
        return RejectedPiece(inspection_id=uuid4(), serial_id=serial, task_id=task_id, disposition=disposition,
                             outcome=outcome, rework_box_id=box)

    counts = count_pieces([
        piece(first),                                                   # ждёт решения
        piece(second, rework),                                          # на доработке
        piece(third, rework, PieceOutcome.REJECTED_AGAIN, box=uuid4()), # снова брак по коробке R …
        piece(third),                                                   # … новая строка ждёт решения
        piece(fourth, rework, PieceOutcome.ACCEPTED, box=uuid4()),      # принято после доработки — не этот брак
        piece(fifth, DefectDisposition.USE_AS_IS),                      # «как есть» до шага T2
        piece(uuid4(), DefectDisposition.SCRAP, PieceOutcome.SCRAPPED, task_id=other),
    ])
    mine = counts[task]
    assert (mine.pending, mine.rework, mine.rechecking, mine.use_as_is, mine.scrapped, mine.conceded) == (2, 1, 0, 1, 0, 0)
    assert mine.states == {first: "pending", second: "rework", third: "pending", fifth: "use_as_is"}
    assert (mine.written_off, mine.defects) == (1, 3)
    assert counts[other].scrapped == 1 and counts[other].defects == 1
    assert BoxRejectCounts().defects == 0


# --- поток по HTTP ----------------------------------------------------------------------------------------------------


def test_a_box_reject_writes_one_open_row_per_rejected_item(production_api):  # noqa: F811
    client, _ = production_api
    task = _task(client, "720К.1", "КБ1", quantity=5, vswr="none")
    inspection = _reject_box(client, task, 3, 2)
    rows = _pieces(inspection)
    assert {row.serial_id for row in rows} == _defect_serials(task) and len(rows) == 2
    assert all(row.outcome is None and row.closed_at is None and row.closed_by is None and row.released_at is None
               and row.rework_box_id is None for row in rows)
    kb = _kb(_project(_board(client), "720К.1"), "КБ1")
    assert (kb["counts"]["rejected"], kb["counts"]["accepted"], kb["done"]) == (2, 3, False)


def test_scrap_closes_the_rows_with_its_author_and_time(production_api):  # noqa: F811
    client, _ = production_api
    task = _task(client, "720К.2", "КБ1", quantity=3, vswr="none")
    inspection = _reject_box(client, task, 2, 1)
    _as(MASTER, name="Мастер")
    _decide_box(client, inspection, "Списание")
    (row,) = _pieces(inspection)
    assert (row.outcome, row.closed_by) == ("scrapped", "Мастер") and row.closed_at is not None
    assert _defect_serials(task) == {row.serial_id}   # статус изделия не меняется: «Брак», коробка та же


def test_rework_is_not_a_write_off_until_the_rest_is_scrapped(production_api):  # noqa: F811
    client, _ = production_api
    task = _task(client, "720К.3", "КБ1", quantity=4, vswr="none")
    inspection = _reject_box(client, task, 2, 2)
    _as(MASTER, name="Мастер")
    _decide_box(client, inspection, "Доработка")
    assert all(row.outcome is None for row in _pieces(inspection))
    kb = _kb(_project(_board(client), "720К.3"), "КБ1")
    assert (kb["counts"]["rework"], kb["counts"]["scrapped"], kb["counts"]["rejected"], kb["done"]) == (2, 0, 0, False)
    assert _card_defects(task) == 0   # на доработке — не брак карточки проекта

    _as(MASTER, name="Мастер")
    assert _scrap_rest(client, inspection, 2, reason="  ").status_code == 422
    stale = _scrap_rest(client, inspection, 1)
    assert stale.status_code == 409 and "уже 2 шт" in stale.json()["detail"]
    done = _scrap_rest(client, inspection, 2)
    assert done.status_code == 200, done.text
    assert done.json() == {"inspection_id": inspection, "scrapped": 2}

    rows = _pieces(inspection)
    assert {row.outcome for row in rows} == {"scrapped"} and {row.closed_by for row in rows} == {"Мастер"}
    with app.state.production_uow_factory() as uow:
        decision = uow.session.scalar(select(ProductionQcDecisionRow).where(
            ProductionQcDecisionRow.inspection_id == UUID(inspection)))
        assert decision.disposition == "Доработка"
        assert decision.act_reference == "Акт 21.12-1; остаток 2 шт списан: Не восстанавливается: оплавлен диэлектрик"
        (event,) = uow.session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == "production.qc_rework_rest_scrapped"))
        assert event.aggregate_id == UUID(inspection) and event.details["scrapped"] == 2
        assert (event.details["before_disposition"], event.details["before_act_reference"]) == ("Доработка",
                                                                                                 "Акт 21.12-1")
        assert event.details["box"] and "before" not in event.details
    kb = _kb(_project(_board(client), "720К.3"), "КБ1")
    assert (kb["counts"]["rework"], kb["counts"]["scrapped"], kb["done"]) == (0, 2, True)
    assert _card_defects(task) == 2
    again = _scrap_rest(client, inspection, 2)
    assert again.status_code == 422 and "нечего" in again.json()["detail"]


@pytest.mark.parametrize("disposition", [None, "Списание", "Использовать как есть"])
def test_only_a_rework_decision_has_a_rest_to_scrap(production_api, disposition):  # noqa: F811
    client, _ = production_api
    task = _task(client, "720К.4", "КБ1", quantity=2, vswr="none")
    inspection = _reject_box(client, task, 1, 1)
    if disposition == "Использовать как есть":
        _decide_box_directly(inspection, disposition)
    elif disposition:
        _as(MASTER, name="Мастер")
        _decide_box(client, inspection, disposition)
    _as(MASTER, name="Мастер")
    refused = _scrap_rest(client, inspection, 1)
    assert refused.status_code == 422 and "«Доработка»" in refused.json()["detail"]
    assert _scrap_rest(client, str(uuid4()), 1).status_code == 404


def test_scrapping_the_rest_needs_the_right_to_decide_rejects(production_api):  # noqa: F811
    client, _ = production_api
    task = _task(client, "720К.5", "КБ1", quantity=2, vswr="none")
    inspection = _reject_box(client, task, 1, 1)
    _as(MASTER, name="Мастер")
    _decide_box(client, inspection, "Доработка")
    _as({"quality": "edit", "production": "view"})
    assert _scrap_rest(client, inspection, 1).status_code == 403
    assert all(row.outcome is None for row in _pieces(inspection))


def test_a_box_decided_by_items_closes_its_rows_with_the_scrap_decision(production_api):  # noqa: F811
    """Путь `qc_items.finalize_task_boxes`: коробка, решённая по изделиям, и «Списание» на неё — одна транзакция."""
    client, _ = production_api
    task = _task(client, "720К.6", "КБ1", quantity=2, vswr="none")
    box = _hand(task, 2)
    actor = Actor(name="Контролёр", department="ОТК")
    with app.state.production_uow_factory() as uow:
        uow.serials.ensure_task(UUID(task["id"]), task["number"], 2)
        uow.session.flush()
        first, second = (serial.id for serial in uow.serials.list_for_task(UUID(task["id"])))
        _box, inspection, _serials = inspect_box_in_transaction(InspectBoxCommand(
            box_id=box.id, expected_version=1, accepted=1, rejected=1, defect_character="4.1.1 Длина",
            defect_description="коротко", instrument_ids=(), actor=actor, now=NOW,
            accepted_serial_ids=(first,), rejected_serial_ids=(second,), defect_number="Б-000777-1"), uow)
        uow.qc.add_decision(QcDecision(id=uuid4(), inspection_id=inspection.id, disposition=DefectDisposition.SCRAP,
                                       decided_by="Мастер", decided_at=NOW, act_reference="Акт 1"))
        uow.commit()
    (row,) = _pieces(str(inspection.id))
    assert (row.serial_id, row.outcome, row.closed_by) == (second, "scrapped", "Мастер")


def test_an_items_mode_kb_counts_its_box_rejects_from_the_journal(production_api):  # noqa: F811
    """КБ по изделиям, брак коробкой: у изделия нет решения ОТК — раньше оно считалось «не сдано»."""
    client, _ = production_api
    task = _task(client, "720К.7", "КБ1", quantity=3, vswr="all")
    inspection = _reject_box(client, task, 0, 2)
    kb = _kb(_project(_board(client), "720К.7"), "КБ1")
    assert kb["batch"] is False
    assert (kb["counts"]["rejected"], kb["counts"]["idle"]) == (2, 1)
    serial = sorted(_defect_serials(task), key=str)[0]

    def refusal() -> str:
        _as(MASTER, name="Мастер")
        response = client.post(f"/api/production/qc/items/{serial}/disposition",
                               json={"version": 1, "disposition": "Списание", "act_reference": "Акт 1"})
        assert response.status_code == 422, response.text
        return response.json()["detail"]

    # Решение по изделию, забракованному коробкой, — по коробке; отказ называет состояние изделия (ревью #1564).
    assert refusal() == BOX_REJECT_REFUSALS["pending"]
    _decide_box(client, inspection, "Доработка")
    kb = _kb(_project(_board(client), "720К.7"), "КБ1")
    assert (kb["counts"]["rework"], kb["counts"]["rejected"], kb["counts"]["scrapped"]) == (2, 0, 0)
    # Шаг T2: «Доработка» выдаёт изделие монтажнику («На доработке», без коробки) — решения по изделию у него нет,
    # отказ `qc_items.dispose_item` общий.
    assert refusal() == "У изделия нет брака ОТК на решение"
    assert _scrap_rest(client, inspection, 2).status_code == 200
    assert refusal() == SCRAPPED_BY_BOX and "уже списано коробкой" in SCRAPPED_BY_BOX


def test_a_kb_owed_by_a_box_reject_stays_on_the_board_after_the_recent_window(file_api):  # noqa: F811
    """Ревью #1564 п. 1: приёмка старше ACCEPTED_DAYS, «Доработка» (и брак без решения) — проект всё ещё в «Проектах в
    ОТК» со штуками; списан остаток — проект уходит, как любой закрытый."""
    from app.shared.clock import moscow_now
    from app.workflows.qc_items_api import ACCEPTED_DAYS

    client, _ = file_api
    rework = _task(client, "723К.1", "КБ1", quantity=4, vswr="none")
    inspection = _reject_box(client, rework, 3, 1)
    _as(MASTER, name="Мастер")
    _decide_box(client, inspection, "Доработка")
    undecided = _task(client, "723К.2", "КБ1", quantity=2, vswr="none")
    box = _hand(undecided, 2, minutes=3)
    _as(QUALITY)
    assert client.post(f"/api/production/boxes/{box.id}/qc", json={
        "version": 1, "accepted": 1, "rejected": 1, "defect_character": "4.1.1 Длина провода",
        "defect_description": "короче", "instrument_ids": []}).status_code == 200
    app.dependency_overrides[moscow_now] = lambda: NOW + timedelta(days=ACCEPTED_DAYS + 1)
    _as(QUALITY)
    board = _board(client)
    assert board["batch_history"] == []   # приёмки вне окна
    project = _project(board, "723К.1")
    kb = _kb(project, "КБ1")
    assert (project["active"], kb["counts"]["rework"], kb["counts"]["accepted"], kb["done"]) == (True, 1, 3, False)
    assert _kb(_project(board, "723К.2"), "КБ1")["counts"]["rejected"] == 1
    _as(MASTER, name="Мастер")
    assert _scrap_rest(client, inspection, 1).status_code == 200
    _as(QUALITY)
    assert "723К.1" not in {item["project"] for item in _board(client)["projects"]}


@pytest.mark.parametrize("race", ["row closed", "act amended"])
def test_scrapping_the_rest_refuses_what_changed_after_it_was_read(production_api, monkeypatch, race):  # noqa: F811
    """Ревью #1564: обе проверки «Списать остаток» на запись — строка закрыта или акт дописан другим после чтения
    (на PostgreSQL READ COMMITTED UPDATE видит чужой коммит). Здесь «другой» пишет в той же транзакции сразу после
    чтения: отказ 409, откат — ни строк, ни акта не тронуто."""
    from app.modules.production.infrastructure import SqlAlchemyQcRepository

    client, _ = production_api
    task = _task(client, "724К.1", "КБ1", quantity=3, vswr="none")
    inspection = _reject_box(client, task, 1, 2)
    _as(MASTER, name="Мастер")
    _decide_box(client, inspection, "Доработка")
    if race == "row closed":
        original = SqlAlchemyQcRepository.rejected_pieces_of

        def read_then_other_closes(self, inspection_id):
            found = original(self, inspection_id)
            self.session.execute(update(ProductionQcRejectedPieceRow).where(
                ProductionQcRejectedPieceRow.inspection_id == inspection_id,
                ProductionQcRejectedPieceRow.serial_id == found[0].serial_id,
            ).values(outcome="scrapped", closed_at=NOW, closed_by="Другой"))
            return found

        monkeypatch.setattr(SqlAlchemyQcRepository, "rejected_pieces_of", read_then_other_closes)
        detail = "Остаток доработки изменился — обновите страницу"
    else:
        original = SqlAlchemyQcRepository.decision_for

        def read_then_other_amends(self, inspection_id):
            found = original(self, inspection_id)
            self.session.execute(update(ProductionQcDecisionRow).where(
                ProductionQcDecisionRow.inspection_id == inspection_id).values(act_reference="Акт 21.12-1; правка"))
            return found

        monkeypatch.setattr(SqlAlchemyQcRepository, "decision_for", read_then_other_amends)
        detail = "Решение по браку изменилось — обновите страницу"
    refused = _scrap_rest(client, inspection, 2)
    assert (refused.status_code, refused.json()["detail"]) == (409, detail)
    monkeypatch.undo()
    assert all(row.outcome is None for row in _pieces(inspection))
    with app.state.production_uow_factory() as uow:
        assert uow.session.scalar(select(ProductionQcDecisionRow.act_reference).where(
            ProductionQcDecisionRow.inspection_id == UUID(inspection))) == "Акт 21.12-1"


def test_project_card_counts_an_item_reject_once_and_not_on_rework_or_as_is(production_api):  # noqa: F811
    """Ревью #1564: правила `rejected_by_task` (КБ по изделиям): брак без решения — брак; «Доработка» и «как есть» —
    нет; «Списание» — брак, а после приёмки коробки по изделиям его считает журнал — один раз, не два."""
    from app.modules.production.infrastructure import ProductionQcReviewRow

    client, _ = production_api
    task = _coax_task(client, "qc-pieces-card", quantity=1)
    _hand(task, 1)
    caliper, analyser = _caliper(client), _instrument(client)
    (serial_id,) = (item["serial_id"] for item in _items(_board(client), "waiting"))
    version = _pass_manual_checks(client, serial_id, caliper)
    assert client.post("/api/production/vswr", json=_body(task, analyser, BAD, position=1)).status_code == 200
    assert _decide(client, serial_id, version, "reject", defect_character="5.8.1 КСВН вне нормы",
                   defect_description="КСВН 1,42 > 1,35").status_code == 200
    task_id = UUID(task["id"])

    def by_task():
        with app.state.production_uow_factory() as uow:
            return uow.qc_reviews.rejected_by_task([task_id])

    def decided(disposition):
        with app.state.production_uow_factory() as uow:
            uow.session.execute(update(ProductionQcReviewRow).where(
                ProductionQcReviewRow.serial_id == UUID(serial_id)).values(
                    disposition=disposition, disposed_at=NOW if disposition else None,
                    disposed_by="Мастер" if disposition else "", act_reference="Акт 1" if disposition else ""))
            uow.commit()

    assert by_task() == {task_id: 1} and _card_defects(task) == 1
    for disposition, expected in (("Доработка", {}), ("Использовать как есть", {}), ("Списание", {task_id: 1})):
        decided(disposition)
        assert by_task() == expected, disposition
    decided(None)

    _as(MASTER, name="Мастер")
    review_version = _items(_board(client), "rejected")[0]["review_version"]
    disposed = client.post(f"/api/production/qc/items/{serial_id}/disposition", json={
        "version": review_version, "disposition": "Списание", "act_reference": "Акт 22.12-01"})
    assert disposed.status_code == 200, disposed.text
    with app.state.production_uow_factory() as uow:
        rows = uow.session.execute(select(ProductionQcRejectedPieceRow.serial_id, ProductionQcRejectedPieceRow.outcome)).all()
    assert rows == [(UUID(serial_id), "scrapped")]   # коробка принята по изделиям — изделие в журнале
    assert by_task() == {} and _card_defects(task) == 1


def test_the_board_with_box_rejects_reads_them_in_a_bounded_number_of_statements(file_api):  # noqa: F811
    """`file_api`: отдельные соединения, как на сервере (у StaticPool второй брак получил бы тот же Б-номер)."""
    from tests.production.test_qc_board_projects import _statements

    client, _ = file_api
    first = _task(client, "721К.1", "КБ1", quantity=8, vswr="none")
    _reject_box(client, first, 1, 1)
    _as(QUALITY)
    base = _statements(client, "/api/production/qc/board")
    for minutes in range(1, 4):   # ещё три брака коробок того же КБ: решённые и нет
        box = _hand(first, 2, minutes=minutes)
        _as(QUALITY)
        response = client.post(f"/api/production/boxes/{box.id}/qc", json={
            "version": 1, "accepted": 0, "rejected": 2, "defect_character": "4.1.1 Длина провода",
            "defect_description": "короче на 5 мм", "instrument_ids": []})
        assert response.status_code == 200, response.text
        if minutes == 2:
            _as(MASTER, name="Мастер")
            _decide_box(client, response.json()["inspection_id"], "Доработка")
    _as(QUALITY)
    many = _statements(client, "/api/production/qc/board")
    assert many - base <= 2, (base, many)   # брак коробок — один запрос журнала и два «без решения» на всю доску
    kb = _kb(_project(_board(client), "721К.1"), "КБ1")
    assert (kb["counts"]["rejected"], kb["counts"]["rework"], kb["counts"]["accepted"]) == (5, 2, 1)


# --- правила базы -----------------------------------------------------------------------------------------------------


def _one_open_row(client):
    task = _task(client, "722К.1", "КБ1", quantity=2, vswr="none")
    inspection = _reject_box(client, task, 1, 1)
    (row,) = _pieces(inspection)
    return task, UUID(inspection), row.serial_id


@pytest.mark.parametrize(("values", "check"), [
    ({"outcome": "lost", "closed_at": NOW, "closed_by": "М"}, "ck_production_qc_rejected_piece_outcome"),
    # `closed` alone: each row satisfies `closed_by` (closed with an author / open without one).
    ({"outcome": "scrapped", "closed_by": "М"}, "ck_production_qc_rejected_piece_closed"),
    ({"closed_at": NOW}, "ck_production_qc_rejected_piece_closed"),
    ({"outcome": "scrapped", "closed_at": NOW, "closed_by": "  "}, "ck_production_qc_rejected_piece_closed_by"),
    ({"outcome": "scrapped", "closed_at": NOW}, "ck_production_qc_rejected_piece_closed_by"),
    ({"outcome": "accepted", "closed_at": NOW, "closed_by": "М"}, "ck_production_qc_rejected_piece_rework_box"),
    ({"outcome": "rejected_again", "closed_at": NOW, "closed_by": "М"}, "ck_production_qc_rejected_piece_rework_box"),
])
def test_the_database_refuses_an_impossible_row(production_api, values, check):  # noqa: F811
    client, _ = production_api
    _task_, inspection, serial = _one_open_row(client)
    with app.state.production_uow_factory() as uow:
        # The exact name: `…_closed` is a prefix of `…_closed_by`.
        with pytest.raises(IntegrityError, match=re.escape(check) + r"(?!\w)"):
            uow.session.execute(update(ProductionQcRejectedPieceRow).where(
                ProductionQcRejectedPieceRow.inspection_id == inspection).values(**values))
            uow.session.flush()


def test_a_rework_box_needs_the_release_and_an_item_has_one_open_row(file_api):  # noqa: F811
    client, _ = file_api
    task, inspection, serial = _one_open_row(client)
    box = _hand(task, 1, minutes=9)
    with app.state.production_uow_factory() as uow:
        with pytest.raises(IntegrityError, match="ck_production_qc_rejected_piece_released"):
            uow.session.execute(update(ProductionQcRejectedPieceRow).where(
                ProductionQcRejectedPieceRow.inspection_id == inspection).values(rework_box_id=box.id))
    second = _hand(_task(client, "722К.2", "КБ1", quantity=1, vswr="none"), 1, minutes=11)
    _as(QUALITY)
    response = client.post(f"/api/production/boxes/{second.id}/qc", json={
        "version": 1, "accepted": 0, "rejected": 1, "defect_character": "4.1.1 Длина провода",
        "defect_description": "короче", "instrument_ids": []})
    assert response.status_code == 200, response.text
    other = response.json()["inspection_id"]
    with app.state.production_uow_factory() as uow:
        with pytest.raises(IntegrityError, match="UNIQUE|ux_production_qc_rejected_piece_open"):
            uow.session.add(ProductionQcRejectedPieceRow(inspection_id=UUID(other), serial_id=serial))
            uow.session.flush()
    with app.state.production_uow_factory() as uow:   # закрытая строка — не мешает новой открытой
        uow.session.execute(update(ProductionQcRejectedPieceRow).where(
            ProductionQcRejectedPieceRow.inspection_id == inspection).values(
                released_at=NOW, rework_box_id=box.id, outcome="rejected_again", closed_at=NOW + timedelta(hours=1),
                closed_by="Контролёр"))
        uow.session.add(ProductionQcRejectedPieceRow(inspection_id=UUID(other), serial_id=serial))
        uow.session.flush()
        counts = box_reject_counts(uow, [UUID(task["id"])])
        assert counts == {} or counts[UUID(task["id"])].pending == 0
        uow.session.rollback()


def test_the_database_refuses_an_unknown_decision_word(production_api):  # noqa: F811
    client, _ = production_api
    task = _task(client, "722К.3", "КБ1", quantity=2, vswr="none")
    inspection = _reject_box(client, task, 1, 1)
    with app.state.production_uow_factory() as uow:
        with pytest.raises(IntegrityError, match="ck_production_qc_decision_disposition"):
            uow.session.add(ProductionQcDecisionRow(id=uuid4(), inspection_id=UUID(inspection), disposition="Ремонт",
                                                    decided_by="М", decided_at=NOW, act_reference="А"))
            uow.session.flush()
