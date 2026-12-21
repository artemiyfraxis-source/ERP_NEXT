"""Очередь стенда ВАЦ (`GET /api/production/vna-bench/queue`): что ждёт ВАЦ — задания «Запущено» с замером КСВН по ЭТК и СИ на
контроль. Правила замера — те же, что у «Замеров КСВН» и окна изделия (выборка «1 из N», «не проверять», норма ЭТК); число
запросов не зависит от числа изделий."""

from datetime import datetime
from uuid import UUID

import pytest
from sqlalchemy import event, update

from app.main import app
from app.modules.production.infrastructure import ProductionTaskRow
from app.modules.techcards.infrastructure import ProjectTechcardRow
from app.shared.clock import moscow_now
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_instrument_control import _upload_measurement
from tests.production.test_instrument_matings import create
from tests.workflows.test_coax_vswr_api import BAD, COAX_CONFIG, GOOD, NORM, _as, _body, _card, _instrument, _launch

URL = "/api/production/vna-bench/queue"
ALL = {"mode": "all", "every": None}
NONE = {"mode": "none", "every": None}


def _norm(control, quantity=10):
    return {"coaxVswrNorm": {**NORM, "control": control}, "kit": {"part_quantity": str(quantity)}}


def _queue(client):
    response = client.get(URL)
    assert response.status_code == 200, response.text
    return response.json()


def _row(client, task):
    return next(row for row in _queue(client)["tasks"] if row["task_id"] == task["id"])


def _session():
    return app.state.production_uow_factory().session_factory


def _set_status(task, status):
    with _session().begin() as session:
        session.execute(update(ProductionTaskRow).where(ProductionTaskRow.id == UUID(task["id"])).values(
            status=status, **({"finished_at": datetime(2026, 9, 22, 8), "finished_by": "Мастер", "finish_basis": "stages"}
                              if status == "Выполнено" else {})))


def test_an_empty_queue_is_an_answer_not_an_error(production_api):  # noqa: F811
    client, _ = production_api
    _as({"quality": "edit"})
    assert _queue(client) == {"generated_at": "2026-09-22T09:00:00+03:00", "waiting_total": 0, "tasks": [], "instruments": []}


def test_a_running_task_waits_with_the_norm_text_and_its_units(production_api):  # noqa: F811
    client, _ = production_api
    _as({"quality": "edit", "production": "edit"})
    task = _launch(client, _card(_norm(ALL), config=COAX_CONFIG), quantity=3)
    row = _row(client, task)
    assert (row["project"], row["kb"], row["number"], row["state"]) == ("591K.3", "КБ1", task["number"], "ok")
    assert row["norm_text"] == "≤ 1,35 до 3 ГГц" and row["control_text"] == "каждое изделие"
    assert (row["waiting"], row["total"], row["units_more"]) == (3, 3, 0)
    assert [(unit["position"], unit["verdict"], unit["verdict_name"], unit["measured_at"]) for unit in row["units"]] == [
        (1, "none", "нет замера", None), (2, "none", "нет замера", None), (3, "none", "нет замера", None)]
    assert all(unit["serial_id"] for unit in row["units"]) and _queue(client)["waiting_total"] == 3


def test_a_passed_unit_leaves_the_queue_and_a_failed_one_stays_with_its_verdict_and_time(production_api):  # noqa: F811
    client, _ = production_api
    _as({"quality": "edit", "production": "edit"})
    task = _launch(client, _card(_norm(ALL), config=COAX_CONFIG), quantity=3)
    instrument = _instrument(client)
    assert client.post("/api/production/vswr", json=_body(task, instrument, GOOD, position=1)).status_code == 200
    assert client.post("/api/production/vswr", json=_body(task, instrument, BAD, position=2, name="b.csv")).status_code == 200
    row = _row(client, task)
    assert (row["waiting"], row["total"]) == (2, 3)
    assert [(unit["position"], unit["verdict"], unit["verdict_name"]) for unit in row["units"]] == [
        (2, "fail", "не годен"), (3, "none", "нет замера")]
    assert row["units"][0]["measured_at"].startswith("2026-09-22T")


def test_sampling_counts_what_the_plan_requires_not_every_item(production_api):  # noqa: F811
    client, _ = production_api
    _as({"quality": "edit", "production": "edit"})
    task = _launch(client, _card(_norm({"mode": "sample", "every": 2}), config=COAX_CONFIG), quantity=5)
    row = _row(client, task)
    assert row["control_text"] == "1 из 2" and (row["waiting"], row["total"]) == (3, 3)
    assert [unit["position"] for unit in row["units"]] == [1, 3, 5]


def test_a_task_without_the_check_is_not_listed_but_one_with_measurements_stays(production_api):  # noqa: F811
    client, _ = production_api
    _as({"quality": "edit", "production": "edit"})
    off = _launch(client, _card(_norm(NONE), config={"coax": {**COAX_CONFIG["coax"], "vswrControl": NONE}}), key="off")
    assert off["id"] not in {row["task_id"] for row in _queue(client)["tasks"]}


def test_only_running_tasks_wait_for_the_vna(production_api):  # noqa: F811
    client, _ = production_api
    _as({"quality": "edit", "production": "edit"})
    done = _launch(client, _card(_norm(ALL), config=COAX_CONFIG), key="done")
    cancelled = _launch(client, _card(_norm(ALL), index="КБ2", config=COAX_CONFIG), key="cancelled")
    assert {done["id"], cancelled["id"]} <= {row["task_id"] for row in _queue(client)["tasks"]}
    _set_status(done, "Выполнено")
    _set_status(cancelled, "Отменено")
    assert _queue(client)["tasks"] == [] and _queue(client)["waiting_total"] == 0


def test_a_harness_without_a_coax_assembly_is_not_a_vswr_task(production_api):  # noqa: F811
    client, _ = production_api
    _as({"quality": "edit", "production": "edit"})
    task = _launch(client, _card(None))
    assert task["id"] not in {row["task_id"] for row in _queue(client)["tasks"]}


def test_an_unreadable_etk_is_listed_with_that_state_not_hidden(production_api):  # noqa: F811
    client, _ = production_api
    _as({"quality": "edit", "production": "edit"})
    card = _card(_norm(ALL), config=COAX_CONFIG)
    task = _launch(client, card)
    with app.state.techcards_uow_factory().session_factory.begin() as session:
        session.execute(update(ProjectTechcardRow).where(ProjectTechcardRow.id == card.id).values(document="сломано"))
    row = _row(client, task)
    assert row["state"] == "etk_unread" and row["state_text"].startswith("ЭТК не прочитана")
    assert (row["waiting"], row["total"], row["norm_text"], row["units"]) == (None, None, None, [])
    assert _queue(client)["waiting_total"] == 0


def _measured_instrument(client, number, name="Переход коаксиальный ADP1A-35M-35F", **extra):
    item = create(client, number=number, name=name)
    _upload_measurement(client, item)
    return item


def test_instruments_whose_control_is_due_are_listed_and_unused_cards_are_not(production_api):  # noqa: F811
    client, _ = production_api
    fresh = _measured_instrument(client, "СИ.006")
    old = _measured_instrument(client, "СИ.007", "Переход коаксиальный SMA-35")
    skipped = _measured_instrument(client, "СИ.008", "Переход коаксиальный SMA-36")
    never = create(client, number="СИ.009", name="Переход без замера")
    with app.state.production_uow_factory().session_factory.begin() as session:
        from app.modules.production.infrastructure import ProductionInstrumentRow
        session.execute(update(ProductionInstrumentRow).where(ProductionInstrumentRow.id == UUID(skipped)).values(status="Не используется"))
    fixture_clock = app.dependency_overrides.get(moscow_now)
    try:
        app.dependency_overrides[moscow_now] = lambda: datetime(2026, 12, 1, 9, 0)   # замер 16.11.2026 — срок 16.11.2027
        assert _queue(client)["instruments"] == []
        app.dependency_overrides[moscow_now] = lambda: datetime(2027, 11, 1, 9, 0)    # до срока 15 дней — «подходит»
        soon = _queue(client)["instruments"]
        assert {row["inventory_number"] for row in soon} == {"СИ.006", "СИ.007"} and {row["state"] for row in soon} == {"soon"}
        app.dependency_overrides[moscow_now] = lambda: datetime(2027, 11, 17, 9, 0)   # срок прошёл
        due = _queue(client)["instruments"]
    finally:
        app.dependency_overrides[moscow_now] = fixture_clock
    assert [(row["inventory_number"], row["state"], row["due_on"]) for row in due] == [
        ("СИ.006", "overdue", "2027-11-16"), ("СИ.007", "overdue", "2027-11-16")]
    assert due[0]["line"].startswith("контроль просрочен") and due[0]["serial_number"] is None
    assert {fresh, old} == {row["instrument_id"] for row in due} and never not in {row["instrument_id"] for row in due}


class _Statements:
    def __init__(self):
        self.count = 0

    def __call__(self, *_args):
        self.count += 1


# Число запросов очереди на 12 заданий, не зависит от числа изделий: одно значение на 12 × 3 и на 12 × 500 (6 000 изделий).
STATEMENT_BOUND = 30


@pytest.mark.parametrize("quantity", [3, 500])
def test_statement_count_does_not_grow_with_items(production_api, quantity):  # noqa: F811
    client, _ = production_api
    _as({"quality": "edit", "production": "edit"})
    controls = [ALL, ALL, {"mode": "sample", "every": 50}]
    for number in range(12):
        # Каждое третье задание — ещё и «Контроль ОТК 1 из 50» (читает сплошной контроль: запросы на задание, не на изделие).
        config = {**COAX_CONFIG, "otkControl": {"mode": "sample", "every": 50}} if number % 3 == 2 else COAX_CONFIG
        card = _card(_norm(controls[number % 3], 1000), index=f"КБ{number + 1}", config=config)
        _launch(client, card, key=f"count-{quantity}-{number}", quantity=quantity)
    engine = _session().kw["bind"]
    counter = _Statements()
    event.listen(engine, "before_cursor_execute", counter)
    try:
        body = _queue(client)
    finally:
        event.remove(engine, "before_cursor_execute", counter)
    assert len(body["tasks"]) == 12
    assert body["waiting_total"] == 8 * quantity + 4 * -(-quantity // 50)
    assert counter.count <= STATEMENT_BOUND, counter.count
