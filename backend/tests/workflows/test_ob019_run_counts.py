"""ОБ.019 job counts, review round 4 (08.12.2026): a run without a machine count never wipes the job's known «сделано»
and never lets the plan write the whole job again; a cutting run closed by «Завершить» always has a count (the
machine's, else the operator's); a typed «Тираж» over the job's remaining needs the excess confirmed; a lost re-send
counts only while the machine holds its job and can be closed; «Сдать группу» pre-fills with the queue's count."""

from datetime import timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import select

from app.modules.production import machine_runs as runs
from app.modules.production import machine_writes as commands
from app.modules.production.cutting_infrastructure import CuttingMemberRow
from app.modules.production.infrastructure import ProductionOutputRow
from app.workflows import machine_runs_api, machine_writes_api
from tests.identity.test_api_tokens import _csrf, tokens_api  # noqa: F401
from tests.workflows.test_machine_runs_api import RUN, START, Machine, _counter, _post
from tests.workflows.test_machine_writes_api import CARD, _events, _job
from tests.workflows.test_machines_api import machines_api  # noqa: F401
from tests.workflows.test_ob019_card_contract import _choices, _lost_continuation, _plan

KEY = ("ГР-0007", "325")


def _body(group_id) -> dict:
    return {"kind": "cutting", "group_id": str(group_id), "length_mm": "325", "confirm_state": 102}


def _hand_in(admin, group_id) -> list[dict]:
    return admin.get(f"/api/production/machines/runs/cutting/{group_id}").json()["runs"]


def _count(admin) -> tuple:
    choice = _choices(admin)[KEY]
    return choice["done"], choice["done_unknown"], choice["frozen"]


def test_a_job_cut_to_the_end_and_closed_in_a_link_loss_is_not_offered_again(machines_api):
    """12 of 12 cut, the machine PC restarts, «Завершить» lands in the link loss: the operator's count is taken, the job
    is not offered for 12 again."""
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id = _job(sessions)
    machine.written(_post(admin, RUN, _body(group_id)).json()["id"])
    machine.report(_counter(START + 12, state=107, alarm=5))
    run = admin.get(RUN).json()["run"]
    assert (run["done"], run["count_known"], run["lost"]) == (12, True, False)
    clock.now += timedelta(seconds=30)  # no report since: no link
    run = admin.get(RUN).json()["run"]
    assert (run["stage"], run["count_known"]) == ("nolink", False)
    refused = _post(admin, RUN + "/close", {"run_id": run["id"]})
    assert (refused.status_code, refused.json()["detail"]) == (422, machine_runs_api.COUNT_NEEDED)
    closed = _post(admin, RUN + "/close", {"run_id": run["id"], "counted": 12})
    assert closed.status_code == 200, closed.text
    assert (closed.json()["run"]["machine_count"], closed.json()["run"]["count_source"]) == (12, "operator")
    assert any(kind == "production.machine_run_closed"
               and text.endswith("введено оператором 12 шт (счётчик станка не прочитан)")
               for kind, text in _events(sessions, ob019))
    machine.report(_counter(START + 12, state=107, alarm=5))  # back on the link
    assert _count(admin) == (12, False, 0)
    plan = _plan(admin, group_id)
    assert (plan["done"], plan["quantity"], plan["done_unknown"]) == (12, 0, False)
    again = _post(admin, RUN, {**_body(group_id), "confirm_state": 107})
    assert (again.status_code, again.json()["detail"]) == (422, "По станку уже сделано 12 из 12 — завершите задание")
    [entry] = _hand_in(admin, group_id)
    assert (entry["count"], entry["unknown"]) == (12, False)


def _forget_count(sessions, run_id: str) -> None:
    """A run closed before every close had a count (production data from before 08.12.2026): «по станку ?»."""
    with sessions.begin() as session:
        row = session.get(commands.MachineWriteRow, UUID(run_id))
        row.payload = {**row.payload, "run": {**runs.info(row), "machine_count": None, "unread": True}}


def _unknown_job(sessions, clock, admin, machine):
    """Job 50: 30 counted by the machine, then a run of it closed without a count — «сделано 30 + ?»."""
    group_id = _job(sessions, lengths=(("325", 50),))
    body = _body(group_id)
    machine.written(_post(admin, RUN, body).json()["id"])
    machine.report(_counter(START + 30, state=102))
    assert _post(admin, RUN + "/close", {"run_id": admin.get(RUN).json()["run"]["id"]}).status_code == 200
    second = _post(admin, RUN, body)
    assert second.status_code == 200, second.text
    machine.written(second.json()["id"])
    machine.report(_counter(START + 33, state=102))
    assert _post(admin, RUN + "/close", {"run_id": second.json()["id"]}).status_code == 200
    _forget_count(sessions, second.json()["id"])
    return group_id, body


def test_a_run_without_a_count_adds_nothing_and_the_plan_needs_a_typed_tirage(machines_api):
    """30 known + one run without a count: «сделано 30 + ?», the plan asks 20 (not 50) and is not written by itself —
    neither plain nor with the plan's own «Тираж» sent back as a value (the screen used to send it): only the operator's
    typed «Тираж» (`typed_tirage`), checked against the upper bound planned − known done."""
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id, body = _unknown_job(sessions, clock, admin, machine)
    assert _count(admin) == (30, True, 0)
    plan = _plan(admin, group_id)
    assert (plan["planned"], plan["done"], plan["quantity"], plan["done_unknown"]) == (50, 30, 20, True)
    for path, extra in ((RUN, {}), (RUN, {"values": {"total_set": "20"}}),
                        (RUN, {"values": {"strip_front_mm": "5"}, "typed_tirage": True}),
                        (RUN, {"typed_tirage": True}), (CARD + "/transfer", {})):
        sent = {key: value for key, value in {**body, **extra}.items() if path == RUN or key != "kind"}
        refused = _post(admin, path, sent)
        assert (refused.status_code, refused.json()["detail"]) == (422, machine_writes_api.COUNT_UNKNOWN), (path, extra)
    over = _post(admin, RUN, {**body, "values": {"total_set": "25"}, "typed_tirage": True})
    assert (over.status_code, over.json()["detail"]) == (422, "Сверх задания +5 шт — подтвердите")
    with sessions() as session:
        assert session.query(commands.MachineWriteRow).filter(commands.MachineWriteRow.purpose == "transfer").count() == 2
    typed = _post(admin, RUN, {**body, "values": {"total_set": "18"}, "typed_tirage": True})
    assert typed.status_code == 200, typed.text


def test_no_new_run_while_the_last_run_has_no_count_until_it_is_closed_with_one(machines_api):
    """30 cut, the job written again, «Обнулить» on the panel: the open run's count is unknown. A re-send, the transfer
    and «Новый тираж» would close it without a count (its job «сделано ?» for good) — refused until «Завершить» with
    «сколько нарезано»; nothing is journalled as «None шт»."""
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id = _job(sessions, lengths=(("325", 50),))
    body = _body(group_id)
    machine.written(_post(admin, RUN, body).json()["id"])
    machine.report(_counter(START + 30, state=102))
    assert _post(admin, RUN + "/close", {"run_id": admin.get(RUN).json()["run"]["id"]}).status_code == 200
    second = _post(admin, RUN, body).json()["id"]
    machine.written(second)
    machine.report(_counter(4, state=102))  # «Обнулить» on the panel: below the run's start
    assert _count(admin) == (30, True, 0)
    for path, sent in ((RUN, {**body, "values": {"total_set": "20"}, "typed_tirage": True}), (RUN, body),
                       (CARD + "/transfer", {key: value for key, value in body.items() if key != "kind"})):
        refused = _post(admin, path, sent)
        assert (refused.status_code, refused.json()["detail"]) == (409, runs.UNKNOWN_BEFORE), (path, sent)
    reset = admin.post(RUN + "/reset", headers=_csrf(admin), json={"expected_active_run_id": second, "confirm_state": 102})
    assert (reset.status_code, reset.json()["detail"]) == (409, runs.UNKNOWN_BEFORE)
    closed = _post(admin, RUN + "/close", {"run_id": second, "counted": 7})
    assert closed.status_code == 200, closed.text
    assert _count(admin) == (37, False, 0)
    reset = admin.post(RUN + "/reset", headers=_csrf(admin), json={"expected_active_run_id": None, "confirm_state": 102})
    assert reset.status_code == 200, reset.text
    machine.written(reset.json()["id"])
    sent = _post(admin, RUN, body)
    assert sent.status_code == 200, sent.text
    assert not any("None" in text for _kind, text in _events(sessions, ob019))


def test_no_new_run_while_a_lost_re_send_has_no_count(machines_api):
    """A lost re-send seen on another wire only while it cut, frozen without a count: another job, the same job, a wire
    batch and «Новый тираж» are refused until «Завершить» takes «сколько нарезано»."""
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id = _job(sessions)
    other = _job(sessions, number="ГР-0008")
    _lost_continuation(sessions, admin, clock, machine, group_id)
    machine.held["32"] = 15000
    machine.report(_counter(START + 8, state=103))
    machine.report(_counter(START + 8, state=102))  # «Стоп»
    run = admin.get(RUN).json()["run"]
    assert (run["lost"], run["frozen_count"], run["count_known"]) == (True, None, False)
    wire = {"kind": "wire", "wire": "ПВАМ 0,35", "values": {"total_set": "5"}, "expected_active_run_id": None,
            "confirm_state": 102}
    for sent in ({**_body(other), "values": {"total_set": "12"}, "typed_tirage": True}, _body(other),
                 _body(group_id), wire):
        refused = _post(admin, RUN, sent)
        assert (refused.status_code, refused.json()["detail"]) == (409, runs.UNKNOWN_BEFORE), sent
    reset = admin.post(RUN + "/reset", headers=_csrf(admin), json={"expected_active_run_id": None, "confirm_state": 102})
    assert (reset.status_code, reset.json()["detail"]) == (409, runs.UNKNOWN_BEFORE)
    assert _post(admin, RUN + "/close", {"run_id": run["id"], "counted": 6}).status_code == 200
    sent = _post(admin, RUN, _body(other))
    assert sent.status_code == 200, sent.text
    assert _count(admin) == (6, False, 0)


def test_a_frozen_count_handed_in_is_not_offered_again_when_its_run_is_closed_later(machines_api):
    """A lost re-send frozen at 5 by «Новый тираж», the group handed in, then «Завершить» on the lost run: the hand-in
    is later than the freeze, so «Сдать группу» does not offer the same 5 again."""
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id = _job(sessions)
    _lost_continuation(sessions, admin, clock, machine, group_id)
    lost = admin.get(RUN).json()["run"]["id"]
    reset = admin.post(RUN + "/reset", headers=_csrf(admin), json={"expected_active_run_id": None, "confirm_state": 102})
    assert reset.status_code == 200, reset.text
    machine.written(reset.json()["id"])
    [entry] = _hand_in(admin, group_id)
    assert (entry["count"], entry["unknown"]) == (5, False)
    clock.now += timedelta(seconds=5)
    with sessions.begin() as session:
        member = session.scalars(select(CuttingMemberRow).where(CuttingMemberRow.group_id == group_id)).first()
        session.add(ProductionOutputRow(
            id=uuid4(), task_id=member.task_id, operation_id=member.operation_id, operator_id=uuid4(),
            started_at=clock.now, finished_at=clock.now, pause_seconds=0, good_quantity=Decimal(5),
            defect_quantity=Decimal(0), output_box_id=uuid4()))
    assert _hand_in(admin, group_id) == []
    clock.now += timedelta(seconds=5)
    machine.report()
    closed = _post(admin, RUN + "/close", {"run_id": lost})
    assert closed.status_code == 200, closed.text
    assert closed.json()["run"]["machine_count"] == 5
    assert _hand_in(admin, group_id) == []


def test_a_typed_tirage_over_the_remaining_needs_the_excess_confirmed(machines_api):
    """Job 12, stopped at 5, «Тираж» 12 typed: 17 pieces in all — only with «Сверх задания +5 шт» confirmed."""
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id = _job(sessions)
    body = _body(group_id)
    machine.written(_post(admin, RUN, body).json()["id"])
    machine.report(_counter(START + 5, state=102))
    for confirm in ({}, {"over_confirm": 4}, {"over_confirm": 12}):
        over = _post(admin, RUN, {**body, "values": {"total_set": "12"}, **confirm})
        assert (over.status_code, over.json()["detail"]) == (422, "Сверх задания +5 шт — подтвердите"), confirm
    sent = _post(admin, RUN, {**body, "values": {"total_set": "12"}, "over_confirm": 5})
    assert sent.status_code == 200, sent.text
    assert any(kind == "production.machine_write_queued" and "сверх задания +5 шт" in text
               for kind, text in _events(sessions, ob019))
    machine.written(sent.json()["id"])
    run = admin.get(RUN).json()["run"]
    assert (run["quantity"], run["done"]) == (17, 5)


def test_the_remaining_itself_needs_no_confirmation(machines_api):
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id = _job(sessions)
    body = _body(group_id)
    machine.written(_post(admin, RUN, body).json()["id"])
    machine.report(_counter(START + 5, state=102))
    sent = _post(admin, RUN, {**body, "values": {"total_set": "7"}})
    assert sent.status_code == 200, sent.text


def test_a_lost_re_send_stops_counting_when_the_panel_holds_another_wire_and_is_closed(machines_api):
    """After a failed re-send another wire is picked on the panel and cut: the job keeps its 5 pieces (frozen), the
    15 foreign ones never count, and «Завершить» closes the lost run with its count."""
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id = _job(sessions)
    _lost_continuation(sessions, admin, clock, machine, group_id)
    lost = admin.get(RUN).json()["run"]
    assert (lost["lost"], lost["count_known"], lost["frozen_count"]) == (True, True, None)
    machine.held["32"] = 15000  # 150,00 мм picked on the panel; nothing cut yet
    machine.report()
    machine.report(_counter(START + 20, state=102))  # 15 pieces of it
    assert _count(admin) == (5, False, 5)
    run = admin.get(RUN).json()["run"]
    assert (run["id"], run["lost"], run["frozen_count"], run["count_known"]) == (lost["id"], True, 5, True)
    closed = _post(admin, RUN + "/close", {"run_id": run["id"]})
    assert closed.status_code == 200, closed.text
    assert (closed.json()["run"]["machine_count"], closed.json()["run"]["lost"]) == (5, False)
    assert _post(admin, RUN + "/close", {"run_id": run["id"]}).status_code == 409
    assert _count(admin) == (5, False, 0)
    assert _plan(admin, group_id)["quantity"] == 7
    [entry] = _hand_in(admin, group_id)
    assert (entry["count"], entry["unknown"]) == (5, False)


def test_a_lost_re_send_seen_on_another_wire_only_while_cutting_asks_the_operator(machines_api):
    """The panel change first seen while the counter already moved: whose pieces those were is not known — the job's
    count turns unknown, «Завершить» asks «сколько нарезано» (and is not refused while the other wire cuts)."""
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id = _job(sessions)
    _lost_continuation(sessions, admin, clock, machine, group_id)
    machine.held["32"] = 15000
    machine.report(_counter(START + 8, state=103))
    assert _count(admin) == (0, True, 0)
    run = admin.get(RUN).json()["run"]
    assert (run["lost"], run["frozen_count"], run["count_known"]) == (True, None, False)
    refused = _post(admin, RUN + "/close", {"run_id": run["id"]})
    assert (refused.status_code, refused.json()["detail"]) == (422, machine_runs_api.COUNT_NEEDED)
    closed = _post(admin, RUN + "/close", {"run_id": run["id"], "counted": 6})
    assert closed.status_code == 200, closed.text
    assert (closed.json()["run"]["machine_count"], closed.json()["run"]["count_source"]) == (6, "operator")
    assert _count(admin) == (6, False, 0)


def test_a_run_frozen_without_a_count_is_handed_in_after_it_is_closed_with_one(machines_api):
    """Frozen with no count, the hand-in shows it unknown; a hand-in of 1 made, then «Завершить» with 6 typed later:
    «Сдать группу» offers the 5 left — the hand-in came after the run started, so it took from it (09.12.2026)."""
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id = _job(sessions)
    _lost_continuation(sessions, admin, clock, machine, group_id)
    machine.held["32"] = 15000
    machine.report(_counter(START + 8, state=103))
    run = admin.get(RUN).json()["run"]
    assert (run["lost"], run["frozen_count"]) == (True, None)
    [unknown] = _hand_in(admin, group_id)
    assert unknown["unknown"] is True
    clock.now += timedelta(seconds=5)
    with sessions.begin() as session:
        member = session.scalars(select(CuttingMemberRow).where(CuttingMemberRow.group_id == group_id)).first()
        session.add(ProductionOutputRow(
            id=uuid4(), task_id=member.task_id, operation_id=member.operation_id, operator_id=uuid4(),
            started_at=clock.now, finished_at=clock.now, pause_seconds=0, good_quantity=Decimal(1),
            defect_quantity=Decimal(0), output_box_id=uuid4()))
    clock.now += timedelta(seconds=5)
    closed = _post(admin, RUN + "/close", {"run_id": run["id"], "counted": 6})
    assert closed.status_code == 200, closed.text
    [entry] = _hand_in(admin, group_id)
    assert (entry["count"], entry["unknown"]) == (5, False)


def test_the_hand_in_prefill_counts_like_the_queue(machines_api):
    """A lost re-send frozen by «Новый тираж»: «Сдать группу» pre-fills the same 5 the queue shows as «сделано»."""
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id = _job(sessions)
    _lost_continuation(sessions, admin, clock, machine, group_id)
    reset = admin.post(RUN + "/reset", headers=_csrf(admin), json={"expected_active_run_id": None, "confirm_state": 102})
    assert reset.status_code == 200, reset.text
    machine.written(reset.json()["id"])
    machine.report(_counter(START + 20, state=102))
    assert _count(admin) == (5, False, 5)
    [entry] = _hand_in(admin, group_id)
    assert (entry["count"], entry["unknown"], entry["runs"]) == (5, False, 1)


# --- review round 6 (08.12.2026): long-open groups keep their early runs; an operator's count is checked and fixable ---

def _foreign_runs(sessions, ob019, clock, group_id, count: int) -> None:
    """`count` closed runs of another job written after the ones so far (a busy machine over a long month)."""
    with sessions.begin() as session:
        for _ in range(count):
            clock.now += timedelta(seconds=1)
            run = {**runs.cutting(group_id, "325", "ГР-0008 · ПВАМ 0,35 · 325,00 мм", 5),
                   "closed_at": commands.moment(clock.now), "machine_count": 5}
            session.add(commands.MachineWriteRow(
                id=uuid4(), equipment_id=ob019, purpose="transfer", status="done", payload={"run": run},
                summary="Передать на станок", created_by=uuid4(), created_by_name="Тест", created_at=clock.now,
                taken_at=clock.now, finished_at=clock.now))


def test_a_group_open_for_long_keeps_its_early_runs_and_a_capped_list_says_unknown(machines_api, monkeypatch):
    """Job 50: 30 cut a month ago, then more runs of other jobs than the list reads. The job's plan reads every run of
    its group — «сделано 30», plan 20 (not 50, which would make 80). The queue list keeps its cap: the job whose runs
    fell beyond it is «сделано ?», never a silent 0; a group with no runs at all stays plain."""
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id = _job(sessions, lengths=(("325", 50),))
    other = _job(sessions, number="ГР-0008")
    _job(sessions, number="ГР-0009")
    machine.written(_post(admin, RUN, _body(group_id)).json()["id"])
    machine.report(_counter(START + 30, state=102))
    assert _post(admin, RUN + "/close", {"run_id": admin.get(RUN).json()["run"]["id"]}).status_code == 200
    monkeypatch.setattr(runs, "JOB_RUNS", 3)
    _foreign_runs(sessions, ob019, clock, other, 5)
    machine.report(_counter(START + 30, state=102))
    plan = _plan(admin, group_id)
    assert (plan["planned"], plan["done"], plan["quantity"], plan["done_unknown"]) == (50, 30, 20, False)
    choices = _choices(admin)
    assert (choices[KEY]["done"], choices[KEY]["done_unknown"]) == (0, True)
    assert (choices[("ГР-0008", "325")]["done"], choices[("ГР-0008", "325")]["done_unknown"]) == (15, True)
    assert choices[("ГР-0009", "325")]["done_unknown"] is False
    monkeypatch.setattr(runs, "JOB_RUNS", 1000)
    assert _count(admin) == (30, False, 0)
    assert _hand_in(admin, group_id)[0]["count"] == 30


def _typed_close(sessions, clock, admin, machine):
    """Job 50: the run cut 12, «Завершить» lands in a link loss — the operator types the count."""
    group_id = _job(sessions, lengths=(("325", 50),))
    machine.written(_post(admin, RUN, _body(group_id)).json()["id"])
    machine.report(_counter(START + 12, state=102))
    clock.now += timedelta(seconds=30)  # no report since: no link
    return group_id, admin.get(RUN).json()["run"]["id"]


def test_an_operator_count_above_the_run_tirage_needs_the_excess_confirmed(machines_api):
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id, run_id = _typed_close(sessions, clock, admin, machine)
    for confirm in ({}, {"count_over_confirm": 69}, {"count_over_confirm": 120}):
        over = _post(admin, RUN + "/close", {"run_id": run_id, "counted": 120, **confirm})
        assert (over.status_code, over.json()["detail"]) == (422, "Больше тиража прогона на +70 шт — подтвердите"), confirm
    closed = _post(admin, RUN + "/close", {"run_id": run_id, "counted": 120, "count_over_confirm": 70})
    assert closed.status_code == 200, closed.text
    assert any(kind == "production.machine_run_closed" and text.endswith("больше тиража прогона +70 шт")
               for kind, text in _events(sessions, ob019))


def test_a_mistyped_operator_count_is_corrected_and_the_job_can_be_loaded_again(machines_api):
    """120 typed for 12 marks the job of 50 done and locks it; corrected to 12 (journalled, with the reason) the job
    asks the remaining 38 again. A stale `expected` and a count the machine gave are refused."""
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id, run_id = _typed_close(sessions, clock, admin, machine)
    closed = _post(admin, RUN + "/close", {"run_id": run_id, "counted": 120, "count_over_confirm": 70})
    assert closed.status_code == 200, closed.text
    machine.report(_counter(START + 12, state=102))  # back on the link
    plan = _plan(admin, group_id)
    assert (plan["done"], plan["quantity"]) == (120, 0)
    [listed] = plan["operator_counts"]
    assert (listed["run_id"], listed["count"], listed["tirage"]) == (run_id, 120, 50)
    assert _choices(admin)[KEY]["operator_counts"] == plan["operator_counts"]
    refused = _post(admin, RUN, _body(group_id))
    assert (refused.status_code, refused.json()["detail"]) == (422, "По станку уже сделано 120 из 50 — завершите задание")
    fix = f"{CARD}/runs/{run_id}/count"
    stale = _post(admin, fix, {"count": 12, "expected": 100, "reason": "опечатка"})
    assert (stale.status_code, stale.json()["detail"]) == (409, runs.FIXED_ALREADY)
    over = _post(admin, fix, {"count": 60, "expected": 120, "reason": "опечатка"})
    assert (over.status_code, over.json()["detail"]) == (422, "Больше тиража прогона на +10 шт — подтвердите")
    assert _post(admin, fix, {"count": 12, "expected": 120, "reason": "   "}).status_code == 422
    fixed = _post(admin, fix, {"count": 12, "expected": 120, "reason": "опечатка"})
    assert fixed.status_code == 200, fixed.text
    view = fixed.json()
    assert (view["machine_count"], view["count_source"]) == (12, "operator")
    [entry] = view["count_fixes"]
    assert (entry["was"], entry["became"], entry["reason"]) == (120, 12, "опечатка")
    assert any(kind == "production.machine_run_count_fixed" and "было 120 → стало 12 шт" in text
               and text.endswith("причина: опечатка") for kind, text in _events(sessions, ob019))
    assert _post(admin, fix, {"count": 11, "expected": 120, "reason": "ещё раз"}).status_code == 409
    plan = _plan(admin, group_id)
    assert (plan["done"], plan["quantity"], plan["operator_counts"][0]["count"]) == (12, 38, 12)
    assert _hand_in(admin, group_id)[0]["count"] == 12
    again = _post(admin, RUN, _body(group_id))
    assert again.status_code == 200, again.text
    machine.written(again.json()["id"])
    assert admin.get(RUN).json()["run"]["quantity"] == 38


def test_a_count_is_not_corrected_while_a_run_of_its_job_is_open(machines_api):
    """12 cut, 2 typed: the next run of the job is written for 48. Raising the count to 12 now would leave the machine
    set to 48 of the 38 left — 10 pieces of wire too many. Refused until that run is closed; then the plan asks 38."""
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id, run_id = _typed_close(sessions, clock, admin, machine)
    assert _post(admin, RUN + "/close", {"run_id": run_id, "counted": 2}).status_code == 200
    machine.report(_counter(START + 12, state=102))  # back on the link
    second = _post(admin, RUN, _body(group_id))
    assert second.status_code == 200, second.text
    machine.written(second.json()["id"])
    assert admin.get(RUN).json()["run"]["quantity"] == 48
    fix = f"{CARD}/runs/{run_id}/count"
    refused = _post(admin, fix, {"count": 12, "expected": 2, "reason": "опечатка"})
    assert (refused.status_code, refused.json()["detail"]) == (409, runs.FIX_WHILE_OPEN)
    assert _plan(admin, group_id)["done"] == 2
    machine.report(_counter(START + 12, state=102))
    assert _post(admin, RUN + "/close", {"run_id": second.json()["id"]}).status_code == 200
    fixed = _post(admin, fix, {"count": 12, "expected": 2, "reason": "опечатка"})
    assert fixed.status_code == 200, fixed.text
    plan = _plan(admin, group_id)
    assert (plan["done"], plan["quantity"]) == (12, 38)


def test_a_count_the_machine_gave_is_not_corrected_by_hand(machines_api):
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id = _job(sessions)
    machine.written(_post(admin, RUN, _body(group_id)).json()["id"])
    machine.report(_counter(START + 5, state=102))
    run_id = admin.get(RUN).json()["run"]["id"]
    assert _post(admin, RUN + "/close", {"run_id": run_id}).status_code == 200
    assert _plan(admin, group_id)["operator_counts"] == []
    refused = _post(admin, f"{CARD}/runs/{run_id}/count", {"count": 4, "expected": 5, "reason": "пересчитали"})
    assert (refused.status_code, refused.json()["detail"]) == (409, runs.FIX_ONLY_OPERATOR)
    assert _post(admin, f"{CARD}/runs/{uuid4()}/count", {"count": 4, "expected": 5, "reason": "x"}).status_code == 404


def test_a_count_already_handed_in_is_not_corrected(machines_api):
    """12 typed and handed in as 12 in «Сдать группу»: corrected to 2, the plan would offer 10 more while the books keep
    12 — the machine would cut 10 too many. Refused with the reason; the run is no longer offered for «Исправить счёт».
    A run closed after the hand-in stays correctable."""
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id, run_id = _typed_close(sessions, clock, admin, machine)
    assert _post(admin, RUN + "/close", {"run_id": run_id, "counted": 12}).status_code == 200
    machine.report(_counter(START + 12, state=102))  # back on the link
    assert [item["run_id"] for item in _plan(admin, group_id)["operator_counts"]] == [run_id]
    clock.now += timedelta(seconds=5)
    with sessions.begin() as session:
        member = session.scalars(select(CuttingMemberRow).where(CuttingMemberRow.group_id == group_id)).first()
        session.add(ProductionOutputRow(
            id=uuid4(), task_id=member.task_id, operation_id=member.operation_id, operator_id=uuid4(),
            started_at=clock.now, finished_at=clock.now, pause_seconds=0, good_quantity=Decimal(12),
            defect_quantity=Decimal(0), output_box_id=uuid4()))
    refused = _post(admin, f"{CARD}/runs/{run_id}/count", {"count": 2, "expected": 12, "reason": "ошибся"})
    assert (refused.status_code, refused.json()["detail"]) == (
        422, machine_runs_api.FIX_BELOW_HANDED.format(taken=12, count=2, below=10))  # only with a confirmation
    plan = _plan(admin, group_id)
    assert (plan["done"], plan["quantity"], plan["operator_counts"]) == (12, 38, [])
    assert _choices(admin)[KEY]["operator_counts"] == []


def _output(sessions, clock, group_id, position, good):
    clock.now += timedelta(seconds=5)
    with sessions.begin() as session:
        member = session.scalars(select(CuttingMemberRow).where(CuttingMemberRow.group_id == group_id,
                                                                CuttingMemberRow.position == position)).one()
        session.add(ProductionOutputRow(
            id=uuid4(), task_id=member.task_id, operation_id=member.operation_id, operator_id=uuid4(),
            started_at=clock.now, finished_at=clock.now, pause_seconds=0, good_quantity=Decimal(good),
            defect_quantity=Decimal(0), output_box_id=uuid4()))


def test_a_run_shared_by_two_kb_of_one_length_is_taken_per_kb(machines_api):
    """Review of #1296: two КБ of 325 мм, 20 each, one run of 30. Handing in КБ1 (20) takes 20 of the run: «Готово по
    КБ» still offers the 10 left for КБ2 and «Исправить счёт» still works — not below the 20 handed in. Both handed in:
    nothing offered twice, the count is closed for correction."""
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id = _job(sessions, lengths=(("325", 20), ("325", 20)))
    machine.written(_post(admin, RUN, _body(group_id)).json()["id"])
    machine.report(_counter(START + 30, state=102))
    clock.now += timedelta(seconds=30)  # no link: «Завершить» takes the operator's count
    run_id = admin.get(RUN).json()["run"]["id"]
    assert _post(admin, RUN + "/close", {"run_id": run_id, "counted": 30}).status_code == 200
    machine.report(_counter(START + 30, state=102))
    [entry] = _hand_in(admin, group_id)
    assert (entry["count"], entry["runs"]) == (30, 1)
    _output(sessions, clock, group_id, 1, 20)
    [entry] = _hand_in(admin, group_id)
    assert (entry["count"], entry["runs"], entry["run_id"]) == (10, 1, run_id)
    assert [item["run_id"] for item in _plan(admin, group_id)["operator_counts"]] == [run_id]
    fix = f"{CARD}/runs/{run_id}/count"
    below = _post(admin, fix, {"count": 15, "expected": 30, "reason": "пересчитали"})
    assert (below.status_code, below.json()["detail"]) == (
        422, machine_runs_api.FIX_BELOW_HANDED.format(taken=20, count=15, below=5))
    fixed = _post(admin, fix, {"count": 25, "expected": 30, "reason": "пересчитали"})
    assert fixed.status_code == 200, fixed.text
    [entry] = _hand_in(admin, group_id)
    assert entry["count"] == 5
    _output(sessions, clock, group_id, 2, 5)
    assert _hand_in(admin, group_id) == []
    assert _plan(admin, group_id)["operator_counts"] == []
    refused = _post(admin, fix, {"count": 24, "expected": 25, "reason": "ещё раз"})
    assert (refused.status_code, refused.json()["detail"]) == (
        422, machine_runs_api.FIX_BELOW_HANDED.format(taken=25, count=24, below=1))
    assert _post(admin, fix, {"count": 26, "expected": 25, "reason": "ещё раз"}).status_code == 409  # all handed in
    _output(sessions, clock, group_id, 2, 15)  # КБ2 cut by hand after: takes nothing from the run, offers nothing
    assert _hand_in(admin, group_id) == []


def test_the_run_group_filter_compiles_to_the_production_proven_accessor():
    """The JSON filter of the runs of a group is the single-key accessor production already runs on PostgreSQL
    (`VnaSessionRow.snapshot["unrestored"].as_string()` → `->>`), one `->` deeper — never the tuple path `#>>`."""
    from sqlalchemy.dialects import postgresql, sqlite

    from app.modules.production.vna_session_infrastructure import VnaSessionRow

    statement = select(commands.MachineWriteRow.id).where(
        commands.MachineWriteRow.purpose == "transfer", runs.group_of_run() == "g1", runs.run_field("length_mm") == "325")
    on_pg = str(statement.compile(dialect=postgresql.psycopg.dialect(), compile_kwargs={"literal_binds": True}))
    assert "((production_machine_writes.payload -> 'run') ->> 'group_id')" in on_pg
    assert "((production_machine_writes.payload -> 'run') ->> 'length_mm')" in on_pg
    assert "#>" not in on_pg
    proven = str(select(VnaSessionRow.id).where(VnaSessionRow.snapshot["unrestored"].as_string().is_not(None))
                 .compile(dialect=postgresql.psycopg.dialect(), compile_kwargs={"literal_binds": True}))
    assert "(production_vna_sessions.snapshot ->> 'unrestored')" in proven
    on_sqlite = str(statement.compile(dialect=sqlite.dialect(), compile_kwargs={"literal_binds": True}))
    assert "JSON_EXTRACT(JSON_QUOTE(JSON_EXTRACT(production_machine_writes.payload, '$.\"run\"')), '$.\"group_id\"')" \
        in on_sqlite


def test_a_kb_handed_in_while_the_run_is_open_takes_from_that_run(machines_api):
    """09.12.2026: cut 20, КБ1 (20) handed in before «Завершить», cut 10 more, closed with 30 — КБ2 is offered the 10
    left, not 20: a hand-in after the run started takes from it."""
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id = _job(sessions, lengths=(("325", 20), ("325", 20)))
    machine.written(_post(admin, RUN, _body(group_id)).json()["id"])
    machine.report(_counter(START + 20, state=103))
    _output(sessions, clock, group_id, 1, 20)
    clock.now += timedelta(minutes=5)
    machine.report(_counter(START + 30, state=102))
    run_id = admin.get(RUN).json()["run"]["id"]
    assert _post(admin, RUN + "/close", {"run_id": run_id}).status_code == 200
    [entry] = _hand_in(admin, group_id)
    assert (entry["count"], entry["run_id"]) == (10, run_id)


def test_a_hand_in_taken_by_a_run_of_unknown_count_is_not_charged_to_the_next_run(machines_api):
    """A run closed without a count, then a run of 12, КБ1 handed in after both: the hand-in is taken by the unknown run
    as its whole, never charged to the next run — that one still offers all its 12."""
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id = _job(sessions, lengths=(("325", 20), ("325", 20)))
    body = _body(group_id)
    first = _post(admin, RUN, body).json()["id"]
    machine.written(first)
    machine.report(_counter(START + 8, state=102))
    assert _post(admin, RUN + "/close", {"run_id": first}).status_code == 200
    _forget_count(sessions, first)
    second = _post(admin, RUN, {**body, "values": {"total_set": "12"}, "typed_tirage": True})
    assert second.status_code == 200, second.text
    machine.written(second.json()["id"])
    machine.report(_counter(START + 20, state=102))
    assert _post(admin, RUN + "/close", {"run_id": second.json()["id"]}).status_code == 200
    _output(sessions, clock, group_id, 1, 8)
    [entry] = _hand_in(admin, group_id)
    assert (entry["count"], entry["unknown"], entry["runs"]) == (12, False, 1)


def test_a_run_without_a_count_takes_a_hand_in_only_up_to_its_tirage(machines_api):
    """09.12.2026 (review of #1299): a run without a count, «Тираж» 8, then a run of 12; КБ1 hands in 20 at once: the
    first run takes 8, the counted one the other 12 — КБ2 is offered nothing, not 12 pieces that do not exist."""
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id = _job(sessions, lengths=(("325", 20), ("325", 20)))
    body = _body(group_id)
    first = _post(admin, RUN, {**body, "values": {"total_set": "8"}})
    assert first.status_code == 200, first.text
    machine.written(first.json()["id"])
    assert admin.get(RUN).json()["run"]["quantity"] == 8
    machine.report(_counter(START + 8, state=102))
    assert _post(admin, RUN + "/close", {"run_id": first.json()["id"]}).status_code == 200
    _forget_count(sessions, first.json()["id"])
    second = _post(admin, RUN, {**body, "values": {"total_set": "12"}, "typed_tirage": True})
    assert second.status_code == 200, second.text
    machine.written(second.json()["id"])
    machine.report(_counter(START + 20, state=102))
    assert _post(admin, RUN + "/close", {"run_id": second.json()["id"]}).status_code == 200
    _output(sessions, clock, group_id, 1, 20)
    assert _hand_in(admin, group_id) == []


def test_a_count_below_the_hand_ins_is_corrected_with_a_confirmation(machines_api):
    """09.12.2026: КБ1 cut by hand and handed in (20) while the run of КБ2 was open; the run closed with 30, really 10.
    «Исправить счёт» to 10 asks to confirm «10 шт сданы не с этого прогона»; confirmed, the run is 10, journalled, and
    the uncovered 10 are no longer charged to it."""
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id = _job(sessions, lengths=(("325", 20), ("325", 20)))
    machine.written(_post(admin, RUN, _body(group_id)).json()["id"])
    machine.report(_counter(START + 10, state=102))
    _output(sessions, clock, group_id, 1, 20)
    clock.now += timedelta(seconds=30)  # no link: «Завершить» takes the operator's count
    run_id = admin.get(RUN).json()["run"]["id"]
    assert _post(admin, RUN + "/close", {"run_id": run_id, "counted": 30}).status_code == 200
    machine.report(_counter(START + 10, state=102))
    fix = f"{CARD}/runs/{run_id}/count"
    asked = _post(admin, fix, {"count": 10, "expected": 30, "reason": "пересчитали"})
    assert (asked.status_code, asked.json()["detail"]) == (
        422, machine_runs_api.FIX_BELOW_HANDED.format(taken=20, count=10, below=10))
    assert _post(admin, fix, {"count": 10, "expected": 30, "reason": "пересчитали", "below_confirm": 9}).status_code == 422
    fixed = _post(admin, fix, {"count": 10, "expected": 30, "reason": "пересчитали", "below_confirm": 10})
    assert fixed.status_code == 200, fixed.text
    assert fixed.json()["machine_count"] == 10
    assert any(kind == "production.machine_run_count_fixed" and "было 30 → стало 10 шт" in text
               and "из них 10 шт сданы не с этого прогона" in text for kind, text in _events(sessions, ob019))
    assert _hand_in(admin, group_id) == []
