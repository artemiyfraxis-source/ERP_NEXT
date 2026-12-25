"""Whatever door the sweep of an item comes through — «Измерить», the next connection of a series, «Повторить», an answer that was on its way
already — one function writes it down (`vna_bench_api._record_item`), and that function asks what may stand between the cables. So here
every door is tried with the piece of a check on the cables, each way it may have got there, each kind of item: nothing of it is
recorded. Then once more with the doors left open: the recorder alone holds. The stub agent answers for the instrument."""

import ast
import re
from datetime import timedelta
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError

import app as erp
from app.modules.production import vna_bench as bench
from app.modules.production.infrastructure import ProductionInstrumentFileRow, ProductionVswrMeasurementRow
from app.modules.production.rf_kit_characterization_infrastructure import RfStandardCharacterizationRow
from app.modules.production.vna_session_infrastructure import VnaBenchItemRow, VnaSessionRepository, VnaSessionRow
from app.modules.production.vna_sessions import SessionConflict
from app.modules.warehouse.label_jobs import LabelJobRow
from app.shared.persistence import AuditEventRow
from app.workflows import vna_bench_api
from app.workflows import vna_bench_checks as checks
from tests.workflows import test_kit_characterization_bench as of_a_kit
from tests.workflows.test_vna_bench_api import (calibrate_from_waiting, capture, control_heartbeat, env, matings, measure, post,  # noqa: F401
                                                production_api, retry, session_path, state, taken_off, tokens_api)
from tests.workflows.test_vna_bench_failures import HUNG, NOT_SENT, fail, heal
from tests.workflows.test_vna_check_guard import ITEMS, answers, begin_check, first_press, line, press, refusal, stand, to_take_off  # noqa: F401
from tests.workflows.test_vna_control_api import CHANGED_BEFORE, connector, later, weekly  # noqa: F401
from tests.workflows.test_kit_characterization_bench import bench_env, env as kit_env  # noqa: F401

WAYS = ("accepted", "lost", "refused")   # what became of «Измерить» of the check: its connection taken, its sweep lost, the request refused
SAID = refusal("ВО.009")   # by a door, before the sweep; and by the recorder, of a sweep that was made:
DROPPED = {"code": "check_piece", "message": "Замер не записан: на кабелях мог стоять ВО.009 (проверка ВАЦ)"}
RECORDED = ("production.instrument_file_uploaded", "production.vswr_recorded", "production.vna_bench_remeasure")
TIMES = {HUNG: 1, NOT_SENT: 3}   # answers in a row that lose a sweep for good: a command that never left ERP gives out twice more by itself


def written(env) -> dict:  # noqa: F811
    """Everything a recorded measurement of an item leaves behind: its row, the record of a КБ, a file on a card, the piece of a kit, a
    label for the printer, their events."""
    with env["sessions"]() as session:
        def count(table, *where):
            return session.scalar(select(func.count()).select_from(table).where(*where))
        kits = [row.snapshot.get("characterization") or {} for row in session.scalars(select(VnaSessionRow))]
        return dict(rows=count(VnaBenchItemRow, VnaBenchItemRow.kind.in_(vna_bench_api.MEASURING)), attempts=count(ProductionVswrMeasurementRow),
                    files=count(ProductionInstrumentFileRow), labels=count(LabelJobRow), pieces=sum(len(one.get("captures") or ()) for one in kits),
                    events=count(AuditEventRow, AuditEventRow.event_type.in_(RECORDED)))


def dropped(env) -> list[str]:  # noqa: F811
    """What the audit says of the sweeps nothing was recorded of."""
    with env["sessions"]() as session:
        return [one.details["reason"] for one in session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == "production.vna_bench_capture_refused").order_by(AuditEventRow.occurred_at))]


def press_check(env, way):  # noqa: F811
    """ВО.009 is connected and «Измерить» of the weekly check pressed."""
    first_press(env, "denied" if way == "refused" else way)


def lose(env, target, error=HUNG):  # noqa: F811
    """The sweep of the item is lost; what the window shows then."""
    fail(env, "capture", error, times=TIMES[error])
    measure(env, state(env), target)
    env["stub"].drive()
    heal(env)
    view = state(env)
    assert view["session"]["can_retry"] and view["session"]["failure"]["target"]
    return view


def hold_the_sweep(env) -> dict:  # noqa: F811
    """The agent goes on up to the sweep and keeps its answer: the instrument is sweeping."""
    while (command := env["stub"].poll())["op"] != "capture":
        assert env["stub"].send(command).status_code == 200
    return command


def worn(env, name) -> int:  # noqa: F811
    """How many times both ends of this СИ were mated, by the ledger."""
    return matings(env, UUID(env["items"][name]["instrument_id"]))


def ask(env, path, body, expect=200):  # noqa: F811
    view = state(env)
    return post(env, session_path(view, path), {"version": view["session"]["version"], **body}, expect)


def on_the_border(env) -> dict[str, str]:  # noqa: F811
    """Each item was measured before and left «на границе», as till 04.12.2026: it has a next connection."""
    for target in env["items"].values():
        measure(env, state(env), target)
        env["stub"].drive()
    with env["sessions"]() as session:
        for row in session.scalars(select(VnaBenchItemRow)):
            row.verdict = "border"
        session.commit()
    return dict(zip(ITEMS, (one["id"] for one in state(env)["session"]["items"])))


def go_through(env, door, name, runs, expect=200):  # noqa: F811
    if door == "items":
        return measure(env, state(env), env["items"][name], expect)
    return ask(env, f"/items/{runs[name]}/connections", {}, expect)


# ---- every door, with the piece of a check on the cables ------------------------------------------------------------------

@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("door", ["items", "connections"])
def test_a_door_does_not_let_an_item_through(stand, door, way):  # noqa: F811
    runs = on_the_border(stand) if door == "connections" else {}
    begin_check(stand, "weekly")
    press_check(stand, way)
    before = written(stand)
    for name in ITEMS:
        assert go_through(stand, door, name, runs, 409)["detail"] == SAID, name
    assert written(stand) == before and to_take_off(stand) == line("ВО.009")


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("door", ["items", "connections"])
def test_with_the_doors_open_the_recorder_alone_lets_nothing_through(stand, monkeypatch, door, way):  # noqa: F811
    """The sweep is made — and not written down: no row, no record of a КБ, no file on a card, no label. Its file stays with its command,
    the audit says why, the window says it of the item."""
    monkeypatch.setattr(checks, "refuse_a_piece", lambda *_args: None)
    runs = on_the_border(stand) if door == "connections" else {}
    begin_check(stand, "weekly")
    press_check(stand, way)
    before = written(stand)
    for number, name in enumerate(ITEMS, start=1):
        go_through(stand, door, name, runs)
        stand["stub"].drive()
        view = state(stand)
        assert written(stand) == before and dropped(stand) == [DROPPED["message"]] * number, name
        assert (view["session"]["state"], view["session"]["error"], view["calibration"]["valid"]) == ("ready", DROPPED["message"], True), name
        if door == "items":
            assert view["session"]["items"][-1]["refusal"] == DROPPED and not view["session"]["items"][-1]["verdict"], name


@pytest.mark.parametrize("way", WAYS)
def test_a_lost_sweep_is_not_repeated(stand, monkeypatch, way):  # noqa: F811
    """«Повторить: СИ…» asked for by itself, past every window. A press the server has taken leaves nothing to repeat, a lost one is what is
    to be repeated then; a refused one leaves the lost sweep of the item where it was."""
    begin_check(stand, "weekly")
    for name, target in stand["items"].items():
        shown = lose(stand, target)["session"]["failure"]
        press_check(stand, way)
        before, item = written(stand), dict(target=shown["target"], chain_token=shown["chain_token"], check_id=None, mode=None)
        code = {"accepted": "stale", "lost": "other_target", "refused": "check_piece"}[way]
        assert retry(stand, state(stand), 409, **item)["detail"]["code"] == code, name
        if way == "refused":   # and with this door open too
            with monkeypatch.context() as patch:
                patch.setattr(checks, "refuse_a_piece", lambda *_args: None)
                retry(stand, state(stand), **item)
            stand["stub"].drive()
            assert dropped(stand)[-1] == state(stand)["session"]["error"] == DROPPED["message"], name
        assert written(stand) == before and to_take_off(stand) == line("ВО.009"), name
        taken_off(stand)
        begin_check(stand, "weekly")


@pytest.mark.parametrize("way", WAYS)
def test_an_answer_that_was_on_its_way_is_not_recorded(stand, way):  # noqa: F811
    """The item is being swept. The check is pressed over it and refused: the answer comes, and nothing is recorded. Or the answer does not
    come in time, the session goes on with the check — and then it comes: that command is over."""
    begin_check(stand, "weekly")
    for name, target in stand["items"].items():
        measure(stand, state(stand), target)
        sweep, before = hold_the_sweep(stand), written(stand)
        if way == "refused":
            view = state(stand)
            said = post(stand, session_path(view, f"/checks/{view['session']['checks'][-1]['id']}/next"), {"version": view["session"]["version"]}, 409)
            assert said["detail"]["code"] == "device_busy", name
            assert stand["stub"].send(sweep).status_code == 200
            assert state(stand)["session"]["items"][-1]["refusal"] == DROPPED and dropped(stand)[-1] == DROPPED["message"], name
        else:
            stand["clock"].now += timedelta(minutes=10)
            control_heartbeat(stand["agent"], version=checks.KIT_AGENT)
            assert state(stand)["session"]["state"] == "recovery_required"
            press_check(stand, way)
            assert stand["stub"].send(sweep).status_code == 409, name
        assert written(stand) == before and to_take_off(stand) == line("ВО.009"), name
        taken_off(stand)
        begin_check(stand, "weekly")


@pytest.mark.parametrize("way", WAYS)
def test_a_piece_of_a_characterized_kit_neither(kit_env, monkeypatch, way):  # noqa: F811
    """«Характеристика мер» has no checks of its own: one is put there by hand, with what its press leaves in each case."""
    view, fa = of_a_kit.open_kit_session(kit_env), str(kit_env["ids"]["fa"])
    with kit_env["sessions"]() as session:
        row = session.scalars(select(VnaSessionRow).order_by(VnaSessionRow.created_at.desc())).first()
        run, calibration = bench.run("control_standard", number="ВО.009"), str(row.calibration_check_id)
        step = {**bench.step("device_status", item=run), **({"left": "unknown"} if way == "lost" else {})}
        row.steps = [*row.steps, step if way == "refused" else {**step, checks.PRESSED: calibration}]
        row.step = len(row.steps)
        row.snapshot = {**row.snapshot, checks.PRESS: dict(id="1", step=row.step - 1, run_id=run["run_id"], kind=run["kind"], piece="ВО.009")}
        session.commit()
    before = written(kit_env)
    assert ask(kit_env, "/characterization/captures", {"fixture_id": fa}, 409)["detail"] == SAID
    with monkeypatch.context() as patch:
        patch.setattr(checks, "refuse_a_piece", lambda *_args: None)
        view = of_a_kit.sweep(kit_env, state(kit_env), of_a_kit.fixture_networks()["fa"], {"fixture_id": fa})
    assert written(kit_env) == before and dropped(kit_env) == [view["session"]["error"]] == [DROPPED["message"]]
    taken_off(kit_env)
    view = of_a_kit.sweep(kit_env, state(kit_env), of_a_kit.fixture_networks()["fa"], {"fixture_id": fa})
    assert written(kit_env) == {**before, "pieces": before["pieces"] + 1} and view["session"]["characterization"]["fixtures"][0]["bands"]["low"]["current"]


# ---- the two ways of 24.12.2026, step by step -----------------------------------------------------------------------------

@pytest.mark.parametrize("refused", ["other_planes", "stale"])
def test_the_control_adapter_of_a_refused_press_is_not_repeated_as_the_lost_item(stand, refused):  # noqa: F811
    """The weekly check is begun, nothing pressed. The sweep of a СИ is lost. ВО.009 goes on the cables, «Измерить» of the check is refused —
    and the lost step of the СИ is still there: «Повторить» would measure ВО.009, judge it and write it into the card of the СИ."""
    begin_check(stand, "weekly")
    lose(stand, stand["items"]["СИ"])
    if refused == "other_planes":
        connector(stand, "3.5mm")
    view, before = state(stand), written(stand)
    body = {"version": view["session"]["version"] - (refused == "stale")}
    assert post(stand, session_path(view, f"/checks/{view['session']['checks'][-1]['id']}/next"), body, 409)["detail"]["code"] == refused
    assert state(stand)["session"]["can_retry"] and retry(stand, state(stand), 409)["detail"] == SAID
    connector(stand, "SMA")
    assert written(stand) == before
    view = taken_off(stand)   # the instrument does nothing for the word: the lost sweep is there still, and is another connection now
    assert view["session"]["can_retry"] and view["session"]["failure"]["target"]["instrument_id"] == stand["items"]["СИ"]["instrument_id"]
    joints = worn(stand, "СИ")
    retry(stand, view)
    stand["stub"].drive()
    now = written(stand)
    assert (now["rows"], now["files"]) == (before["rows"] + 1, before["files"] + 1) and state(stand)["session"]["items"][-1]["verdict"]["final"]
    assert worn(stand, "СИ") == joints + 4   # both of its ends: the lost connection and this one


@pytest.mark.parametrize("refused", ["device_busy", "stale"])
def test_a_check_pressed_while_the_item_is_swept_leaves_no_measurement_of_the_item(stand, refused):  # noqa: F811
    """«Измерить» of a СИ in one window, and while the instrument sweeps, «Измерить» of the check in the other — refused. Whose curve comes
    back nobody can tell: it is not recorded, and the item waits for the word and is measured anew."""
    begin_check(stand, "weekly")
    before, joints = written(stand), worn(stand, "СИ")
    measure(stand, state(stand), stand["items"]["СИ"])
    sweep, view = hold_the_sweep(stand), state(stand)
    body = {"version": view["session"]["version"] - (refused == "stale")}
    assert post(stand, session_path(view, f"/checks/{view['session']['checks'][-1]['id']}/next"), body, 409)["detail"]["code"] == refused
    assert taken_off(stand, 409)["detail"]["code"] == "device_busy"   # no word while the instrument moves
    assert stand["stub"].send(sweep).status_code == 200
    assert stand["stub"].poll() is None   # and nothing after it
    view = state(stand)
    assert (written(stand), view["session"]["items"][-1]["refusal"]) == (before, DROPPED)
    assert worn(stand, "СИ") == joints + 2   # it was connected, as far as anyone knows
    view = taken_off(stand)
    assert view["session"]["items"][-1]["refusal"] == DROPPED   # what has happened to it is true after the word as well
    # The screen of another item takes the text away; the item was not measured all the same, and has no «next connection» to go on with.
    post(stand, session_path(view, "/preview"), {"version": view["session"]["version"], "target": stand["items"]["своя сборка"]})
    stand["stub"].drive()
    view = state(stand)
    assert view["session"]["items"][-1]["refusal"] == {"code": "refused", "message": "Замер не записан — подключите изделие и измерьте его ещё раз"}
    measure(stand, view, stand["items"]["СИ"], reason="")   # nothing was recorded: no reason is asked for
    stand["stub"].drive()
    assert state(stand)["session"]["items"][-1]["verdict"]["final"] and written(stand)["rows"] == before["rows"] + 1


@pytest.mark.parametrize("error", [HUNG, NOT_SENT], ids=["swept", "never sent"])
@pytest.mark.parametrize("lost", ["a СИ", "a connection of the curve"])
def test_a_calibration_that_has_run_out_does_not_shut_the_way_to_a_new_one(stand, lost, error):  # noqa: F811
    """A sweep is lost, «Измерить» of a check is refused, and then the calibration is four hours old. The window offers no «Снято» any more
    and lets nobody calibrate before «Повторить»: refused as well, it would leave the operator nothing but to stop the session. It reads the
    instrument, records nothing — the calibration is asked before anything else is — and gives the session back to «Откалибровать»."""
    begin_check(stand, "reference")
    if lost == "a СИ":
        lose(stand, stand["items"]["СИ"], error)
        press_check(stand, "refused")
        refused = SAID
    else:
        fail(stand, "capture", error, times=TIMES[error])
        press(stand)
        heal(stand)
        connector(stand, "3.5mm")   # the card of a cable was put right meanwhile
        refused = CHANGED_BEFORE
    before = written(stand)
    assert retry(stand, state(stand), 409)["detail"] == refused and to_take_off(stand) == line("ВО.009")
    stand["clock"].now += timedelta(hours=4, minutes=1)
    control_heartbeat(stand["agent"], version=checks.KIT_AGENT)
    view = state(stand)
    assert view["session"]["can_retry"] and not view["session"]["failure"]["go_on"] and to_take_off(stand) is None
    retry(stand, view)
    stand["stub"].drive()
    view = state(stand)
    assert (view["session"]["state"], view["calibration"]["valid"], written(stand)) == ("ready", False, before)
    calibrate_from_waiting(stand, view)   # the ACM is where ВО.009 was
    measure(stand, state(stand), stand["items"]["СИ"])
    stand["stub"].drive()
    assert state(stand)["session"]["items"][-1]["verdict"]["final"] and written(stand)["rows"] == before["rows"] + 1


def test_what_was_not_recorded_names_the_piece_whatever_it_is():
    left = [checks.OnCables(dict(id="1", kind=kind, piece=piece), 0).dropped for kind, piece in (
        ("control_standard", "ВО.009"), ("kit_standards", "КЗ розетка 6650F27-DF"), ("kit_standards", "Перемычка розетка – розетка MA6666B-11"))]
    assert left == [f"Замер не записан: на кабелях {one} (проверка ВАЦ)" for one in (
        "мог стоять ВО.009", "могла стоять мера КЗ розетка 6650F27-DF", "могла стоять перемычка розетка – розетка MA6666B-11")]
    assert {bench.refusal_code(one) for one in left} == {"check_piece"}


# ---- the press is on record before anything can refuse it -----------------------------------------------------------------

@pytest.mark.parametrize("breaks", ["_expire", "_another_on_the_cables"])
def test_a_press_refused_before_the_session_is_even_locked_is_on_record(stand, monkeypatch, breaks):  # noqa: F811
    """Another window has written meanwhile (24.12.2026: «снято» and «Измерить» at once over a lost step of the check)."""
    def changed(*_args, **_more):
        raise SessionConflict("Сессия изменилась — обновите шаг")
    begin_check(stand, "weekly")
    view = state(stand)
    with monkeypatch.context() as patch:
        patch.setattr(vna_bench_api, breaks, changed)
        said = post(stand, session_path(view, f"/checks/{view['session']['checks'][-1]['id']}/next"), {"version": view["session"]["version"]}, 409)
    assert said["detail"]["code"] == "stale" and answers(stand, "ВО.009") == "hhhh"


@pytest.mark.parametrize("pressed", ["while the ACM is calibrated", "while that calibration is read back"])
def test_only_the_acm_itself_clears_the_cables(stand, pressed):  # noqa: F811
    """A new calibration counts because the ACM stood in the place of the piece. A press during it is refused — and if the instrument was
    done with the ACM by then, ВО.009 may be on the cables when the calibration comes into force a moment later."""
    begin_check(stand, "weekly")
    later(stand, minutes=5)
    post(stand, session_path(state(stand), "/steps/calibration"), {"version": state(stand)["session"]["version"]})
    while (command := stand["stub"].poll())["op"] != "acm_calibrate":
        stand["stub"].send(command)
    if pressed != "while the ACM is calibrated":
        stand["stub"].send(command)
        command = stand["stub"].poll()
    view = state(stand)
    said = post(stand, session_path(view, f"/checks/{view['session']['checks'][-1]['id']}/next"), {"version": view["session"]["version"]}, 409)
    assert said["detail"]["code"] == "device_busy" and not view["calibration"]["valid"]
    stand["stub"].send(command)
    stand["stub"].drive()
    assert state(stand)["calibration"]["valid"]
    assert answers(stand, "ВО.009") == ("ffff" if pressed == "while the ACM is calibrated" else "hhhh")


def test_a_press_that_cannot_be_put_on_record_begins_nothing(stand, monkeypatch):  # noqa: F811
    """Without its record the piece on the cables would be nobody's: the request answers an error, and no step of it is made."""
    def gone(*_args):
        raise OperationalError("UPDATE production_vna_sessions", {}, Exception("the connection is gone"))
    begin_check(stand, "weekly")
    view = state(stand)
    with monkeypatch.context() as patch, pytest.raises(OperationalError):
        patch.setattr(VnaSessionRepository, "hold", gone)
        post(stand, session_path(view, f"/checks/{view['session']['checks'][-1]['id']}/next"), {"version": view["session"]["version"]})
    after = state(stand)["session"]
    assert (after["version"], after["state"], after["checks"][-1]["phases"][0]["status"]) == (view["session"]["version"], "ready", "pending")
    assert stand["stub"].poll() is None


@pytest.mark.parametrize("page", ["today's", "one that does not say what it repeats"])
def test_a_refused_repeat_of_a_step_of_the_check_is_a_press_too(stand, page):  # noqa: F811
    """«Повторить: контрольный переход ВО.009» is pressed with it on the cables, as «Измерить» is — by an administrator as well."""
    begin_check(stand, "weekly")
    first_press(stand, "lost")
    before, body = to_take_off(stand), {} if page == "today's" else dict(target=None, capture=None, check_id=None, mode=None)
    shown = state(stand)["session"]["checks"][-1]["on_cables"]["press"]
    refused = retry(stand, state(stand), 409, version=1, **body)["detail"]["code"]
    now = state(stand)["session"]["checks"][-1]["on_cables"]
    assert refused == "stale" and now["press"] != shown and to_take_off(stand) == before
    retry(stand, state(stand))   # accepted, it is one as well
    stand["stub"].drive()
    done = state(stand)["session"]["checks"][-1]
    assert done["status"] == "passed" and done["on_cables"]["press"] not in (shown, now["press"])


# ---- by the code itself: nobody else writes a measurement of an item ------------------------------------------------------

BENCH, CHECKS, CONTROL = "workflows/vna_bench_api.", "workflows/vna_bench_checks.", "workflows/vna_control_api."
UPLOAD, PLAN, STOCK = "workflows/coax_vswr_api.", "workflows/vna_measurement_api.", "workflows/purchasing_items_stock."
VSWR, ROWS, PRODUCTION = "modules/production/vswr.", "modules/production/infrastructure.", "modules/production/"
SWEPT, KEPT, A_CHECK, NAMESAKE = "at the sweep", "the store itself", "not an item: the row of a check", "not an item: a namesake"
RECORDERS = {"_instrument", "_assembly", "_adhoc", "_kit_capture", "_auto_record"}
# What a measurement of an item is written down with, and everybody in the whole application who uses it, each with the reason why he may.
# A sweep of the bench goes through `_record_item`, which asks what is on the cables. «By hand» — what does not come from the cables now: a
# file somebody has chosen, a decision on a measurement that is recorded. A new writer in any module fails the test: it goes through the
# recorder, or it is named here and says why it need not.
# «Row()» — a row of this table is made; «owner.method» — of a repository; «[key]» — a key of a record; else a function, by its name.
WRITERS = {
    # the row of a sweep: from the table up to the answer of the instrument, where every sweep comes from
    "VnaBenchItemRow()": {PRODUCTION + "vna_session_infrastructure.VnaSessionRepository.add_item": KEPT},
    "add_item": {BENCH + "_add": SWEPT, STOCK + "build_match_index": NAMESAKE, STOCK + "run_import": NAMESAKE},
    "_add": {**{BENCH + name: SWEPT for name in ("_instrument", "_instrument_pair", "_assembly", "_adhoc")}, BENCH + "_load": A_CHECK,
             **{CHECKS + name: A_CHECK for name in ("_flex", "_control", "_curve_connection", "_kit")}},
    "_instrument_pair": {BENCH + "_instrument": SWEPT},
    **{name: {BENCH + "_record_item": SWEPT} for name in ("_adhoc", "_kit_capture", "_auto_record")},
    "_instrument": {BENCH + "_record_item": SWEPT, "workflows/qc_plan_api.build_plan": NAMESAKE,
                    "modules/warehouse/labels/defaults.default_template": NAMESAKE},
    "_assembly": {BENCH + "_record_item": SWEPT, "modules/techcards/partner_feed._project": NAMESAKE},
    "_record_item": {BENCH + "_judge": SWEPT},
    "_judge": {BENCH + "complete_command": SWEPT},
    "complete_command": {PLAN + "command_result": SWEPT},
    # an attempt of a КБ
    "ProductionVswrMeasurementRow()": {ROWS + "SqlAlchemyVswrRepository.add": KEPT},
    "SqlAlchemyVswrRepository.add": {},   # many read by one of their own; written is through the unit of work
    "vswr.add": {VSWR + "_record_attempt": SWEPT, VSWR + "border_decision": "by hand", VSWR + "confirm_pass": "by hand"},
    "_record_attempt": {VSWR + "record_vswr": SWEPT, VSWR + "preview_vswr": "not an item: judged and never kept"},
    "record_vswr": {BENCH + "_assembly": SWEPT, UPLOAD + "upload_measurement": "by hand: a file the ОТК has chosen",
                    PLAN + "record_session": "by hand: a session by the plan of a КБ, where no check can be begun"},
    "border_decision": {BENCH + "decide": "by hand: «Принять» or «Брак» of a recorded one"},
    "confirm_pass": {BENCH + "confirm": "by hand: the «годен» of a recorded one"},
    # a file on the card of a СИ
    "ProductionInstrumentFileRow()": {ROWS + "SqlAlchemyInstrumentFileRepository.add": KEPT},
    "SqlAlchemyInstrumentFileRepository.add": {},
    "instrument_files.add": {BENCH + "_card_file": SWEPT, PRODUCTION + "quality.attach_instrument_file": "by hand"},
    "attach_instrument_file": {PRODUCTION + "api.upload_instrument_file": "by hand: a file somebody has chosen"},
    "_card_file": {BENCH + "_record_series": SWEPT, BENCH + "_record_pair": SWEPT, CONTROL + "_put_in_force": "not an item: an approved curve"},
    "_record_pair": {BENCH + "_record_series": SWEPT},
    "_record_series": {BENCH + "_auto_record": SWEPT, BENCH + "record": "by hand: «Записать в карточку» of a recorded one",
                       BENCH + "record_instrument_measurement": "by hand"},
    "record_instrument_measurement": {"workflows/instrument_concessions_api.grant_concession": "by hand: a decision on a recorded one"},
    # a piece of a kit: its sweeps in the session, then the curve of them
    "[captures]": {BENCH + "_kit_capture": SWEPT, BENCH + "_session_setup": "not an item: a new session has none", BENCH + "_kit_view": "not an item: shown",
                   "modules/warehouse/vna_jobs_api.recent": NAMESAKE},
    "RfStandardCharacterizationRow()": {PRODUCTION + "rf_kit_characterization_infrastructure.RfKitRepository.append_revision": KEPT},
    "append_revision": {BENCH + "characterization_save": "by hand: «Сохранить» of recorded sweeps"},
}
TABLES = {row.__tablename__: f"{row.__name__}()" for row in (
    VnaBenchItemRow, ProductionVswrMeasurementRow, ProductionInstrumentFileRow, RfStandardCharacterizationRow)}


def last(name: str) -> str:
    return name.rsplit(".", 1)[-1]


def functions_of(tree: ast.Module) -> dict[str, list[ast.AST]]:
    """The functions of a module and the methods of its classes, inner ones in them; "" — what is outside of all."""
    found: dict[str, list[ast.AST]] = {}
    for node in tree.body:
        for one in node.body if isinstance(node, ast.ClassDef) else [node]:
            name = one.name if isinstance(one, (ast.FunctionDef, ast.AsyncFunctionDef)) else ""
            found.setdefault(f"{node.name}.{name}" if name and one is not node else name, []).append(one)
    return found


def imported(tree: ast.Module) -> list[tuple[str, ast.alias]]:
    return [(last(node.module or ""), one) for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) for one in node.names]


def uses(nodes: list[ast.AST], renamed: dict[str, str]) -> set[str]:
    """What a function uses, in the words of `WRITERS`. `renamed` — what its module has imported under another name."""
    inside, given = [one for node in nodes for one in ast.walk(node)], {}

    def names(node) -> set[str]:
        if isinstance(node, ast.Call):
            return names(node.func)
        if isinstance(node, ast.Name):
            return {renamed.get(node.id, node.id), *given.get(node.id, ())}
        return {node.attr} if isinstance(node, ast.Attribute) else set()
    for node in inside:   # another name given in here: `table = SomeRow`, `store = uow.vswr`, `files = SomeRepository(session)`
        for to in node.targets if isinstance(node, ast.Assign) else ():
            for name, value in zip(to.elts, node.value.elts) if isinstance(to, ast.Tuple) and isinstance(node.value, ast.Tuple) else [(to, node.value)]:
                if isinstance(name, ast.Name):
                    given.setdefault(name.id, set()).update(names(value))
    found = {name for one in inside if isinstance(one, (ast.Name, ast.Attribute)) for name in names(one)}
    for one in inside:
        if isinstance(one, ast.Attribute):
            found |= {f"{owner}.{one.attr}" for owner in names(one.value)}
        elif isinstance(one, ast.Call):   # the row itself, or `insert(SomeRow)`, `bulk_insert_mappings(SomeRow, …)`
            found |= {f"{name}()" for each in (ast.walk(one) if any("insert" in name for name in names(one.func)) else [one.func]) for name in names(each)}
        elif isinstance(one, ast.keyword):
            found.add(f"[{one.arg}]")
        elif isinstance(one, ast.Constant) and isinstance(one.value, str):
            found |= {TABLES.get(table, "") for table in re.findall(r'insert\s+into\s+"?(\w+)', one.value, re.IGNORECASE)}
        for key in one.keys if isinstance(one, ast.Dict) else [one.slice] if isinstance(one, ast.Subscript) and isinstance(one.ctx, ast.Store) else ():
            found |= {f"[{key.value}]"} if isinstance(key, ast.Constant) else set()
    return found


def test_nobody_else_in_the_whole_application_writes_a_measurement_of_an_item():
    root, found, doors, taken = Path(erp.__file__).parent, {what: set() for what in WRITERS}, set(), set()
    words = {*TABLES, *(word for what in WRITERS for word in re.findall(r"\w+", what) if word != "add")}
    for path in root.rglob("*.py"):
        text, module = path.read_text(encoding="utf-8"), path.relative_to(root).with_suffix("").as_posix()
        if not any(word in text for word in words):
            continue
        tree = ast.parse(text)
        taken |= {(home, one.name) for home, one in imported(tree)}
        renamed = {one.asname: one.name for _, one in imported(tree) if one.asname}
        for name, nodes in functions_of(tree).items():
            for what in WRITERS.keys() & uses(nodes, renamed):
                found[what].add(f"{module}.{name}")
            doors |= {f"{module}.{name}" for node in nodes if any(
                last(ast.unparse(by.func)) in ("post", "put", "patch") for by in getattr(node, "decorator_list", ()) if isinstance(by, ast.Call))}
    assert found == {what: set(who) for what, who in WRITERS.items()}
    # The list is whole: whoever writes is written for in his turn, up to a request — of the agent of the VNA, or of a person.
    whole = {last(what) for what in WRITERS}
    ends = {name for who in WRITERS.values() for name, why in who.items() if last(name) not in whole and not why.startswith("not an item")}
    assert ends <= doors and not {(last(name.rpartition(".")[0].replace("/", ".")), last(name)) for name in ends} & taken
    # And the recorder asks, whatever it is going to write.
    bench_api = functions_of(ast.parse(Path(vna_bench_api.__file__).read_text(encoding="utf-8")))
    assert {"on_the_cables", *RECORDERS} <= uses(bench_api["_record_item"], {})


@pytest.mark.parametrize(("source", "what"), [pytest.param(source, what, id=name) for name, what, source in (
    ("a function under another name", "record_vswr",
     "from .vswr import record_vswr as keep\ndef door(uow, one):\n    return guard(lambda: keep(one, uow))"),
    ("a function of a module", "record_vswr",
     "from app.modules.production import vswr\ndef door(uow, one):\n    return vswr.record_vswr(one, uow)"),
    ("the unit of work of a class", "vswr.add", "class Door:\n    def write(self, one):\n        self.uow.vswr.add(one, b'')"),
    ("a repository in a variable", "instrument_files.add", "def door(uow, one):\n    store = uow.instrument_files\n    store.add(one)"),
    ("a repository of one's own", "SqlAlchemyVswrRepository.add", "def door(session, one):\n    SqlAlchemyVswrRepository(session).add(one, b'')"),
    ("the same in a variable", "SqlAlchemyInstrumentFileRepository.add",
     "def door(session, one):\n    files = SqlAlchemyInstrumentFileRepository(session)\n    files.add(one)"),
    ("a row under another name", "ProductionVswrMeasurementRow()",
     "from .infrastructure import ProductionVswrMeasurementRow as Row\ndef door(session):\n    session.add(Row(id=1))"),
    ("a row in a variable", "VnaBenchItemRow()", "def door(session):\n    table, now = VnaBenchItemRow, None\n    session.add(table(id=1))"),
    ("an insert of rows", "ProductionInstrumentFileRow()",
     "def door(session, rows):\n    session.execute(pg_insert(infrastructure.ProductionInstrumentFileRow).values(rows))"),
    ("an insert of the table", "ProductionVswrMeasurementRow()",
     "def door(connection):\n    connection.execute(ProductionVswrMeasurementRow.__table__.insert(), {})"),
    ("SQL", "VnaBenchItemRow()", "def door(connection):\n    connection.execute(text('INSERT INTO production_vna_bench_items (id) VALUES (1)'))"),
    ("a new record", "[captures]", "def door(row, one):\n    row.snapshot = {**row.snapshot, 'captures': [one]}"),
    ("a key of a record", "[captures]", "def door(row, one):\n    row.snapshot['characterization']['captures'] = [one]"),
    ("a record by dict()", "[captures]", "def door(row, one):\n    row.snapshot = dict(row.snapshot, captures=[one])"))])
def test_a_writer_is_seen_however_it_is_written(source, what):
    tree = ast.parse(source)
    [door] = [nodes for name, nodes in functions_of(tree).items() if name]
    assert what in WRITERS and what in uses(door, {one.asname: one.name for _, one in imported(tree) if one.asname})
