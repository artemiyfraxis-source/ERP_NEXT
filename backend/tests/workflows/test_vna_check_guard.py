"""A check of the VNA that has begun stands between the cables: no item is measured through it, whatever window asks; what is left of it
for a new one leaves a trace, and whoever approves a curve sees how many times it was taken before — with the stub agent."""

from datetime import timedelta
from uuid import UUID

import pytest
from sqlalchemy import func, select

from app.modules.production.vna_session_infrastructure import VnaBenchItemRow, VnaSessionRow
from app.shared.clock import as_utc
from app.shared.persistence import AuditEventRow
from app.workflows import vna_bench_checks as checks
from app.workflows.vna_bench_checks import REFERENCE
from tests.workflows import test_vna_bench_checks as kit
from tests.workflows.test_vna_bench_api import (annul, calibrate_from_waiting, capture, control_heartbeat, env, matings, measure, post,  # noqa: F401
                                                production_api, retry, session_path, state, tokens_api, weekly_ready)
from tests.workflows.test_vna_bench_checks import measuring, monthly  # noqa: F401
from tests.workflows.test_vna_control_api import (APPROVED, CARD, CHANGED_BEFORE, appoint, approve, ask, begin, connect, connector, kit_passed,  # noqa: F401
                                                  later, lose_a_sweep, take, weekly)

CHECK = {"code": "check_begun", "message": "Идёт проверка ВАЦ: закончите её или начните заново"}
CURVE = {"code": "check_begun", "message": "Идёт съёмка эталонной кривой: закончите её или начните заново"}


def ready(env):  # noqa: F811
    """A curve can be taken: the adapter is appointed, the monthly check is passed."""
    appoint(env)
    kit_passed(env)
    return env


def items(env, *kinds) -> int:  # noqa: F811
    with env["sessions"]() as session:
        return session.scalar(select(func.count()).select_from(VnaBenchItemRow).where(VnaBenchItemRow.kind.in_(kinds)))


def left_behind(env) -> list[dict]:  # noqa: F811
    with env["sessions"]() as session:
        return [row.details for row in session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == checks.ABANDONED).order_by(AuditEventRow.occurred_at))]


def another_session(env):  # noqa: F811
    """The session is stopped with the check in the middle of it; five minutes later another one is opened and calibrated."""
    view = state(env)
    post(env, session_path(view, "/abort"), {"version": view["session"]["version"], "drop_calibration": True})
    env["stub"].drive()
    env["clock"].now += timedelta(minutes=5)
    control_heartbeat(env["agent"], version=checks.KIT_AGENT)
    post(env, "/sessions")
    env["stub"].drive()
    calibrate_from_waiting(env, state(env))


# ---- nothing is measured through a check that has begun ------------------------------------------------------------------

def test_no_item_is_measured_through_a_monthly_check_that_has_begun(measuring):  # noqa: F811
    """With the open of the kit on port 1 «Измерить» would write its sweep down as the item's, and the check would read «Прервано»."""
    kit.begin(measuring)
    kit.press(measuring, times=2)
    view, before = state(measuring), items(measuring, "instrument")

    def joints():
        return [matings(measuring, measuring["ids"][key]) for key in ("dut", "cable1", "cable2")]
    of_the_item, *of_the_cables = joints()
    assert measure(measuring, view, expect=409)["detail"] == CHECK
    after = state(measuring)
    check = after["session"]["checks"][-1]
    assert (check["status"], [p["status"] for p in check["phases"]][:3]) == ("pending", ["passed", "passed", "pending"])
    assert (after["session"]["version"], after["session"]["items"], items(measuring, "instrument")) == (view["session"]["version"], [], before)
    # The press says that the item was connected, and no sweep will count it: a check first. Pressed again, it is the same joint.
    assert joints() == [of_the_item, *(count + 1 for count in of_the_cables)]
    measure(measuring, state(measuring), expect=409)
    assert joints() == [of_the_item, *(count + 1 for count in of_the_cables)]
    kit.press(measuring)   # and the check goes on from its third connection to the end
    assert kit.check_of(measuring)["status"] == "passed"
    measuring["stub"].connected = None
    measure(measuring, state(measuring))


def test_no_item_is_measured_through_a_curve_that_is_being_taken(weekly):  # noqa: F811
    ready(weekly)
    for made in (1, 2):
        take(weekly, *(1.020, 1.022)[:made])
        view = state(weekly)
        assert measure(weekly, view, expect=409)["detail"] == CURVE
        after = state(weekly)["session"]
        assert (after["version"], after["checks"][-1]["status"], after["items"]) == (view["session"]["version"], "pending", [])
    assert connect(weekly, 1.021)["status"] == "passed"


def test_no_item_goes_over_a_lost_connection_of_a_curve_and_it_is_still_there_to_repeat(weekly):  # noqa: F811
    """The instrument did not answer in the middle of the curve: its adapter stands there all the same, and the refusal leaves
    the failed step where it was."""
    ready(weekly)
    take(weekly, 1.020)
    view = lose_a_sweep(weekly, 1.022)
    assert measure(weekly, view, expect=409)["detail"] == CURVE
    after = state(weekly)["session"]
    assert (after["version"], after["state"], after["can_retry"], after["items"]) == (view["session"]["version"], "recovery_required", True, [])
    retry(weekly, state(weekly))
    weekly["stub"].drive()
    assert connect(weekly, 1.021)["status"] == "passed"


def test_with_nothing_taken_a_check_holds_nobody(measuring):  # noqa: F811
    """Begun by mistake: the item is measured, and the check is there to go on with."""
    kit.begin(measuring)
    measuring["stub"].connected = None
    measure(measuring, state(measuring))
    measuring["stub"].drive()
    assert items(measuring, "instrument") == 1 and left_behind(measuring) == []
    kit.press(measuring, times=1)
    assert measure(measuring, state(measuring), expect=409)["detail"] == CHECK


def test_a_curve_with_nothing_taken_is_begun_anew_when_the_stand_has_changed(weekly):  # noqa: F811
    """«…или снимите кривую заново» — and that is what the server accepts, with no connection taken as well: the window has to offer it."""
    ready(weekly)
    begin(weekly, REFERENCE)
    connector(weekly, "3.5mm")
    assert connect(weekly, 1.020, expect=409)["detail"] == CHANGED_BEFORE
    begin(weekly, REFERENCE)
    assert connect(weekly, 1.020, 1.022, 1.021)["status"] == "passed"
    assert left_behind(weekly) == []   # nothing was taken of the first one: there is nothing to tell


@pytest.mark.parametrize("way_out", ["begun anew", "a new calibration"])
def test_the_ways_out_of_a_check_that_has_begun(measuring, way_out):  # noqa: F811
    kit.begin(measuring)
    kit.press(measuring, times=4)
    if way_out == "begun anew":
        kit.begin(measuring)
        assert [one["made"] for one in left_behind(measuring)] == [4]
    else:   # the ACM stood on the cables since: the check starts from its first piece
        kit.recalibrate(measuring)
    measuring["stub"].connected = None
    measure(measuring, state(measuring))


def test_a_repeat_that_has_begun_holds_the_item_too(measuring):  # noqa: F811
    """The failed check was annulled, so nothing stops the VNA any more — but the piece of the repeat stands between the cables."""
    kit.begin(measuring)
    kit.press(measuring, wrong={"thru"})
    kit.repeat(measuring, "thru")
    kit.press(measuring, times=1)
    annul(measuring, "kit_standards", "предел перемычки не учитывал её потерь")
    assert measure(measuring, state(measuring), expect=409)["detail"] == CHECK


def test_a_monthly_check_holds_the_item_whatever_was_begun_after_it(measuring):  # noqa: F811
    """A weekly check in between does not take its place: the monthly one still goes on from the same connection."""
    kit.begin(measuring)
    kit.press(measuring, times=1)
    weekly_ready(measuring)
    view = state(measuring)
    measuring["stub"].connected = None
    post(measuring, session_path(view, "/checks"), {"version": view["session"]["version"], "kind": "weekly"})
    measuring["stub"].drive()
    assert left_behind(measuring) == []   # and so it is not left behind either
    assert measure(measuring, state(measuring), expect=409)["detail"] == CHECK


def test_the_next_connection_of_an_older_item_is_not_taken_through_a_check_either(measuring):  # noqa: F811
    """«Перемерить» of a series left «на границе» before 04.12.2026: the same sweep by another address."""
    measuring["stub"].connected = None
    measure(measuring, state(measuring))
    measuring["stub"].drive()
    with measuring["sessions"]() as session:
        row = session.scalars(select(VnaBenchItemRow).where(VnaBenchItemRow.kind == "instrument")).one()
        row.verdict = "border"
        run = row.run_id
        session.commit()
    kit.begin(measuring)
    kit.press(measuring, times=1)
    view = state(measuring)
    refused = post(measuring, session_path(view, f"/items/{run}/connections"), {"version": view["session"]["version"]}, 409)
    assert refused["detail"] == CHECK


# ---- what is given up is not gone on with, and is not silent --------------------------------------------------------------

@pytest.mark.parametrize("instead", ["another curve", "a weekly check"])
def test_a_curve_given_up_is_not_gone_on_with(weekly, instead):  # noqa: F811
    """The windows never offer it; a request with a fresh version could finish it all the same and send it for approval."""
    ready(weekly)
    if instead == "a weekly check":
        take(weekly)
        approve(weekly)
    take(weekly, 1.020, 1.021)
    old = state(weekly)["session"]["checks"][-1]["id"]
    begin(weekly, REFERENCE if instead == "another curve" else "compare")
    view = state(weekly)
    refused = post(weekly, session_path(view, f"/checks/{old}/next"), {"version": view["session"]["version"], "mode": REFERENCE}, 409)
    assert refused["detail"] == {"code": "stale", "message": "После этой проверки начата новая — продолжайте её"}
    assert next(one for one in state(weekly)["session"]["checks"] if one["id"] == old)["status"] == "refused"
    assert connect(weekly, *((1.020, 1.022, 1.021) if instead == "another curve" else (1.021,)))["status"] == "passed"


def test_a_curve_given_up_leaves_its_trace_with_what_it_had_shown(weekly):  # noqa: F811
    """After the second connection the difference is on the screen: begun anew until it looks well, a curve must not pass for the first one."""
    ready(weekly)
    take(weekly, 1.020, 1.023)
    left, at = state(weekly)["session"], weekly["clock"].now
    begin(weekly, REFERENCE)
    [event] = left_behind(weekly)
    seen = event.pop("seen")
    assert event == {"session_id": left["id"], "new_session_id": left["id"], "check_id": left["checks"][-1]["id"], "kind": "reference",
                     "operator": "Admin", "made": 2, "last_at": as_utc(at).isoformat()}
    assert len(seen) == 1 and seen[0].startswith("подключение 2 — отличие от первого: КСВН 0,00") and "при U" in seen[0]
    begin(weekly, REFERENCE)   # nothing was taken of this one, and the one before it has been told
    assert len(left_behind(weekly)) == 1
    connect(weekly, 1.020)
    begin(weekly, REFERENCE)
    assert [(one["made"], one["seen"]) for one in left_behind(weekly)[1:]] == [(1, [])]   # one connection is compared with nothing
    connect(weekly, 1.020, 1.022, 1.021)
    begin(weekly, REFERENCE)   # a whole one is left behind by nobody: it waits for approval
    assert len(left_behind(weekly)) == 2


def test_a_curve_given_up_for_a_check_or_with_its_session_is_told_too(weekly):  # noqa: F811
    ready(weekly)
    take(weekly)
    approve(weekly)
    take(weekly, 1.020, 1.022)
    begin(weekly, "compare")
    assert [(one["kind"], one["made"]) for one in left_behind(weekly)] == [("reference", 2)]
    connect(weekly, 1.021)
    take(weekly, 1.020)
    first = state(weekly)["session"]["id"]
    another_session(weekly)
    assert len(left_behind(weekly)) == 1   # nothing has been begun instead yet
    kit.begin(weekly)
    assert [(one["session_id"], one["new_session_id"], one["made"]) for one in left_behind(weekly)[1:]] == [
        (first, state(weekly)["session"]["id"], 1)]


def test_a_monthly_check_left_with_its_session_names_the_new_one(monthly):  # noqa: F811
    kit.begin(monthly)
    kit.press(monthly, times=2)
    first = state(monthly)["session"]["id"]
    another_session(monthly)
    kit.begin(monthly)
    [event] = left_behind(monthly)
    assert (event["session_id"], event["new_session_id"], event["made"]) == (first, state(monthly)["session"]["id"], 2) and first != event["new_session_id"]
    assert "kind" not in event   # as every event of a monthly check before


# ---- whoever approves a curve sees how many times it was taken --------------------------------------------------------------

def test_the_approval_says_how_many_times_the_curve_was_taken_before(weekly):  # noqa: F811
    def before():
        return ask(weekly, f"{CARD}/control-adapter")["waiting"]["before"]
    ready(weekly)
    take(weekly)
    assert before() == {"abandoned": 0, "disagreed": 0, "replaced": 0}
    later(weekly, minutes=1)
    take(weekly, 1.020, 1.023)          # given up at the second connection
    take(weekly, 1.020)                 # and at the first
    assert take(weekly, 1.020, 1.060)["status"] == "failed"
    take(weekly, 1.020, 1.021)
    calibrate_from_waiting(weekly, state(weekly))   # the ACM: these two are under a calibration that is gone
    connect(weekly, 1.020, 1.022, 1.021)
    taken = {"abandoned": 3, "disagreed": 1, "replaced": 1}   # the first whole one was not good enough for somebody
    assert before() == taken
    def approved():
        with weekly["sessions"]() as session:
            return [event.details for event in session.scalars(select(AuditEventRow).where(
                AuditEventRow.event_type == "production.vna_reference_curve_approved").order_by(AuditEventRow.occurred_at))]
    approve(weekly)
    [event] = approved()
    assert event["attempts_before"] == taken
    assert event["message"].endswith(f"{APPROVED}. Съёмок до этой: брошено незаконченными — 3, подключения разошлись — 1, снято и переснято — 1")
    later(weekly, minutes=5)
    take(weekly)
    assert before() == {"abandoned": 0, "disagreed": 0, "replaced": 0}   # counted since the curve in force
    approve(weekly)
    assert approved()[1]["message"].endswith(f"утверждена. {APPROVED}")   # the first one, and nothing to say of others
