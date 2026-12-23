"""A slow or failed instrument command never costs the calibration (СИ.002, 22.12.2026).

Five commands of that day failed with «ВАЦ: The operation has timed out.»: the agent's own request to ERP got no answer
within 10 s, before any call to the instrument. Two of them were the screen of the next СИ — the operator was left with
«Повторить» and «Восстановить», pressed the second one and the 09:33 calibration was gone. These tests replay that day
against the stub agent and hold the rules that came out of it (`production/vna_failures.py`).
"""

from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.modules.production.domain import ProductionValidationError
from app.modules.production.infrastructure import ProductionInstrumentFileRow
from app.modules.production.mating_infrastructure import InstrumentMatingRow
from app.modules.production.vna_check_infrastructure import NO_REFERENCE
from app.modules.production.vna_session_infrastructure import VnaCommandRow, VnaSessionRow
from app.shared.persistence import AuditEventRow
from app.workflows import vna_bench_api as api
from app.workflows.vna_bench_checks import KIT_AGENT
from tests.workflows.test_vna_bench_api import (ADHOC_ROWS, KIT, URL, _events, _legacy_border_assembly,  # noqa: F401
                                                _legacy_border_item, assembly_session, calibrate, capture, connect_next,
                                                control_heartbeat, env, matings, measure, post, production_api, retry,
                                                second_cable, session_path, state, straight_bench, tokens_api)

TIMED_OUT = "ВАЦ: The operation has timed out."   # agent 2.15.2: the web request's own text, in the receipt as it came
NOT_SENT = ("ВАЦ: ERP не ответил агенту (попыток: 3 за 27 с) — команда на прибор не отправлялась\n"
            "The operation has timed out.")         # agent 2.16.0 after its own attempts
HUNG = ("ВАЦ не ответил за 120 с на «apply_screen» (последний вызов COM: set DISPlay.WINDow(1).SPLit); результат неизвестен — "
        "нажмите «Повторить»: ERP перечитает прибор и, если калибровка цела, повторит шаг. Проверьте S2VNA")


def fail(env, op, error, times=None):  # noqa: F811
    """The next `times` answers on `op` are this error (None — every one)."""
    stub, answer = env["stub"], type(env["stub"]).answer
    left = {"n": times}

    def answers(command):
        if command["op"] == op and left["n"] != 0:
            if left["n"] is not None:
                left["n"] -= 1
            return dict(session_id=command["session_id"], expected_version=command["expected_version"],
                        expected_step=command["expected_step"], error=error,
                        **({"backup_saved": False} if op == "prepare" else {}))
        return answer(stub, command)
    stub.answer = answers


def heal(env):  # noqa: F811
    env["stub"].__dict__.pop("answer", None)


def commands(env, *ops):  # noqa: F811
    with env["sessions"]() as session:
        rows = session.scalars(select(VnaCommandRow).order_by(VnaCommandRow.created_at, VnaCommandRow.expected_version))
        return [(row.op, row.status) for row in rows if not ops or row.op in ops]


def calibration_id(env):  # noqa: F811
    with env["sessions"]() as session:
        return session.scalar(select(VnaSessionRow.calibration_check_id).order_by(VnaSessionRow.created_at.desc()))


def dut(env):  # noqa: F811
    return dict(kind="instrument", instrument_id=str(env["ids"]["dut"]))


def preview(env, view, target=None):  # noqa: F811
    return post(env, session_path(view, "/preview"), {"version": view["session"]["version"], "target": target or dut(env)})


# ---- the incident ----------------------------------------------------------------------------------------------------

def test_the_lost_calibration_of_22_12_replayed(env):  # noqa: F811
    """10:18: the operator picks the next СИ, its screen times out again and again. The calibration stays, nothing is
    aborted, and once the connection is back the item is simply measured in the same session."""
    view = calibrate(env)
    kept = calibration_id(env)
    fail(env, "apply_screen", TIMED_OUT)
    preview(env, view)
    env["stub"].drive()
    view = state(env)
    assert view["session"] is not None and view["calibration"]["valid"], view["session"]
    assert "abort" not in [op for op, _ in commands(env)]
    assert view["session"]["can_retry"] is True
    # Not «The operation has timed out»: what happened and what to do, the raw text one level down.
    shown = view["session"]["failure"]
    assert "timed out" not in shown["text"] and "timed out" not in view["session"]["error"]
    assert "не дошла до ВАЦ" in shown["text"] and "калибровка" in shown["text"].lower() and "«Повторить»" in shown["text"]
    assert "The operation has timed out" in shown["detail"] and shown["go_on"] is True
    heal(env)
    measure(env, view)   # no «Повторить» first: the screen that never came does not stand in the way
    env["stub"].drive()
    view = state(env)
    assert view["session"]["items"][0]["verdict"]["code"] == "pass" and view["session"]["state"] == "ready"
    assert calibration_id(env) == kept


def test_an_old_agents_unsent_command_is_issued_again_by_the_server(env):  # noqa: F811
    """Agent 2.15.2 asks ERP once; until it is updated the server sends the same command again — at most twice."""
    view = calibrate(env)
    fail(env, "apply_screen", TIMED_OUT, times=2)
    preview(env, view)
    env["stub"].drive()
    view = state(env)
    assert view["session"]["state"] == "ready" and not view["session"]["error"], view["session"]
    assert commands(env, "apply_screen") == [("apply_screen", "failed"), ("apply_screen", "failed"), ("apply_screen", "done")]
    # A third failure in a row is shown instead of hammering the instrument's PC.
    fail(env, "apply_screen", TIMED_OUT)
    measure(env, view)
    env["stub"].drive()
    view = state(env)
    assert commands(env, "apply_screen")[-3:] == [("apply_screen", "failed")] * 3
    assert view["session"]["can_retry"] is True and view["calibration"]["valid"]


@pytest.mark.parametrize("op", ["prepare", "apply_profile", "begin_calibration", "acm_calibrate", "save_calibration", "device_status",
                                "apply_screen", "capture", "release", "abort", "restore"])
def test_every_unsent_command_is_issued_again(env, op):  # noqa: F811
    """09:29 begin_calibration, 09:31 restore, 10:19 prepare: whatever the command, it never reached the instrument."""
    if op == "prepare":
        fail(env, op, TIMED_OUT, times=2)
    if op == "apply_profile":
        fail(env, op, TIMED_OUT, times=2)
    if op in ("begin_calibration", "acm_calibrate", "save_calibration", "device_status"):
        fail(env, op, TIMED_OUT, times=2)
    view = calibrate(env)
    if op in ("apply_screen", "capture"):
        fail(env, op, TIMED_OUT, times=2)
        measure(env, view)
        env["stub"].drive()
        assert state(env)["session"]["items"][0]["verdict"]["code"] == "pass"
    if op == "release":
        fail(env, op, TIMED_OUT, times=2)
        post(env, session_path(view, "/close"), {"version": view["session"]["version"]})
        env["stub"].drive()
        assert state(env)["session"] is None
    if op in ("abort", "restore"):
        fail(env, op, TIMED_OUT, times=2)
        post(env, session_path(view, "/abort"), {"version": view["session"]["version"], "drop_calibration": True})
        env["stub"].drive()
        assert state(env)["session"] is None
    assert [status for _, status in commands(env, op)][:3] == ["failed", "failed", "done"]


def test_the_strip_says_to_go_on_only_where_the_server_lets(env):  # noqa: F811
    """«Можно и просто продолжить» — not while the session is opening or closing: there the step can only be repeated."""
    fail(env, "apply_profile", TIMED_OUT)
    post(env, "/sessions")
    env["stub"].drive()
    view = state(env)
    assert view["session"]["can_retry"] is True and view["session"]["failure"]["go_on"] is False
    heal(env)
    retry(env, view)
    env["stub"].drive()
    fail(env, "release", TIMED_OUT)
    view = state(env)
    post(env, session_path(view, "/close"), {"version": view["session"]["version"]})
    env["stub"].drive()
    view = state(env)
    assert view["session"]["can_retry"] is True and view["session"]["failure"]["go_on"] is False
    assert measure(env, view, expect=409)["detail"]["code"] == "recovery_required"


def test_the_strip_offers_no_measurement_before_there_is_a_calibration(env):  # noqa: F811
    """A step of the first calibration never sent: it may be left behind, but there is nothing to measure on."""
    post(env, "/sessions")
    env["stub"].drive()
    fail(env, "begin_calibration", TIMED_OUT)
    view = state(env)
    post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
    env["stub"].drive()
    view = state(env)
    assert view["session"]["can_retry"] is True and view["session"]["failure"]["go_on"] is False
    assert measure(env, view, expect=409)["detail"]["code"] == "calibration_expired"


def test_a_manual_repeat_of_an_unsent_command_runs_the_very_same_step(env):  # noqa: F811
    """Three answers «not sent» in a row: the operator decides. Nothing happened on the instrument, so nothing is read again,
    and his «Повторить» has its own two silent repeats."""
    view = calibrate(env)
    fail(env, "apply_screen", NOT_SENT)
    preview(env, view)
    env["stub"].drive()
    view = state(env)
    assert commands(env, "apply_screen") == [("apply_screen", "failed")] * 3 and view["session"]["can_retry"]
    assert view["session"]["failure"]["detail"] == "The operation has timed out."
    heal(env)
    fail(env, "apply_screen", NOT_SENT, times=2)
    retry(env, view)
    env["stub"].drive()
    view = state(env)
    assert view["session"]["state"] == "ready" and view["calibration"]["valid"]
    assert commands(env, "device_status", "apply_screen")[-4:] == [("apply_screen", "failed")] * 3 + [("apply_screen", "done")]


def test_erp_restarts_in_the_middle_of_a_calibrated_session(env):  # noqa: F811
    """A release restarts the API while the bench measures: an answer to the claim, a lease check (502) and an answer of the
    instrument are lost. The agent keeps polling; the session, its calibration and the one sweep survive, nothing is counted
    twice and nobody is asked anything."""
    from sqlalchemy.orm import sessionmaker

    from app.main import app
    from app.modules.production.infrastructure import SqlAlchemyProductionReadUnitOfWork, SqlAlchemyProductionUnitOfWork
    from app.workflows import vna_bench_api

    def restart(minutes=0):
        """New processes over the same database: nothing of the old ones is left in memory."""
        with env["sessions"]() as session:
            engine = session.get_bind()
        fresh = sessionmaker(bind=engine, expire_on_commit=False)
        app.state.production_uow_factory = lambda: SqlAlchemyProductionUnitOfWork(fresh)
        app.state.production_read_uow_factory = lambda: SqlAlchemyProductionReadUnitOfWork(fresh)
        vna_bench_api._expiry_warned.clear()
        env["clock"].now += timedelta(minutes=minutes)

    stub = env["stub"]
    view = calibrate(env)
    kept, valid_until = calibration_id(env), view["calibration"]["valid_until"]
    measure(env, view)
    # The claim was made, its answer lost with the old process: the next poll hands the same command out.
    first = stub.poll()
    restart()
    again = stub.poll()
    assert (first["op"], first["id"]) == ("device_status", again["id"])
    assert stub.send(again).status_code == 200
    # The command came through, but the lease check right after it met the restart.
    screen = stub.poll()
    restart()
    unsent = dict(session_id=screen["session_id"], expected_version=screen["expected_version"], expected_step=screen["expected_step"],
                  error="ВАЦ: Удаленный сервер возвратил ошибку: (502) Недопустимый шлюз.")
    assert stub.send(screen, unsent).status_code == 200
    screen = stub.poll()
    assert screen["op"] == "apply_screen" and stub.send(screen).status_code == 200
    # The sweep is done while ERP is down for two minutes; its answer waits on the PC, and the confirmation is lost once more.
    sweep = stub.poll()
    answer = stub.answer(sweep)
    restart(minutes=2)
    assert state(env)["session"]["command"]["state"] == "running"
    assert stub.send(sweep, answer).status_code == 200
    restart()
    assert stub.send(sweep, answer).status_code == 200
    stub.drive()
    view = state(env)
    assert view["session"]["state"] == "ready" and view["session"]["items"][0]["verdict"]["code"] == "pass", view["session"]
    assert view["calibration"]["valid"] and view["calibration"]["valid_until"] == valid_until and calibration_id(env) == kept
    assert commands(env)[-4:] == [("device_status", "done"), ("apply_screen", "failed"), ("apply_screen", "done"), ("capture", "done")]
    assert matings(env, env["ids"]["cable1"]) == 1 + 1   # the calibration and one sweep


# ---- the ways a failure used to cost the calibration ---------------------------------------------------------------------

def test_a_retry_whose_own_reading_fails_can_be_retried(env):  # noqa: F811
    """«Повторить» first reads the device; when THAT command failed only the stop was left — and with it the calibration."""
    view = calibrate(env)
    fail(env, "apply_screen", HUNG, times=1)
    preview(env, view)
    env["stub"].drive()
    fail(env, "device_status", NOT_SENT)
    view = state(env)
    retry(env, view)
    env["stub"].drive()
    view = state(env)
    assert view["session"]["can_retry"] is True and view["calibration"]["valid"]
    heal(env)
    retry(env, view)
    env["stub"].drive()
    view = state(env)
    assert view["session"]["state"] == "ready" and view["calibration"]["valid"]
    assert commands(env, "apply_screen")[-1] == ("apply_screen", "done")


@pytest.mark.parametrize("error", [NOT_SENT, HUNG, "ВАЦ: прибор не принял шкалу графика 1"])
@pytest.mark.parametrize("action", ["measure", "preview", "close", "recalibrate"])
def test_a_failed_screen_blocks_nothing(env, error, action):  # noqa: F811
    """The screen decorates the instrument: whatever became of it, the operator measures, picks another item,
    recalibrates or closes the session — without a stop that erases the calibration."""
    view = calibrate(env)
    kept = calibration_id(env)
    fail(env, "apply_screen", error, times=3 if error == NOT_SENT else 1)
    preview(env, view)
    env["stub"].drive()
    view = state(env)
    assert view["calibration"]["valid"] and view["session"]["state"] == "recovery_required"
    if action == "measure":
        measure(env, view)
        env["stub"].drive()
        assert state(env)["session"]["items"][0]["verdict"]["code"] == "pass" and calibration_id(env) == kept
    elif action == "preview":
        preview(env, view, dict(kind="instrument", instrument_id=str(env["ids"]["standard"])))
        env["stub"].drive()
        assert state(env)["session"]["state"] == "ready" and calibration_id(env) == kept
    elif action == "recalibrate":
        post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
        env["stub"].drive()
        assert state(env)["calibration"]["valid"] and calibration_id(env) != kept
    else:
        post(env, session_path(view, "/close"), {"version": view["session"]["version"]})
        with env["sessions"]() as session:   # the agent refuses `release` with a hash it never put on the instrument
            release = session.scalar(select(VnaCommandRow).where(VnaCommandRow.op == "release"))
            assert release.args["screen_hash"] is None
        env["stub"].drive()
        assert state(env)["session"] is None
    assert "abort" not in [op for op, _ in commands(env)]


def test_the_item_left_behind_stays_refused_and_is_measured_anew(env):  # noqa: F811
    """«Измерить» of a СИ met a hung S2VNA; the operator looked at another one first and came back. Looking decides nothing (the
    page asks for the screen by itself): the item is still on the cables, the step still offered."""
    view = calibrate(env)
    fail(env, "apply_screen", HUNG, times=1)
    measure(env, view)
    env["stub"].drive()
    view = preview(env, state(env), dict(kind="instrument", instrument_id=str(env["ids"]["standard"])))
    env["stub"].drive()
    view = state(env)
    assert view["session"]["can_retry"] is True and view["session"]["items"][0]["refusal"]["code"] == "refused"
    measure(env, view)
    env["stub"].drive()
    items = state(env)["session"]["items"]
    assert [i["verdict"] and i["verdict"]["code"] for i in items] == [None, "pass"] and items[0]["refusal"]["code"] == "stopped"


def test_a_screen_s2vna_refuses_does_not_stop_the_measurement(env):  # noqa: F811
    """A known refusal (S2VNA did not take a limit line): ERP judges the raw sweep, which needs the traces only — the
    item goes on with a plain screen, the adapters still taken off on the instrument."""
    view = calibrate(env)
    refused = []

    def answers(command, answer=type(env["stub"]).answer):
        if command["op"] == "apply_screen" and any(t["limits"] for t in command["args"]["screen"]["traces"]):
            refused.append(command["args"])
            return dict(session_id=command["session_id"], expected_version=command["expected_version"],
                        expected_step=command["expected_step"],
                        error="ВАЦ: проверка чтением не совпала: CALCulate(1).SELected.LIMit.DATA")
        return answer(env["stub"], command)
    env["stub"].answer = answers
    measure(env, view)
    env["stub"].drive()
    view = state(env)
    item = view["session"]["items"][0]
    assert len(refused) == 1 and item["verdict"]["code"] == "pass" and view["session"]["state"] == "ready", view["session"]
    assert "простом экране" in view["session"]["screen_note"]
    with env["sessions"]() as session:
        applied = session.scalars(select(VnaCommandRow).where(VnaCommandRow.op == "apply_screen", VnaCommandRow.status == "done")).all()
        swept = session.scalar(select(VnaCommandRow).where(VnaCommandRow.op == "capture"))
        assert applied[-1].args["deembed"] == refused[0]["deembed"]
        assert swept.args["screen_hash"] == applied[-1].args["screen_hash"]


def test_an_unknown_state_of_the_instrument_refuses_the_sweep_in_words(env):  # noqa: F811
    """The agent was stopped inside S2VNA: nobody knows whether the fixture simulator (the adapters' correction) is on."""
    view = calibrate(env)
    fail(env, "apply_screen", HUNG, times=1)
    measure(env, view)
    env["stub"].drive()
    view = state(env)
    assert commands(env, "capture") == [] and view["session"]["can_retry"] and view["calibration"]["valid"]
    # The screen measures a refused item anew; without a refusal it would ask for «the next connection».
    assert view["session"]["items"][0]["refusal"] == dict(code="refused", message="Замер не снят: ВАЦ не выполнил шаг")
    assert "Неизвестно" in view["session"]["failure"]["text"] and "поправка на переходы" in view["session"]["failure"]["text"]
    retry(env, view)
    env["stub"].drive()
    assert state(env)["session"]["items"][0]["verdict"]["code"] == "pass"


@pytest.mark.parametrize("op", ["begin_calibration", "acm_calibrate"])
def test_a_refused_calibration_leaves_the_session_open(env, op):  # noqa: F811
    """21.12: «АКМ не подключён к USB» ended the whole session. Now the reason is shown and «Откалибровать» works."""
    post(env, "/sessions")
    env["stub"].drive()
    view = state(env)
    fail(env, op, "ВАЦ: АКМ не подключён к USB ПК ВАЦ — подключите АКМ и нажмите «Восстановить»", times=1)
    post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
    env["stub"].drive()
    view = state(env)
    assert view["session"]["state"] == "ready" and not view["calibration"]["valid"]
    # The reason stands beside the calibration button, once; no button of the past in it.
    step = view["session"]["steps"][0]
    assert (step["status"], step["refusal"]["message"]) == ("refused", "АКМ не подключён к USB ПК ВАЦ — подключите АКМ")
    assert view["session"]["failure"] is None
    post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
    env["stub"].drive()
    assert state(env)["calibration"]["valid"] and state(env)["session"]["failure"] is None


def test_a_recalibration_that_never_began_keeps_the_valid_calibration(env):  # noqa: F811
    view = calibrate(env)
    kept = calibration_id(env)
    fail(env, "begin_calibration", "ВАЦ: АКМ не подключён к USB ПК ВАЦ — подключите АКМ и нажмите «Восстановить»")
    post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
    env["stub"].drive()
    view = state(env)
    assert view["calibration"]["valid"] and calibration_id(env) == kept
    assert [(s["key"], s["status"]) for s in view["session"]["steps"]] == [("calibration", "passed")]
    assert "АКМ не подключён к USB" in view["session"]["failure"]["text"]
    assert "Прежняя калибровка действует" in view["session"]["failure"]["text"] and view["session"]["can_retry"] is False
    measure(env, view)
    env["stub"].drive()
    assert state(env)["session"]["items"][0]["verdict"]["code"] == "pass"


def test_a_recalibration_after_an_item_writes_the_profile_first(env):  # noqa: F811
    """СИ.002, 17.12.2026: the agent begins a calibration on the profile's own traces and limit lines, the item's screen had
    replaced them — every recalibration after the first item was refused, only a stop and a new session helped."""
    view = calibrate(env)
    assert [op for op, _ in commands(env)] == ["prepare", "apply_profile", "begin_calibration", "acm_calibrate",
                                               "save_calibration", "device_status"]   # nothing on S2VNA yet: as before
    measure(env, view)
    env["stub"].drive()
    view, first = state(env), calibration_id(env)
    post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
    assert state(env)["calibration"]["valid"]   # until the instrument begins the new one
    env["stub"].drive()
    view = state(env)
    assert [op for op, _ in commands(env)][-5:] == ["apply_profile", "begin_calibration", "acm_calibrate", "save_calibration",
                                                    "device_status"]
    assert view["calibration"]["valid"] and calibration_id(env) != first
    assert [(s["key"], s["status"]) for s in view["session"]["steps"]] == [("calibration", "passed")]
    # The profile took the item's screen off S2VNA: the same item shows it again.
    screens = len(commands(env, "apply_screen"))
    preview(env, view)
    env["stub"].drive()
    assert len(commands(env, "apply_screen")) == screens + 1


@pytest.mark.parametrize("error, times", [("ВАЦ: проверка чтением не совпала: SENSe(1).SWEep.POINts", None), (TIMED_OUT, 3)],
                         ids=["refused", "unsent"])
def test_a_recalibration_whose_profile_is_not_written_keeps_the_calibration(env, error, times):  # noqa: F811
    view = calibrate(env)
    measure(env, view)
    env["stub"].drive()
    view, kept = state(env), calibration_id(env)
    fail(env, "apply_profile", error, times=times)
    post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
    env["stub"].drive()
    heal(env)
    view = state(env)
    assert view["calibration"]["valid"] and calibration_id(env) == kept and "begin_calibration" not in [
        op for op, _ in commands(env)][-3:]
    text = view["session"]["failure"]["text"]
    assert ("не дошла до ВАЦ" in text) if times else ("Прежняя калибровка действует" in text), text
    # The screen offers the measurement, not a calibration: the one in force is the session's.
    assert [(s["key"], s["status"]) for s in view["session"]["steps"]] == [("calibration", "passed")]
    measure(env, view)   # whatever it was, the next item goes on
    env["stub"].drive()
    assert state(env)["session"]["items"][-1]["verdict"]["code"] == "pass" and calibration_id(env) == kept


def test_the_old_calibration_ends_when_the_instrument_has_begun_a_new_one(env):  # noqa: F811
    """`begin_calibration` passed, the ACM refused: standards are half collected, the old correction is not to be measured on."""
    view = calibrate(env)
    fail(env, "acm_calibrate", "ВАЦ: ACM Auto-Orientation Error", times=1)
    post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
    env["stub"].drive()
    view = state(env)
    assert view["session"]["state"] == "ready" and not view["calibration"]["valid"] and calibration_id(env) is None
    assert view["session"]["steps"][0]["status"] == "refused"
    assert measure(env, view, expect=409)["detail"]["code"] == "calibration_expired"


def test_closing_after_a_screen_of_unknown_fate_names_no_screen(env):  # noqa: F811
    """The answer of the next СИ's screen was lost, but the agent had put it on: `release` with the screen before it would be
    refused, and a stop the only way out."""
    view = calibrate(env)
    measure(env, view)
    env["stub"].drive()
    fail(env, "apply_screen", HUNG, times=1)
    preview(env, state(env), dict(kind="instrument", instrument_id=str(env["ids"]["standard"])))
    env["stub"].drive()
    env["stub"].applied = "f" * 64
    view = state(env)
    post(env, session_path(view, "/close"), {"version": view["session"]["version"]})
    env["stub"].drive()
    assert state(env)["session"] is None and commands(env, "release") == [("release", "done")]


def test_the_next_connection_puts_the_screen_back_after_one_that_failed(env):  # noqa: F811
    """An old series on the border: between its connections the screen of another СИ hung on S2VNA."""
    view = calibrate(env)
    env["stub"].dut_vswr = 1.065
    measure(env, view)
    env["stub"].drive()
    _legacy_border_item(env)
    item = state(env)["session"]["items"][0]
    fail(env, "apply_screen", HUNG, times=1)
    preview(env, state(env), dict(kind="instrument", instrument_id=str(env["ids"]["standard"])))
    env["stub"].drive()
    env["stub"].screen_on = None   # half a screen
    connections = connect_next(env, item)["connections"]
    assert [op for op, _ in commands(env)][-3:] == ["device_status", "apply_screen", "capture"]
    assert [c["status"] for c in connections][:2] == ["passed", "passed"]


def test_after_a_stop_the_old_step_is_never_repeated(env):  # noqa: F811
    """`restore` loads the state saved BEFORE the session, with its own calibration: S2VNA then says «Кор» for a
    calibration ERP knows nothing about. A restore that failed after loading must not offer «Повторить» of the item."""
    view = calibrate(env)
    fail(env, "apply_screen", HUNG, times=1)
    preview(env, view)
    env["stub"].drive()
    view = state(env)
    fail(env, "restore", "ВАЦ: проверка чтением не совпала: восстановленное состояние и назначения набора")
    post(env, session_path(view, "/abort"), {"version": view["session"]["version"], "drop_calibration": True})
    env["stub"].drive()
    view = state(env)
    assert view["session"]["state"] == "recovery_required" and view["session"]["can_retry"] is False
    assert retry(env, view, 409)["detail"]["code"] == "stale"
    assert post(env, session_path(view, "/items"), {"version": view["session"]["version"], "target": dut(env)},
                expect=409)["detail"]["code"] == "recovery_required"


def test_an_unsent_sweep_counts_no_mating(env):  # noqa: F811
    """10.7: a lost sweep mated its connectors; one that never reached the instrument is the same connection still."""
    view = calibrate(env)
    fail(env, "capture", NOT_SENT, times=3)
    measure(env, view)
    env["stub"].drive()
    view = state(env)
    retry(env, view)
    env["stub"].drive()
    assert state(env)["session"]["items"][0]["verdict"]["code"] == "pass"
    assert matings(env, env["ids"]["cable1"]) == 1 + 1   # the calibration and the one real sweep


def test_a_connection_left_behind_is_counted_whether_it_was_swept_or_not(env):  # noqa: F811
    """10.7: a real mating is never counted as zero. The item was on the cables when «Измерить» was pressed; the operator goes on
    to another one instead of repeating."""
    other = dict(kind="instrument", instrument_id=str(env["ids"]["standard"]))
    calibrate(env)
    for number, (error, times) in enumerate(((NOT_SENT, 3), (HUNG, 1)), start=1):
        fail(env, "capture", error, times=times)
        measure(env, state(env))
        env["stub"].drive()
        assert matings(env, env["ids"]["dut"]) == (number - 1) * 2   # nobody has decided anything yet
        measure(env, state(env), other)
        env["stub"].drive()
        assert matings(env, env["ids"]["dut"]) == number * 2 and matings(env, env["ids"]["cable1"]) == 1 + 2 * number


@pytest.mark.parametrize("then", ["again", "repeat", "stop", "close", "another item"])
@pytest.mark.parametrize("failure", ["reading unsent", "screen hung", "sweep unsent", "sweep hung"])
def test_a_connection_of_an_item_is_counted_once(env, failure, then):  # noqa: F811
    """Decision of 22.12.2026: one count per real mating. «Измерить» is pressed with the item screwed on, so it is connected
    whichever step fails. The strip offers «…или измерить это»: the same item is pressed again without unscrewing it, or the
    step is repeated — one connection; stopped, closed or left for another item — still one."""
    view = calibrate(env)
    fail(env, *{"reading unsent": ("device_status", NOT_SENT, 3), "screen hung": ("apply_screen", HUNG, 1),
                "sweep unsent": ("capture", NOT_SENT, 3), "sweep hung": ("capture", HUNG, 1)}[failure])
    measure(env, view)
    env["stub"].drive()
    heal(env)
    view, item, cable = state(env), env["ids"]["dut"], env["ids"]["cable1"]
    assert view["session"]["state"] == "recovery_required" and matings(env, item) == 0 and matings(env, cable) == 1   # the ACM
    version = {"version": view["session"]["version"]}
    if then == "again":
        measure(env, view)
    elif then == "repeat":
        retry(env, view)
    elif then == "another item":
        measure(env, view, dict(kind="instrument", instrument_id=str(env["ids"]["standard"])))
    else:
        post(env, session_path(view, {"stop": "/abort", "close": "/close"}[then]), {**version, **(
            {"drop_calibration": True} if then == "stop" else {})})
    env["stub"].drive()
    if then in ("again", "repeat"):
        assert state(env)["session"]["items"][-1]["verdict"]["code"] == "pass"
    assert matings(env, item) == 2   # both its sides, once
    assert matings(env, cable) == 1 + (2 if then == "another item" else 1)


def _untouched(env):  # noqa: F811
    with env["sessions"]() as session:
        row = session.scalar(select(VnaSessionRow))
        return row.version, row.state, deepcopy(row.steps), deepcopy(row.snapshot), session.scalar(
            select(func.count()).select_from(InstrumentMatingRow))


@pytest.mark.parametrize("failure", [("apply_screen", NOT_SENT, 3), ("capture", NOT_SENT, 3), ("capture", HUNG, 1)],
                         ids=["screen unsent", "sweep unsent", "sweep hung"])
def test_the_retry_measures_only_what_the_screen_has_chosen(env, failure):  # noqa: F811
    """СИ.035 is lost, the operator scans СИ.009, screws it on and presses «Повторить»: the step keeps its object, so the curve
    of СИ.009 became a measurement of СИ.035 (review of #1587, 22.12.2026). The server decides, not the screen."""
    calibrate(env)
    fail(env, *failure)
    measure(env, state(env))
    env["stub"].drive()
    heal(env)
    view, before = state(env), _untouched(env)
    failed = view["session"]["failure"]
    assert (failed["name"], failed["capture"], failed["check_id"]) == ("СИ.035", None, None)
    # What a screen opened anew shows: the object and how it is connected.
    assert failed["target"] == {**view["session"]["items"][-1]["target"], "left": None, "right": None}
    assert failed["through"] == "напрямую" and failed["chain_token"] == post(env, session_path(view, "/plan"), {"target": dut(env)})["chain_token"]
    other = dict(kind="instrument", instrument_id=str(env["ids"]["standard"]))
    assert retry(env, view, 409, target=other)["detail"] == dict(
        code="other_target", message="«Повторить» относится к СИ.035, а на экране выбрано СИ.009 — вернитесь к СИ.035 или измерьте "
                                     "выбранное заново")
    assert retry(env, view, 409, target=None, check_id=view["session"]["items"][-1]["id"])["detail"]["code"] == "other_target"
    # A page opened before the update cannot say what it shows: refused in words it prints as they are.
    old = post(env, session_path(view, "/retry"), {"version": view["session"]["version"]}, 409)["detail"]
    assert old["code"] == "page_outdated" and old["message"].startswith("Обновите страницу (F5): «Повторить» относится к СИ.035")
    assert _untouched(env) == before and env["stub"].poll() is None
    retry(env, view, target=dut(env))
    env["stub"].drive()
    item = state(env)["session"]["items"][-1]
    assert item["verdict"]["code"] == "pass" and item["target"]["number"] == "СИ.035"


def test_the_retry_goes_only_through_the_adapters_of_the_lost_step(env):  # noqa: F811
    """A through X is lost, the operator puts Y on the port and on the screen: the sweep would be corrected by the file of X and
    recorded as A's (review of #1610)."""
    from tests.workflows.test_vna_fixture_chain import card, network, port as face, profile_points
    second_cable(env, False)   # both cable ends are sockets: the plugs of the adapters mate on either port
    calibrate(env)
    x, y = (str(card(env, number, (face(), face()), data=network(profile_points(env), seed))) for number, seed in (("СИ.061", 1.0), ("СИ.062", 2.0)))
    item = str(card(env, "СИ.063", (face(male=False), face(male=False))))
    one = lambda card_id, **more: dict(instrument_id=card_id, **more)  # noqa: E731
    lost = dict(kind="instrument", instrument_id=item, left=[one(x)], right=[one(y, reversed=True)])
    fail(env, "capture", HUNG, times=1)
    measure(env, state(env), lost)
    env["stub"].drive()
    heal(env)
    view, before = state(env), _untouched(env)
    failed = view["session"]["failure"]
    assert failed["target"]["left"] == [one(x, reversed=False)] and failed["target"]["right"] == [one(y, reversed=True)]
    assert failed["name"] == "СИ.063" and failed["through"] == "через СИ.061 (порт 1), СИ.062 (порт 2, развёрнут)"
    said = "«Повторить» относится к СИ.063 через СИ.061 (порт 1), СИ.062 (порт 2, развёрнут), а на экране выбрано СИ.063 "
    for chain, words in ((dict(left=[one(y)], right=[one(x, reversed=True)]), "через СИ.062 (порт 1), СИ.061 (порт 2, развёрнут)"),
                         (dict(left=[one(x)], right=None), "через СИ.061 (порт 1)"),
                         (dict(left=[one(x, reversed=True)], right=[one(y, reversed=True)]),
                          "через СИ.061 (порт 1, развёрнут), СИ.062 (порт 2, развёрнут)"),
                         ({}, "напрямую")):   # a bare scan of the same number: the screen shows no adapters
        answer = retry(env, view, 409, target=dict(kind="instrument", instrument_id=item, **chain))["detail"]
        assert answer == dict(code="other_target", message=f"{said}{words} — верните прежние переходы или измерьте выбранное заново")
    assert _untouched(env) == before and env["stub"].poll() is None
    retry(env, view, target=lost)
    env["stub"].drive()
    assert state(env)["session"]["items"][-1]["verdict"] is not None


def test_a_lost_assembly_is_repeated_only_for_its_own_position(env, monkeypatch):  # noqa: F811
    first = assembly_session(env, monkeypatch)
    fail(env, "capture", HUNG, times=1)
    measure(env, state(env), first)
    env["stub"].drive()
    heal(env)
    view = state(env)
    failed = view["session"]["failure"]
    assert failed["name"] == "КБ1 № 1" and failed["target"]["position"] == 1
    assert failed["chain_token"] == post(env, session_path(view, "/plan"), {"target": first})["chain_token"]
    assert retry(env, view, 409, target={**first, "position": 2})["detail"]["message"].startswith(
        "«Повторить» относится к КБ1 № 1, а на экране выбрано КБ1 № 2 — вернитесь к КБ1 № 1")
    retry(env, view, target=first)
    env["stub"].drive()
    assert state(env)["session"]["items"][-1]["verdict"] is not None


def test_a_lost_own_assembly_is_known_by_its_number(env, monkeypatch):  # noqa: F811
    monkeypatch.setattr(api, "_coax_refs", lambda _factory: (ADHOC_ROWS, (), ()))
    own = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150, factory_number="FRX.M.1")
    second_cable(env, False)   # both cable ends are sockets again: the two plugs of the own assembly mate them directly
    calibrate(env)
    fail(env, "capture", HUNG, times=1)
    measure(env, state(env), own)
    env["stub"].drive()
    heal(env)
    view = state(env)
    assert view["session"]["failure"]["name"] == "FRX.M.1"
    for changed, name in ((dict(factory_number="FRX.M.2"), "FRX.M.2"), (dict(length_mm=200), "FRX.M.1"),
                          (dict(factory_number=None), "сборка SMA-C174P – SMA-C316F, RG-316")):
        assert f"выбрано {name} — " in retry(env, view, 409, target={**own, **changed})["detail"]["message"]
    retry(env, view, target=own)
    env["stub"].drive()
    assert state(env)["session"]["items"][-1]["verdict"]["code"] == "pass"


def test_a_lost_phase_of_a_check_is_repeated_only_for_the_check(env):  # noqa: F811
    calibrate(env)
    with env["sessions"]() as session:
        row = session.scalar(select(VnaSessionRow))
        session.add(ProductionInstrumentFileRow(
            id=uuid4(), instrument_id=env["ids"]["standard"], kind="Прочее", file_name="ref.s2p", is_reference=True,
            content=env["stub"].sweep(row.snapshot["profile"]), uploaded_at=env["clock"].now, uploaded_by=row.operator_id))
        session.commit()
    view = state(env)
    post(env, session_path(view, "/checks"), {"version": view["session"]["version"], "kind": "weekly"})
    env["stub"].drive()
    view = state(env)
    check = view["session"]["checks"][0]["id"]
    fail(env, "capture", HUNG, times=1)
    post(env, session_path(view, f"/checks/{check}/next"), {"version": view["session"]["version"]})
    env["stub"].drive()
    heal(env)
    view = state(env)
    failure = view["session"]["failure"]
    assert (failure["name"], failure["check_id"], failure["target"]) == ("контрольная мера СИ.009", check, None)
    lost = view["session"]["checks"][0]   # what the screen takes for the check it is in
    assert (lost["status"], lost["finished_at"], failure["through"]) == ("refused", None, None)
    assert retry(env, view, 409, target=dut(env), check_id=None)["detail"] == dict(
        code="other_target", message="«Повторить» относится к проверке «контрольная мера СИ.009», а на экране выбрано СИ.035 — измерьте "
                                     "выбранное или начните проверку заново")
    # A tab that names the check whatever it shows: two answers are none, the sweep would take the СИ for the measure.
    both = retry(env, view, 409, target=dut(env), check_id=check)["detail"]
    assert both["code"] == "other_target" and "на экране выбрано СИ.035" in both["message"]
    assert retry(env, view, 409, capture=dict(standard_id=str(uuid4())), check_id=check)["detail"]["code"] == "other_target"
    retry(env, view)
    env["stub"].drive()
    # Swept and judged: what refuses now is the journal, not the lost sweep. Once C4 names the curve (0270) — «passed» again.
    repeated = state(env)["session"]["checks"][0]
    assert (repeated["status"], repeated["refusal"]["message"]) == ("refused", NO_REFERENCE)


def test_an_old_check_without_a_card_has_a_name(env):  # noqa: F811
    """«Шевеление кабелей» of a session opened before it was dropped: its item has no number, and the state is still answered."""
    names = {kind: api._object_name(None, dict(kind=kind)) for kind in api.CHECK_NAMES}
    assert names["flex"] == "проверка кабелей" and names["control_standard"] == "контрольная мера"


def test_a_step_without_an_object_is_repeated_from_any_page(env):  # noqa: F811
    """Nothing is between the cables for a calibration: «Повторить» of a step that never reached the instrument asks nothing."""
    fail(env, "begin_calibration", NOT_SENT, times=3)
    post(env, "/sessions", {})
    env["stub"].drive()
    view = state(env)
    post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
    env["stub"].drive()
    heal(env)
    view = state(env)
    failure = view["session"]["failure"]
    assert view["session"]["can_retry"] and [
        failure[key] for key in ("name", "target", "through", "chain_token", "capture", "check_id")] == [None] * 6
    post(env, session_path(view, "/retry"), {"version": view["session"]["version"]})
    env["stub"].drive()
    assert state(env)["calibration"]["valid"]


def test_an_attempt_after_an_attempt_is_still_one_connection(env):  # noqa: F811
    """Hung, repeated, hung again, pressed again, unsent, repeated, measured: nobody has touched the item."""
    view = calibrate(env)
    for error, times, then in ((HUNG, 1, "repeat"), (HUNG, 1, "again"), (NOT_SENT, 3, "repeat")):
        if view["session"]["state"] == "ready":
            measure(env, view)
        fail(env, "capture", error, times=times)
        env["stub"].drive()
        heal(env)
        view = state(env)
        assert view["session"]["state"] == "recovery_required"
        if then == "again":
            measure(env, view)
        else:
            retry(env, view)
    env["stub"].drive()
    assert state(env)["session"]["items"][-1]["verdict"]["code"] == "pass"
    assert matings(env, env["ids"]["dut"]) == 2 and matings(env, env["ids"]["cable1"]) == 1 + 1


def test_the_same_item_through_another_fixture_is_another_connection(env):  # noqa: F811
    """Never sent, then measured again with a fixture put on the port: the first connection was real all the same."""
    from tests.workflows.test_vna_fixture_chain import card, network, port, profile_points
    view = calibrate(env)
    fixture = card(env, "СИ.061", (port(), port(male=False)), data=network(profile_points(env), 1.0))
    fail(env, "capture", NOT_SENT, times=3)
    measure(env, view)
    env["stub"].drive()
    heal(env)
    measure(env, state(env), {**dut(env), "right": [dict(instrument_id=str(fixture))]})
    env["stub"].drive()
    assert state(env)["session"]["items"][-1]["verdict"] is not None
    assert matings(env, env["ids"]["dut"]) == 2 + 2 and matings(env, fixture) == 2


@pytest.mark.parametrize("moved", ["to the other port", "turned"])
@pytest.mark.parametrize("failure", [("capture", NOT_SENT, 3), ("capture", HUNG, 1)], ids=["sweep unsent", "sweep hung"])
def test_the_same_parts_connected_another_way_are_another_connection(env, failure, moved):  # noqa: F811
    """The same СИ and the same adapter, but the adapter stands on the other port now, or turned: it was unscrewed. Both cable ends
    are sockets; every side mates, whichever way it stands."""
    from tests.workflows.test_vna_fixture_chain import card, network, port as face, profile_points
    second_cable(env, False)
    calibrate(env)
    turned = moved == "turned"
    fixture = str(card(env, "СИ.061", (face(), face(male=turned)), data=network(profile_points(env), 1.0)))
    measured = card(env, "СИ.062", (face(male=not turned), face()))
    first = dict(kind="instrument", instrument_id=str(measured), left=[dict(instrument_id=fixture)])
    second = {**first, "left": [dict(instrument_id=fixture, reversed=True)]} if turned else {
        **first, "left": [], "right": [dict(instrument_id=fixture, reversed=True)]}   # its plug toward the cable on either port
    fail(env, *failure)
    measure(env, state(env), first)
    env["stub"].drive()
    heal(env)
    measure(env, state(env), second)
    env["stub"].drive()
    assert state(env)["session"]["items"][-1]["verdict"] is not None
    assert matings(env, measured) == 2 * 2 and matings(env, UUID(fixture)) == 2 * 2


def test_an_adapter_moved_after_its_last_mating_is_not_taken_again(env):  # noqa: F811
    """499 of 500: the sweep never left, but the connection was real — the 500th. Moved to the other port it would be the 501st: the
    lost one is counted before the plan of another connection is made (#1580)."""
    from tests.workflows.test_vna_bench_chain_token import worn_to
    from tests.workflows.test_vna_fixture_chain import card, network, port as face, profile_points
    second_cable(env, False)   # both cable ends are sockets: the plug of the adapter mates on either port
    calibrate(env)
    x, y = (card(env, number, (face(), face(male=False)), data=network(profile_points(env), seed)) for number, seed in (("СИ.061", 1.0), ("СИ.062", 2.0)))
    item = dict(kind="instrument", instrument_id=str(card(env, "СИ.063", (face(), face()))))
    worn_to(env, x, 499, resource=500)
    fail(env, "capture", NOT_SENT, times=3)
    measure(env, state(env), {**item, "left": [dict(instrument_id=str(x))]})
    env["stub"].drive()
    heal(env)
    refused = measure(env, state(env), {**item, "left": None, "right": [dict(instrument_id=str(x), reversed=True)]}, 409)["detail"]
    assert "СИ.061" in refused["message"] and "500" in refused["message"], refused
    measure(env, state(env), {**item, "left": None, "right": [dict(instrument_id=str(y), reversed=True)]})
    env["stub"].drive()
    assert state(env)["session"]["items"][-1]["verdict"] is not None
    assert matings(env, x) == 499 + 2 and matings(env, y) == 2   # both ends of each, once


ROW = SimpleNamespace(snapshot=dict(cables=[dict(instrument_id="c1", end="B"), dict(instrument_id="c2", end="B")]))
LINK = dict(side="left", order=0, instrument_id="a1", reversed=False, file_id="f", sha256="s")
NEXT = {**LINK, "instrument_id": "a2", "order": 1}


def _through(kind, links):
    """An object of this kind as a sweep carries it, measured through these stand links."""
    about = dict(
        instrument=dict(instrument_id="x", fixtures=links, pair=dict(instrument_id="y", reversed_a=False, reversed_b=True)),
        assembly=dict(task_id="t", product_position=1, assembly=dict(adapters=links)),
        adhoc=dict(adhoc=dict(connector_a="A", connector_b="B", cable="C", length_mm=100.0, name="n", factory_number="FRX.M.1",
                              adapters=links)))[kind]
    return dict(kind=kind, run_id="r", target="dut", connection_no=1, standard=None, **about)


@pytest.mark.parametrize("kind", api.ITEMS)
def test_what_makes_two_presses_one_connection(kind):
    """Every way the same names can stand differently."""
    item = _through(kind, [LINK])
    assert api._same_connection(ROW, item, deepcopy(item))
    # A new file of the same adapter does not unscrew it.
    assert api._same_connection(ROW, item, _through(kind, [{**LINK, "file_id": "g", "sha256": "h"}]))
    for links in ([{**LINK, "side": "right"}], [{**LINK, "reversed": True}], [{**LINK, "instrument_id": "a9"}], [], [LINK, NEXT]):
        assert not api._same_connection(ROW, item, _through(kind, links)), links
    # The next connection of a series: «отключите, поверните на 120° и подключите снова» — each press is another one.
    assert not api._same_connection(ROW, {**item, "connection_no": 2}, {**item, "connection_no": 2})
    swapped = [{**LINK, "order": 1}, {**NEXT, "order": 0}]
    assert not api._same_connection(ROW, _through(kind, [LINK, NEXT]), _through(kind, swapped))
    assert not api._same_connection(ROW, item, {**item, "connection_no": 2})


def test_what_makes_another_object_or_a_turned_half_another_connection():
    pair, assembly, own = (_through(kind, [LINK]) for kind in ("instrument", "assembly", "adhoc"))
    for change in (dict(reversed_a=True), dict(reversed_b=False), dict(instrument_id="z")):
        assert not api._same_connection(ROW, pair, {**pair, "pair": {**pair["pair"], **change}}), change
    assert not api._same_connection(ROW, assembly, {**assembly, "product_position": 2})
    assert not api._same_connection(ROW, own, {**own, "adhoc": {**own["adhoc"], "factory_number": "FRX.M.2"}})
    unnamed = {**own, "adhoc": {k: v for k, v in own["adhoc"].items() if k != "factory_number"}}
    assert not api._same_connection(ROW, unnamed, deepcopy(unnamed))   # the next one of the batch looks just the same
    piece = dict(kind="kit_characterization", standard_id="s", fixtures=[dict(instrument_id="a1", reversed=False)])
    assert api._same_connection(ROW, piece, deepcopy(piece))
    for fixtures in ([], [dict(instrument_id="a1", reversed=True)], [dict(instrument_id="a2", reversed=False)]):
        assert not api._same_connection(ROW, piece, {**piece, "fixtures": fixtures})


@pytest.mark.parametrize("failure", [("apply_screen", HUNG, 1), ("capture", NOT_SENT, 3), ("capture", HUNG, 1)],
                         ids=["screen hung", "sweep unsent", "sweep hung"])
def test_looking_at_another_view_does_not_unscrew_the_item(env, failure):  # noqa: F811
    """Between the failure and the next «Измерить» the operator switches the view on S2VNA, twice: still one connection."""
    calibrate(env)
    fail(env, *failure)
    measure(env, state(env))
    env["stub"].drive()
    heal(env)
    for screen in [s["id"] for s in env["admin"].get(URL + "/screens").json()["screens"]][:2]:
        view = state(env)
        post(env, session_path(view, "/screen"), {"version": view["session"]["version"], "screen_id": screen})
        env["stub"].drive()
        assert state(env)["session"]["state"] == "ready"
    assert matings(env, env["ids"]["dut"]) == 2   # counted when the failed step was left
    measure(env, state(env))
    env["stub"].drive()
    assert state(env)["session"]["items"][-1]["verdict"]["code"] == "pass" and matings(env, env["ids"]["dut"]) == 2
    measure(env, state(env))   # a sweep was accepted since: measuring anew is another connection, as ever
    env["stub"].drive()
    assert matings(env, env["ids"]["dut"]) == 2 * 2


@pytest.mark.parametrize("failure", [("apply_screen", HUNG, 1), ("capture", HUNG, 1)], ids=["screen hung", "sweep hung"])
def test_papers_between_two_presses_do_not_unscrew_the_item(env, monkeypatch, failure):  # noqa: F811
    """A label, «Записать», the factory number — of what was measured before: the item on the cables is connected once."""
    from tests.workflows.test_vna_fixture_chain import card as add, port as face
    monkeypatch.setattr(api, "_coax_refs", lambda _factory: (ADHOC_ROWS, (), ()))
    second_cable(env, False)   # both cable ends are sockets: everything measured here has two plugs
    calibrate(env)
    done, dut_id = (add(env, number, (face(), face())) for number in ("СИ.061", "СИ.062"))
    own = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150)
    for target in (dict(kind="instrument", instrument_id=str(done)), own):
        measure(env, state(env), target)
        env["stub"].drive()
    card, own = state(env)["session"]["items"]
    fail(env, *failure)
    item_on_cables = dict(kind="instrument", instrument_id=str(dut_id))
    measure(env, state(env), item_on_cables)
    env["stub"].drive()
    heal(env)
    for item, action, body in ((card, "label", {}), (card, "record", {}), (own, "factory-number", {"factory_number": "FRX.M.1"})):
        view = state(env)
        post(env, session_path(view, f"/items/{item['id']}/{action}"), {"version": view["session"]["version"], **body})
    assert matings(env, dut_id) == 2
    measure(env, state(env), item_on_cables)
    env["stub"].drive()
    assert state(env)["session"]["items"][-1]["verdict"]["code"] == "pass" and matings(env, dut_id) == 2


def test_the_controllers_decision_about_one_assembly_does_not_unscrew_the_next(env, monkeypatch):  # noqa: F811
    first = assembly_session(env, monkeypatch)
    env["stub"].dut_vswr = 1.5
    measure(env, state(env), first)
    env["stub"].drive()
    _legacy_border_assembly(env)
    connect_next(env, state(env)["session"]["items"][0])
    _legacy_border_assembly(env)   # border again: the controller decides
    cable = env["ids"]["cable1"]
    before, second = matings(env, cable), {**first, "position": 2}
    fail(env, "capture", HUNG, times=1)
    measure(env, state(env), second)
    env["stub"].drive()
    heal(env)
    view = state(env)
    post(env, session_path(view, f"/items/{view['session']['items'][0]['id']}/decision"), {
        "version": view["session"]["version"], "decision": "accept"})
    assert matings(env, cable) == before + 1
    measure(env, state(env), second)
    env["stub"].drive()
    assert state(env)["session"]["items"][-1]["verdict"] is not None and matings(env, cable) == before + 1


@pytest.mark.parametrize("turned_to", ["measured and refused", "only chosen"])
@pytest.mark.parametrize("first, then", [("not read", "again"), ("view after a loss", "again"), ("sweep hung", "again"),
                                         ("sweep unsent", "again"), ("sweep hung", "repeat"), ("sweep unsent", "repeat")])
def test_another_object_on_the_screen_takes_the_first_one_off_the_cables(env, first, turned_to, then):  # noqa: F811
    """СИ.009 is chosen (its screen goes onto the VNA) or its «Измерить» is refused — it has been measured, no reason given: it stands
    between the cables now. СИ.035 after it is another connection, although not one sweep has come in between."""
    calibrate(env)
    other = dict(kind="instrument", instrument_id=str(env["ids"]["standard"]))
    measure(env, state(env), other)
    env["stub"].drive()
    if first == "not read":
        env["stub"].corrupt = 1
    else:
        fail(env, "capture", *((NOT_SENT, 3) if first == "sweep unsent" else (HUNG, 1)))
    measure(env, state(env))
    env["stub"].drive()
    heal(env)
    if first == "view after a loss":
        view = state(env)
        screen = env["admin"].get(URL + "/screens").json()["screens"][0]["id"]
        post(env, session_path(view, "/screen"), {"version": view["session"]["version"], "screen_id": screen})
        env["stub"].drive()
    view = state(env)
    if turned_to == "only chosen":
        post(env, session_path(view, "/preview"), {"version": view["session"]["version"], "target": other})
        env["stub"].drive()
    else:
        assert measure(env, view, other, expect=409, reason=" ")["detail"]["code"]
    view = state(env)
    if then == "repeat":
        retry(env, view)
    else:
        measure(env, view)
    env["stub"].drive()
    assert state(env)["session"]["items"][-1]["verdict"]["code"] == "pass" and matings(env, env["ids"]["dut"]) == 2 * 2
    assert api.PENDING_CONNECTION not in _untouched(env)[3]


@pytest.mark.parametrize("refused", ["a check", "ports", "calibration"])
@pytest.mark.parametrize("first", ["not read", "sweep hung", "sweep unsent"])
def test_what_would_take_the_item_off_does_so_even_refused(env, first, refused):  # noqa: F811
    """The control standard is on the cables, the check is refused (it has no reference curve); so are the adapter that is not in the
    register and a calibration from an old page. The item after it is another connection."""
    calibrate(env)
    if first == "not read":
        env["stub"].corrupt = 1
    else:
        fail(env, "capture", *((NOT_SENT, 3) if first == "sweep unsent" else (HUNG, 1)))
    measure(env, state(env))
    env["stub"].drive()
    heal(env)
    view = state(env)
    version = {"version": view["session"]["version"]}
    if refused == "a check":
        post(env, session_path(view, "/checks"), {**version, "kind": "weekly"}, 409)
    elif refused == "ports":
        post(env, session_path(view, "/ports"), {**version, "port1": str(uuid4())}, 404)
    else:
        post(env, session_path(view, "/steps/calibration"), {"version": 1}, 409)
    assert state(env)["session"]["state"] == view["session"]["state"]
    measure(env, state(env))
    env["stub"].drive()
    assert state(env)["session"]["items"][-1]["verdict"]["code"] == "pass" and matings(env, env["ids"]["dut"]) == 2 * 2


def _on_the_cables(env):  # noqa: F811
    return [matings(env, env["ids"][cable]) for cable in ("cable1", "cable2")]


def test_a_refusal_about_the_request_leaves_the_item_on_and_counts_nothing(env):  # noqa: F811
    """No reason given, an old page: press again. The sweep of the accepted press counts the connection — one."""
    calibrate(env)
    measure(env, state(env))
    env["stub"].drive()
    start = _on_the_cables(env)
    measure(env, state(env), expect=409, reason=" ")
    post(env, session_path(state(env), "/items"), {"version": 1, "target": dut(env), "reason": "проверка"}, 409)
    assert _on_the_cables(env) == start and api.REFUSED_BOOKED not in _untouched(env)[3]
    measure(env, state(env))
    env["stub"].drive()
    assert _on_the_cables(env) == [count + 1 for count in start]


@pytest.mark.parametrize("then", ["the same item", "twelve idle hours"])
def test_an_item_refused_for_the_calibration_has_worn_the_cables(env, then):  # noqa: F811
    """The calibration is over: the item comes off for the ACM, and no sweep will ever count it. At once — nobody has to settle anything
    later, not even the watchdog that closes an idle session."""
    calibrate(env)
    start = _on_the_cables(env)
    _over(env)
    for _ in range(2):
        assert measure(env, state(env), expect=409)["detail"]["code"] == "calibration_expired"
    assert _on_the_cables(env) == [count + 1 for count in start]
    if then == "twelve idle hours":
        env["clock"].now += timedelta(hours=13)
        control_heartbeat(env["agent"])
        assert state(env)["session"] is None
        assert _on_the_cables(env) == [count + 1 for count in start]
        return
    post(env, session_path(state(env), "/steps/calibration"), {"version": state(env)["session"]["version"]})
    env["stub"].drive()
    assert api.REFUSED_BOOKED not in _untouched(env)[3]
    measure(env, state(env))
    env["stub"].drive()
    assert state(env)["session"]["items"][-1]["verdict"]["code"] == "pass"
    assert _on_the_cables(env) == [count + 1 + 1 + 1 for count in start]   # the refused one, the ACM, the item again


def test_a_lost_item_refused_for_the_calibration_is_on_record_already(env):  # noqa: F811
    """Its connection is counted when the calibration begins; the refused press is about the very same one."""
    calibrate(env)
    start = _on_the_cables(env)
    fail(env, "capture", HUNG, times=1)
    measure(env, state(env))
    env["stub"].drive()
    heal(env)
    _over(env)
    assert measure(env, state(env), expect=409)["detail"]["code"] == "calibration_expired"
    assert _on_the_cables(env) == start
    post(env, session_path(state(env), "/steps/calibration"), {"version": state(env)["session"]["version"]})
    env["stub"].drive()
    assert _on_the_cables(env) == [count + 1 + 1 for count in start]   # the lost one and the ACM


def _over(env):  # noqa: F811
    """The calibration is over: four hours and five minutes later."""
    env["clock"].now += timedelta(hours=4, minutes=5)
    control_heartbeat(env["agent"])


@pytest.mark.parametrize("first, worn", [("not read", 0), ("lost, another one looked at", 1), ("connection 2 lost", 1)])
def test_a_refused_press_and_the_connection_before_it(env, first, worn):  # noqa: F811
    """On record already — an unread sweep of the very object; not — when something else has been on the cables since, or each press of a
    series is a connection of its own («поверните на 120° и подключите снова»)."""
    calibrate(env)
    item = None
    if first == "not read":
        env["stub"].corrupt = 1
        measure(env, state(env))
        env["stub"].drive()
    elif first == "connection 2 lost":
        measure(env, state(env))
        env["stub"].drive()
        _legacy_border_item(env)
        item = state(env)["session"]["items"][0]
        fail(env, "capture", HUNG, times=1)
        connect_next(env, item)
        heal(env)
    else:
        fail(env, "capture", HUNG, times=1)
        measure(env, state(env))
        env["stub"].drive()
        heal(env)
        view = state(env)
        post(env, session_path(view, "/preview"), {"version": view["session"]["version"], "target": dict(
            kind="instrument", instrument_id=str(env["ids"]["standard"]))})
    start = _on_the_cables(env)
    _over(env)
    view = state(env)
    if item is None:
        refused = measure(env, view, expect=409)
    else:
        refused = post(env, session_path(view, f"/items/{item['id']}/connections"), {"version": view["session"]["version"]}, 409)
    assert refused["detail"]["code"] == "calibration_expired"
    assert _on_the_cables(env) == [count + worn for count in start]


def test_the_screen_of_the_page_does_not_forget_what_is_booked(env):  # noqa: F811
    """`/preview` is nobody's decision: between two refused presses on the same item it changes nothing."""
    calibrate(env)
    _over(env)
    measure(env, state(env), expect=409)
    start, view = _on_the_cables(env), state(env)
    post(env, session_path(view, "/preview"), {"version": view["session"]["version"], "target": dut(env)})
    assert _untouched(env)[3][api.REFUSED_BOOKED]
    measure(env, state(env), expect=409)
    assert _on_the_cables(env) == start


def test_while_the_acm_is_on_the_cables_a_second_tab_wears_nothing(env):  # noqa: F811
    post(env, "/sessions")
    env["stub"].drive()
    view = state(env)
    post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
    start = _on_the_cables(env)
    assert measure(env, state(env), expect=409)["detail"]["code"] == "device_busy"   # not «нет калибровки»
    assert _on_the_cables(env) == start


@pytest.mark.parametrize("connection, meanwhile, joints, marked", [
    (1, "the same, refused", 1, True), (1, "the same, accepted", 1, False), (1, "another one, accepted", 2, False),
    (1, "its screen", 1, False), (2, "the same, accepted", 1, False), (2, "another one, accepted", 2, False)])
def test_what_a_second_tab_does_before_the_wear_is_written(env, monkeypatch, connection, meanwhile, joints, marked):  # noqa: F811
    """Two tabs, or a request sent again after a timeout: the second one comes in between the refusal of the first and its own write.
    The same press is one joint — refused as well, or accepted: then its sweep counts it. After anything else accepted the refused one
    is still counted, without a mark: the next press is another connection."""
    calibrate(env)
    path, said = "/items", dict(target=dut(env))
    if connection == 2:
        measure(env, state(env))
        env["stub"].drive()
        _legacy_border_item(env)
        path, said = f"/items/{state(env)['session']['items'][0]['id']}/connections", {}
    start, view, book, inside = _on_the_cables(env), state(env), api._book_refused, []

    def press(expect=200, **more):
        return post(env, session_path(view, path), {"version": view["session"]["version"], **said, **more}, expect)

    def an_old_plan():
        assert press(409, chain_token="old")["detail"]["code"] == "chain_changed"
    second = {"the same, refused": an_old_plan, "the same, accepted": press, "its screen": lambda: preview(env, view),
              "another one, accepted": lambda: measure(env, view, dict(kind="instrument", instrument_id=str(env["ids"]["standard"])))}

    def booked(*args):
        if not inside:
            inside.append(1)
            second[meanwhile]()
        return book(*args)
    monkeypatch.setattr(api, "_book_refused", booked)
    an_old_plan()
    assert inside and (api.REFUSED_BOOKED in _untouched(env)[3]) == marked
    env["stub"].drive()
    assert _on_the_cables(env) == [count + joints for count in start]
    assert not _events(env, "production.vna_bench_matings_not_counted")


@pytest.mark.parametrize("audit", [True, False])
def test_a_wear_that_could_not_be_written_is_named_for_the_hand(env, monkeypatch, audit):  # noqa: F811
    """The refusal is the answer all the same, even if the audit cannot be written either."""
    calibrate(env)
    _over(env)
    start = _on_the_cables(env)

    def broken(*_args):
        raise ProductionValidationError("Журнал сочленений недоступен")
    monkeypatch.setattr(api, "_count", broken)
    if not audit:
        monkeypatch.setattr(api, "_name_uncounted", broken)
    assert measure(env, state(env), expect=409)["detail"]["code"] == "calibration_expired"
    assert _on_the_cables(env) == start
    with env["sessions"]() as session:
        events = session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == "production.vna_bench_matings_not_counted")).all()
        assert [(one["instrument_id"], one["delta"]) for event in events for one in event.details["matings"]] == [
            (str(env["ids"][cable]), 1) for cable in ("cable1", "cable2") if audit]


def test_an_empty_number_and_none_are_one_assembly():
    target = lambda number: api.Target(kind="adhoc", connector_a="A", connector_b="B", cable="C", length_mm=1, factory_number=number)  # noqa: E731
    assert api._target_subject(target("")) == api._target_subject(target(None)) != api._target_subject(target("FRX.M.1"))


@pytest.mark.parametrize("kind, port, ends", [("monthly", "p1", [1, 0]), ("monthly", "p2", [0, 1]), ("weekly", "", [1, 1])])
def test_a_refused_phase_of_a_check_has_worn_its_own_port(env, kind, port, ends):  # noqa: F811
    """OPEN on a port, the calibration is over, «Измерить» refused: OPEN comes off for the ACM — one mating on that port, none on the
    other; the control standard stands between both."""
    calibrate(env)
    if kind == "weekly":
        with env["sessions"]() as session:
            row = session.scalar(select(VnaSessionRow))
            session.add(ProductionInstrumentFileRow(
                id=uuid4(), instrument_id=env["ids"]["standard"], kind="Прочее", file_name="ref.s2p", is_reference=True,
                content=env["stub"].sweep(row.snapshot["profile"]), uploaded_at=env["clock"].now, uploaded_by=row.operator_id))
            session.commit()
    control_heartbeat(env["agent"], version=KIT_AGENT)
    view = state(env)
    post(env, session_path(view, "/checks"), {"version": view["session"]["version"], "kind": kind})
    env["stub"].drive()

    def go_on(expect=200):
        view = state(env)
        check = view["session"]["checks"][0]
        return post(env, session_path(view, f"/checks/{check['id']}/next"), {"version": view["session"]["version"]}, expect)
    waiting = lambda: next(p for p in state(env)["session"]["checks"][0]["phases"] if p["status"] == "pending")  # noqa: E731
    while not waiting()["key"].endswith(port):
        env["stub"].connected = ("kit", next(s for s in KIT if s["type"] == waiting()["key"].split("_")[0].upper()))
        go_on()
        env["stub"].drive()
    start = _on_the_cables(env)
    _over(env)
    for _ in range(2):
        assert go_on(409)["detail"]["code"] == "calibration_expired"
    assert [now - count for now, count in zip(_on_the_cables(env), start)] == ends


@pytest.mark.parametrize("number", [None, "FRX.M.1"])
def test_an_own_assembly_without_a_number_is_another_one_at_every_press(env, monkeypatch, number):  # noqa: F811
    """A batch of like assemblies: the sweep of the first is lost, the second is screwed on. Only «Повторить» or a number says it is the
    same one; in doubt the ledger counts more."""
    monkeypatch.setattr(api, "_coax_refs", lambda _factory: (ADHOC_ROWS, (), ()))
    second_cable(env, False)
    own = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150, factory_number=number)
    calibrate(env)
    cable, start = env["ids"]["cable1"], matings(env, env["ids"]["cable1"])
    fail(env, "capture", HUNG, times=2)
    measure(env, state(env), own)
    env["stub"].drive()
    retry(env, state(env))   # the very same one, whatever it is called
    env["stub"].drive()
    heal(env)
    measure(env, state(env), own)
    env["stub"].drive()
    assert state(env)["session"]["items"][-1]["verdict"]["code"] == "pass"
    assert matings(env, cable) - start == (1 if number else 2)


@pytest.mark.parametrize("between", ["calibration", "another item", "ports", "a check"])
def test_what_takes_the_item_off_the_cables_ends_its_connection(env, between):  # noqa: F811
    calibrate(env)
    fail(env, "capture", HUNG, times=1)
    measure(env, state(env))
    env["stub"].drive()
    heal(env)
    view = state(env)
    version = {"version": view["session"]["version"]}
    if between == "calibration":
        post(env, session_path(view, "/steps/calibration"), version)
    elif between == "another item":
        measure(env, view, dict(kind="instrument", instrument_id=str(env["ids"]["standard"])))
    elif between == "a check":   # begun and given up before its first sweep: its measure was asked for
        with env["sessions"]() as session:
            row = session.scalar(select(VnaSessionRow))
            session.add(ProductionInstrumentFileRow(
                id=uuid4(), instrument_id=env["ids"]["standard"], kind="Прочее", file_name="ref.s2p", is_reference=True,
                content=env["stub"].sweep(row.snapshot["profile"]), uploaded_at=env["clock"].now, uploaded_by=row.operator_id))
            session.commit()
        post(env, session_path(view, "/checks"), {**version, "kind": "weekly"})
    else:
        post(env, session_path(view, "/ports"), {**version, "port1": None, "port2": None})
    env["stub"].drive()
    measure(env, state(env))
    env["stub"].drive()
    assert state(env)["session"]["items"][-1]["verdict"]["code"] == "pass" and matings(env, env["ids"]["dut"]) == 2 * 2


def test_a_sweep_the_judge_refused_leaves_the_item_on_the_cables(env):  # noqa: F811
    """It arrived unreadable, the calibration holds: the item is measured again as it stands — one connection."""
    calibrate(env)
    env["stub"].corrupt = 1
    measure(env, state(env))
    env["stub"].drive()
    view = state(env)
    assert view["session"]["items"][0]["refusal"] is not None and view["calibration"]["valid"]
    assert matings(env, env["ids"]["dut"]) == 2
    measure(env, view)
    env["stub"].drive()
    assert state(env)["session"]["items"][-1]["verdict"]["code"] == "pass" and matings(env, env["ids"]["dut"]) == 2


def test_a_sweep_closed_without_restoring_counts_its_connection(env):  # noqa: F811
    """«Закрыть без восстановления» straight after a hung sweep, without a stop before it."""
    view = calibrate(env)
    fail(env, "capture", HUNG, times=1)
    measure(env, view)
    env["stub"].drive()
    view = state(env)
    post(env, session_path(view, "/release-unrestored"), {"version": view["session"]["version"]})
    env["stub"].drive()
    assert state(env)["session"] is None and matings(env, env["ids"]["dut"]) == 2


def test_a_sweep_stopped_while_it_waits_to_go_out_again_counts_its_connection(env):  # noqa: F811
    """The agent had taken it and got no answer from ERP; the second copy is queued when «Прервать» is pressed."""
    view = calibrate(env)
    measure(env, view)
    stub = env["stub"]
    while (command := stub.poll())["op"] != "capture":
        assert stub.send(command).status_code == 200
    assert stub.send(command, dict(session_id=command["session_id"], expected_version=command["expected_version"],
                                   expected_step=command["expected_step"], error=TIMED_OUT)).status_code == 200
    view = state(env)
    assert view["session"]["command"]["state"] == "queued" and matings(env, env["ids"]["dut"]) == 0
    post(env, session_path(view, "/abort"), {"version": view["session"]["version"], "drop_calibration": True})
    stub.drive()
    assert state(env)["session"] is None and matings(env, env["ids"]["dut"]) == 2


@pytest.mark.parametrize("broken_at", ["record_batch", "_capture_entries"])
def test_a_stop_goes_through_when_the_counter_fails_and_the_audit_names_what_to_enter(env, monkeypatch, broken_at):  # noqa: F811
    view = calibrate(env)
    fail(env, "capture", HUNG, times=1)
    measure(env, view)
    env["stub"].drive()
    heal(env)

    def broken(*_args, **_kwargs):
        raise ValueError("счётчик сочленений недоступен")
    monkeypatch.setattr(f"app.workflows.vna_bench_api.{broken_at}", broken)
    view = state(env)
    post(env, session_path(view, "/abort"), {"version": view["session"]["version"], "drop_calibration": True})
    env["stub"].drive()
    assert state(env)["session"] is None and matings(env, env["ids"]["dut"]) == 0
    with env["sessions"]() as session:
        event = session.scalar(select(AuditEventRow).where(AuditEventRow.event_type == "production.vna_bench_matings_not_counted"))
        assert event.details["session_id"] == view["session"]["id"] and "недоступен" in event.details["error"]
        named = {(m["instrument_id"], m["end"], m["delta"]) for m in event.details["matings"]}
        if broken_at == "record_batch":
            assert named >= {(str(env["ids"]["dut"]), "A", 1), (str(env["ids"]["dut"]), "B", 1)}
        else:   # not even that could be told: the session and the connection are named
            assert not named and event.details["connection"]


def test_a_sweep_stopped_by_the_operator_counts_its_connection_once(env):  # noqa: F811
    """«Прервать» while S2VNA sweeps: the agent's answer is refused then, so the stop counts it. The stop itself fails and is
    pressed again: the same connection still."""
    view = calibrate(env)
    measure(env, view)
    stub = env["stub"]
    while (command := stub.poll())["op"] != "capture":
        assert stub.send(command).status_code == 200
    counted = matings(env, env["ids"]["cable1"])
    stop = lambda: post(env, session_path(state(env), "/abort"), {"version": state(env)["session"]["version"],  # noqa: E731
                                                                  "drop_calibration": True})
    stop()
    assert matings(env, env["ids"]["cable1"]) == counted + 1 and matings(env, env["ids"]["dut"]) == 2
    assert stub.send(command).status_code == 409
    fail(env, "restore", "ВАЦ: проверка чтением не совпала: восстановленное состояние и назначения набора", times=1)
    stub.drive()
    assert state(env)["session"]["state"] == "recovery_required"
    stop()
    stub.drive()
    assert state(env)["session"] is None and matings(env, env["ids"]["cable1"]) == counted + 1


def test_a_reading_that_refuses_an_item_does_not_lose_its_connection(env):  # noqa: F811
    """Another temperature: the sweep is dropped, a new calibration takes the item off the cables, it is screwed on again."""
    view = calibrate(env)
    env["stub"].temps = {"vna_c": [32.0, 32.5], "acm_c": None}
    measure(env, view)
    env["stub"].drive()
    view = state(env)
    assert not view["calibration"]["valid"] and matings(env, env["ids"]["dut"]) == 2
    env["stub"].temps = {"vna_c": [30.0, 30.5], "acm_c": 29.8}
    post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
    env["stub"].drive()
    measure(env, state(env))
    env["stub"].drive()
    assert state(env)["session"]["items"][-1]["verdict"]["code"] == "pass" and matings(env, env["ids"]["dut"]) == 2 * 2


def test_a_step_of_the_calibration_that_fails_counts_no_connection(env):  # noqa: F811
    """Nothing is connected in the flow yet: no sweep is ahead of the step."""
    post(env, "/sessions")
    env["stub"].drive()
    fail(env, "begin_calibration", NOT_SENT, times=3)
    view = state(env)
    post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
    env["stub"].drive()
    heal(env)
    view = state(env)
    post(env, session_path(view, "/abort"), {"version": view["session"]["version"]})
    env["stub"].drive()
    assert state(env)["session"] is None and matings(env, env["ids"]["cable1"]) == 0


def test_the_screen_of_an_item_only_looked_at_counts_no_connection(env):  # noqa: F811
    """Chosen, not measured: nobody has pressed «Измерить»."""
    view = calibrate(env)
    fail(env, "apply_screen", HUNG, times=1)
    preview(env, view)
    env["stub"].drive()
    heal(env)
    view = state(env)
    post(env, session_path(view, "/abort"), {"version": view["session"]["version"], "drop_calibration": True})
    env["stub"].drive()
    assert matings(env, env["ids"]["dut"]) == 0 and matings(env, env["ids"]["cable1"]) == 1   # the ACM of the calibration


def test_a_stop_before_the_sweep_began_counts_the_connection(env):  # noqa: F811
    view = calibrate(env)
    measure(env, view)
    stub = env["stub"]
    for op in ("device_status", "apply_screen"):
        command = stub.poll()
        assert command["op"] == op and stub.send(command).status_code == 200
    view = state(env)   # the sweep is queued, the agent has not taken it
    post(env, session_path(view, "/abort"), {"version": view["session"]["version"], "drop_calibration": True})
    stub.drive()
    assert state(env)["session"] is None and matings(env, env["ids"]["dut"]) == 2


# ---- stopping a calibrated session ----------------------------------------------------------------------------------------

def test_a_stop_that_costs_the_calibration_is_confirmed(env):  # noqa: F811
    view = calibrate(env)
    refused = post(env, session_path(view, "/abort"), {"version": view["session"]["version"]}, expect=409)["detail"]
    assert refused["code"] == "calibration_loss" and "будет стёрта" in refused["message"]
    assert view["calibration"]["calibrated_at"][11:16] in refused["message"] or "калибровка" in refused["message"].lower()
    assert state(env)["session"]["state"] == "ready" and state(env)["calibration"]["valid"]
    post(env, session_path(view, "/abort"), {"version": view["session"]["version"], "drop_calibration": True})
    env["stub"].drive()
    assert state(env)["session"] is None


def test_a_stop_without_a_valid_calibration_needs_no_confirmation(env):  # noqa: F811
    post(env, "/sessions")
    env["stub"].drive()
    view = state(env)
    post(env, session_path(view, "/abort"), {"version": view["session"]["version"]})
    env["stub"].drive()
    assert state(env)["session"] is None
    view = calibrate(env)
    env["clock"].now += timedelta(hours=4, minutes=1)   # expired: there is nothing to lose
    control_heartbeat(env["agent"])
    post(env, session_path(view, "/abort"), {"version": view["session"]["version"]})


# ---- the clock ----------------------------------------------------------------------------------------------------------

def test_a_calibration_finished_while_the_state_was_being_read_is_valid(env):  # noqa: F811
    """`calibrated_at` is the start of the request that completed it: a state read that began a moment earlier saw a
    negative age and called a fresh calibration invalid."""
    calibrate(env)
    with env["sessions"]() as session:
        row = session.scalar(select(VnaSessionRow))
        row.calibrated_at = env["clock"].now + timedelta(seconds=3)
        session.commit()
    assert state(env)["calibration"]["valid"]
    with env["sessions"]() as session:   # a clock set back by an hour is still refused
        row = session.get(VnaSessionRow, UUID(state(env)["session"]["id"]))
        row.calibrated_at = env["clock"].now + timedelta(hours=1)
        session.commit()
    assert not state(env)["calibration"]["valid"]


def test_the_stop_by_an_admin_is_still_journaled_once(env):  # noqa: F811
    view = calibrate(env)
    post(env, session_path(view, "/abort"), {"version": view["session"]["version"]}, expect=409)
    assert _events(env, "production.vna_bench_session_stopped_by_admin") == 0


# ---- what the instrument holds after a stop --------------------------------------------------------------------------------

@pytest.mark.parametrize("cleared", [True, False, None])
def test_the_stop_says_what_became_of_the_instruments_calibration(env, cleared):  # noqa: F811
    """`abort` never clears the active calibration and `restore` brings back the one of before the session: agent 2.16.0 reads
    it back when asked; an agent before that answers its constant, and both receipts are kept as they came."""
    view = calibrate(env)
    plain, asked = type(env["stub"]).answer, {}

    def answer(command):
        payload = plain(env["stub"], command)
        if command["op"] in ("abort", "restore"):
            asked[command["op"]] = command.get("read_back")
            if cleared is not True:
                payload["result"].update({"calibration_cleared": cleared} if command["op"] == "abort" else {"correction_active": True})
        else:
            assert "read_back" not in command
        return payload
    env["stub"].answer = answer
    post(env, session_path(view, "/abort"), {"version": view["session"]["version"], "drop_calibration": True})
    env["stub"].drive()
    assert state(env)["session"] is None and asked == {"abort": True, "restore": True}
    with env["sessions"]() as session:
        kept = {c.op: c.result for c in session.scalars(select(VnaCommandRow).where(VnaCommandRow.op.in_(("abort", "restore"))))}
    assert kept["abort"]["calibration_cleared"] is cleared
    assert kept["restore"] == ({"serial": kept["abort"]["serial"], "restored": True} if cleared is True
                               else {"serial": kept["abort"]["serial"], "restored": True, "correction_active": True})


def test_a_scanned_instrument_is_planned_and_measured_as_the_server_answered_it(env):  # noqa: F811
    """22.12.2026: «Сервер не принял запрос: поле «target.kit» — лишнее поле» on every СИ found by its number — the server
    refused the very field it had just answered."""
    view = calibrate(env)
    found = post(env, "/resolve", {"query": "СИ.035"})["candidates"][0]
    assert "kit" in found
    plan = post(env, session_path(view, "/plan"), {"target": found})
    assert plan["refusal"] is None
    measure(env, view, found)
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    assert item["verdict"]["code"] == "pass" and "kit" not in item["target"]
