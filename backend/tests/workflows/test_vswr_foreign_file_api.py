"""Чей замер в файле решает сервер (обход 26.12.2026: файл КБ1.6 записался в КБ1.3 как «Годен 1,25») и какое изделие ждёт замера."""

from uuid import UUID, uuid4

from sqlalchemy import func, select

from app.main import app
from app.modules.production.infrastructure import ProductionSerialRow, ProductionVswrMeasurementRow
from app.shared.persistence import AuditEventRow
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_qc_items import _coax_task, _hand
from tests.workflows.test_coax_vswr_api import (BAD, GOOD, NORM, _as, _body, _both, _capture_job, _card, _end_file, _instrument,
                                                   _launch, _pair_body, _setup)

URL = "/api/production/vswr"


def named(task) -> dict[int, str]:
    """Номера изделий задания; у КБ теста без шаблона номера в ЭТК — выданы здесь."""
    with app.state.production_uow_factory() as uow:
        rows = list(uow.session.scalars(select(ProductionSerialRow).where(ProductionSerialRow.task_id == UUID(task["id"])).order_by(ProductionSerialRow.position)))
        return {row.position: row.factory_number for row in rows}


def stored() -> tuple[int, int]:
    with app.state.production_uow_factory() as uow:
        return (uow.session.scalar(select(func.count()).select_from(ProductionVswrMeasurementRow)),
                uow.session.scalar(select(func.count()).select_from(AuditEventRow).where(AuditEventRow.event_type.like("%vswr%"))))


def sweep(peak: float) -> bytes:
    return _both([(1000, 1.10), (1800, peak), (3000, 1.20)])


def ask(client, path, task, instrument, name, position, content=GOOD, **extra):
    body = {key: value for key, value in _body(task, instrument, content, position=position, name=name).items() if key not in ("file_confirmed", "remeasure_reason")}
    return client.post(URL + path, json={**body, **extra})


def test_a_file_of_another_item_is_refused_by_name_and_nothing_is_stored(production_api):  # noqa: F811
    client, _ = production_api
    _, task, instrument = _setup(client)
    numbers = named(task)
    assert numbers[3] == "FRX.591К.3.КБ1.3"
    before = stored()
    for path in ("/preview", ""):
        for extra in ({}, {"file_confirmed": True}):   # подтверждение чужого файла не открывает
            refused = ask(client, path, task, instrument, "FRX.591К.3.КБ1.2.s2p", 3, **extra)
            assert refused.status_code == 422, refused.text
            detail = refused.json()["detail"]
            assert detail["code"] == "file_of_other_item"
            assert "591К.3.КБ1.2" in detail["message"] and "FRX.591К.3.КБ1.3" in detail["message"]
    assert stored() == before
    assert ask(client, "", task, instrument, "FRX.591К.3.КБ1.3.s2p", 3).status_code == 200


def test_a_name_without_a_number_is_a_question_answered_by_the_person(production_api):  # noqa: F811
    client, _ = production_api
    _, task, instrument = _setup(client)
    before = stored()
    shown = ask(client, "/preview", task, instrument, "trace_0001.s2p", 1)
    assert shown.status_code == 200 and shown.json()["file_question"] == (
        "В имени файла «trace_0001.s2p» нет номера изделия — подтвердите, что это замер FRX.591К.3.КБ1.1")
    refused = ask(client, "", task, instrument, "trace_0001.s2p", 1)
    assert refused.status_code == 422
    assert refused.json()["detail"] == {"code": "file_item_unconfirmed", "message": shown.json()["file_question"]}
    assert stored() == before
    assert ask(client, "", task, instrument, "trace_0001.s2p", 1, file_confirmed=True).status_code == 200
    # Уже записанный файл — тот же замер, спрашивать не о чем; имя с номером вопроса не вызывает.
    again = ask(client, "/preview", task, instrument, "trace_0001.s2p", 1).json()
    assert again["recorded"] is True and "file_question" not in again
    assert "file_question" not in ask(client, "/preview", task, instrument, "КБ1.2.s2p", 2).json()


def test_a_batch_of_twenty_with_one_foreign_file_loses_only_that_one(production_api):  # noqa: F811
    """«Загрузить замеры…» шлёт файлы по одному (как и раньше): отказ получает чужой, остальные записаны без вопросов."""
    client, _ = production_api
    _as({"quality": "edit", "production": "edit"})
    task = _launch(client, _card({"coaxVswrNorm": NORM, "kit": {"part_quantity": "20"}}), key="foreign-batch", quantity=20)
    instrument = _instrument(client)
    numbers = named(task)
    names = {position: f"{number}.s2p" for position, number in numbers.items()}
    names[7] = f"{numbers[8].rsplit('.', 1)[0]}.99.s2p"
    answers = {}
    for position, name in names.items():
        content = sweep(1.10 + position / 100)
        checked = ask(client, "/preview", task, instrument, name, position, content)
        answers[position] = (checked.status_code, ask(client, "", task, instrument, name, position, content).status_code)
        assert "file_question" not in checked.json()
    assert answers == {position: (422, 422) if position == 7 else (200, 200) for position in range(1, 21)}
    with app.state.production_uow_factory() as uow:
        kept = {row.file_name for row in uow.session.scalars(select(ProductionVswrMeasurementRow))}
    assert kept == {name for position, name in names.items() if position != 7}


def test_the_files_of_two_ends_and_a_capture_are_judged_too(production_api):  # noqa: F811
    client, _ = production_api
    _, task, instrument = _setup(client)
    ends = [_end_file("A", file_name="КБ1.1 А.s1p"), _end_file("B", file_name="КБ1.2 Б.s1p")]
    body = {**_pair_body(task, instrument, ends), "file_confirmed": False}
    refused = client.post(URL, json=body)
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "file_of_other_item"
    ends[1]["file_name"] = "КБ1.1 Б.s1p"
    assert client.post(URL, json=body).status_code == 200
    # Снято с прибора заданием агента: имя без номера — не вопрос (чьё это изделие, известно), чужой номер — отказ.
    job = _capture_job(instrument, GOOD)
    assert ask(client, "", task, instrument, "FRX.591К.3.КБ1.3.csv", 2, capture_job_id=job).status_code == 422
    taken = ask(client, "", task, instrument, "S2VNA.csv", 2, capture_job_id=job)
    assert taken.status_code == 200, taken.text


def test_errors_of_the_request_come_before_the_question(production_api):  # noqa: F811
    client, _ = production_api
    _, task, instrument = _setup(client)
    assert ask(client, "", task, instrument, "x.csv", 1, b"abc", file_confirmed=True).status_code == 422
    unknown = client.post(URL, json={**_body(task, instrument, GOOD, name="x.csv"), "task_id": str(uuid4()), "file_confirmed": False})
    assert unknown.status_code == 404


def test_an_incomplete_sweep_is_told_from_a_reject(production_api):  # noqa: F811
    client, _ = production_api
    _, task, instrument = _setup(client)
    short = _both([(1500, 1.10), (2000, 1.21), (2500, 1.10)])
    one = ask(client, "/preview", task, instrument, "КБ1.1.s2p", 1, short).json()["measurement"]
    assert (one["verdict"], one["incomplete"]) == ("fail", True) and "не покрывает полосу" in one["verdict_reason"]
    two = ask(client, "/preview", task, instrument, "КБ1.1.s2p", 1, BAD).json()["measurement"]
    assert (two["verdict"], two["incomplete"]) == ("fail", False)
    assert ask(client, "/preview", task, instrument, "КБ1.1.s2p", 1).json()["measurement"]["incomplete"] is False


def test_the_overview_says_who_waits_for_a_measurement(production_api):  # noqa: F811
    """`to_measure`: не мерили — да; измерено, забраковано, у монтажника — нет; сдано после доработки — снова да. Как в очереди."""
    client, _ = production_api
    task, instrument = _coax_task(client, "to-measure", quantity=5), _instrument(client)
    _hand(task, 5)

    def overview():
        return {row["position"]: row for row in client.get(f"{URL}/tasks/{task['id']}").json()["serials"]}

    def queued():
        row = next(one for one in client.get("/api/production/vna-bench/queue").json()["tasks"] if one["task_id"] == task["id"])
        return [unit["position"] for unit in row["units"]]

    def decide(position, decision, **extra):
        card = client.get(f"/api/production/qc/items/{overview()[position]['serial_id']}").json()["item"]
        answer = client.post(f"/api/production/qc/items/{card['serial_id']}/decision", json={"version": card["version"], "decision": decision, **extra})
        assert answer.status_code == 200, answer.text

    waits = lambda: [position for position, row in overview().items() if row["to_measure"]]  # noqa: E731
    assert waits() == [1, 2, 3, 4, 5] == queued()
    numbers = named(task)
    assert ask(client, "", task, instrument, f"{numbers[1]}.s2p", 1).status_code == 200
    assert ask(client, "", task, instrument, f"{numbers[2]}.s2p", 2, sweep(1.21)).status_code == 200
    decide(2, "rework", reason="Перепаять")
    decide(4, "reject", defect_character="5.8.1 КСВН вне нормы", defect_description="непропай")
    assert waits() == [3, 5] == queued()
    assert (overview()[4]["status"], overview()[4]["latest"]) == ("Брак", None)
    back = overview()[2]["serial_id"]
    _as({"production": "edit", "myops": "edit"}, name="Монтажник")
    done = client.post(f"/api/production/my/serials/{back}/rework-done")
    assert done.status_code == 200, done.text
    _as({"quality": "edit", "production": "edit"})
    assert waits() == [2, 3, 5] == queued()
    assert overview()[2]["vswr_gap"] == "нужен новый замер после доработки"
