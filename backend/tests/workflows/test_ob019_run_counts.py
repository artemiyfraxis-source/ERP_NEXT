"""ОБ.019 job counts, review round 4 (08.12.2026): a run without a machine count never wipes the job's known «сделано»
and never lets the plan write the whole job again; a cutting run closed by «Завершить» always has a count (the
machine's, else the operator's); a typed «Тираж» over the job's remaining needs the excess confirmed; a lost re-send
counts only while the machine holds its job and can be closed; «Сдать группу» pre-fills with the queue's count."""

from datetime import timedelta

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


def test_a_run_without_a_count_adds_nothing_and_the_plan_needs_a_typed_tirage(machines_api):
    """30 known + one run without a count: «сделано 30 + ?», the plan asks 20 (not 50) and is not written by itself —
    only with the operator's own «Тираж», which is not checked against an unknown remaining."""
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id = _job(sessions, lengths=(("325", 50),))
    body = _body(group_id)
    machine.written(_post(admin, RUN, body).json()["id"])
    machine.report(_counter(START + 30, state=102))
    first = admin.get(RUN).json()["run"]["id"]
    assert _post(admin, RUN + "/close", {"run_id": first}).status_code == 200  # 30 by the machine
    second = _post(admin, RUN, body)
    assert second.status_code == 200, second.text
    machine.written(second.json()["id"])
    machine.report(_counter(4, state=102))  # «Обнулить» on the panel: below the run's start
    assert _count(admin) == (30, True, 0)
    reset = admin.post(RUN + "/reset", headers=_csrf(admin),
                       json={"expected_active_run_id": second.json()["id"], "confirm_state": 102})
    assert reset.status_code == 200, reset.text  # «Новый тираж» closes it without a count
    machine.written(reset.json()["id"])
    assert _count(admin) == (30, True, 0)
    plan = _plan(admin, group_id)
    assert (plan["planned"], plan["done"], plan["quantity"], plan["done_unknown"]) == (50, 30, 20, True)
    for path in (RUN, CARD + "/transfer"):
        sent = {key: value for key, value in body.items() if path == RUN or key != "kind"}
        refused = _post(admin, path, sent)
        assert (refused.status_code, refused.json()["detail"]) == (422, machine_writes_api.COUNT_UNKNOWN), path
    typed = _post(admin, RUN, {**body, "values": {"total_set": "25"}})
    assert typed.status_code == 200, typed.text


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
