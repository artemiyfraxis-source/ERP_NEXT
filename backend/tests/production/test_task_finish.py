"""Закрытие задания (0239): «Выполнено» хранит момент, автора и основание — этапы, сдачу площадки или отгрузку;
«Вернуть в работу» их снимает; «План и факт» берёт момент закрытия из задания (владелец 03.12.2026: ПЗ-0022
«опоздание 42 дн», хотя изделия отгружены)."""

import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from alembic import command
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from app.main import app
from app.modules.production.domain import (
    FinishBasis, ProductionOperation, ProductionStatus, ProductionTask, ProductionValidationError,
)
from app.shared.clock import moscow_now
from tests.migrations.seed_any_revision import seed
from tests.production.test_api import MASTER_ID, _as, launch_from_card, production_api  # noqa: F401 — фикстура
from tests.production.test_box_luhn_migration import _config

NOW = datetime(2026, 12, 3, 10, 0)
PARENT = "0238_access_setter_sections"
REVISION = "0239_production_task_finish"


def _task(quantity=3) -> ProductionTask:
    operation = ProductionOperation(
        id=uuid4(), position=1, code="OP-01", stage="Сборка", description="", seconds_per_unit=Decimal(60),
        setup_seconds=Decimal(0), norm_seconds=180,
    )
    return ProductionTask.create(
        number="ПЗ-0022", source_idempotency_key="key-22", source_fingerprint="fp", project="591К.3", item="КБ1",
        name="Жгут", quantity=quantity, fulfillment_request_id=None, deadline=None, launched_by="Мастер",
        operations=(operation,), created_at=NOW - timedelta(days=50),
    )


def _closure(task: ProductionTask):
    return task.status, task.finished_at, task.finished_by, task.finish_basis


# --- домен --------------------------------------------------------------------------------------------------------


def test_complete_records_the_moment_the_author_and_the_basis():
    task = _task()

    by_stages = task.complete(Decimal(3), Decimal(3), basis=FinishBasis.STAGES, at=NOW, by=" Мастер ")
    by_delivery = task.complete(Decimal(3), Decimal(3), basis=FinishBasis.DELIVERY, at=NOW, by="Кладовщик ЖУК")

    assert _closure(by_stages) == (ProductionStatus.DONE, NOW, "Мастер", FinishBasis.STAGES)
    assert by_delivery.finish_basis is FinishBasis.DELIVERY and by_delivery.version == task.version + 1


def test_close_by_shipment_needs_no_reported_stages_and_keeps_the_shipment_moment():
    task = _task()
    shipped_at = NOW - timedelta(days=40)

    closed = task.close_by_shipment(at=shipped_at, by="Кладовщик")

    assert _closure(closed) == (ProductionStatus.DONE, shipped_at, "Кладовщик", FinishBasis.SHIPMENT)
    assert closed.version == task.version + 1


def test_closing_refuses_a_missing_author_or_moment_and_a_shipment_basis_through_complete():
    task = _task()

    with pytest.raises(ProductionValidationError, match="кто закрывает"):
        task.close_by_shipment(at=NOW, by="  ")
    with pytest.raises(ProductionValidationError, match="момент закрытия"):
        task.complete(Decimal(3), Decimal(3), basis=FinishBasis.STAGES, at=None, by="Мастер")
    with pytest.raises(ProductionValidationError, match="отдельный переход"):
        task.complete(Decimal(3), Decimal(3), basis=FinishBasis.SHIPMENT, at=NOW, by="Мастер")
    with pytest.raises(ProductionValidationError, match="сдано 1 из 3"):
        task.complete(Decimal(1), Decimal(3), basis=FinishBasis.STAGES, at=NOW, by="Мастер")


def test_closing_twice_or_a_cancelled_task_is_refused():
    done = _task().close_by_shipment(at=NOW, by="Кладовщик")
    cancelled = _task().set_cancelled(True)

    with pytest.raises(ProductionValidationError, match="уже в статусе «Выполнено»"):
        done.close_by_shipment(at=NOW, by="Кладовщик")
    with pytest.raises(ProductionValidationError, match="перевести в «Выполнено» нельзя"):
        cancelled.close_by_shipment(at=NOW, by="Кладовщик")


def test_reopen_clears_the_closure():
    done = _task().close_by_shipment(at=NOW, by="Кладовщик")

    reopened = done.reopen()

    assert _closure(reopened) == (ProductionStatus.RUNNING, None, None, None)


# --- приложение и хранение -----------------------------------------------------------------------------------------


def _stored(task_id):
    with app.state.production_uow_factory() as uow:
        return uow.production.get(UUID(task_id))


def _launch(client, key, ops=(("", "Сборка", 0, 0),), quantity=3):
    response = launch_from_card(client, key, "591К.3", "КБ1", quantity, list(ops))
    assert response.status_code == 200, response.text
    return response.json()["task"]


def test_shop_done_button_stores_stages_basis_and_return_to_work_clears_it(production_api):
    client, operator_id = production_api
    task = _launch(client, "finish-stages")
    operation = task["operations"][0]
    assigned = client.post(
        f"/api/production/tasks/{task['id']}/operations/{operation['id']}/assign",
        json={"version": task["version"], "operator_ids": [str(operator_id)]},
    )
    assert assigned.status_code == 200, assigned.text
    _as(operator_id, "Оператор", {"operator"}, {"myops": "edit"})
    started = client.post(f"/api/production/tasks/{task['id']}/operations/{operation['id']}/work/start", json={})
    assert started.status_code == 200, started.text
    submitted = client.post(f"/api/production/work/{started.json()['session']['id']}/submit", json={"good_quantity": "3"})
    assert submitted.status_code == 200, submitted.text
    _as(MASTER_ID, "Мастер", {"foreman"}, {"production": "edit", "myops": "edit"})
    current = _stored(task["id"])
    app.dependency_overrides[moscow_now] = lambda: NOW

    done = client.post(f"/api/production/tasks/{task['id']}/status", json={"version": current.version, "done": True})
    closed = _stored(task["id"])
    reopened = client.post(f"/api/production/tasks/{task['id']}/status", json={"version": closed.version, "done": False})

    assert done.status_code == 200, done.text
    shown = done.json()["task"]
    assert (shown["finished_by"], shown["finish_basis"]) == ("Мастер", "stages")
    assert datetime.fromisoformat(shown["finished_at"]).replace(tzinfo=None) == NOW
    assert reopened.json()["task"]["finished_at"] is None and reopened.json()["task"]["finish_basis"] is None
    assert (closed.status, closed.finished_at.replace(tzinfo=None), closed.finished_by, closed.finish_basis) == (
        ProductionStatus.DONE, NOW, "Мастер", FinishBasis.STAGES,
    )
    assert reopened.status_code == 200, reopened.text
    assert _closure(_stored(task["id"])) == (ProductionStatus.RUNNING, None, None, None)


def test_site_delivery_of_the_whole_run_stores_delivery_basis_and_cancelling_it_clears(production_api):
    client, _operator_id = production_api
    task = _launch(client, "finish-delivery", quantity=10)
    handed = client.post(f"/api/production/tasks/{task['id']}/handover", json={"version": task["version"], "site": "ЖУК"}).json()["task"]
    app.dependency_overrides[moscow_now] = lambda: NOW

    delivered = client.post(f"/api/production/tasks/{task['id']}/deliveries", json={"version": handed["version"]}).json()
    closed = _stored(task["id"])
    cancelled = client.post(
        f"/api/production/tasks/{task['id']}/deliveries/{delivered['delivery']['id']}/cancel",
        json={"version": delivered["task"]["version"]},
    )

    assert (closed.status, closed.finished_at.replace(tzinfo=None), closed.finished_by, closed.finish_basis) == (
        ProductionStatus.DONE, NOW, "Мастер", FinishBasis.DELIVERY,
    )
    assert cancelled.status_code == 200, cancelled.text
    assert _closure(_stored(task["id"])) == (ProductionStatus.RUNNING, None, None, None)


def test_cancelling_a_site_delivery_keeps_a_task_closed_by_shipment(production_api):
    """Ревью #1167: отмена сдачи площадки не возвращает в работу задание, закрытое по отгрузке — его основание
    отгрузка, а не сданное."""
    client, _operator_id = production_api
    task = _launch(client, "finish-shipment-site", quantity=10)
    handed = client.post(f"/api/production/tasks/{task['id']}/handover", json={"version": task["version"], "site": "ЖУК"}).json()["task"]
    delivered = client.post(f"/api/production/tasks/{task['id']}/deliveries",
                            json={"version": handed["version"], "quantity": 4}).json()
    assert delivered["task"]["status"] == "Запущено"
    with app.state.production_uow_factory() as uow:
        uow.production.add(uow.production.get(UUID(task["id"])).close_by_shipment(at=NOW, by="Кладовщик"))
        uow.commit()
    shipped = _stored(task["id"])

    cancelled = client.post(
        f"/api/production/tasks/{task['id']}/deliveries/{delivered['delivery']['id']}/cancel",
        json={"version": shipped.version},
    )

    assert cancelled.status_code == 200, cancelled.text
    stored = _stored(task["id"])
    assert (stored.status, stored.finish_basis, stored.finished_by) == (ProductionStatus.DONE, FinishBasis.SHIPMENT, "Кладовщик")
    assert stored.finished_at.replace(tzinfo=None) == NOW and stored.version == shipped.version + 1


def test_shipment_closure_is_stored_and_plan_vs_fact_finishes_at_the_shipment_without_shortfall(production_api):
    client, operator_id = production_api
    task = launch_from_card(client, "finish-shipment", "591К.3", "КБ1", 10, [("CUT_WIRE+2crimp", "Резка", 60, 0)]).json()["task"]
    operation = task["operations"][0]
    assigned = client.post(
        f"/api/production/tasks/{task['id']}/operations/{operation['id']}/assign",
        json={"version": task["version"], "operator_ids": [str(operator_id)]},
    )
    assert assigned.status_code == 200, assigned.text
    assert client.post("/api/production/plan/baseline").status_code == 201
    planned_finish = datetime.fromisoformat(client.get("/api/production/plan/baseline").json()["rows"][0]["planned_finish"])
    shipped_at = planned_finish.replace(tzinfo=None) + timedelta(days=2)
    with app.state.production_uow_factory() as uow:
        uow.production.add(uow.production.get(UUID(task["id"])).close_by_shipment(at=shipped_at, by="Кладовщик"))
        uow.commit()
    # Через 40 дней после отгрузки опоздание не растёт: конец — момент отгрузки.
    app.dependency_overrides[moscow_now] = lambda: shipped_at + timedelta(days=40)

    row = client.get("/api/production/plan/baseline").json()["rows"][0]

    stored = _stored(task["id"])
    assert (stored.status, stored.finish_basis, stored.finished_by) == (ProductionStatus.DONE, FinishBasis.SHIPMENT, "Кладовщик")
    assert row["status"] == "Выполнено" and row["finished"] is True
    # Отгрузка на два дня позже плана — не «Закончено позже»: ни в строке, ни в счётчиках.
    assert row["closed_by_shipment"] is True and row["late_finish"] is False and row["finish_delay_minutes"] is None
    summary = client.get("/api/production/plan/baseline").json()["summary"]
    assert summary["late_finish"] == 0
    assert datetime.fromisoformat(row["finished_at"]).replace(tzinfo=None) == shipped_at
    assert row["done_quantity"] == "10" and row["short"] is False and row["shortfall"] == "0"


def test_database_refuses_done_without_closure_and_running_with_it(production_api):
    client, _operator_id = production_api
    task = _launch(client, "finish-check")
    with app.state.production_uow_factory() as uow:
        uow.production.add(uow.production.get(UUID(task["id"])).close_by_shipment(at=NOW, by="Кладовщик"))
        uow.commit()
    with app.state.production_uow_factory() as uow:
        stored = uow.production.get(UUID(task["id"]))
    for broken in (
        replace(stored, finished_at=None, version=stored.version + 1),
        replace(stored, finished_by="", version=stored.version + 1),
        replace(stored, finish_basis=None, version=stored.version + 1),
        replace(stored, status=ProductionStatus.RUNNING, version=stored.version + 1),
    ):
        with app.state.production_uow_factory() as uow:
            with pytest.raises(IntegrityError):
                uow.production.add(broken)


# --- миграция ------------------------------------------------------------------------------------------------------


def test_migration_backfills_done_tasks_from_the_journal_and_checks_new_rows(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "task-finish.db"
    config = _config(path)
    command.upgrade(config, PARENT)
    engine = create_engine(f"sqlite+pysqlite:///{path.as_posix()}")
    try:
        seed(engine, rows=3)
    finally:
        engine.dispose()
    with sqlite3.connect(path) as db:
        journaled, silent, running = (row[0] for row in db.execute("SELECT id FROM production_tasks ORDER BY id LIMIT 3"))
        db.execute("UPDATE production_tasks SET status = 'Выполнено', handed_to = '' WHERE id IN (?, ?)", (journaled, silent))
        db.execute("UPDATE production_tasks SET handed_to = 'ЖУК' WHERE id = ?", (silent,))
        db.execute("UPDATE production_tasks SET status = 'Запущено' WHERE id = ?", (running,))
        for at, kind in (("2026-11-01 10:00:00", "production.done"), ("2026-11-20 15:30:00", "production.done"),
                         ("2026-11-25 09:00:00", "production.work_started")):
            db.execute(
                "INSERT INTO audit_events (id, aggregate_id, event_type, actor_id, actor_name, actor_department, occurred_at, details) "
                "VALUES (?, ?, ?, ?, ?, 'Производство', ?, '{}')", (uuid4().hex, journaled, kind, uuid4().hex, f"Мастер {at[8:10]}", at),
            )
        created = db.execute("SELECT created_at FROM production_tasks WHERE id = ?", (silent,)).fetchone()[0]

    command.upgrade(config, REVISION)

    with sqlite3.connect(path) as db:
        rows = {row[0]: row[1:] for row in db.execute(
            "SELECT id, status, finished_at, finished_by, finish_basis FROM production_tasks WHERE id IN (?, ?, ?)",
            (journaled, silent, running),
        )}
        assert rows[journaled] == ("Выполнено", "2026-11-20 15:30:00", "Мастер 20", "stages")
        assert rows[silent] == ("Выполнено", created, "ERP (миграция 0239)", "delivery")
        assert rows[running] == ("Запущено", None, None, None)
        assert db.execute("SELECT count(*) FROM production_tasks WHERE status <> 'Выполнено' AND finished_at IS NOT NULL").fetchone() == (0,)
        for statement in (
            f"UPDATE production_tasks SET status = 'Выполнено' WHERE id = '{running}'",
            f"UPDATE production_tasks SET finished_at = '2026-12-03 10:00:00', finished_by = 'Мастер', finish_basis = 'stages' WHERE id = '{running}'",
            f"UPDATE production_tasks SET finished_at = NULL WHERE id = '{journaled}'",
            f"UPDATE production_tasks SET finished_by = '' WHERE id = '{journaled}'",
            f"UPDATE production_tasks SET finish_basis = 'manual' WHERE id = '{journaled}'",
            f"UPDATE production_tasks SET status = 'Запущено' WHERE id = '{journaled}'",
        ):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(statement)
        db.execute(
            f"UPDATE production_tasks SET status = 'Выполнено', finished_at = '2026-12-03 10:00:00', "
            f"finished_by = 'Кладовщик', finish_basis = 'shipment' WHERE id = '{running}'"
        )

    command.downgrade(config, PARENT)

    with sqlite3.connect(path) as db:
        columns = {row[1] for row in db.execute("PRAGMA table_info(production_tasks)")}
        statuses = dict(db.execute("SELECT id, status FROM production_tasks WHERE id IN (?, ?)", (journaled, running)))
    assert not {"finished_at", "finished_by", "finish_basis"} & columns
    assert statuses == {journaled: "Выполнено", running: "Выполнено"}
    engine = create_engine(f"sqlite+pysqlite:///{path.as_posix()}")
    try:
        with engine.connect() as connection:
            assert connection.execute(text("SELECT count(*) FROM production_tasks")).scalar_one() == 3
    finally:
        engine.dispose()


def test_plan_vs_fact_of_a_stages_closure_ends_at_the_last_final_stage_handover_not_the_late_button(production_api):
    client, operator_id = production_api
    task = launch_from_card(client, "finish-late-button", "591К.3", "КБ1", 10, [("CUT_WIRE+2crimp", "Резка", 60, 0)]).json()["task"]
    operation = task["operations"][0]
    assigned = client.post(
        f"/api/production/tasks/{task['id']}/operations/{operation['id']}/assign",
        json={"version": task["version"], "operator_ids": [str(operator_id)]},
    )
    assert assigned.status_code == 200, assigned.text
    assert client.post("/api/production/plan/baseline").status_code == 201
    planned_finish = datetime.fromisoformat(client.get("/api/production/plan/baseline").json()["rows"][0]["planned_finish"]).replace(tzinfo=None)
    _as(MASTER_ID, "Артемий", {"admin"}, {})
    behalf = {"on_behalf_of": str(operator_id)}
    app.dependency_overrides[moscow_now] = lambda: planned_finish - timedelta(hours=2)
    started = client.post(f"/api/production/tasks/{task['id']}/operations/{operation['id']}/work/start", params=behalf, json={})
    assert started.status_code == 200, started.text
    handed_at = planned_finish - timedelta(hours=1)
    app.dependency_overrides[moscow_now] = lambda: handed_at
    submitted = client.post(f"/api/production/work/{started.json()['session']['id']}/submit", params=behalf, json={"good_quantity": "10"})
    assert submitted.status_code == 200, submitted.text
    # Мастер отмечает «Выполнено» через 3 дня после сдачи.
    pressed_at = planned_finish + timedelta(days=3)
    app.dependency_overrides[moscow_now] = lambda: pressed_at
    done = client.post(f"/api/production/tasks/{task['id']}/status", json={"version": _stored(task["id"]).version, "done": True})
    assert done.status_code == 200, done.text

    row = client.get("/api/production/plan/baseline").json()["rows"][0]

    assert _stored(task["id"]).finished_at.replace(tzinfo=None) == pressed_at
    assert row["finished"] is True and datetime.fromisoformat(row["finished_at"]).replace(tzinfo=None) == handed_at
    assert row["late_finish"] is False and row["short"] is False
