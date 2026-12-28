"""«Отменить сдачу после доработки…» и «Вернуть…» коробку, когда ОТК уже решал изделия задания: место в очереди не теряет ни принятое изделие, ни
проверяемое (`qc_items.hand_in_hold`, координатор 28.12.2026). Коробки 3 + 1, приняты 1, 2, 4, третье ждёт: отмена сдачи в 1 шт
убирала место — третье выпадало из очереди, полная коробка не закрывалась."""

from collections import Counter
from datetime import datetime, timedelta
from itertools import combinations_with_replacement, product
from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy import select

from app.main import app
from app.modules.production.domain import ProductionValidationError
from app.modules.production.execution import CancelReworkCommand, ReturnBoxCommand, cancel_rework_hand_in, return_box
from app.modules.production.infrastructure import ProductionBoxRow, ProductionOutputRow
from app.modules.production.qc_items import (
    NO_VSWR, AcceptBatchCommand, DecideItemCommand, RecordCheckCommand, ReviewCheck, ReviewDefect, ReviewState, VswrRule, accept_batch,
    batch_candidates, decide_item, final_boxes, latest_reviews, record_check, task_queue,
)
from tests.factories import Actor
from tests.production.test_api import production_api  # noqa: F401 — фикстура
from tests.production.test_qc_items import QUALITY, _as
from tests.production.test_rework_cancel_and_scrap import _cancel, _defect
from tests.production.test_stage_after_defects import _decide, _rework, _work
from tests.production.test_walk_execution_facts import _as_master, _as_operator, _chain

CHECK = ReviewCheck(position=1, kind="visual", title="Внешний осмотр", criterion="", source="", tools="", required=True)


def _task(client, operator_id, key, layout, stages=("Монтаж",)):
    """Задание: `layout[0]` годных первой сдачей, остальное — брак «Доработка», сданный после доработки отдельными сдачами."""
    task = _chain(client, operator_id, key, quantity=sum(layout), stages=stages)
    record = _decide(client, _work(client, operator_id, task, 1, layout[0], sum(layout[1:]))["defect"])
    for good in layout[1:]:
        _as_operator(operator_id)
        done = _rework(client, record, good)
        assert done.status_code == 200, done.text
        record = _defect(client, task)
    # Часы теста стоят, а места раздаются по времени сдачи: сдачи после доработки — позже основной, по порядку.
    with app.state.production_uow_factory() as uow:
        rows = {row.id: row for row in uow.session.scalars(select(ProductionBoxRow).where(ProductionBoxRow.task_id == UUID(task["id"])))}
        order = [item["box_id"] for item in record["hand_ins"]]
        for at, box_id in enumerate(order, 1):
            rows[UUID(box_id)].closed_at += timedelta(minutes=at)
        uow.session.commit()
    return task


class _Shared:
    """Команды подряд в одной транзакции, которую в конце никто не сохраняет: перебор не портит задание."""
    def __init__(self, uow):
        self._uow = uow

    def __enter__(self):
        return self

    def __exit__(self, *_error):
        return None

    def commit(self):
        self._uow.session.flush()

    def __getattr__(self, name):
        return getattr(self._uow, name)


def _facts(uow, task_id):
    task = uow.production.get(task_id)
    boxes = final_boxes(uow.qc_reviews.queue_boxes(task_id), task)
    serials = list(uow.serials.list_for_task(task_id))
    reviews = list(uow.qc_reviews.for_task(task_id))
    queue = task_queue(boxes, serials, reviews)
    latest = latest_reviews(reviews)
    accepted = [latest[item.id] for item in serials if item.id in latest and latest[item.id].accepted_outcome and item.current_box_id is None]
    return SimpleNamespace(boxes=boxes, places=queue.capacity, waiting=batch_candidates(queue), latest=latest, accepted=accepted,
                           untouched={item.id for item in queue.waiting}, reviewed=[latest[item.id] for item in queue.reviewed],
                           serials=sorted(serials, key=lambda item: item.position))


def _press(uow, task_id, accept, waiting, actor, now):
    """«Принять партию»: `accept` — «Годен», `waiting` ждут замера КСВН (правило требует его только у них)."""
    rule = VswrRule(*[lambda serial: serial.position if serial.id in waiting else None] * 2)
    return accept_batch(AcceptBatchCommand(
        task_id=task_id, expected_version=uow.production.get(task_id).version, sifted=(), checklist_of=lambda _serial: (CHECK,),
        etk_revision=None, actor=actor, now=now, waiting=frozenset(waiting), vswr=rule), uow)


def _check(uow, serial_id, actor, now):
    latest = latest_reviews(uow.qc_reviews.for_serial(serial_id)).get(serial_id)
    return record_check(RecordCheckCommand(serial_id, 1, "ok", "", None, latest.version if latest else 0, (CHECK,), None, actor, now), uow)


def _decide_item(uow, serial_id, decision, actor, now):
    latest = latest_reviews(uow.qc_reviews.for_serial(serial_id)).get(serial_id)
    defects = () if decision == "accept" else (ReviewDefect(1, None, "Обрыв", None, "конец А"),)
    return decide_item(DecideItemCommand(serial_id, decision, latest.version if latest else 0, (CHECK,), None, actor, now,
                                         defects=defects, vswr=NO_VSWR), uow)


def _reach(uow, task_id, states, by_press, actor, now):
    """Довести изделия до `states` теми же командами, что контролёр: приёмка партией (остальные ждут) или по одному."""
    ids = [item.id for item in _facts(uow, task_id).serials]
    good = {serial_id for serial_id, state in zip(ids, states) if state == "принято"}
    if good and by_press:
        _press(uow, task_id, good, [item for item in ids if item not in good], actor, now)
    for serial_id, state in zip(ids, states):
        if state == "принято" and not by_press:
            _check(uow, serial_id, actor, now)
            _decide_item(uow, serial_id, "accept", actor, now)
        elif state == "проверяется":
            _check(uow, serial_id, actor, now)
        elif state in ("доработка", "брак"):
            _decide_item(uow, serial_id, {"доработка": "rework", "брак": "reject"}[state], actor, now)


STATES = ("ждёт", "проверяется", "принято", "доработка")


@pytest.mark.parametrize("by_press", [True, False], ids=["batch", "one-by-one"])
@pytest.mark.parametrize("layout,states", [((3, 1), STATES), ((1, 1, 1), STATES), ((1, 2), (*STATES, "брак")), ((2, 1), (*STATES, "брак"))],
                         ids=["3+1", "1+1+1", "1+2", "2+1"])
def test_nothing_that_takes_places_away_loses_a_piece_the_inspector_has_touched(production_api, layout, states, by_press):  # noqa: F811
    """Перебор: сдачи × состояние каждого изделия × что делают (отменяют сдачу после доработки, возвращают любую коробку)."""
    client, operator_id = production_api
    task = UUID(_task(client, operator_id, "hold-all", layout)["id"])
    actor, now = ACTOR, NOW
    factory = app.state.production_uow_factory
    with factory() as uow:
        hand_ins = [(row.id, row.output_box_id, int(row.good_quantity), row.rework_of_defect_id) for row in uow.session.scalars(
            select(ProductionOutputRow).where(ProductionOutputRow.task_id == task, ProductionOutputRow.rework_of_defect_id.is_not(None)))]
        version = uow.defects.get(hand_ins[0][3]).version
        boxes = {box.id: (box.version, int(box.available)) for box in _facts(uow, task).boxes}
    assert sorted(good for _id, _box, good, _defect in hand_ins) == sorted(layout[1:])
    actions = [("отмена", box_id, pieces, lambda uow, output_id=output_id: cancel_rework_hand_in(
        CancelReworkCommand(output_id, version, "ошибся", actor, now), uow)) for output_id, box_id, pieces, _defect in hand_ins]
    actions += [("возврат", box_id, pieces, lambda uow, box_id=box_id, seen=seen: return_box(
        ReturnBoxCommand(box_id, seen, actor, now, "пересчитать"), uow)) for box_id, (seen, pieces) in boxes.items()]
    outcomes = Counter()
    # Три изделия — все наборы состояний; четыре — все сочетания, в прямом и обратном порядке номеров (порядок решает,
    # какие нетронутые штуки выпадают, — номера с конца).
    grid = product(states, repeat=sum(layout)) if sum(layout) < 4 else {
        order for combo in combinations_with_replacement(states, sum(layout)) for order in (combo, combo[::-1])}
    for combo in grid:
        for action, box_id, pieces, act in actions:
            with factory() as real:
                uow = _Shared(real)
                _reach(uow, task, combo, by_press, actor, now)
                before = _facts(uow, task)
                rework = [item for item in before.reviewed if item.state is ReviewState.REWORK]
                queued = any(box.id == box_id for box in before.boxes)
                opened = [item for item in before.reviewed if item.state is ReviewState.OPEN]
                # Держат принятые без закрытой коробки, начатые проверки и брак, которому не хватит места.
                needed = queued and (bool(before.accepted or opened) or (
                    len(before.reviewed) > before.places - pieces and len(before.reviewed) > len(rework)))
                try:
                    act(uow)
                except ProductionValidationError as error:
                    outcomes[action, "отказ"] += 1
                    if not queued:
                        assert "принял ОТК" in str(error) or "принята ОТК" in str(error) or "изменилась" in str(error), (combo, str(error))
                        continue
                    assert needed, (combo, str(error))
                    # Отказ называет число и что сделать; ничего не изменилось.
                    if before.accepted:
                        assert f"ОТК уже принял изделий: {len(before.accepted)}, а их коробки не закрыты — сначала" in str(error)
                        assert not before.waiting or f"решите ждущие изделия в ОТК: {len(before.waiting)}" in str(error)
                    elif opened:
                        assert str(error).endswith(f"ОТК уже проверяет изделий: {len(opened)} — сначала решите их в ОТК")
                    else:
                        assert f"у ОТК изделий с браком: {len(before.reviewed) - len(rework)}, а мест" in str(error) and "решите брак ОТК" in str(error)
                    assert _facts(uow, task).places == before.places
                    continue
                outcomes[action, "можно"] += 1
                assert not needed, combo
                after = _facts(uow, task)
                assert after.places == before.places - pieces and after.accepted == []
                # Из очереди ушли только нетронутые штуки и не больше, чем отменено.
                gone = {item.id for item in before.waiting} - {item.id for item in after.waiting}
                assert gone <= before.untouched and len(gone) <= pieces, combo
                # Решили остальное: у каждого принятого есть место — его коробка закрыта или ждёт только доработку.
                for item in after.waiting:
                    _check(uow, item.id, actor, now)
                    _decide_item(uow, item.id, "accept", actor, now)
                end = _facts(uow, task)
                assert all(review.box_id is not None for review in end.accepted), combo
                assert not end.accepted or any(item.state is ReviewState.REWORK or item.state is ReviewState.REJECTED for item in end.reviewed), combo
    assert len(outcomes) == 4, outcomes


ACTOR, NOW = Actor(id=UUID("10000000-0000-0000-0000-000000000001"), name="Контролёр", department="ОТК"), datetime(2026, 12, 28, 12)


def _saved(work):
    """Те же команды с записью: `work(uow)` в одной транзакции."""
    with app.state.production_uow_factory() as uow:
        found = work(_Shared(uow))
        uow.commit()
        return found


def _return(client, box):
    _as(QUALITY)
    return client.post(f"/api/production/boxes/{box.id}/return", json={"version": box.version, "reason": "пересчитать"})


def test_the_refusal_says_what_to_do_first_and_doing_it_opens_the_way(production_api):  # noqa: F811
    """Случай из ревью #1800: коробки 3 + 1, приняты 1, 2, 4, третье ждёт. Штуки на деле нет — ОТК возвращает её монтажнику,
    полная коробка закрывается, и ошибочная сдача отменяется."""
    client, operator_id = production_api
    task = _task(client, operator_id, "hold-way", (3, 1))
    task_id = UUID(task["id"])
    ids = [item.id for item in _saved(lambda uow: _facts(uow, task_id)).serials]
    _saved(lambda uow: _press(uow, task_id, {ids[0], ids[1], ids[3]}, [ids[2]], ACTOR, NOW))
    big, small = _saved(lambda uow: _facts(uow, task_id)).boxes
    defect = _defect(client, task)

    why = "ОТК уже принял изделий: 3, а их коробки не закрыты — сначала решите ждущие изделия в ОТК: 1"
    cancelled = _cancel(client, defect["hand_ins"][0], defect["version"])
    assert cancelled.status_code == 422 and cancelled.json()["detail"].endswith(why), cancelled.text
    for box in (big, small):
        returned = _return(client, box)
        assert returned.status_code == 422 and returned.json()["detail"].endswith(f"не вернуть: {why}"), returned.text
    assert [item.id for item in _saved(lambda uow: _facts(uow, task_id)).waiting] == [ids[2]]

    _saved(lambda uow: _decide_item(uow, ids[2], "rework", ACTOR, NOW))
    after = _saved(lambda uow: _facts(uow, task_id))
    assert [box.id for box in after.boxes] == [small.id] and after.accepted == []
    done = _cancel(client, defect["hand_ins"][0], defect["version"])
    assert done.status_code == 200, done.text
    assert _defect(client, task)["rework_left"] == "1"


def test_a_box_of_an_earlier_stage_gives_no_places_and_is_not_held(production_api):  # noqa: F811
    client, operator_id = production_api
    task = _task(client, operator_id, "hold-early", (3, 1), stages=("Резка", "Монтаж"))
    task_id = UUID(task["id"])
    with app.state.production_uow_factory() as uow:
        first = uow.session.scalar(select(ProductionBoxRow.number).where(ProductionBoxRow.task_id == task_id, ProductionBoxRow.quantity == 3))
    _work(client, operator_id, task, 2, 3, boxes=[first])
    ids = [item.id for item in _saved(lambda uow: _facts(uow, task_id)).serials]
    _saved(lambda uow: _press(uow, task_id, {ids[0]}, ids[1:3], ACTOR, NOW))
    assert len(_saved(lambda uow: _facts(uow, task_id)).accepted) == 1
    defect = _defect(client, task)
    done = _cancel(client, defect["hand_ins"][0], defect["version"])
    assert done.status_code == 200, done.text
