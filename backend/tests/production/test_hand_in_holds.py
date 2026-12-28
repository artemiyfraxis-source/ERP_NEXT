"""«Отменить сдачу после доработки…» и «Вернуть…» коробку, когда ОТК уже решал изделия задания: место в очереди не теряет ни принятое изделие, ни
проверяемое (`qc_items.hand_in_hold`, координатор 28.12.2026). Коробки 3 + 1, приняты 1, 2, 4, третье ждёт: отмена сдачи в 1 шт
убирала место — третье выпадало из очереди, полная коробка не закрывалась."""

from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal
from itertools import combinations_with_replacement
import sys
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.main import app
from app.modules.production.application import ConcurrentProductionUpdate, ResourceConflict
from app.modules.production.domain import ProductionValidationError
from app.modules.production.execution import (
    CancelReworkCommand, CorrectBoxCommand, ManualOutputCommand, ReturnBoxCommand, ReworkHandInCommand, cancel_rework_hand_in, correct_box,
    hand_in_rework, record_manual_output, return_box,
)
from app.modules.production.infrastructure import ProductionBoxRow, ProductionInstrumentRow, ProductionOutputRow
from app.modules.production.qc_items import (
    NO_VSWR, AcceptBatchCommand, DecideItemCommand, DisposeItemCommand, RecordCheckCommand, ReviewCheck, ReviewDefect, ReviewState,
    VswrRule, accept_batch, batch_candidates, decide_item, dispose_item, final_boxes, full_box_closing, latest_reviews, record_check,
    rework_done, task_queue, vswr_witnesses,
)
from app.modules.production.traceability import BoxStatus, DefectDisposition, SerialStatus
from app.modules.production.vswr import VswrMeasurement, VswrVerdict
from app.workflows import qc_box_sweep
from tests.factories import Actor
from tests.production.test_api import production_api  # noqa: F401 — фикстура
from tests.production.test_qc_dimensions import _operations
from tests.production.test_qc_items import COAX, QUALITY, _as
from tests.production.test_rework_cancel_and_scrap import _cancel, _defect
from tests.production.test_stage_after_defects import _decide, _rework, _work
from tests.production.test_walk_execution_facts import _as_master, _as_operator, _chain, _tasks
from tests.workflows.test_coax_vswr_api import NORM, _instrument, _launch
from tests.workflows.test_qc_plan_api import _coax_card

RULE = NO_VSWR   # правило замера КСВН у команд перебора; обход «с КСВН» ставит «каждое изделие» (`OWN`)
OWN = VswrRule(witness=lambda serial: serial.position, planned=lambda serial: serial.position)
CHECK = ReviewCheck(position=1, kind="visual", title="Внешний осмотр", criterion="", source="", tools="", required=True)


def _etk_task(client, operator_id, key, quantity, vswr, index="КБ7"):
    """Задание по ЭТК с операцией (её читает правило замера КСВН); `vswr` — «КСВН каждое», контроль словарём или без КСВН."""
    config = {"coax": {**COAX["coax"], "vswrControl": vswr if isinstance(vswr, dict) else {"mode": "all" if vswr else "none"}}}
    _as_master()
    task = _launch(client, _coax_card(operations=_operations([("Длина отрезка", "500 ± 5 мм")])[-1:], norm=NORM, config=config, index=index), key=key, quantity=quantity)
    for operation in task["operations"]:
        assigned = client.post(f"/api/production/tasks/{task['id']}/operations/{operation['id']}/assign",
                               json={"version": _tasks(client)[task["id"]]["version"], "operator_ids": [str(operator_id)]})
        assert assigned.status_code == 200, assigned.text
    return _tasks(client)[task["id"]]


def _task(client, operator_id, key, layout, stages=("Монтаж",), launched=None):
    """Задание: `layout[0]` годных первой сдачей, остальное — брак «Доработка», сданный после доработки отдельными сдачами."""
    task = launched or _chain(client, operator_id, key, quantity=sum(layout), stages=stages)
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
    rule = VswrRule(*[lambda serial: serial.position if serial.id in waiting else None] * 2) if RULE is NO_VSWR else RULE
    return accept_batch(AcceptBatchCommand(
        task_id=task_id, expected_version=uow.production.get(task_id).version, sifted=(), checklist_of=lambda _serial: (CHECK,),
        etk_revision=None, actor=actor, now=now, waiting=frozenset(waiting), vswr=rule), uow)


def _check(uow, serial_id, actor, now):
    latest = latest_reviews(uow.qc_reviews.for_serial(serial_id)).get(serial_id)
    return record_check(RecordCheckCommand(serial_id, 1, "ok", "", None, latest.version if latest else 0, (CHECK,), None, actor, now), uow)


def _decide_item(uow, serial_id, decision, actor, now, rule=None):
    latest = latest_reviews(uow.qc_reviews.for_serial(serial_id)).get(serial_id)
    defects = () if decision == "accept" else (ReviewDefect(1, None, "Обрыв", None, "конец А"),)
    return decide_item(DecideItemCommand(serial_id, decision, latest.version if latest else 0, (CHECK,), None, actor, now,
                                         defects=defects, vswr=rule or RULE), uow)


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
        elif state in ("доработка", "вернулось"):
            _decide_item(uow, serial_id, "rework", actor, now)
            if state == "вернулось":
                _back(uow, serial_id)
        elif state in ("брак", "списано", "как есть"):
            _reject(uow, serial_id)
            if state != "брак":
                _dispose(uow, serial_id, DefectDisposition.SCRAP if state == "списано" else DefectDisposition.USE_AS_IS)


def _good(uow, serial_id):
    _check(uow, serial_id, ACTOR, NOW)
    _decide_item(uow, serial_id, "accept", ACTOR, NOW)


def _back(uow, serial_id):
    rework_done(serial_id, ACTOR, NOW, uow, checklist=(CHECK,), etk_revision=None, privileged=True)


def _reject(uow, serial_id):
    latest = latest_reviews(uow.qc_reviews.for_serial(serial_id)).get(serial_id)
    decide_item(DecideItemCommand(serial_id, "reject", latest.version if latest is not None and latest.state is ReviewState.OPEN else 0, (CHECK,), None,
                                  ACTOR, NOW, defects=(MINOR,), vswr=RULE), uow)


def _dispose(uow, serial_id, how):
    latest = latest_reviews(uow.qc_reviews.for_serial(serial_id))[serial_id]
    dispose_item(DisposeItemCommand(serial_id, how, "Акт 1", latest.version, ACTOR, NOW, vswr=RULE), uow)


MINOR = ReviewDefect(1, "4.1.1", "Царапина", "Малозначительный", "конец А")
STATES = ("ждёт", "проверяется", "принято", "доработка")
ALL = (*STATES, "вернулось", "брак", "списано", "как есть")


@pytest.mark.parametrize("layout,states,by_press", [((3, 1), STATES, True), ((3, 1), STATES, False), ((1, 1, 1), STATES, True), ((2, 1), ALL, True),
                                                    ((1, 2), ALL, False)], ids=["3+1-batch", "3+1-one-by-one", "1+1+1", "2+1", "1+2"])
def test_nothing_that_takes_places_away_loses_a_piece_the_inspector_has_touched(production_api, layout, states, by_press):  # noqa: F811
    """Перебор: сдачи × состояние каждого изделия × что делают (отменяют сдачу после доработки, возвращают любую коробку)."""
    client, operator_id = production_api
    task = UUID(_task(client, operator_id, "hold-all", layout)["id"])
    actor, now = ACTOR, NOW
    fitter = Actor(id=operator_id, name="Оператор", department="Производство")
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
    # Все сочетания состояний, в прямом и обратном порядке номеров (порядок решает, какие нетронутые штуки выпадают, — с конца).
    grid = {order for combo in combinations_with_replacement(states, sum(layout)) for order in (combo, combo[::-1])}
    for combo in grid:
        for action, box_id, pieces, act in actions:
            with factory() as real:
                uow = _Shared(real)
                _reach(uow, task, combo, by_press, actor, now)
                before = _facts(uow, task)
                rework = [item for item in before.reviewed if item.state is ReviewState.REWORK]
                queued = any(box.id == box_id for box in before.boxes)
                opened = [item for item in before.reviewed if item.state is ReviewState.OPEN]
                undecided = [item for item in before.reviewed if item.state is ReviewState.REJECTED and item.disposition is None]
                # Держат принятые без закрытой коробки, начатые проверки, брак, которому не хватит места, и списанное в этой коробке.
                short = len(before.reviewed) > before.places - pieces and len(before.reviewed) > len(rework)
                needed = queued and (bool(before.accepted or opened) or short or any(item.box_id == box_id for item in before.reviewed))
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
                    elif opened:
                        assert str(error).endswith(f"ОТК уже проверяет изделий: {len(opened)} — сначала решите их в ОТК")
                    elif short:
                        assert f"у ОТК изделий с браком: {len(before.reviewed) - len(rework)}, а мест" in str(error)
                    if before.accepted or (short and not opened):   # совет назван полностью: кого решить, кого дождаться
                        assert not before.waiting or f"решите ждущие изделия в ОТК: {len(before.waiting)}" in str(error)
                        assert not undecided or f"решите брак ОТК: {len(undecided)}" in str(error)
                        assert not rework or f"дождитесь изделий с доработки: {len(rework)}" in str(error)
                        assert "следующее «Годен»" not in str(error)   # есть кого решать или ждать
                    assert _facts(uow, task).places == before.places
                    continue
                outcomes[action, "можно"] += 1
                assert not needed, combo
                after = _facts(uow, task)
                assert after.places == before.places - pieces and after.accepted == []
                # Из очереди ушли только нетронутые штуки и не больше, чем отменено.
                gone = {item.id for item in before.waiting} - {item.id for item in after.waiting}
                assert gone <= before.untouched and len(gone) <= pieces, combo
                _to_the_end(uow, task, fitter, (combo, action), late=bool(sum(map(len, combo)) % 2))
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


# --- Все последовательности: после каждого шага полная коробка решённых изделий закрыта ------------------------------------------


REFUSED = (ProductionValidationError, ConcurrentProductionUpdate, ResourceConflict)


def _closer(uow, task):
    return full_box_closing(uow, task, lambda: RULE)


def _steps(uow, task_id, fitter):
    """Всё, что можно сделать с заданием сейчас: (название, команда)."""
    facts = _facts(uow, task_id)
    waiting = {item.id for item in facts.waiting}
    found = []

    for item in facts.serials:
        name, review = item.position, facts.latest.get(item.id)
        if item.id in waiting:
            found.append((f"{name} годен", lambda i=item.id: _good(uow, i)))
            found.append((f"{name} на доработку", lambda i=item.id: _decide_item(uow, i, "rework", ACTOR, NOW)))
            found.append((f"{name} брак", lambda i=item.id: _reject(uow, i)))
            if len(waiting) > 1:
                found.append((f"партией {name}", lambda i=item.id: _press(uow, task_id, {i}, waiting - {i}, ACTOR, NOW)))
        elif review is not None and review.state is ReviewState.REJECTED and review.disposition is None:
            for how in DefectDisposition:
                found.append((f"{name} {how.value}", lambda i=item.id, how=how: _dispose(uow, i, how)))
        elif item.status is SerialStatus.REWORK:
            found.append((f"{name} вернулось", lambda i=item.id: _back(uow, i)))
        if RULE is not NO_VSWR:
            found += _measure_steps(uow, task_id, item, review, item.id in waiting)
    boxes = {box.id: box for box in uow.boxes.list(task_id=task_id, limit=100)}
    records = {row.id: row for row in uow.defects.for_tasks([task_id])}
    task = uow.production.get(task_id)
    for output in uow.outputs.active_for_tasks((task_id,)):
        box = boxes[output.output_box_id]
        if box.status is BoxStatus.OPERATOR_CLOSED:
            found.append((f"вернуть {box.quantity}", lambda b=box: return_box(ReturnBoxCommand(b.id, b.version, ACTOR, NOW, "пересчитать"), uow)))
        if box.status is BoxStatus.RETURNED:
            for less in (0, 1):
                found.append((f"исправить −{less}", lambda b=box, o=output, less=less: correct_box(CorrectBoxCommand(
                    b.id, b.version, fitter, NOW, o.id, o.good_quantity - less, o.defect_quantity, "Обрыв", "обрыв жилы", close_full_boxes=_closer), uow)))
        if output.rework_of_defect_id is not None:
            found.append(("отменить сдачу", lambda o=output: cancel_rework_hand_in(CancelReworkCommand(
                o.id, records[o.rework_of_defect_id].version, "ошибся", ACTOR, NOW), uow)))
    [record] = records.values()
    if uow.outputs.reworked(record.id) < record.quantity:
        found.append(("сдать после доработки", lambda: hand_in_rework(ReworkHandInCommand(
            record.id, record.version, Decimal(1), fitter, NOW, master=True, close_full_boxes=_closer), uow)))
        # Сдача мимо закрытия (ЭТК не прочиталась, ещё не найденный путь), а потом — проход проверки воркера.
        found.append(("сдача мимо закрытия и проверка", lambda: (hand_in_rework(ReworkHandInCommand(
            record.id, record.version, Decimal(1), fitter, NOW, master=True), uow), _swept(uow, task_id))))
    if uow.outputs.total_for_operation(task.final_operation.id) < task.quantity:
        found.append(("досдать", lambda: record_manual_output(ManualOutputCommand(
            task_id, task.final_operation.id, Decimal(1), ACTOR, NOW, performer=fitter, close_full_boxes=_closer), uow)))
    return found


def _held(uow, task_id):
    """Принятые без годного замера, которого требует правило (по решению до 09.12.2026): в коробку не идут, пока их не измерят."""
    facts = _facts(uow, task_id)
    found = vswr_witnesses(facts.serials, uow.qc_reviews.for_task(task_id), uow.vswr.outcomes(task_id=task_id), RULE.planned)
    return {serial_id for serial_id, witness in found.items() if witness is not None and not witness.passes
            and facts.latest.get(serial_id) is not None and facts.latest[serial_id].accepted_outcome}


def _record(uow, serial_id, verdict):
    """Замер изделия, как его пишет стенд; потом — то, что делает воркер по сообщению о годном замере."""
    instrument = uow.session.scalar(select(ProductionInstrumentRow.id))
    attempt = uow.vswr.next_attempt(serial_id)
    uow.vswr.add(VswrMeasurement(
        id=uuid4(), serial_id=serial_id, attempt=attempt, instrument_id=instrument, band_from_mhz=Decimal(10), band_to_mhz=Decimal(3000),
        max_vswr=Decimal("1.1") if verdict is VswrVerdict.PASS else Decimal("1.9"), max_vswr_mhz=Decimal(1000), norm={}, norm_vswr_max=Decimal("1.35"), verdict=verdict, verdict_manual=False,
        verdict_reason="", inspector_id=ACTOR.id, inspector_name=ACTOR.name, measured_at=NOW + timedelta(seconds=attempt), file_name="x.csv",
        points=2, remeasure_reason="перемер" if attempt > 1 else None), b"x")
    uow.session.flush()
    serial = uow.qc_reviews.serial(serial_id)
    if verdict is VswrVerdict.PASS and (close := _closer(uow, uow.production.get(serial.task_id))) is not None:
        close(NOW, "закрыта замером КСВН")


def _measure_steps(uow, task_id, item, review, waiting):
    """Мерят ждущее и брак без решения; принятое — только если его замера не хватает (поздний замер). И само такое изделие:
    принято по правилу до 09.12.2026, без замера."""
    found = []
    undecided = review is not None and review.state is ReviewState.REJECTED and review.disposition is None
    if waiting or undecided or item.id in _held(uow, task_id):
        for verdict in (VswrVerdict.PASS, VswrVerdict.FAIL):
            found.append((f"{item.position} замер {verdict.value}", lambda i=item.id, v=verdict: _record(uow, i, v)))
    if waiting and not uow.vswr.outcomes(serial_ids=[item.id]):
        old = VswrRule(planned=RULE.planned)
        found.append((f"{item.position} принято без замера", lambda i=item.id: (_check(uow, i, ACTOR, NOW), _decide_item(uow, i, "accept", ACTOR, NOW, old))))
    return found


SWEPT: Counter = Counter()   # сколько коробок закрывала проверка за шаг обхода


def _no_place(uow, task_id):
    """Начало обхода «без места»: первая коробка закрыта, вторую штуку ОТК вернул, её сдачу отменили, штука снова на проверке."""
    first, second = [item.id for item in _facts(uow, task_id).serials]
    if RULE is not NO_VSWR:
        _record(uow, first, VswrVerdict.PASS)
    _good(uow, first)
    _decide_item(uow, second, "rework", ACTOR, NOW)
    next(act for name, act in _steps(uow, task_id, ACTOR) if name == "отменить сдачу")()
    _back(uow, second)


def _swept(uow, task_id):
    """Проход проверки открытых коробок (`qc_box_sweep`): закрыл — значит, отбор это задание назвал; второй проход закрывать нечего."""
    uow.session.flush()
    listed = task_id in qc_box_sweep.candidates(uow.session, None, 50)
    closed = qc_box_sweep.close_task(lambda: uow, None, task_id, NOW)
    assert listed or not closed
    SWEPT[closed] += 1
    assert qc_box_sweep.close_task(lambda: uow, None, task_id, NOW) == 0


def _state(uow, task_id):
    """Чем состояние задания отличается от другого: изделия (решение, место, коробка закрыта, приняты с ждущими) и коробки."""
    facts = _facts(uow, task_id)
    boxes = sorted(uow.boxes.list(task_id=task_id, limit=100), key=lambda box: (box.closed_at or box.created_at, box.number or ""))
    order = {box.id: at for at, box in enumerate(boxes)}
    held = uow.qc_reviews.left_others_waiting([item.id for item in facts.serials])
    items = tuple((item.status, review and (review.state, review.disposition, order.get(review.box_id), (item.id, review.attempt) in held),
                   order.get(item.current_box_id)) for item in facts.serials for review in [facts.latest.get(item.id)])
    reworked = {output.output_box_id for output in uow.outputs.active_for_tasks((task_id,)) if output.rework_of_defect_id}
    measured = vswr_witnesses(facts.serials, uow.qc_reviews.for_task(task_id), uow.vswr.outcomes(task_id=task_id), OWN.planned) if RULE is OWN else {}
    return items, tuple((box.status, box.quantity, box.id in reworked) for box in boxes), tuple(
        (witness.outcome, witness.other_attempt) for _id, witness in sorted(measured.items(), key=lambda pair: pair[1].position))


def _sound(uow, task_id, path):
    """После каждого шага: свободное место занято решённым, полная коробка решённых изделий закрыта — если никто не ждёт партии."""
    facts, held = _facts(uow, task_id), _held(uow, task_id) if RULE is not NO_VSWR else set()
    reviews = facts.latest
    placed = Counter(review.box_id for review in reviews.values() if review.box_id is not None)
    free = sum(int(box.available) - placed[box.id] for box in facts.boxes)
    homeless = [item.position for item in facts.serials if item.current_box_id is None and (review := reviews.get(item.id)) is not None
                and review.final and review.box_id is None and item.id not in held]
    on_hold = bool(facts.waiting) and bool(uow.qc_reviews.left_others_waiting([item.id for item in facts.serials]))
    if not on_hold:
        assert not (homeless and free > 0), (path, "решено, есть место, а изделие без места", homeless)
        for box in facts.boxes:
            assert not box.available or placed[box.id] != int(box.available), (path, "полная коробка решённых изделий не закрыта")
    # Без места принятое бывает, только пока его сдачу отменили или вернули: сдано меньше, чем изделий в задании.
    handed = sum(int(box.quantity) for box in uow.boxes.list(task_id=task_id, limit=100) if box.status is not BoxStatus.RETURNED)
    assert not homeless or on_hold or handed < len(facts.serials), (path, homeless)
    # Всё сдано и решено — открытых коробок нет: тупика «решать нечего, а коробка открыта» не осталось.
    if not held and handed == len(facts.serials) and all((review := reviews.get(item.id)) is not None and review.final for item in facts.serials):
        assert not [box for box in facts.boxes if box.available], (path, "всё решено, коробка открыта")   # пустая (исправлена до 0) — не в счёт
    # Не решено — не «Принято»; принятое без годного замера места не занимает.
    for item in facts.serials:
        assert item.status is not SerialStatus.QC_ACCEPTED or reviews[item.id].accepted_outcome, path
        assert item.id not in held or (item.current_box_id is None and reviews[item.id].box_id is None), (path, "без замера, а в коробке")


def _to_the_end(uow, task_id, fitter, path, *, late):
    """Довести задание до конца самым обычным путём и проверить `_sound` после каждого шага: решить всё в ОТК, вернуть с доработки и
    принять, сдать недостающее заново (`late` — уже после всех решений: тогда коробку закрывает сама сдача) — открытых коробок нет."""
    def hand_in():
        while step := next((act for name, act in _steps(uow, task_id, fitter) if name in ("исправить −0", "сдать после доработки", "досдать")), None):
            step()
            _sound(uow, task_id, path)

    if not late:
        hand_in()
    for _round in range(3):
        for item in _facts(uow, task_id).waiting:
            _good(uow, item.id)
            _sound(uow, task_id, path)
        facts = _facts(uow, task_id)
        for item in facts.serials:
            review = facts.latest.get(item.id)
            if review is not None and review.state is ReviewState.REJECTED and review.disposition is None:
                _dispose(uow, item.id, DefectDisposition.SCRAP)
            elif item.status is SerialStatus.REWORK:
                _back(uow, item.id)
                _good(uow, item.id)
            _sound(uow, task_id, path)
        hand_in()
    end = _facts(uow, task_id)
    assert end.places == 0 and all(item.current_box_id is not None for item in end.serials), (path, "не закрыто")


@pytest.mark.parametrize("how", ["сдать после доработки", "вернуть и исправить", "КСВН без замера"],
                         ids=["hand-in", "correct", "no-vswr"])
def test_the_reworked_piece_accepted_before_its_hand_in_is_recorded_again_closes_with_that_hand_in(production_api, how):  # noqa: F811
    """Тупик из ревью #1810: ОТК вернул штуку монтажнику, мастер отменил её сдачу, штуку переделали и приняли — места ей нет; сдачу
    записали снова, решать больше нечего. Коробку закрывает сама сдача; принял её тот, кто решил изделие, а не сдавший."""
    client, operator_id = production_api
    task = _task(client, operator_id, "hold-dead-end", (1, 1), launched=_etk_task(client, operator_id, "hold-dead-end", 2, how == "КСВН без замера"))
    task_id = UUID(task["id"])
    first, second = [item.id for item in _saved(lambda uow: _facts(uow, task_id)).serials]
    _saved(lambda uow: _good(uow, first))
    _saved(lambda uow: _decide_item(uow, second, "rework", ACTOR, NOW))
    if how == "вернуть и исправить":   # ОТК вернул коробку, а монтажник исправил её, когда изделие уже приняли
        [small] = _saved(lambda uow: _facts(uow, task_id)).boxes
        returned = _return(client, small)
        assert returned.status_code == 200, returned.text
        _as_master()
        [output] = client.get(f"/api/production/boxes/{small.id}/outputs").json()["outputs"]
    else:
        defect = _defect(client, task)
        assert _cancel(client, defect["hand_ins"][0], defect["version"]).status_code == 200
    _saved(lambda uow: (_back(uow, second), _good(uow, second)))
    assert [review.box_id for review in _saved(lambda uow: _facts(uow, task_id)).accepted] == [None]

    _as_operator(operator_id)
    again = (client.post(f"/api/production/boxes/{small.id}/correct", json={
        "version": returned.json()["box"]["version"], "output_id": output["id"], "good_quantity": "1", "defect_quantity": "0"})
        if how == "вернуть и исправить" else _rework(client, _defect(client, task), 1))
    assert again.status_code == 200, again.text
    box, end = again.json()["box"], _saved(lambda uow: _facts(uow, task_id))
    with app.state.production_uow_factory() as uow:
        inspection = uow.qc.by_box(UUID(box["id"]))
    if how == "КСВН без замера":   # ЭТК требует замер, его нет — «Принято ОТК» не ставится, и отказ говорит, что закроет коробку
        assert inspection is None and box["status"] == "Закрыта оператором"
        [last] = end.boxes
        refused = _return(client, last)
        assert refused.status_code == 422 and refused.json()["detail"].endswith(
            "коробку закроет проверка (раз в 5 минут), следующее «Годен» ОТК по этому заданию или следующая сдача; принятому без годного замера КСВН сначала нужен замер")
        return
    assert box["status"] == "Подтверждена" and end.boxes == [] and str(end.serials[1].current_box_id) == box["id"]
    assert (inspection.accepted, inspection.rejected, inspection.inspector_id) == (1, 0, ACTOR.id)


@pytest.mark.parametrize("layout,depth,rule,start", [((1, 1), 4, NO_VSWR, ""), ((2, 1), 3, NO_VSWR, ""), ((1, 1), 4, OWN, ""), ((1, 1), 6, NO_VSWR, "без места"),
                                                     ((1, 1), 6, OWN, "без места")], ids=["1+1", "2+1", "1+1-vswr", "1+1-no-place", "1+1-no-place-vswr"])
def test_after_every_step_of_any_sequence_a_full_box_of_decided_pieces_is_closed(production_api, monkeypatch, layout, depth, rule, start):  # noqa: F811
    client, operator_id = production_api
    monkeypatch.setattr(sys.modules[__name__], "RULE", rule)
    monkeypatch.setattr(qc_box_sweep, "etk_rule", lambda _read, _uow, _task: rule)
    _as(QUALITY)
    _instrument(client)
    task_id = UUID(_task(client, operator_id, "hold-walk", layout)["id"])
    fitter = Actor(id=operator_id, name="Оператор", department="Производство")
    seen: dict = {}
    steps = Counter()
    with app.state.production_uow_factory() as real:
        uow, session = _Shared(real), real.session

        def walk(path, left):
            state = _state(uow, task_id)
            if seen.get(state, -1) >= left:
                return
            seen[state] = left
            if not left:
                return
            for name, act in _steps(uow, task_id, fitter):
                point = session.begin_nested()
                try:
                    act()
                    done = True
                except REFUSED:
                    done = False
                    steps[name.split(" ", 1)[-1], "отказ"] += 1
                if done:
                    session.flush()
                    steps[name.split(" ", 1)[-1], "можно"] += 1
                    _sound(uow, task_id, (*path, name))
                    walk((*path, name), left - 1)
                point.rollback()
                session.expire_all()

        if start:
            _no_place(uow, task_id)
            SWEPT.clear()
        walk((), depth)
        assert not start or SWEPT[1], SWEPT   # проверка закрывала коробку, оставленную сдачей
    assert len(seen) > (15 if start else 100), steps
