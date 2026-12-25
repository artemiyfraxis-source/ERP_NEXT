"""A piece of a check may stand between the cables from the first «Измерить» of the check until the operator says that it is off: no item
is measured meanwhile, whatever window asks and whatever became of the check. What is cut short of a check leaves a trace, and whoever
approves a curve sees how many times it was taken before — with the stub agent."""

from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.main import app
from app.modules.production.vna_check_infrastructure import VnaCheckRow
from app.modules.production.vna_session_infrastructure import VnaBenchItemRow, VnaCommandRow, VnaSessionRow
from app.shared.clock import as_utc
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow
from app.workflows import vna_bench_api
from app.workflows import vna_bench_checks as checks
from app.workflows.vna_bench_checks import HOLDS, REFERENCE
from tests.identity.test_api_tokens import _csrf
from tests.workflows import test_vna_bench_checks as kit
from tests.workflows.test_vna_bench_api import (ADHOC_ROWS, KIT, REMEASURE, TEMPS, URL, annul, calibrate_from_waiting, capture,  # noqa: F401
                                                control_heartbeat, env, matings, measure, on_cables, port, post, production_api, retry,
                                                session_path, state, taken_off, tokens_api, weekly_ready)
from tests.workflows.test_vna_bench_api_more import _adapter_assembly
from tests.workflows.test_vna_bench_checks import measuring, monthly  # noqa: F401
from tests.workflows.test_vna_bench_failures import HUNG, fail, heal
from tests.workflows.test_vna_bench_manual_chain import TARGET as OWN_ASSEMBLY
from tests.workflows.test_vna_control_api import (APPROVED, CARD, CHANGED_BEFORE, adapter, appoint, approve, ask, begin, connect,  # noqa: F401
                                                  connector, kit_passed, later, take, weekly)
from tests.workflows.test_vna_pair_bench import pair_card

HELD_BY = {"weekly": HOLDS["control_standard"], "monthly": HOLDS["kit_standards"], "reference": HOLDS[REFERENCE]}


def refusal(piece) -> dict:
    """The one answer to «Измерить» of an item, whatever check it is."""
    return {"code": "check_piece", "message": f"На кабелях может стоять {piece} (проверка ВАЦ). Снимите {'его' if piece.startswith('ВО') else 'её'} и подтвердите"}


def line(piece) -> str:
    """And what the window says: «Снимите меру КЗ розетка 6650F27-DF с кабелей»."""
    first, *rest = piece.split(" ")
    return f"Снимите {' '.join(({'мера': 'меру', 'перемычка': 'перемычку'}.get(first, first), *rest))} с кабелей"


def ready(env):  # noqa: F811
    """A curve can be taken: the adapter is appointed, the monthly check is passed."""
    appoint(env)
    kit_passed(env)
    return env


def items(env, *kinds) -> int:  # noqa: F811
    with env["sessions"]() as session:
        return session.scalar(select(func.count()).select_from(VnaBenchItemRow).where(VnaBenchItemRow.kind.in_(kinds)))


def cut_short(env) -> list[dict]:  # noqa: F811
    with env["sessions"]() as session:
        return [row.details for row in session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == checks.ABANDONED).order_by(AuditEventRow.occurred_at))]


def recalibrate(env):  # noqa: F811
    """«Откалибровать заново», five minutes later in the same session."""
    later(env, minutes=5)
    calibrate_from_waiting(env, state(env))


def another_session(env):  # noqa: F811
    """The session is stopped with the check in the middle of it; five minutes later another one is opened and calibrated."""
    view = state(env)
    post(env, session_path(view, "/abort"), {"version": view["session"]["version"], "drop_calibration": True})
    env["stub"].drive()
    assert not (state(env)["session"] or {}).get("checks") or held_by(env) is None   # a closed session holds nothing
    env["clock"].now += timedelta(minutes=5)
    control_heartbeat(env["agent"], version=checks.KIT_AGENT)
    post(env, "/sessions")
    env["stub"].drive()
    calibrate_from_waiting(env, state(env))


def held_by(env) -> str | None:  # noqa: F811
    """What the window reads: at most one check of the session says that it holds."""
    [said] = [check["holds"] for check in state(env)["session"]["checks"] if check["holds"]] or [None]
    return said


def to_take_off(env) -> str | None:  # noqa: F811
    """The line of the window: at most one check of the session has it, gone on with or not."""
    [said] = [check["on_cables"]["text"] for check in state(env)["session"]["checks"] if check["on_cables"]] or [None]
    return said


# ---- nothing is measured while a piece of a check may be on the cables ----------------------------------------------------

# What «Измерить» of an item answers: h — held, the piece of the check may stand between the cables; f — free, the item is measured. One
# letter an item, in the order of ITEMS.
ITEMS = ("СИ", "пара", "своя сборка", "КБ")
CHECKS = ("weekly", "monthly", "reference")
CELLS = {
    # the check, and what became of its first «Измерить»: the answer after it, and after a new calibration
    ("weekly", "accepted"): ("hhhh", "ffff"),   # over with its one connection — and ВО.009 is still there
    ("weekly", "lost"): ("hhhh", "ffff"),
    ("weekly", "left"): ("hhhh", "ffff"),
    ("weekly", "refused"): ("hhhh", "ffff"),
    ("weekly", "denied"): ("hhhh", "ffff"),
    ("weekly", "none"): ("ffff", "ffff"),       # begun by mistake: nothing of it was connected
    ("monthly", "accepted"): ("hhhh", "ffff"),
    ("monthly", "lost"): ("hhhh", "ffff"),
    ("monthly", "left"): ("hhhh", "ffff"),
    ("monthly", "refused"): ("hhhh", "ffff"),
    ("monthly", "denied"): ("hhhh", "ffff"),
    ("monthly", "none"): ("ffff", "ffff"),
    ("reference", "accepted"): ("hhhh", "ffff"),
    ("reference", "lost"): ("hhhh", "ffff"),
    ("reference", "left"): ("hhhh", "ffff"),
    ("reference", "refused"): ("hhhh", "ffff"),
    ("reference", "denied"): ("hhhh", "ffff"),
    ("reference", "none"): ("ffff", "ffff"),
}
EXITS = {
    # how the check was left after its «Измерить»: of the weekly, the monthly one, the capture of a curve
    "finished": ("hhhh", "hhhh", "hhhh"),
    "begun anew": ("hhhh", "hhhh", "hhhh"),
    "another check over it": ("hhhh", "hhhh", "hhhh"),
    "lost, then another check": ("hhhh", "hhhh", "hhhh"),
    "decided on by a superadministrator": ("hhhh", "hhhh", "hhhh"),   # the failed one annulled, the curve approved
    "calibrated anew": ("ffff", "ffff", "ffff"),
    "said to be off the cables": ("ffff", "ffff", "ffff"),
}
OPEN, JUMPER = "мера ХХ розетка 6650F27-KF", "перемычка розетка – розетка MA6666B-11"   # between the plugs of `stand`
OPEN_PLUG, JUMPER_PLUG = "мера ХХ вилка 6650F27-KM", "перемычка вилка – розетка MA6666C-11"   # between a socket and a plug, `measuring`
PIECE = {"weekly": "ВО.009", "monthly": OPEN, "reference": "ВО.009"}   # of the first connection
INSTEAD = {"weekly": "monthly", "monthly": "weekly", "reference": "weekly"}


@pytest.fixture()
def stand(weekly, monkeypatch):  # noqa: F811
    """One stand for everything: any check may be begun on it, and an item of each kind goes on its cables."""
    weekly_ready(weekly)
    task_id, *_rest, plan = _adapter_assembly(weekly, monkeypatch)
    plan["profile"]["target_step_mhz"] = 20.0   # a short КБ: the grid of the СИ serves it
    monkeypatch.setattr(vna_bench_api, "_coax_refs", lambda _factory: (tuple({**one, "Тип/Серия": "SMA-female"} for one in ADHOC_ROWS[:2]), (), ()))
    halves = [pair_card(weekly, number, (port("BNC", male=male), port("SMA", male=False)), norm_id=norm)
              for number, male, norm in (("СИ.050", True, "mil-55339-44c"), ("СИ.051", False, "mil-55339-46b"))]
    weekly["items"] = dict(zip(ITEMS, (
        dict(kind="instrument", instrument_id=str(adapter(weekly, "ВО.012"))),
        dict(kind="instrument", instrument_id=str(halves[0]), pair_with=str(halves[1])),
        OWN_ASSEMBLY,
        dict(kind="assembly", task_id=str(task_id), position=1))))
    return weekly


def begin_check(env, check):  # noqa: F811
    control_heartbeat(env["agent"], version=checks.KIT_AGENT)
    view = state(env)
    post(env, session_path(view, "/checks"), {"version": view["session"]["version"],
                                              **({"kind": "weekly", "mode": REFERENCE} if check == "reference" else {"kind": check})})
    env["stub"].drive()


def press(env, times=1, *, right=True, seen=None, expect=200):  # noqa: F811
    """«Измерить» of the check begun last, as today's window sends it, with the right piece on the cables — or a wrong one. `seen` — the
    version of a window that is behind."""
    for _ in range(times):
        view = state(env)
        check = view["session"]["checks"][-1]
        phase = next(one for one in check["phases"] if one["status"] == "pending")
        kind = phase["key"].split("_")[0].upper()
        env["stub"].connected = ("load",) if not right else ("kit", next(one for one in KIT if one["type"] == kind)) if check["kind"] == "monthly" else None
        post(env, session_path(view, f"/checks/{check['id']}/next"), {"version": view["session"]["version"] if seen is None else seen,
                                                                      **({"mode": REFERENCE} if check.get("mode") == REFERENCE else {})}, expect)
        env["stub"].drive()
        env["stub"].connected = None


def first_press(env, became):  # noqa: F811
    if became == "none":
        return
    if became == "denied":   # the server itself refuses, no step is made of it: the piece has been connected all the same
        press(env, seen=state(env)["session"]["version"] - 1, expect=409)
        return
    if became in ("lost", "left"):   # the instrument does not answer; and then the operator goes on to something else
        fail(env, "capture", HUNG, times=1)
    env["stub"].corrupt = int(became == "refused")   # the sweep cannot be read
    press(env)
    heal(env)
    view = state(env)
    assert view["session"]["can_retry"] == (became in ("lost", "left")) and view["calibration"]["valid"]
    if became == "left":   # another screen on S2VNA leaves the failed step behind
        screen = next(one for one in env["admin"].get(URL + "/screens").json()["screens"] if one["purpose"] == "engineer")
        post(env, session_path(view, "/screen"), {"version": view["session"]["version"], "screen_id": screen["id"]})
        env["stub"].drive()
        assert not state(env)["session"]["can_retry"]


def leave(env, check, how) -> str:  # noqa: F811
    """The check pressed and left in this way; what stands between the cables then."""
    begin_check(env, check)
    if how == "lost, then another check":
        first_press(env, "lost")
        begin_check(env, INSTEAD[check])
        return PIECE[check]
    if how in ("finished", "decided on by a superadministrator"):
        decided = how != "finished"
        whole = {"weekly": 1, "monthly": 21, "reference": 3}[check]
        press(env, whole - 1)
        press(env, right=not decided or check == "reference")   # the last one is out of tolerance: there is something to annul
        done = state(env)["session"]["checks"][-1]
        assert done["finished_at"] and done["status"] == ("failed" if decided and check != "reference" else "passed")
        if decided and check == "reference":
            approve(env)
        elif decided:
            with env["sessions"]() as session:
                failed = session.scalars(select(VnaCheckRow).where(VnaCheckRow.passed.is_(False))).one()
            done = env["admin"].post(f"/api/production/instruments/{failed.instrument_id}/vna-checks/{failed.id}/annulment",
                                     json={"reason": "мера стояла не та, стенд исправен"}, headers=_csrf(env["admin"]))
            assert done.status_code == 200, done.text
        return JUMPER if check == "monthly" else PIECE[check]
    press(env)
    if how in ("begun anew", "another check over it"):
        begin_check(env, check if how == "begun anew" else INSTEAD[check])
    elif how == "calibrated anew":
        recalibrate(env)
    else:
        taken_off(env)
    return PIECE[check]


def answers(env, piece) -> str:  # noqa: F811
    """«Измерить» of an item of each kind, one after another: a letter an item."""
    said = ""
    for name, target in env["items"].items():
        view = state(env)
        answer = env["admin"].post(URL + session_path(view, "/items"), headers=_csrf(env["admin"]),
                                   json={"version": view["session"]["version"], "target": target, "reason": REMEASURE})
        if answer.status_code == 200:
            env["stub"].drive()
            last = state(env)["session"]["items"][-1]
            assert last["verdict"] and len(state(env)["session"]["items"]) > len(view["session"]["items"]), (name, last)
        else:
            assert (answer.status_code, answer.json()["detail"]) == (409, refusal(piece)), (name, answer.text)
            assert state(env)["session"]["items"] == view["session"]["items"], name
        said += "f" if answer.status_code == 200 else "h"
        assert to_take_off(env) == (None if answer.status_code == 200 else line(piece)), name   # the window reads what the refusal says
    return said


@pytest.mark.parametrize(("check", "became"), CELLS, ids=lambda one: one)
def test_an_item_waits_from_the_first_press_of_a_check_whatever_became_of_the_sweep(stand, check, became):
    """The sweep of the first «Измерить» may be taken, lost, left behind, refused by the instrument or by the server: the piece it was
    pressed for stands between the cables all the same, and an item swept then would be that piece."""
    current, new = CELLS[check, became]
    begin_check(stand, check)
    first_press(stand, became)
    pressed, goes_on = became not in ("none", "denied"), (check, became) != ("weekly", "accepted")
    assert answers(stand, PIECE[check]) == current
    assert held_by(stand) == (HELD_BY[check] if pressed and goes_on else None)   # over, it leads nobody back to it
    if became == "lost":   # and what the operator has to repeat is still there after the refusals
        assert state(stand)["session"]["can_retry"]
    recalibrate(stand)   # the ACM has been on the cables: the check begins from its first connection, and it is said what was dropped
    assert answers(stand, PIECE[check]) == new and held_by(stand) is None
    said = cut_short(stand)
    assert [(one["because"], one["made"], one.get("kind", "monthly"), "new_session_id" in one, "last_at" in one) for one in said] == (
        [("calibration", int(became == "accepted"), check, False, became == "accepted")] if pressed and goes_on else [])


@pytest.mark.parametrize("check", CHECKS)
@pytest.mark.parametrize("how", EXITS)
def test_only_the_word_of_the_operator_or_a_new_calibration_clears_the_cables(stand, how, check):
    """Every way out of a check that has been pressed. The server never sees the cables: that the check is over, begun anew, given up for
    another or decided on by somebody in an office says nothing of what stands between them."""
    piece = leave(stand, check, how)
    assert answers(stand, piece) == EXITS[how][CHECKS.index(check)]
    # A monthly check is not given up for a weekly one: the window goes on leading back to it.
    goes_on = check == "monthly" and how in ("another check over it", "lost, then another check")
    assert held_by(stand) == (HELD_BY["monthly"] if goes_on else None)
    if EXITS[how][CHECKS.index(check)] == "hhhh":
        taken_off(stand)
        measure(stand, state(stand), stand["items"]["СИ"])
        assert held_by(stand) is to_take_off(stand) is None


def test_the_tables_have_every_cell():
    assert set(CELLS) == {(check, became) for check in CHECKS for became in ("accepted", "lost", "left", "refused", "denied", "none")}
    assert {len(one) for pair in CELLS.values() for one in pair} == {len(one) for row in EXITS.values() for one in row} == {len(ITEMS)}
    assert {len(row) for row in EXITS.values()} == {len(CHECKS)}
    assert [how for how, row in EXITS.items() if set(row) == {"ffff"}] == ["calibrated anew", "said to be off the cables"]


def test_the_word_of_the_operator_is_kept_who_when_and_which_piece(stand):
    """An event of the VNA's audit, where nothing is ever changed: it names the press it is of, and nothing after it is covered."""
    begin_check(stand, "monthly")
    press(stand, 4)   # ХХ three times, КЗ
    check = state(stand)["session"]["checks"][-1]
    later(stand, minutes=1)
    control_heartbeat(stand["agent"], version=checks.KIT_AGENT)
    shown = on_cables(state(stand))
    view = taken_off(stand)
    assert to_take_off(stand) is None and view["session"]["checks"][-1]["holds"] is None
    with stand["sessions"]() as session:
        row = session.scalars(select(VnaSessionRow)).one()
        [event] = session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == checks.REMOVED))
        now = stand["clock"].now
        assert (event.aggregate_id, event.actor_name, as_utc(vna_bench_api.bench.aware(event.occurred_at, now))) == (row.instrument_id, "Admin", as_utc(now))
        assert event.details == {"session_id": str(row.id), "check_id": check["id"], "piece": "мера КЗ розетка 6650F27-DF", "press": shown["press"],
                                 "calibration_id": str(row.calibration_check_id), "steps": len(row.steps)}
    press(stand)   # the check goes on from its fifth connection — and the piece is on the cables again
    assert [one["status"] for one in state(stand)["session"]["checks"][-1]["phases"]][:6] == ["passed"] * 5 + ["pending"]
    assert held_by(stand) == HELD_BY["monthly"] and answers(stand, "мера КЗ розетка 6650F27-DF") == "hhhh"
    assert cut_short(stand) == []   # nothing of it was given up


def test_the_word_does_not_bring_back_a_check_whose_sweep_was_refused(stand):
    """«К изделиям»: the reason stays with the check, and it does not wait for its connection again."""
    begin_check(stand, "monthly")
    first_press(stand, "refused")
    check = state(stand)["session"]["checks"][-1]
    assert check["status"] == "refused" and check["refusal"]
    after = taken_off(stand)["session"]["checks"][-1]
    assert (after["status"], after["refusal"], after["on_cables"]) == ("refused", check["refusal"], None)


def test_the_word_covers_a_press_the_server_has_refused_too(stand):
    begin_check(stand, "reference")
    first_press(stand, "denied")
    assert to_take_off(stand) == line("ВО.009")
    taken_off(stand)
    measure(stand, state(stand), stand["items"]["СИ"])
    stand["stub"].drive()
    assert to_take_off(stand) is None
    first_press(stand, "denied")   # and speaks of nothing after it
    assert measure(stand, state(stand), stand["items"]["СИ"], expect=409)["detail"] == refusal("ВО.009")


def test_a_check_whose_piece_was_taken_off_to_go_to_the_items_does_not_lead_the_window_any_more(stand):
    """It may be gone on with, from the list of checks — but after another check on the way it is that one's piece that comes off next."""
    begin_check(stand, "monthly")
    press(stand)
    taken_off(stand)
    measure(stand, state(stand), stand["items"]["СИ"])
    stand["stub"].drive()
    begin_check(stand, "weekly")
    press(stand)
    assert (held_by(stand), to_take_off(stand)) == (None, line("ВО.009"))
    taken_off(stand)
    [of_the_month] = [one for one in state(stand)["session"]["checks"] if one["kind"] == "monthly"]
    view = state(stand)
    stand["stub"].connected = ("kit", KIT[0])
    post(stand, session_path(view, f"/checks/{of_the_month['id']}/next"), {"version": view["session"]["version"]})
    stand["stub"].drive()
    assert (held_by(stand), to_take_off(stand)) == (HELD_BY["monthly"], line(OPEN))   # connected again, it leads again


def test_the_word_leaves_a_lost_step_of_the_check_behind(stand):
    """«Повторить» would sweep what is on the cables now — an item — and write it down as the piece. Whoever presses it all the same, in a
    window that is behind, has put the piece on the cables again."""
    begin_check(stand, "weekly")
    first_press(stand, "lost")
    behind = state(stand)
    taken_off(stand)
    view = state(stand)
    assert not view["session"]["can_retry"] and view["calibration"]["valid"] and to_take_off(stand) is None
    assert retry(stand, behind, 409)["detail"]["code"] == "stale"
    assert answers(stand, "ВО.009") == "hhhh"
    taken_off(stand)
    assert answers(stand, "ВО.009") == "ffff"


def test_the_word_is_of_the_press_its_window_has_shown(stand):
    """«Снимите ВО.009» stood on this screen when «Измерить» was pressed in another one, and refused: the version of the session is the same,
    the piece is not off."""
    begin_check(stand, "reference")
    press(stand)
    shown = state(stand)
    press(stand, seen=shown["session"]["version"] - 1, expect=409)
    assert state(stand)["session"]["version"] == shown["session"]["version"]
    assert taken_off(stand, 409, view=shown)["detail"] == {
        "code": "stale", "message": "В проверке ВАЦ с тех пор нажали «Измерить» — экран обновлён. Снимите ВО.009 с кабелей и подтвердите"}
    assert answers(stand, "ВО.009") == "hhhh"
    taken_off(stand)
    assert answers(stand, "ВО.009") == "ffff"


def test_a_word_of_nothing_of_a_moving_instrument_or_of_somebody_else_is_not_taken(stand, monkeypatch):
    assert taken_off(stand, 409)["detail"] == {"code": "stale", "message": "На кабелях уже ничего нет — экран обновлён"}
    begin_check(stand, "reference")
    assert taken_off(stand, 409)["detail"]["code"] == "stale"   # begun, and nothing connected
    view, check = state(stand), state(stand)["session"]["checks"][-1]
    post(stand, session_path(view, f"/checks/{check['id']}/next"), {"version": view["session"]["version"], "mode": REFERENCE})
    assert taken_off(stand, 409)["detail"] == {"code": "device_busy", "message": "Прибор выполняет команду — дождитесь её окончания"}
    stand["stub"].drive()
    now = state(stand)
    word = {"version": now["session"]["version"], "press": on_cables(now)["press"]}
    assert post(stand, session_path(view, "/check-piece/removed"), {**word, "version": word["version"] - 1}, 409)["detail"]["code"] == "stale"
    post(stand, session_path(view, "/check-piece/removed"), {"version": word["version"]}, 422)   # it has to say what it is about
    with monkeypatch.context() as patch:   # an administrator too: the one who has connected it says so
        patch.setitem(app.dependency_overrides, authenticated_principal, lambda: Principal(
            actor=Actor(id=uuid4(), name="Администратор", department="ERP"), email="admin@example.test",
            roles=frozenset({"admin"}), permissions={}))
        assert post(stand, session_path(view, "/check-piece/removed"), word, 404)["detail"]["code"] == "not_found"
    with stand["sessions"]() as session:
        assert not session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == checks.REMOVED)).all()


def test_the_cables_of_a_closed_session_are_nobodys(stand):
    """The next session begins with the ACM on them — and a word given in the first one says nothing of its steps."""
    begin_check(stand, "weekly")
    press(stand)
    taken_off(stand)
    for target in stand["items"].values():   # the first session goes on for longer than the second one below
        measure(stand, state(stand), target)
        stand["stub"].drive()
    begin_check(stand, "weekly")
    press(stand)
    taken_off(stand)
    with stand["sessions"]() as session:
        said = max(event.details["steps"] for event in session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == checks.REMOVED)))
    another_session(stand)
    assert to_take_off(stand) is None
    measure(stand, state(stand), stand["items"]["СИ"])
    stand["stub"].drive()
    begin_check(stand, "monthly")
    press(stand)
    with stand["sessions"]() as session:
        assert len(session.scalars(select(VnaSessionRow).order_by(VnaSessionRow.created_at.desc())).first().steps) < said
    assert measure(stand, state(stand), stand["items"]["СИ"], expect=409)["detail"] == refusal(OPEN)
    assert held_by(stand) == HELD_BY["monthly"]   # and the check that goes on leads the window


@pytest.mark.parametrize("first", ["the check", "the item"])
def test_of_a_check_and_an_item_pressed_at_once_one_is_told_that_the_session_has_changed(stand, first):
    """Two windows over one screen: a check is begun in one, an item measured in the other. Never both: the second asks with the version it
    has seen. Two threads on one row of the base — `test_vna_failures_postgres`."""
    view = state(stand)
    seen = {"version": view["session"]["version"]}
    asked = {"the check": ("/checks", {**seen, "kind": "monthly"}),
             "the item": ("/items", {**seen, "target": stand["items"]["СИ"], "reason": REMEASURE})}
    control_heartbeat(stand["agent"], version=checks.KIT_AGENT)
    post(stand, session_path(view, asked[first][0]), asked[first][1])
    [(path, body)] = [one for name, one in asked.items() if name != first]
    assert post(stand, session_path(view, path), body, 409)["detail"]["code"] == "stale"
    stand["stub"].drive()
    assert post(stand, session_path(view, path), body, 409)["detail"]["code"] == "stale"   # and once the first one is over
    after = state(stand)["session"]
    assert (len(after["checks"]), len(after["items"])) == ((1, 0) if first == "the check" else (0, 1))


@pytest.mark.parametrize("first", ["the word", "the next connection"])
def test_of_the_word_and_the_next_connection_pressed_at_once_the_piece_wins(stand, first):
    """«Снято» in one window, «Измерить» of the check in the other: whoever is first, a piece may be on the cables after both."""
    begin_check(stand, "reference")
    press(stand)
    view, check = state(stand), state(stand)["session"]["checks"][-1]
    asked = {"the word": ("/check-piece/removed", {"version": view["session"]["version"], "press": on_cables(view)["press"]}),
             "the next connection": (f"/checks/{check['id']}/next", {"version": view["session"]["version"], "mode": REFERENCE})}
    post(stand, session_path(view, asked[first][0]), asked[first][1])
    stand["stub"].drive()
    [(path, body)] = [one for name, one in asked.items() if name != first]
    assert post(stand, session_path(view, path), body, 409)["detail"]["code"] == "stale"
    assert answers(stand, "ВО.009") == "hhhh"


def test_a_refused_press_changes_nothing_but_the_wear_of_the_cables_and_the_check_goes_on(measuring):  # noqa: F811
    kit.begin(measuring)
    kit.press(measuring, times=2)
    view, before = state(measuring), items(measuring, "instrument")

    def joints():
        return [matings(measuring, measuring["ids"][key]) for key in ("dut", "cable1", "cable2")]
    of_the_item, *of_the_cables = joints()
    assert measure(measuring, view, expect=409)["detail"] == refusal(OPEN_PLUG)
    after = state(measuring)
    check = after["session"]["checks"][-1]
    assert (check["status"], [p["status"] for p in check["phases"]][:3]) == ("pending", ["passed", "passed", "pending"])
    assert (after["session"]["version"], after["session"]["items"], items(measuring, "instrument")) == (view["session"]["version"], [], before)
    # The press says that the item was connected, and no sweep will count it: the piece first. Pressed again, it is the same joint.
    assert joints() == [of_the_item, *(count + 1 for count in of_the_cables)]
    measure(measuring, state(measuring), expect=409)
    assert joints() == [of_the_item, *(count + 1 for count in of_the_cables)]
    kit.press(measuring)   # and the check goes on from its third connection to the end
    assert (kit.check_of(measuring)["status"], held_by(measuring), to_take_off(measuring)) == ("passed", None, line(JUMPER_PLUG))
    measuring["stub"].connected = None
    measure(measuring, state(measuring), expect=409)
    taken_off(measuring)
    measure(measuring, state(measuring))


def test_of_two_checks_that_have_begun_the_one_on_the_cables_now_is_named(stand):
    """A curve does not take the place of a monthly check: both go on. The refusal names the piece connected last, the window leads to the
    check pressed last; when it is over, the other one still waits for its next connection."""
    begin_check(stand, "monthly")
    press(stand)
    begin_check(stand, "reference")
    assert held_by(stand) == HELD_BY["monthly"]   # nothing of the curve is on the cables yet
    assert cut_short(stand) == []   # and the monthly check is not given up for it
    press(stand)
    assert held_by(stand) == HELD_BY["reference"] and answers(stand, "ВО.009") == "hhhh"
    [of_the_month] = [one for one in state(stand)["session"]["checks"] if one["kind"] == "monthly"]
    view = state(stand)
    stand["stub"].connected = ("kit", KIT[0])
    post(stand, session_path(view, f"/checks/{of_the_month['id']}/next"), {"version": view["session"]["version"]})
    stand["stub"].drive()
    stand["stub"].connected = None
    assert held_by(stand) == HELD_BY["monthly"] and answers(stand, OPEN) == "hhhh"
    sweep = stand["stub"].sweep
    assert connect(stand, 1.020, 1.021)["status"] == "passed"   # the curve to its end
    stand["stub"].sweep = sweep
    assert held_by(stand) == HELD_BY["monthly"]   # measured, it waits for the approval — and leads nobody back
    begin_check(stand, "monthly")
    assert held_by(stand) is None and answers(stand, "ВО.009") == "hhhh"   # begun anew, and ВО.009 is where it was
    taken_off(stand)
    assert answers(stand, "ВО.009") == "ffff"


def test_a_check_whose_kit_no_card_describes_any_more_holds_the_item_and_says_so(monthly):  # noqa: F811
    """Without its steps the window could not tell that it has begun: it offered «Измерить», and the server refused."""
    kit.begin(monthly)
    kit.press(monthly, times=2)
    connector(monthly, "N")
    check = kit.check_of(monthly)
    assert (check["status"], check["refusal"]["code"], check["phases"], check["holds"]) == ("refused", "kit_choice", [], HELD_BY["monthly"])
    assert measure(monthly, state(monthly), expect=409)["detail"] == refusal(OPEN)   # as it was called when it was connected
    view = state(monthly)
    assert post(monthly, session_path(view, f"/checks/{check['id']}/next"), {"version": view["session"]["version"]}, 409)["detail"]["code"] == "kit_choice"
    assert measure(monthly, state(monthly), expect=409)["detail"] == refusal("мера набора СИ.003")   # which one it is now no card tells


def test_a_repeat_that_has_begun_holds_the_item_too(measuring):  # noqa: F811
    """The failed check was annulled, so nothing stops the VNA any more — but the piece of the repeat stands between the cables."""
    kit.begin(measuring)
    kit.press(measuring, wrong={"thru"})
    kit.repeat(measuring, "thru")
    assert held_by(measuring) is None   # asked for, nothing connected yet
    kit.press(measuring, times=1)
    annul(measuring, "kit_standards", "предел перемычки не учитывал её потерь")
    assert held_by(measuring) == HELD_BY["monthly"]
    assert measure(measuring, state(measuring), expect=409)["detail"] == refusal(JUMPER_PLUG)


def test_a_calibration_that_has_run_out_holds_nothing_until_the_new_one(monthly):  # noqa: F811
    """After four hours the refusal and the window are about the calibration: the check begins anew with the next one anyway."""
    kit.begin(monthly)
    kit.press(monthly, times=1)
    monthly["clock"].now += timedelta(hours=4, minutes=1)
    control_heartbeat(monthly["agent"], version=checks.KIT_AGENT)
    assert held_by(monthly) is to_take_off(monthly) is None
    assert measure(monthly, state(monthly), expect=409)["detail"]["code"] == "calibration_expired"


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
    assert refused["detail"] == refusal(OPEN_PLUG)


def test_a_check_begun_before_the_release_holds_by_what_was_taken_of_it(measuring):  # noqa: F811
    """No press of it was put on record; its connections say under which calibration they were made, and the step which piece it was."""
    kit.begin(measuring)
    kit.press(measuring, times=1)
    with measuring["sessions"]() as session:
        row = session.scalars(select(VnaSessionRow)).one()
        row.steps = [{key: value for key, value in step.items() if key != checks.PRESSED} for step in row.steps]
        row.snapshot = {key: value for key, value in row.snapshot.items() if key != checks.PRESS}
        session.commit()
    assert held_by(measuring) == HELD_BY["monthly"] and to_take_off(measuring) == "Снимите меру ХХ вилка с кабелей"
    assert measure(measuring, state(measuring), expect=409)["detail"] == refusal("мера ХХ вилка")
    taken_off(measuring)
    measuring["stub"].connected = None
    measure(measuring, state(measuring))


# ---- what is cut short is not gone on with, and is not silent -------------------------------------------------------------

def test_a_curve_with_nothing_taken_is_begun_anew_when_the_stand_has_changed(weekly):  # noqa: F811
    """«…или снимите кривую заново» — and that is what the server accepts, with no connection taken as well: the window has to offer it."""
    ready(weekly)
    begin(weekly, REFERENCE)
    connector(weekly, "3.5mm")
    assert connect(weekly, 1.020, expect=409)["detail"] == CHANGED_BEFORE
    begin(weekly, REFERENCE)
    assert connect(weekly, 1.020, 1.022, 1.021)["status"] == "passed"
    assert cut_short(weekly) == []   # nothing was pressed in the first one: there is nothing to tell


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
    [event] = cut_short(weekly)
    seen, calibration = event.pop("seen"), event.pop("calibration_id")
    assert event == {"session_id": left["id"], "new_session_id": left["id"], "check_id": left["checks"][-1]["id"], "kind": "reference",
                     "operator": "Admin", "made": 2, "last_at": as_utc(at).isoformat()}
    assert len(seen) == 1 and seen[0].startswith("подключение 2 — отличие от первого: КСВН 0,00") and "при U" in seen[0]
    with weekly["sessions"]() as session:
        assert calibration == str(session.scalars(select(VnaSessionRow)).one().calibration_check_id)
    begin(weekly, REFERENCE)   # nothing was pressed in this one, and the one before it has been told
    assert len(cut_short(weekly)) == 1
    connect(weekly, 1.020)
    begin(weekly, REFERENCE)
    assert [(one["made"], one["seen"]) for one in cut_short(weekly)[1:]] == [(1, [])]   # one connection is compared with nothing
    connect(weekly, 1.020, 1.022, 1.021)
    begin(weekly, REFERENCE)   # a whole one is left behind by nobody: it waits for approval
    assert len(cut_short(weekly)) == 2


def test_a_check_given_up_after_a_lost_sweep_is_told_though_nothing_was_taken_of_it(stand):
    """It has begun: it is not given up without a word. One nobody has pressed in — what is begun instead here — is: nothing was connected."""
    pairs = (("weekly", "weekly"), ("weekly", "monthly"), ("weekly", "reference"), ("monthly", "monthly"), ("reference", "weekly"), ("reference", "monthly"))
    for number, (check, instead) in enumerate(pairs, start=1):
        begin_check(stand, check)
        first_press(stand, "lost")
        assert held_by(stand) == HELD_BY[check]
        begin_check(stand, instead)
        assert held_by(stand) is None
        told = cut_short(stand)
        assert (len(told), told[-1].get("kind", "monthly"), told[-1]["made"], "because" in told[-1]) == (number, check, 0, False)


def test_each_attempt_is_told_once_the_one_a_calibration_has_ended_at_that_moment(monthly):  # noqa: F811
    """A piece out of tolerance, a new calibration, the same check from its first piece again, one more calibration — and then another
    check instead of it."""
    def told():
        return [(one["made"], one["out"] != [], one.get("because"), "new_session_id" in one) for one in cut_short(monthly)]
    kit.begin(monthly)
    kit.press(monthly, wrong={"open_p1"}, times=4)
    recalibrate(monthly)
    assert told() == [(4, True, "calibration", False)]   # before anybody has begun another check
    kit.press(monthly, times=2)
    assert len(told()) == 1
    recalibrate(monthly)
    assert told()[1:] == [(2, False, "calibration", False)]   # its own two connections: neither the older ones nor what they had shown
    kit.press(monthly, times=1)
    kit.begin(monthly)
    assert told()[2:] == [(1, False, None, True)]   # what the calibrations had ended is not told again
    recalibrate(monthly)   # nothing was pressed in the new one
    assert len(told()) == 3
    assert len({one["calibration_id"] for one in cut_short(monthly)}) == 3


def test_a_check_the_temperature_has_cut_short_is_told_when_the_sweep_is_refused(monthly):  # noqa: F811
    """The calibration is gone with that reading; the check would have waited for somebody to begin another one."""
    kit.begin(monthly)
    kit.press(monthly, times=3)
    monthly["stub"].temps = {**TEMPS, "vna_c": [one + 1.6 for one in TEMPS["vna_c"]]}
    kit.press(monthly, times=1)
    assert not state(monthly)["calibration"]["valid"]
    assert [(one["made"], one["because"]) for one in cut_short(monthly)] == [(3, "calibration")]
    recalibrate(monthly)
    assert len(cut_short(monthly)) == 1


def test_a_calibration_refused_before_it_has_begun_cuts_nothing_short(monthly):  # noqa: F811
    """The one in force stands, and the check goes on from its next connection: there is nothing to tell."""
    kit.begin(monthly)
    kit.press(monthly, times=2)
    fail(monthly, "begin_calibration", "ВАЦ: АКМ не подключён к USB ПК ВАЦ", times=1)
    view = state(monthly)
    post(monthly, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
    monthly["stub"].drive()
    heal(monthly)
    assert state(monthly)["calibration"]["valid"] and cut_short(monthly) == []
    assert held_by(monthly) == HELD_BY["monthly"]
    kit.press(monthly, times=1)
    assert [one["status"] for one in kit.check_of(monthly)["phases"]][:4] == ["passed", "passed", "passed", "pending"]


def test_a_curve_given_up_for_a_check_or_with_its_session_is_told_too(weekly):  # noqa: F811
    ready(weekly)
    take(weekly)
    approve(weekly)
    take(weekly, 1.020, 1.022)
    begin(weekly, "compare")
    assert [(one["kind"], one["made"]) for one in cut_short(weekly)] == [("reference", 2)]
    connect(weekly, 1.021)
    take(weekly, 1.020)
    first = state(weekly)["session"]["id"]
    another_session(weekly)
    assert len(cut_short(weekly)) == 1   # nothing has been begun instead yet
    kit.begin(weekly)
    assert [(one["session_id"], one["new_session_id"], one["made"]) for one in cut_short(weekly)[1:]] == [
        (first, state(weekly)["session"]["id"], 1)]


def test_a_monthly_check_left_with_its_session_names_the_new_one(monthly):  # noqa: F811
    kit.begin(monthly)
    kit.press(monthly, times=2)
    first = state(monthly)["session"]["id"]
    another_session(monthly)
    kit.begin(monthly)
    [event] = cut_short(monthly)
    assert (event["session_id"], event["new_session_id"], event["made"]) == (first, state(monthly)["session"]["id"], 2) and first != event["new_session_id"]
    assert "kind" not in event   # as every event of a monthly check before


def test_an_event_of_before_the_release_still_tells_its_check_once(monthly):  # noqa: F811
    """It does not name the calibration: whatever was taken of that check has been said."""
    kit.begin(monthly)
    kit.press(monthly, times=2)
    check = kit.check_of(monthly)["id"]
    with monthly["sessions"]() as session:
        row = session.scalars(select(VnaSessionRow)).one()
        session.add(AuditEventRow(id=uuid4(), aggregate_id=row.instrument_id, event_type=checks.ABANDONED, actor_id=row.operator_id, actor_name="Admin",
                                  actor_department="", occurred_at=monthly["clock"].now, details={"session_id": str(row.id), "check_id": check, "made": 2}))
        session.commit()
    kit.begin(monthly)
    assert len(cut_short(monthly)) == 1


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
