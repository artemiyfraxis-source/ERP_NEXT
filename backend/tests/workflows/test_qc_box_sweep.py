"""Проверка открытых коробок ОТК воркером (`workflows/qc_box_sweep.py`, координатор 28.12.2026): что бы ни оставило полную коробку
решённых изделий открытой, один проход её закрывает — тем же правилом, что решение ОТК. Не годна к приёмке — остаётся открытой;
закрывать нечего — ни одной записи."""

from datetime import timedelta
import logging

import pytest
from sqlalchemy import event

from app import outbox_worker
from app.main import app
from app.modules.operations.infrastructure import SqlAlchemyWorkerHeartbeats  # noqa: F401 — таблица отметок воркера
from app.modules.production.infrastructure import ProductionTaskRow
from app.modules.production.qc_items import VswrRule
from app.workflows import coax_vswr_api, otk_sample, qc_box_sweep
from tests.production import test_hand_in_holds as holds
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_qc_items import QUALITY, _as
from tests.workflows.test_coax_vswr_api import BAD, GOOD, NOW, _instrument
from tests.workflows.test_full_box_closing import (  # noqa: F401
    FIRST, _accepted_without_place, _acceptances, _decisions_before_the_clock, _hand_in, _measure, _state, _worker,
)
from tests.workflows.test_otk_passport_print import _messages, otk  # noqa: F401


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(qc_box_sweep, "_told", {})
    monkeypatch.setattr(outbox_worker, "_last_qc_boxes", float("-inf"))
    monkeypatch.setattr(outbox_worker, "_qc_boxes_after", None)
    monkeypatch.delenv(qc_box_sweep.ENV_FLAG, raising=False)


def _sweep(now=NOW, **options):
    return qc_box_sweep.sweep(lambda: app.state.production_uow_factory(), lambda: app.state.techcards_uow_factory(), now, **options)


class _Writes:
    """Что базе велели записать за блок."""
    def __init__(self, sessions):
        self.engine, self.statements = sessions.kw["bind"], []

    def _seen(self, _connection, _cursor, statement, *_rest):
        if statement.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE")):
            self.statements.append(statement)

    def __enter__(self):
        event.listen(self.engine, "before_cursor_execute", self._seen)
        return self.statements

    def __exit__(self, *_error):
        event.remove(self.engine, "before_cursor_execute", self._seen)


def _unread(_factory, task, reader=None):
    return otk_sample._unread(task, "проверка", kind=otk_sample.UNPARSED)


def test_a_late_measurement_whose_loss_has_no_norm_closes_the_box_with_the_next_check(otk, monkeypatch):  # noqa: F811
    """Затухание без нормы: сообщения о годном замере нет, воркер замера о нём не узнаёт — коробку закрывает проверка."""
    client, sessions, _warehouse = otk
    monkeypatch.setattr(coax_vswr_api, "measured_loss_norm", lambda *_args, **_kwargs: None)
    task, task_id, _ids = _accepted_without_place(client, "sweep-1", True)
    _hand_in(client, task)
    before = _acceptances(task_id)
    assert _sweep().closed == 0 and len(_state(task_id).boxes) == 1        # замера нет — не годна к приёмке
    _as(QUALITY)
    _measure(client, task, _instrument(client), GOOD, 2, "sn2.csv")
    assert _messages(sessions) == []
    _worker(sessions)
    assert len(_state(task_id).boxes) == 1
    assert _sweep().closed == 1
    assert _state(task_id).boxes == [] and _acceptances(task_id) == [*before, (FIRST.id, 1, "закрыта проверкой")]
    assert _sweep().closed == 0 and len(_acceptances(task_id)) == len(before) + 1


def test_an_etk_readable_again_closes_the_box_when_nothing_is_left_to_decide(otk, monkeypatch, caplog):  # noqa: F811
    client, sessions, _warehouse = otk
    task, task_id, _ids = _accepted_without_place(client, "sweep-2", False)
    real = otk_sample.read_task_etk
    monkeypatch.setattr(otk_sample, "read_task_etk", _unread)
    _hand_in(client, task)
    caplog.clear()
    with caplog.at_level(logging.WARNING), _Writes(sessions) as writes:
        for minutes in (0, 5, 10):
            assert _sweep(NOW + timedelta(minutes=minutes)).closed == 0
    assert writes == [] and len(_state(task_id).boxes) == 1
    # Раз в сутки на задание, без проекта, КБ и номера задания.
    [line] = [record.getMessage() for record in caplog.records]
    assert str(task_id) in line and "ЭТК не прочитана (документ не разбирается)" in line
    assert not any(name in line for name in (task["project"], task["item"], task["number"]))
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        _sweep(NOW + timedelta(days=1))
    assert len(caplog.records) == 1

    monkeypatch.setattr(otk_sample, "read_task_etk", real)
    assert _sweep().closed == 1
    assert _state(task_id).boxes == [] and _acceptances(task_id)[-1] == (FIRST.id, 1, "закрыта проверкой")


def test_what_acceptance_would_refuse_stays_open_and_nothing_is_written(otk):  # noqa: F811
    """Замер негоден, замера нет, кто-то ещё ждёт ОТК — коробка открыта; решать нечего — тоже ни одной записи."""
    client, sessions, _warehouse = otk
    with _Writes(sessions) as writes:
        assert _sweep() == qc_box_sweep.SweepRun()
    assert writes == []
    task, task_id, _ids = _accepted_without_place(client, "sweep-3", True)
    _hand_in(client, task)
    _as(QUALITY)
    _measure(client, task, _instrument(client), BAD, 2, "sn2.csv")
    with _Writes(sessions) as writes:
        assert _sweep().closed == 0
    assert writes == [] and len(_state(task_id).boxes) == 1


def test_a_box_held_while_others_wait_is_not_closed(otk):  # noqa: F811
    """«Принять партию» приняла двух, двое ждут замера: полная по счёту коробка держится, пока ждут, — проверка её не закрывает."""
    client, sessions, _warehouse = otk
    task = holds._task(client, holds.UUID("10000000-0000-0000-0000-000000000002"), "sweep-4", (2, 2))
    task_id = holds.UUID(task["id"])
    ids = [item.id for item in _state(task_id).serials]
    holds._saved(lambda uow: holds._press(uow, task_id, {ids[0], ids[2]}, [ids[1], ids[3]], FIRST, holds.NOW))
    with app.state.production_uow_factory() as uow:
        assert qc_box_sweep.candidates(uow.session, None, 10) == [task_id]
    with _Writes(sessions) as writes:
        assert _sweep().closed == 0
    assert writes == [] and len(_state(task_id).boxes) == 2


@pytest.mark.parametrize("status", ["Отменено", "Отгружено"])
def test_a_cancelled_or_shipped_task_is_left_alone(otk, monkeypatch, status):  # noqa: F811
    client, _sessions, _warehouse = otk
    task, task_id, _ids = _accepted_without_place(client, "sweep-5", False)
    with monkeypatch.context() as patch:
        patch.setattr(otk_sample, "read_task_etk", _unread)
        _hand_in(client, task)
    if status == "Отменено":
        with app.state.production_uow_factory() as uow:
            uow.session.get(ProductionTaskRow, task_id).status = status
            uow.commit()
    else:
        monkeypatch.setattr("app.modules.production.api.shipped_task_ids", lambda _uow, tasks: {item.id for item in tasks})
    assert _sweep().closed == 0 and len(_state(task_id).boxes) == 1


def test_a_finished_task_still_waiting_for_the_box_is_checked(otk, monkeypatch):  # noqa: F811
    """«Выполнено» ставят, когда этапы сделаны, — ОТК может быть ещё впереди."""
    client, _sessions, _warehouse = otk
    task, task_id, _ids = _accepted_without_place(client, "sweep-6", False)
    with monkeypatch.context() as patch:
        patch.setattr(otk_sample, "read_task_etk", _unread)
        _hand_in(client, task)
    holds._as_master()
    listed = next(item for item in client.get("/api/production/tasks").json()["tasks"] if item["id"] == task["id"])
    done = client.post(f"/api/production/tasks/{task_id}/status", json={"version": listed["version"], "done": True})
    assert done.status_code == 200, done.text
    assert _sweep().closed == 1


def test_a_run_is_bounded_goes_on_from_where_it_stopped_and_one_broken_task_stops_nobody(otk, monkeypatch, caplog):  # noqa: F811
    client, _sessions, _warehouse = otk
    made = []
    with monkeypatch.context() as patch:
        for key in ("sweep-7", "sweep-8"):
            task, task_id, _ids = _accepted_without_place(client, key, False, index=f"КБ{key[-1]}")
            with patch.context() as closed:
                closed.setattr(otk_sample, "read_task_etk", _unread)
                _hand_in(client, task)
            made.append(task_id)
    first, second = sorted(made)
    run = _sweep(limit=1)
    assert (run.closed, run.after) == (1, first) and _state(first).boxes == [] and len(_state(second).boxes) == 1
    real = qc_box_sweep.close_task
    secret = "проект 591К"

    def fails(*_args):
        raise RuntimeError(secret)

    monkeypatch.setattr(qc_box_sweep, "close_task", fails)
    caplog.clear()
    broken = _sweep()
    assert (broken.closed, broken.after, broken.errors) == (0, None, ("RuntimeError",)) and _sweep().errors == ("RuntimeError",)
    # Раз в сутки на задание, с местом ошибки и без её текста: в нём бывают имена.
    [line] = [record.getMessage() for record in caplog.records if record.levelno == logging.ERROR]
    assert str(second) in line and "ошибка RuntimeError" in line and "in fails" in line and "591К" not in line
    monkeypatch.setattr(qc_box_sweep, "close_task", real)
    assert _sweep(limit=1, after=first) == qc_box_sweep.SweepRun(1, second) and _state(second).boxes == []


def test_a_run_stops_when_its_time_is_out_and_the_next_one_goes_on(monkeypatch):
    """Чтение ЭТК полусотни заданий не держит общий цикл воркера: ~2 секунды, начатое задание доделано, дальше — с того же места."""
    from contextlib import nullcontext
    from types import SimpleNamespace

    tasks, clock, seen = [holds.UUID(int=number) for number in range(1, 6)], [0.0], []
    monkeypatch.setattr(qc_box_sweep, "candidates", lambda _session, after, limit: [item for item in tasks if after is None or item > after][:limit])

    def slow(_uow, _techcards, task_id, _now):
        seen.append(task_id)
        clock[0] += 0.9
        return 1

    monkeypatch.setattr(qc_box_sweep, "close_task", slow)
    factory = lambda: nullcontext(SimpleNamespace(session=SimpleNamespace(rollback=lambda: None)))  # noqa: E731
    run = lambda after, **options: qc_box_sweep.sweep(factory, None, NOW, after=after, clock=lambda: clock[0], **options)  # noqa: E731
    assert run(None) == qc_box_sweep.SweepRun(3, tasks[2])       # 0,9 + 0,9 + 0,9 с: четвёртое — уже не в этот раз
    assert run(tasks[2]) == qc_box_sweep.SweepRun(2, None) and seen == tasks
    clock[0], seen[:] = 0.0, []
    assert run(None, seconds=0).after == tasks[0] and seen == tasks[:1]   # хотя бы одно задание проход делает всегда


def test_the_worker_runs_the_check_every_five_minutes_and_the_switch_turns_it_off(otk, monkeypatch):  # noqa: F811
    from app.modules.operations.background import JOB_GROUP_KEYS
    from app.modules.operations.infrastructure import WorkerHeartbeatRow

    _client, sessions, _warehouse = otk
    runs = []

    def tick(_now, _sessions, after):
        runs.append(after)
        return qc_box_sweep.SweepRun(2, FIRST.id if len(runs) == 1 else None, ("OperationalError",) if len(runs) == 2 else ())

    clock = [1000.0]
    monkeypatch.setattr(outbox_worker.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(qc_box_sweep, "qc_box_sweep_tick", tick)
    # Не успел за проход — продолжает на следующем круге воркера, с того же места; обошёл все — следующий обход через 5 минут.
    assert [outbox_worker.run_qc_boxes(sessions) for _ in range(3)] == [2, 2, 0] and runs == [None, FIRST.id]
    beat = lambda: next(row for row in _rows(sessions, WorkerHeartbeatRow) if row.job_group == "qc_boxes")  # noqa: E731
    assert "qc_boxes" in JOB_GROUP_KEYS and "заданий с ошибкой: 1 (OperationalError)" in beat().error
    monkeypatch.setenv(qc_box_sweep.ENV_FLAG, "0")
    clock[0] += outbox_worker.QC_BOXES_INTERVAL_SECONDS
    assert outbox_worker.run_qc_boxes(sessions) == 0 and len(runs) == 2                              # выключена — проверки нет, отметка есть


def _rows(sessions, model):
    with sessions() as session:
        return list(session.query(model))


def test_the_rule_is_the_one_of_the_decision(otk, monkeypatch):  # noqa: F811
    """Своего правила у проверки нет: закрывает `finalize_task_boxes`."""
    from app.modules.production import qc_items

    client, _sessions, _warehouse = otk
    task, task_id, _ids = _accepted_without_place(client, "sweep-9", False)
    with monkeypatch.context() as patch:
        patch.setattr(otk_sample, "read_task_etk", _unread)
        _hand_in(client, task)
    calls = []
    monkeypatch.setattr(qc_items, "finalize_task_boxes", lambda _uow, item, actor, _now, *, vswr, note: calls.append((item.id, actor, type(vswr), note)) or [])
    assert _sweep().closed == 0 and calls == [(task_id, None, VswrRule, "закрыта проверкой")]
