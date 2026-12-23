"""A calibration lives its whole validity window, whatever happens to the session (owner, 22.12.2026: «так надо чтобы калибровка
сохранялась, а не затиралась») — `workflows/vna_kept_calibration.py`, switched off until the bench check and the change of the
СТО. The stub agent keeps «files» as agent 2.17.0 does: one per profile, found again only by their very hashes."""

from datetime import datetime, timedelta
from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy import select

from app.modules.production.infrastructure import ProductionInstrumentFileRow
from app.modules.production.vna_check_infrastructure import VnaCheckRow
from app.modules.production.vna_session_infrastructure import VnaBenchItemRow, VnaCommandRow, VnaSessionRow
from app.shared.clock import SHOP_TZ, as_utc
from app.workflows import vna_kept_calibration as keep
from tests.workflows.test_vna_bench_api import (TEMPS, _events, _legacy_border_item, calibrate, capture, connect_next,  # noqa: F401
                                                control_heartbeat, env, matings, measure, post, production_api, retry,
                                                session_path, state, straight_bench, tokens_api)
from tests.workflows.test_vna_bench_failures import HUNG, NOT_SENT, TIMED_OUT, commands, fail, heal

PART = "5" * 64
OWN = "what the session itself has written"   # `calibrated_part_hash` of #1598, untouched


@pytest.fixture()
def kept(env, monkeypatch):  # noqa: F811
    """The bench with the switch on, agent 2.17.0 and a calibrated part on record (`part`: what the next session will hold)."""
    monkeypatch.setenv(keep.SWITCH, "1")
    control_heartbeat(env["agent"], version=keep.AGENT)
    env["part"], find = PART, keep.find

    def found(uow, snapshot, **about):
        # `calibrated_part_hash` is written at the opening (#1598); most tests say what it is.
        if env["part"] != OWN:
            snapshot.pop(keep.PART, None)
        if env["part"] not in (None, OWN):
            snapshot[keep.PART] = env["part"]
        return find(uow, snapshot, **about)
    monkeypatch.setattr(keep, "find", found)
    stub, answer = env["stub"], type(env["stub"]).answer
    stub.files, stub.saved, stub.reload = {}, 0, {}

    def answers(command):
        payload, op, args = answer(stub, command), command["op"], command["args"]
        if "result" not in payload:
            return payload
        if op == "save_calibration" and (store := args.get("store")):
            stub.saved += 1
            stub.files[store["profile_hash"]] = {**{k: f"{stub.saved}{n}" * 32 for n, k in enumerate(
                ("state_sha256", "coefficients_sha256", "definition_hash"))}, "part_hash": store["part_hash"]}
            payload["result"]["stored"] = {k: v for k, v in stub.files[store["profile_hash"]].items() if k != "part_hash"}
        if op == "apply_profile" and (wanted := args.get("calibration")):
            held = stub.files.get(wanted["profile_hash"])
            good = held is not None and all(held[k] == wanted[k] for k in held)
            back = {k: wanted[k] for k in ("state_sha256", "coefficients_sha256", "definition_hash")}
            payload["result"]["calibration"] = {**back, **(dict(loaded=True, largest_difference=0.0) if good else dict(
                loaded=False, reason="файла калибровки нет на ПК ВАЦ" if held is None else "файл калибровки не тот, что приняла ERP")),
                **stub.reload}
            if payload["result"]["calibration"]["loaded"]:
                stub.lost_correction = ()
        return payload
    type(stub).kept_answer = staticmethod(answers)
    stub.answer = answers
    return env


def answering(env):  # noqa: F811
    """After `fail`/`heal`: the stub that keeps files again."""
    heal(env)
    env["stub"].answer = type(env["stub"]).kept_answer


def failing(env, op, error, times=None):  # noqa: F811
    plain = env["stub"].answer
    fail(env, op, error, times=times)
    refusing, left = env["stub"].answer, {"n": times}

    def answers(command):
        if command["op"] == op and left["n"] != 0:
            if left["n"] is not None:
                left["n"] -= 1
            return refusing(command)
        return plain(command)
    env["stub"].answer = answers


def stop(env, view):  # noqa: F811
    """«Прервать сеанс» as the screen sends it: nothing is lost, nothing to confirm."""
    post(env, session_path(view, "/abort"), {"version": view["session"]["version"]})
    env["stub"].drive()
    assert state(env)["session"] is None


def close(env, view):  # noqa: F811
    post(env, session_path(view, "/close"), {"version": view["session"]["version"]})
    env["stub"].drive()
    assert state(env)["session"] is None


def reopen(env, body=None):  # noqa: F811
    env["clock"].now += timedelta(seconds=30)   # two sessions never open in the same instant
    post(env, "/sessions", body)
    env["stub"].drive()
    return state(env)


def later(env, **delta):  # noqa: F811
    env["clock"].now += timedelta(**delta)
    control_heartbeat(env["agent"], version=keep.AGENT)


def recalibrate(env, view):  # noqa: F811
    post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
    env["stub"].drive()
    return state(env)


def moment(env, value):  # noqa: F811
    """An instant of the API: SQLite drops the zone of a stored moment, it was written in the clock's."""
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=env["clock"].now.tzinfo)


def row_of(env, view):  # noqa: F811
    with env["sessions"]() as session:
        return session.get(VnaSessionRow, UUID(view["session"]["id"]))


def ops_of(env, view):  # noqa: F811
    with env["sessions"]() as session:
        return [c.op for c in session.scalars(select(VnaCommandRow).where(VnaCommandRow.session_id == UUID(view["session"]["id"]))
                                              .order_by(VnaCommandRow.expected_version))]


def args_of(env, op):  # noqa: F811
    with env["sessions"]() as session:
        return [c.args for c in session.scalars(select(VnaCommandRow).where(VnaCommandRow.op == op)
                                                .order_by(VnaCommandRow.created_at, VnaCommandRow.expected_version))]


# ---- the owner's requirement ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("end", [stop, close])
def test_the_calibration_goes_on_in_the_next_session(kept, end):
    env = kept  # noqa: F811
    first = calibrate(env)
    calibrated_at, valid_until = first["calibration"]["calibrated_at"], moment(env, first["calibration"]["valid_until"])
    assert {k: moment(env, v) for k, v in first["calibration"]["kept"].items()} == dict(calibrated_at=moment(env, calibrated_at), valid_until=valid_until)
    assert "continued" not in first["calibration"]
    later(env, minutes=46)
    end(env, state(env))
    post(env, "/sessions")
    labels = []
    while (command := env["stub"].poll()) is not None:
        labels.append(state(env)["session"]["command"]["label"])
        assert env["stub"].send(command).status_code == 200
    view = state(env)
    assert labels[1:] == ["возврат сохранённой калибровки", "проверка сохранённой калибровки"]
    # Open and calibrated, nobody was asked, no ACM; the clock of the calibration itself — not four more hours.
    assert ops_of(env, view) == ["prepare", "apply_profile", "device_status"]
    assert view["session"]["state"] == "ready" and not view["session"]["error"] and view["session"]["failure"] is None
    assert view["calibration"]["valid"] and moment(env, view["calibration"]["valid_until"]) == valid_until
    assert moment(env, view["calibration"]["calibrated_at"]) == moment(env, calibrated_at)
    assert view["calibration"]["continued"] == dict(session_id=first["session"]["id"], operator=first["session"]["operator"])
    assert [(s["key"], s["status"]) for s in view["session"]["steps"]] == [("calibration", "passed")]
    # Form В.1 has a row of this session with today's temperatures and the number of that calibration.
    source, row = row_of(env, first), row_of(env, view)
    assert keep.continued(source) is None and keep.continued(row)["session_id"] == str(source.id)
    with env["sessions"]() as session:
        made, now = session.get(VnaCheckRow, source.calibration_check_id), session.get(VnaCheckRow, row.calibration_check_id)
        assert now.id != made.id and now.kind == "session" and now.passed and now.calibration_id == made.calibration_id != ""
        assert f"Продолжена калибровка АКМ сеанса {str(source.id)[:8]}" in now.note and first["session"]["operator"] in now.note
    assert _events(env, "production.vna_bench_calibration_continued") == 1
    # Every measurement made on it names the session it comes from: in its row and in the file on the СИ's card.
    measure(env, view)
    env["stub"].drive()
    assert state(env)["session"]["items"][0]["verdict"]["code"] == "pass"
    with env["sessions"]() as session:
        item = session.scalar(select(VnaBenchItemRow))
        assert item.result["calibration"]["continued_from"] == dict(session_id=str(source.id), check_id=str(made.id))
        file = session.scalar(select(ProductionInstrumentFileRow).where(ProductionInstrumentFileRow.instrument_id == env["ids"]["dut"]))
        assert f"Calibration continued from session {source.id}, journal {made.id}" in bytes(file.content).decode()


def test_it_goes_on_from_session_to_session_until_its_time_is_over(kept):
    env = kept  # noqa: F811
    first = calibrate(env)
    for _ in range(2):
        later(env, minutes=90)
        stop(env, state(env))
        view = reopen(env)
        assert moment(env, view["calibration"]["valid_until"]) == moment(env, first["calibration"]["valid_until"])
        assert view["calibration"]["continued"]["session_id"] == first["session"]["id"]
    assert args_of(env, "apply_profile")[1]["calibration"] == args_of(env, "apply_profile")[2]["calibration"]
    later(env, minutes=61)   # 4 h 1 min: over in the middle of the session, and nothing to explain in the next one
    view = state(env)
    assert not view["calibration"]["valid"] and "kept" not in view["calibration"] and "4 часов" in view["calibration"]["reason"]
    close(env, view)
    view = reopen(env)
    assert ops_of(env, view) == ["prepare", "apply_profile"] and "not_continued" not in view["calibration"]
    # Its own calibration afterwards: the mark is gone.
    view = recalibrate(env, view)
    assert view["calibration"]["valid"] and view["calibration"]["kept"] and "continued" not in view["calibration"]
    assert keep.continued(row_of(env, view)) is None


@pytest.mark.parametrize("made, opened, goes_on", [
    # 28.03.2027, 02:00 → 03:00: from 23:00 to 03:30 the wall clock counts four hours and a half, one more than have passed.
    ((2027, 3, 27, 23, 0), (2027, 3, 28, 3, 30), True), ((2027, 3, 27, 22, 20), (2027, 3, 28, 3, 30), False),
    # 31.10.2027, 03:00 → 02:00: half past two for the second time — from 23:20 the wall clock counts 3 h 10 min of 4 h 10 min.
    ((2027, 10, 31, 0, 0), (2027, 10, 31, 2, 30), True), ((2027, 10, 30, 23, 20), (2027, 10, 31, 2, 30), False)],
    ids=["spring, 3 h 30", "spring, 4 h 10", "autumn, 3 h 30", "autumn, 4 h 10"])
def test_four_hours_are_real_hours_on_the_nights_the_clock_is_changed(kept, made, opened, goes_on):
    env = kept
    close(env, calibrate(env))
    made, now = datetime(*made, tzinfo=SHOP_TZ), datetime(*opened, tzinfo=SHOP_TZ, fold=1)   # the second pass; in spring there is one
    with env["sessions"]() as session:
        row = session.scalar(select(VnaSessionRow))
        snapshot = {k: v for k, v in row.snapshot.items() if k != keep.KEY}
        row.updated_at, row.snapshot = made, {**snapshot, keep.KEY: {**row.snapshot[keep.KEY], "calibrated_at": as_utc(made).isoformat()}}
        session.commit()
        found = keep.find(SimpleNamespace(session=session), snapshot, instrument_id=row.instrument_id, serial=row.instrument_serial,
                          machine_id=row.machine_id, now=now)
    assert (found is not None and found["continued"]) == goes_on


def test_a_calibration_of_each_profile_is_kept_on_its_own(kept):
    env = kept  # noqa: F811
    first = calibrate(env)
    close(env, state(env))
    fine = reopen(env, {"step_mhz": 5.0})
    assert not fine["calibration"]["valid"] and fine["calibration"]["not_continued"]["reason"] == "она сделана на другой сетке частот"
    fine = recalibrate(env, fine)
    assert fine["calibration"]["valid"] and len(env["stub"].files) == 2
    close(env, fine)
    assert reopen(env)["calibration"]["continued"]["session_id"] == first["session"]["id"]
    close(env, state(env))
    assert reopen(env, {"step_mhz": 5.0})["calibration"]["continued"]["session_id"] == fine["session"]["id"]


@pytest.mark.parametrize("between", ["cable", "temperature", "nothing"])
def test_what_happened_in_between_on_another_grid_counts(kept, between):
    """The parts and the temperature are the same again, but the cable was off, or the VNA was hotter: another connection,
    another state (СТО п. 11.5.1). ERP saw it in the session between."""
    env = kept  # noqa: F811
    first = calibrate(env)
    close(env, state(env))
    if between == "cable":
        env["part"] = "6" * 64
    if between == "temperature":
        env["stub"].temps = {"vna_c": [33.0, 33.5], "acm_c": 31.0}
    fine = recalibrate(env, reopen(env, {"step_mhz": 5.0}))
    assert fine["calibration"]["valid"]
    close(env, fine)
    env["part"], env["stub"].temps = PART, dict(TEMPS)
    view = reopen(env)
    if between == "nothing":
        assert view["calibration"]["continued"]["session_id"] == first["session"]["id"]
        return
    assert ops_of(env, view) == ["prepare", "apply_profile"]
    assert {"cable": "сменяли кабель", "temperature": "температура ВАЦ уходила"}[between] in view["calibration"]["not_continued"]["reason"]


# ---- switched off ----------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("switch", [None, "", "0", "true", "check"])
def test_switched_off_nothing_differs(kept, monkeypatch, switch):
    env = kept  # noqa: F811
    monkeypatch.setenv(keep.SWITCH, switch) if switch is not None else monkeypatch.delenv(keep.SWITCH)
    first = calibrate(env)
    assert [set(a) for a in args_of(env, "save_calibration")] == [{"method", "traces"}]
    assert set(first["calibration"]) == {"valid", "calibrated_at", "valid_until", "reason", "temperatures"}
    with env["sessions"]() as session:
        saved = session.scalar(select(VnaCommandRow).where(VnaCommandRow.op == "save_calibration"))
        assert set(saved.result) == {"serial", "method", "correction"}
    assert keep.KEY not in row_of(env, first).snapshot
    measure(env, first)
    env["stub"].drive()
    with env["sessions"]() as session:
        assert set(session.scalar(select(VnaBenchItemRow)).result["calibration"]) == {"check_id", "calibrated_at", "load_check"}
    view = state(env)
    body = {"version": view["session"]["version"]}
    assert post(env, session_path(view, "/abort"), body, expect=409)["detail"]["code"] == "calibration_loss"
    post(env, session_path(view, "/abort"), {**body, "drop_calibration": True})
    env["stub"].drive()
    view = reopen(env)
    assert ops_of(env, view) == ["prepare", "apply_profile"] and not view["calibration"]["valid"]
    assert [set(a) for a in args_of(env, "apply_profile")] == [{"profile"}] * 2


def test_switching_it_off_promises_nothing_any_more_and_keeps_the_marks(kept, monkeypatch):
    env = kept  # noqa: F811
    stop(env, calibrate(env))
    view = reopen(env)
    monkeypatch.setenv(keep.SWITCH, "0")
    seen = state(env)
    assert seen["calibration"]["valid"] and not {"kept", "continued"} & set(seen["calibration"])
    measure(env, seen)   # the calibration of this session is what it is: the measurement says so
    env["stub"].drive()
    with env["sessions"]() as session:
        assert "continued_from" in session.scalar(select(VnaBenchItemRow)).result["calibration"]
    view = state(env)
    assert post(env, session_path(view, "/abort"), {"version": view["session"]["version"]}, expect=409)["detail"]["code"] == "calibration_loss"


# ---- anything it depends on has changed --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("change, reason", [
    ("part", "с тех пор сменили кабель или постоянный переход порта"), ("acm", "с тех пор в карточке стенда сменили АКМ"),
    ("pc", "она лежит на другом ПК или сделана на другом приборе"), ("gone", "файла калибровки нет на ПК ВАЦ"),
    ("replaced", "файл калибровки не тот, что приняла ERP"), ("difference", "агент ПК ВАЦ её не вернул"),
    ("correction", "«Кор»"), ("temperature", "Температура ВАЦ ушла"), ("unread", "не прочитана")],
    ids=["part", "acm", "pc", "gone", "replaced", "difference", "correction", "temperature", "unread"])
def test_a_calibration_that_no_longer_fits_is_not_continued_and_says_why(kept, change, reason):
    env = kept  # noqa: F811
    first, stub = calibrate(env), env["stub"]
    stop(env, state(env))
    with env["sessions"]() as session:
        source = session.get(VnaSessionRow, UUID(first["session"]["id"]))
        if change == "acm":
            source.snapshot = {**source.snapshot, "acm": {**source.snapshot["acm"], "serial": "OTHER"}}
        if change == "pc":
            source.machine_id = "pc-9"
        session.commit()
    if change == "part":
        env["part"] = "6" * 64
    if change == "gone":
        stub.files.clear()
    if change == "replaced":
        next(iter(stub.files.values()))["state_sha256"] = "f" * 64
    if change == "difference":   # the agent says «loaded», the numbers do not: ERP does not take its word
        stub.reload = dict(largest_difference=0.02)
    if change == "correction":
        plain = stub.answer
        stub.answer = lambda command: (setattr(stub, "lost_correction", ("S22",)) if command["op"] == "device_status" else None,
                                       plain(command))[1]
    if change == "temperature":
        stub.temps = {"vna_c": [31.4, 30.5], "acm_c": None}
    if change == "unread":
        stub.temps = {"vna_c": [None, None], "acm_c": None}
    view = reopen(env)
    assert view["session"]["state"] == "ready" and not view["session"]["error"] and not view["calibration"]["valid"]
    said = view["calibration"]["not_continued"]
    assert reason in said["reason"] and moment(env, said["calibrated_at"]) == moment(env, first["calibration"]["calibrated_at"])
    assert _events(env, "production.vna_bench_calibration_continued") == 0
    # Refused once, it is not tried again — even when what it was refused for has come back.
    env["part"], stub.temps, stub.reload, stub.lost_correction = PART, dict(TEMPS), {}, ()
    answering(env)
    close(env, view)
    view = reopen(env)
    assert ops_of(env, view) == ["prepare", "apply_profile"] and reason in view["calibration"]["not_continued"]["reason"]
    # …and an ordinary calibration works, and is kept again.
    view = recalibrate(env, view)
    assert view["calibration"]["valid"] and "not_continued" not in view["calibration"] and view["calibration"]["kept"]
    stop(env, view)
    assert reopen(env)["calibration"]["continued"]["session_id"] == view["session"]["id"]


def test_the_part_the_session_itself_writes_decides(kept):
    """No stand-in: the hash of #1598. The same cables — the calibration goes on; an adapter put on them for good — it does not."""
    from tests.workflows.test_vna_bench_api_more import _port_adapters
    env = kept  # noqa: F811
    env["part"] = OWN
    calibrate(env)
    close(env, state(env))
    view = reopen(env)
    assert view["calibration"]["valid"] and row_of(env, view).snapshot[keep.KEY]["continued"]
    close(env, view)
    _port_adapters(env)
    view = reopen(env)
    assert not view["calibration"]["valid"] and "continued" not in (row_of(env, view).snapshot.get(keep.KEY) or {})


def test_a_session_that_does_not_know_its_calibrated_part_never_continues(kept):
    """The calibration was kept; the session that opens now has no `calibrated_part_hash` — as with a server before #1598."""
    env = kept  # noqa: F811
    stop(env, calibrate(env))
    env["part"] = ""
    view = reopen(env)
    assert ops_of(env, view) == ["prepare", "apply_profile"] and not {"kept", "not_continued"} & set(view["calibration"])


@pytest.mark.parametrize("case", ["no hash then", "old agent", "not stored", "newer not stored"])
def test_nothing_on_record_is_never_continued(kept, monkeypatch, case):
    """A session opened before the calibrated part was recorded, an agent that keeps nothing, a file that was not written."""
    env, stub = kept, kept["stub"]  # noqa: F811
    if case == "no hash then":
        env["part"] = ""
    if case == "old agent":
        control_heartbeat(env["agent"], version="2.16.0")
    plain = stub.answer

    def unstored(command):
        payload = plain(command)
        if command["op"] == "save_calibration" and "result" in payload:
            payload["result"].pop("stored", None)
            payload["result"]["store_warning"] = "файл калибровки не записан"
        return payload
    if case == "not stored":
        stub.answer = unstored
    view = calibrate(env)
    if case == "newer not stored":   # the file on the PC is of the calibration before: not the one this stand holds now
        stub.answer = unstored
        view = recalibrate(env, view)
    assert view["calibration"]["valid"] and "kept" not in view["calibration"]
    asked = [a.get("store") for a in args_of(env, "save_calibration")]
    assert (asked == [None]) == (case in ("no hash then", "old agent"))
    body = {"version": view["session"]["version"]}   # nothing is kept: the stop costs the calibration and says so
    assert post(env, session_path(view, "/abort"), body, expect=409)["detail"]["code"] == "calibration_loss"
    post(env, session_path(view, "/abort"), {**body, "drop_calibration": True})
    stub.drive()
    env["part"] = PART
    control_heartbeat(env["agent"], version=keep.AGENT)
    view = reopen(env)
    assert ops_of(env, view) == ["prepare", "apply_profile"] and not view["calibration"]["valid"]
    assert "not_continued" not in view["calibration"]


# ---- on the way back ---------------------------------------------------------------------------------------------------------------

def test_a_load_that_hung_s2vna_is_not_tried_again(kept):
    """The one thing left is the stop; a next session that loaded the same file would hang the same way."""
    env = kept  # noqa: F811
    stop(env, calibrate(env))
    failing(env, "apply_profile", HUNG.replace("apply_screen", "apply_profile"), times=1)
    view = reopen(env)
    assert view["session"]["state"] == "recovery_required" and view["session"]["can_retry"] is False
    answering(env)
    stop(env, view)
    view = reopen(env)
    assert ops_of(env, view) == ["prepare", "apply_profile"] and args_of(env, "apply_profile")[-1].keys() == {"profile"}
    assert view["calibration"]["not_continued"]["reason"] == "прибор не принял её обратно в прошлом сеансе"
    assert recalibrate(env, view)["calibration"]["valid"]


def test_a_session_that_never_reached_the_instrument_costs_nothing(kept):
    """22.12.2026, 10:19: the first command of the new session timed out. The next one goes on with the calibration."""
    env = kept  # noqa: F811
    first = calibrate(env)
    stop(env, state(env))
    failing(env, "prepare", TIMED_OUT)
    assert reopen(env)["session"] is None   # nothing was saved, nothing touched: the session is over by itself
    answering(env)
    failing(env, "apply_profile", TIMED_OUT, times=2)   # and an unsent load goes out again by itself
    view = reopen(env)
    assert view["calibration"]["valid"] and view["calibration"]["continued"]["session_id"] == first["session"]["id"]


def test_a_profile_refused_in_words_goes_on_without_the_calibration(kept):
    env = kept  # noqa: F811
    stop(env, calibrate(env))
    failing(env, "apply_profile", "ВАЦ: Call was rejected by callee. (Exception from HRESULT: 0x80010001)", times=1)
    view = reopen(env)
    assert ops_of(env, view) == ["prepare", "apply_profile", "apply_profile"] and view["session"]["state"] == "ready"
    assert not view["calibration"]["valid"] and view["calibration"]["not_continued"]["reason"]
    assert recalibrate(env, view)["calibration"]["valid"]


def test_s2vna_not_ready_says_nothing_about_the_calibration(kept):
    env, stub = kept, kept["stub"]  # noqa: F811
    view = calibrate(env)
    plain = stub.answer

    def busy(command):
        payload = plain(command)
        if command["op"] == "device_status" and "result" in payload:
            payload["result"]["ready"] = False
        return payload
    stub.answer = busy
    measure(env, view)
    stub.drive()
    view = state(env)
    assert view["calibration"]["valid"] and "не готов" in view["session"]["items"][0]["refusal"]["message"]
    stop(env, view)
    view = reopen(env)   # not accepted, not refused either
    assert not view["calibration"]["valid"] and "не готов" in view["session"]["failure"]["text"]
    answering(env)
    close(env, view)
    assert reopen(env)["calibration"]["continued"]


def test_a_hung_step_does_not_make_the_operator_fear_for_a_kept_calibration(kept):
    env = kept  # noqa: F811
    view = calibrate(env)
    failing(env, "device_status", HUNG.replace("apply_screen", "device_status"), times=1)
    measure(env, view)
    env["stub"].drive()
    text = state(env)["session"]["failure"]["text"]
    assert text.endswith("Нажмите «Повторить». Калибровка сохранится.") and "если она цела" not in text


# ---- in the same session -------------------------------------------------------------------------------------------------------------

def test_a_recalibration_that_fails_half_way_brings_the_calibration_back(kept):
    """`begin_calibration` took it off the instrument, the ACM then refused: before, a valid calibration was gone."""
    env = kept  # noqa: F811
    view = calibrate(env)
    row = row_of(env, view)
    failing(env, "acm_calibrate", "ВАЦ: ACM Auto-Orientation Error", times=1)
    view = recalibrate(env, view)
    assert view["calibration"]["valid"] and view["session"]["state"] == "ready"
    assert view["calibration"]["calibrated_at"] and "continued" not in view["calibration"]
    text = view["session"]["failure"]["text"]
    assert text.startswith("Новая калибровка не выполнена: АКМ не определил") and "Прежняя калибровка возвращена" in text
    assert [(s["key"], s["status"]) for s in view["session"]["steps"]] == [("calibration", "passed")]
    assert row_of(env, view).calibration_check_id == row.calibration_check_id   # the same session: no second journal row
    assert _events(env, "production.vna_bench_calibration_continued") == 0
    measure(env, view)
    env["stub"].drive()
    view = state(env)
    assert view["session"]["items"][0]["verdict"]["code"] == "pass" and view["session"]["failure"] is None


def test_a_calibration_s2vna_has_lost_comes_back_and_the_item_is_measured_at_once(kept):
    """S2VNA was restarted between two items: its memory is empty, the file is not. «Измерить» takes a few seconds longer; the
    item has been on the cables since the click — one connection."""
    env = kept  # noqa: F811
    view = calibrate(env)
    env["stub"].lost_correction = ("S11", "S21", "S12", "S22")
    measure(env, view)
    env["stub"].drive()
    view = state(env)
    assert ops_of(env, view)[-5:] == ["device_status", "apply_profile", "device_status", "apply_screen", "capture"]
    assert view["calibration"]["valid"] and view["session"]["state"] == "ready" and view["session"]["failure"] is None
    assert view["session"]["items"][0]["verdict"]["code"] == "pass" and matings(env, env["ids"]["dut"]) == 2


def test_the_return_that_never_left_is_repeated_for_its_own_item_only(kept):
    """«Кор» is lost, the return of the calibration did not reach the VNA: «Повторить» names the item whose sweep is ahead."""
    env = kept  # noqa: F811
    view = calibrate(env)
    env["stub"].lost_correction = ("S11", "S21", "S12", "S22")
    failing(env, "apply_profile", NOT_SENT, times=3)
    measure(env, view)
    env["stub"].drive()
    view = state(env)
    assert view["session"]["state"] == "recovery_required" and view["session"]["can_retry"]
    assert view["session"]["failure"]["name"] == "СИ.035" and matings(env, env["ids"]["dut"]) == 0
    other = dict(kind="instrument", instrument_id=str(env["ids"]["standard"]))
    assert retry(env, view, 409, target=other)["detail"]["code"] == "other_target"
    retry(env, view)
    env["stub"].drive()
    view = state(env)
    assert view["session"]["items"][0]["verdict"]["code"] == "pass" and view["calibration"]["valid"]
    assert matings(env, env["ids"]["dut"]) == 2


@pytest.mark.parametrize("then", ["gone", "stop"])
def test_an_item_whose_calibration_does_not_come_back_was_connected_once(kept, then):
    env = kept  # noqa: F811
    view = calibrate(env)
    env["stub"].lost_correction = ("S11", "S21", "S12", "S22")
    if then == "gone":
        env["stub"].files.clear()
    measure(env, view)
    if then == "stop":   # while the calibration is on its way back
        env["stub"].send(env["stub"].poll())
        assert state(env)["session"]["command"]["label"] == "возврат сохранённой калибровки"
        stop(env, state(env))
    else:
        env["stub"].drive()
        view = state(env)
        assert view["session"]["state"] == "ready" and "нет на ПК" in view["calibration"]["not_continued"]["reason"]
    assert matings(env, env["ids"]["dut"]) == 2


def test_a_series_whose_calibration_comes_back_sweeps_on_its_own_screen(kept):
    """An old series on the border: its next connection counted on the screen that was there; the profile took it off."""
    env = kept  # noqa: F811
    view = calibrate(env)
    env["stub"].dut_vswr = 1.065
    measure(env, view)
    env["stub"].drive()
    _legacy_border_item(env)
    env["stub"].lost_correction = ("S11", "S21", "S12", "S22")
    connections = connect_next(env, state(env)["session"]["items"][0])["connections"]
    assert ops_of(env, state(env))[-5:] == ["device_status", "apply_profile", "device_status", "apply_screen", "capture"]
    assert [c["status"] for c in connections][:2] == ["passed", "passed"]


def test_a_calibration_over_by_temperature_is_over_for_good(kept):
    env = kept  # noqa: F811
    view = calibrate(env)
    env["stub"].temps = {"vna_c": [31.5, 30.5], "acm_c": None}
    measure(env, view)
    env["stub"].drive()
    view = state(env)
    assert not view["calibration"]["valid"] and "Температура ВАЦ ушла" in view["calibration"]["not_continued"]["reason"]
    env["stub"].temps = dict(TEMPS)
    stop(env, view)
    view = reopen(env)
    assert ops_of(env, view) == ["prepare", "apply_profile"] and not view["calibration"]["valid"]
    assert commands(env, "acm_calibrate") == [("acm_calibrate", "done")]
