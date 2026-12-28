"""Полная коробка решённых изделий закрывается, когда появилось место ИЛИ недостававший факт (координатор 28.12.2026): поздний замер —
воркер по сообщению о годном замере, прочитавшаяся ЭТК — следующая сдача, сдача из очереди резки. Каждый тупик кончается закрытой
коробкой; принял её контролёр последнего решения по её изделиям, а чем закрыта — в журнале."""

from copy import deepcopy
from datetime import timedelta
from uuid import UUID

import pytest
from sqlalchemy import select

from app.main import app
from app.modules.production.infrastructure import ProductionBoxRow, ProductionTaskRow
from app.modules.production.qc_items import NO_VSWR, VswrRule
from app.shared.persistence import AuditEventRow, OutboxMessageRow
from app.workflows import otk_sample
from app.workflows.otk_passport_print import dispatch_next_vswr_passed
from tests.factories import Actor
from tests.production import test_cutting_batch as combined, test_hand_in_holds as holds
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_cutting_batch_lines import harness
from tests.production.test_cutting_execution import action, start
from tests.production.test_cutting_groups import batch, document, groups
from tests.production.test_cutting_queue import done, issue, queue
from tests.production.test_hand_in_holds import _back, _check, _decide_item, _etk_task, _facts, _return, _saved, _task
from tests.production.test_qc_items import QUALITY, _as
from tests.production.test_rework_cancel_and_scrap import _cancel, _defect
from tests.production.test_stage_after_defects import _rework, _work
from tests.production.test_walk_execution_facts import _as_operator
from tests.workflows.test_coax_vswr_api import BAD, GOOD, NOW, _body, _instrument
from tests.workflows.test_otk_passport_print import otk  # noqa: F401

OPERATOR = UUID("10000000-0000-0000-0000-000000000002")
FIRST = Actor(id=UUID("10000000-0000-0000-0000-000000000001"), name="Первый контролёр", department="ОТК")
SECOND = Actor(id=OPERATOR, name="Второй контролёр", department="ОТК")
# Решение до 09.12.2026: приняли без годного замера, которого требует ЭТК, — в коробку такое изделие не идёт.
OLD = VswrRule(planned=lambda serial: serial.position)


@pytest.fixture(autouse=True)
def _decisions_before_the_clock(monkeypatch):
    """Часы API в тестах стоят: решения ОТК, записанные командами, — раньше замеров и сдач, записанных запросами."""
    monkeypatch.setattr(holds, "NOW", NOW - timedelta(hours=1))


def _accepted_without_place(client, key, vswr, *, first=True, rule=NO_VSWR, index="КБ7"):
    """Две сдачи по штуке; вторую штуку ОТК вернул, её сдачу отменили, штуку переделали и приняли — места ей нет."""
    task = _task(client, OPERATOR, key, (1, 1), launched=_etk_task(client, OPERATOR, key, 2, vswr, index))
    task_id = UUID(task["id"])
    ids = [item.id for item in _state(task_id).serials]
    if first:
        _saved(lambda uow: holds._good(uow, ids[0]))
    _saved(lambda uow: _decide_item(uow, ids[1], "rework", FIRST, holds.NOW))
    defect = _defect(client, task)
    assert _cancel(client, defect["hand_ins"][0], defect["version"]).status_code == 200
    _saved(lambda uow: (_back(uow, ids[1]), _check(uow, ids[1], FIRST, holds.NOW), _decide_item(uow, ids[1], "accept", FIRST, holds.NOW, rule)))
    return task, task_id, ids


def _state(task_id):
    return _saved(lambda uow: _facts(uow, task_id))


def _hand_in(client, task):
    _as_operator(OPERATOR)
    response = _rework(client, _defect(client, task), 1)
    assert response.status_code == 200, response.text
    return response.json()["box"]


def _acceptances(task_id):
    """Приёмки коробок задания: (кто, годных, чем закрыта) — по порядку."""
    with app.state.production_uow_factory() as uow:
        boxes = set(uow.session.scalars(select(ProductionBoxRow.id).where(ProductionBoxRow.task_id == task_id)))
        return [(event.actor_id, event.details["accepted"], event.details.get("note")) for event in uow.session.scalars(
            select(AuditEventRow).where(AuditEventRow.event_type == "production.qc_accepted").order_by(AuditEventRow.occurred_at))
            if event.aggregate_id in boxes]


def _measure(client, task, analyser, curve, position, name):
    _as(QUALITY)
    response = client.post("/api/production/vswr", json=_body(task, analyser, curve, position=position, name=name))
    assert response.status_code == 200, response.text


def _worker(sessions):
    while dispatch_next_vswr_passed(NOW, sessions) is not None:
        pass


def _repeat(sessions):
    """То же сообщение пришло ещё раз (воркер упал до отметки «обработано»)."""
    with sessions() as session:
        session.query(OutboxMessageRow).update({"published_at": None})
        session.commit()
    _worker(sessions)


def test_a_late_passing_measurement_closes_the_box_it_was_missing_for(otk):  # noqa: F811
    client, sessions, _warehouse = otk
    task, task_id, ids = _accepted_without_place(client, "late-1", True)
    box = _hand_in(client, task)
    assert box["status"] == "Закрыта оператором"   # замера нет — «Принято ОТК» не ставится
    before = _acceptances(task_id)
    _as(QUALITY)
    analyser = _instrument(client)
    _measure(client, task, analyser, GOOD, 2, "sn2.csv")
    assert _state(task_id).boxes                  # запись замера коробку не закрывает: строка задания уже под замком
    _worker(sessions)
    assert _state(task_id).boxes == [] and _acceptances(task_id) == [*before, (FIRST.id, 1, "закрыта замером КСВН")]
    _repeat(sessions)
    assert len(_acceptances(task_id)) == len(before) + 1


def test_a_failing_late_measurement_closes_nothing(otk):  # noqa: F811
    client, sessions, _warehouse = otk
    task, task_id, _ids = _accepted_without_place(client, "late-2", True)
    _hand_in(client, task)
    _as(QUALITY)
    _measure(client, task, _instrument(client), BAD, 2, "sn2.csv")
    _worker(sessions)
    assert len(_state(task_id).boxes) == 1


def test_a_sample_measured_again_and_passing_closes_the_box_of_the_items_it_covers(otk):  # noqa: F811
    """«КСВН 1 из 2»: вторая штука идёт за образцом. Образец измерен негодно — принятую вторую коробка не берёт; образец измерен
    снова и годен (решения по нему ещё нет) — коробка со второй закрывается."""
    client, sessions, _warehouse = otk
    task, task_id, ids = _accepted_without_place(client, "sample-1", {"mode": "sample", "every": 2}, first=False, rule=OLD)
    _as(QUALITY)
    analyser = _instrument(client)
    _measure(client, task, analyser, BAD, 1, "sn1.csv")
    _hand_in(client, task)
    _worker(sessions)
    assert len(_state(task_id).boxes) == 2 and _acceptances(task_id) == []
    _measure(client, task, analyser, GOOD, 1, "sn1-again.csv")
    _worker(sessions)
    assert _acceptances(task_id) == [(FIRST.id, 1, "закрыта замером КСВН")]
    [left] = _state(task_id).waiting              # образец без решения принятым не стал
    assert left.id == ids[0]


def test_an_unread_etk_is_named_in_the_refusal_and_the_next_hand_in_closes_the_box(otk, monkeypatch):  # noqa: F811
    client, _sessions, _warehouse = otk
    task, task_id, _ids = _accepted_without_place(client, "etk-1", False)
    real = otk_sample.read_task_etk
    unread = lambda _factory, item, reader=None: otk_sample._unread(item, "проверка", kind=otk_sample.UNPARSED)  # noqa: E731
    monkeypatch.setattr(otk_sample, "read_task_etk", unread)
    assert _hand_in(client, task)["status"] == "Закрыта оператором"
    [box] = _state(task_id).boxes
    refused = _return(client, box)
    assert refused.status_code == 422 and refused.json()["detail"].endswith(
        "ОТК уже принял изделий: 1, а их коробки не закрыты. ЭТК задания не прочиталась (документ не разбирается): откройте техкарту задания "
        "и проверьте её; коробку закроет проверка (раз в 5 минут), следующее «Годен» ОТК по этому заданию или следующая сдача"), refused.json()
    defect = _defect(client, task)
    cancelled = _cancel(client, defect["hand_ins"][0], defect["version"])
    assert cancelled.status_code == 422 and "ЭТК задания не прочиталась (документ не разбирается)" in cancelled.json()["detail"]
    # ЭТК снова читается: следующая сдача задания (здесь — ввод готовых) закрывает и ту коробку.
    monkeypatch.setattr(otk_sample, "read_task_etk", real)
    with app.state.production_uow_factory() as uow:
        uow.session.get(ProductionTaskRow, task_id).quantity = 3
        uow.serials.ensure_task(task_id, task["number"], 3)
        uow.commit()
    holds._as_master()
    made = client.post(f"/api/production/tasks/{task_id}/operations/{task['operations'][0]['id']}/manual-output", json={"good_quantity": 1})
    assert made.status_code == 200, made.text
    assert _acceptances(task_id)[-1] == (FIRST.id, 1, "закрыта сдачей")
    assert [item.position for item in _state(task_id).waiting] == [3]


def cut_task_without_place(client, way):
    """КБ, которую ОТК принимает по изделиям, а последняя операция — резка: первую штуку сдали и ОТК вернул её монтажнику, коробку
    вернули — места штуке нет, она снова на проверке. → (задание, изделие, сдать ещё одну штуку из очереди или группы резки)."""
    doc = document()
    for part in (doc["operations"], doc["build_config"]["ops"]):
        del part[1:]
    doc["route"] = {"source": "manual", "blocks": [{"key": "cut", "ops": [1], "name": "Резка", "kit": True, "final": True}], "edges": []}
    batch(client, [issue("708К.", "КБ1", doc), issue("708К.", "КБ2", deepcopy(doc))])
    holds._as_master()
    group = groups(client)[0]
    group = client.post(f"/api/production/cutting-groups/{group['id']}/assign", json={"version": group["version"], "operator_ids": [str(OPERATOR)]}).json()["group"]
    row = next(item for item in queue(client)["rows"] if item["item"] == "КБ1")
    task_id = UUID(row["task_id"])
    if way == "submit":
        _client, _operator, group = start((client, OPERATOR, group))
    current = {"group": group}

    def hand_in():
        if way == "queue":
            return done(client, row, 1, operator=OPERATOR)
        member = next(item for item in current["group"]["rows"] if item["task_id"] == str(task_id))
        response = action(client, OPERATOR, current["group"], "submit", rows=[{"member_id": member["id"], "good_quantity": "1", "defect_quantity": "0"}])
        current.update(response.json())
        return response

    first = hand_in()
    assert first.status_code == 200, first.text
    return task_id, _take_the_place_away(client, task_id), hand_in


def _take_the_place_away(client, task_id):
    """ОТК вернул сданную штуку монтажнику и её коробку — на исправление; штука снова на проверке, а места ей нет. → изделие."""
    [box] = _state(task_id).boxes
    piece = _state(task_id).serials[0].id
    _saved(lambda uow: _decide_item(uow, piece, "rework", FIRST, holds.NOW))
    assert _return(client, box).status_code == 200
    _saved(lambda uow: (_back(uow, piece), _check(uow, piece, FIRST, holds.NOW)))
    holds._as_master()
    return piece


@pytest.mark.parametrize("way", ["queue", "submit"])
def test_a_cut_that_is_the_last_operation_closes_the_box_of_a_decided_piece(otk, way):  # noqa: F811
    client, _sessions, _warehouse = otk
    task_id, piece, hand_in = cut_task_without_place(client, way)
    _saved(lambda uow: _decide_item(uow, piece, "accept", FIRST, holds.NOW))
    response = hand_in()
    assert response.status_code == 200, response.text
    end = _state(task_id)
    assert end.boxes == [] and end.serials[0].current_box_id is not None
    assert _acceptances(task_id) == [(FIRST.id, 1, "закрыта сдачей")]


def _group_action(client, group, name, **payload):
    response = action(client, OPERATOR, group, name, **payload)
    assert response.status_code == 200, response.text
    return response.json()["group"]


def test_a_group_hand_in_of_one_kb_leaves_the_box_of_the_other_alone(otk, monkeypatch):  # noqa: F811
    """В группе резки две КБ, у обеих решённые изделия: сдали одну — закрылась её коробка, коробка другой ждёт своей сдачи."""
    client, _sessions, _warehouse = otk
    first_task, piece, hand_in = cut_task_without_place(client, "submit")
    _saved(lambda uow: _decide_item(uow, piece, "accept", FIRST, holds.NOW))
    [group] = groups(client)
    other = next(row for row in group["rows"] if row["task_id"] != str(first_task))
    other_task = UUID(other["task_id"])
    rows = [{"member_id": other["id"], "good_quantity": "1", "defect_quantity": "0"}]
    group = _group_action(client, group, "submit", rows=rows)
    other_piece = _take_the_place_away(client, other_task)
    _saved(lambda uow: _decide_item(uow, other_piece, "accept", FIRST, holds.NOW))
    # Коробка другой КБ — полная и решённая, но открытая (сдача мимо закрытия, как до 28.12.2026).
    with monkeypatch.context() as patch:
        patch.setattr(otk_sample, "full_box_closer", lambda _techcards: None)
        group = _group_action(client, group, "submit", rows=rows)

    mine = next(row for row in group["rows"] if row["task_id"] == str(first_task))
    group = _group_action(client, group, "submit", rows=[{"member_id": mine["id"], "good_quantity": "1", "defect_quantity": "0"}])
    assert _state(first_task).boxes == [] and len(_acceptances(first_task)) == 1
    assert len(_state(other_task).boxes) == 1 and _acceptances(other_task) == []
    _group_action(client, group, "submit", rows=rows)
    assert _acceptances(other_task) == [(FIRST.id, 1, "закрыта сдачей")]


def test_the_last_line_of_a_combined_group_closes_the_box(otk):  # noqa: F811
    """«Готово» по строке группы: КБ сдаётся, когда готовы все её отрезы, — и коробка решённой штуки закрывается этой же строкой."""
    client, _sessions, _warehouse = otk
    doc = harness(marks=False, tubes=False)
    for part in (doc["operations"], doc["build_config"]["ops"]):
        del part[1:]
    doc["route"] = {"source": "manual", "blocks": [{"key": "cut", "ops": [1], "name": "Нарезанные провода", "final": True}], "edges": []}
    combined.launch(client, [combined.issue("КБ1", doc), combined.issue("КБ2", deepcopy(doc))])
    holds._as_master()
    [group] = combined.groups(client)
    group = _group_action_plain(client, group)
    _client, _operator, group = start((client, OPERATOR, group))
    member = group["rows"][0]
    task_id = UUID(member["task_id"])
    lines = [(line["key"], line["plan"] // 4) for line in group["lines"] if line["member_id"] == member["id"]]   # тираж 4 шт
    assert len(lines) == 2

    def cut_one(group):
        for at, (key, per_unit) in enumerate(lines, 1):
            holds._as_master()
            group = _group_action(client, group, "line", member_id=member["id"], line_key=key, quantity=per_unit)
            assert len(_state(task_id).boxes) <= (at == len(lines))   # КБ сдана только с последним отрезом
        return group

    group = cut_one(group)
    piece = _take_the_place_away(client, task_id)
    _saved(lambda uow: _decide_item(uow, piece, "accept", FIRST, holds.NOW))
    cut_one(group)
    assert _state(task_id).boxes == [] and _acceptances(task_id) == [(FIRST.id, 1, "закрыта сдачей")]


def _group_action_plain(client, group):
    response = client.post(f"/api/production/cutting-groups/{group['id']}/assign", json={"version": group["version"], "operator_ids": [str(OPERATOR)]})
    assert response.status_code == 200, response.text
    return response.json()["group"]


@pytest.mark.parametrize("last", [FIRST, SECOND], ids=["first-last", "second-last"])
def test_the_box_is_recorded_on_the_inspector_whose_decision_on_its_pieces_was_last(production_api, last):  # noqa: F811
    """Двое решают изделия одной коробки: принял её тот, чьё решение по ней последнее, — закрыла её сдача или само решение."""
    client, _ = production_api
    task = _etk_task(client, OPERATOR, "two-1", 2, False)
    made = _work(client, OPERATOR, task, 1, 2)
    task_id = UUID(task["id"])
    ids = [item.id for item in _state(task_id).serials]
    for serial_id in ids:
        _saved(lambda uow, i=serial_id: _decide_item(uow, i, "rework", FIRST, holds.NOW))
    [box] = _state(task_id).boxes
    returned = _return(client, box)
    assert returned.status_code == 200, returned.text
    order = [SECOND, FIRST] if last is FIRST else [FIRST, SECOND]
    for minutes, (serial_id, who) in enumerate(zip(ids, order), 1):
        moment = holds.NOW + timedelta(minutes=minutes)
        _saved(lambda uow, i=serial_id, w=who, m=moment: (_back(uow, i), _check(uow, i, w, m), _decide_item(uow, i, "accept", w, m)))
    _as_operator(OPERATOR)
    corrected = client.post(f"/api/production/boxes/{box.id}/correct", json={
        "version": returned.json()["box"]["version"], "output_id": made["output_id"], "good_quantity": "2", "defect_quantity": "0"})
    assert corrected.status_code == 200, corrected.text
    assert _state(task_id).boxes == [] and _acceptances(task_id) == [(last.id, 2, "закрыта сдачей")]
    with app.state.production_uow_factory() as uow:   # кто решил каждое изделие — в журнале изделия
        assert {row.inspector_id for row in uow.qc_reviews.for_task(task_id) if row.attempt == 2} == {FIRST.id, SECOND.id}


def test_a_box_closed_by_the_decision_itself_has_no_note(production_api):  # noqa: F811
    client, _ = production_api
    task = _task(client, OPERATOR, "plain-1", (1, 1), launched=_etk_task(client, OPERATOR, "plain-1", 2, False))
    task_id = UUID(task["id"])
    for item in _state(task_id).serials:
        _saved(lambda uow, i=item.id: holds._good(uow, i))
    assert [note for _who, _good, note in _acceptances(task_id)] == [None, None]
