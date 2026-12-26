"""The weekly check of the VNA from end to end (СТО ФРАК-002-2026, проект изм. 3, 14.1, 14.3, 14.4): a superadministrator appoints the
control adapter in the VNA's card, whoever works at the bench measures the reference curve, the superadministrator approves it, and
from then on the bench compares with it — with the stub agent and the sign-in of the bench tests."""

from datetime import timedelta
import hashlib
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, update

from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.infrastructure import ProductionInstrumentFileRow, ProductionInstrumentRow
from app.modules.production.rf_infrastructure import RfInterfaceRow, RfRepository
from app.modules.production.rf_interfaces import RfDetails
from app.modules.production.vna_check_infrastructure import NO_REFERENCE, VnaCheckRow
from app.modules.production.vna_control_infrastructure import VnaControlStandardRow, VnaReferenceCurveRow
from app.modules.production.vna_control_standard import FIRST_CURVE, OTHER_SESSION
from app.modules.production.vna_dsp import read_touchstone
from app.modules.production.vna_session_infrastructure import VnaBenchItemRow, VnaSessionRepository, VnaSessionRow
from app.shared.persistence import AuditEventRow
from app.workflows import vna_control_api as control
from app.workflows.vna_bench_checks import LIMITS_NOTE, REFERENCE
from tests.evidence_guards import evidence_unlocked
from tests.workflows.test_vna_bench_api import (S2_INSTRUMENT, calibrate, calibrate_from_waiting, capture, control_heartbeat,  # noqa: F401
                                                env, gamma, grid, matings, measure, port, post, production_api, retry, session_path, state,
                                                taken_off, tokens_api, touchstone)
from tests.workflows.test_vna_bench_failures import fail, heal, HUNG
from tests.workflows.test_vna_bench_checks import plugs
from tests.identity.test_api_tokens import _csrf

CARD = f"/api/production/instruments/{S2_INSTRUMENT}"
BENCH = "/api/production/vna-bench/control"
APPOINTED, APPROVED = "СТО ФРАК-002, таблица 3", "переход проверен мерами 6650F27"


def ask(env, address, expect=200):  # noqa: F811
    response = env["admin"].get(address)
    assert response.status_code == expect, response.text
    return response.json()


def send(env, address, body, expect=200):  # noqa: F811
    response = env["admin"].post(address, json=body, headers=_csrf(env["admin"]))
    assert response.status_code == expect, response.text
    return response.json()


def level(env, access_level):  # noqa: F811
    """The same person in the sign-in he has, at another level."""
    with env["sessions"]() as session:
        session.execute(update(IdentityUserRow).where(IdentityUserRow.login == "admin").values(access_level=access_level))
        session.commit()


def later(env, **passed):  # noqa: F811
    """Time goes on and the agent of the PC goes on reporting."""
    env["clock"].now += timedelta(**passed)
    control_heartbeat(env["agent"])


def adapter(env, number, *ends, **changes) -> UUID:  # noqa: F811
    """A card of the registry; розетка – розетка 3,5 мм by default."""
    key = uuid4()
    with env["sessions"]() as session:
        session.add(ProductionInstrumentRow(**{**dict(
            id=key, version=1, inventory_number=number, name="Переход коаксиальный ADP1A", instrument_type="Оснастка", kind="Принадлежность",
            status="Действует", serial_number=f"T-{number}"), **changes}))
        session.flush()
        RfRepository(session).save(key, RfDetails(ends or (port(male=False), port(male=False)), "adapter", True, "Паспорт", norm_id="adp1a-35"))
        session.commit()
    return key


def kit_passed(env, passed=True):  # noqa: F811
    """The row of a monthly check as the bench writes it: its 21 connections are measured elsewhere (`test_vna_bench_checks`)."""
    with env["sessions"]() as session:
        session.add(VnaCheckRow(
            id=uuid4(), instrument_id=UUID(S2_INSTRUMENT), kind="kit_standards", passed=passed, performed_at=env["clock"].now, recorded_at=env["clock"].now,
            source=f"erp-vna-bench:{uuid4()}", payload_hash="0" * 64, operator="", actor="", calibration_id="", acm_serial="", profile="",
            standard_inventory="СИ.003", reference="", kit_ratio=0.5 if passed else 1.31, note=""))
        session.commit()


@pytest.fixture()
def weekly(env):  # noqa: F811
    """A calibrated bench with the shop's cables (a plug on both ports), ВО.004 for the control adapter, a superadministrator."""
    plugs(env)
    env["ids"]["control"] = adapter(env, "ВО.004")
    level(env, "superadmin")
    calibrate(env)
    return env


def appoint(env, key="control", reason=APPOINTED, current=None, expect=200):  # noqa: F811
    return send(env, f"{CARD}/control-adapter", {"adapter_id": str(env["ids"].get(key, key)), "reason": reason, "current": current}, expect)


def begin(env, mode, expect=200, **more):  # noqa: F811
    view = state(env)
    answer = post(env, session_path(view, "/checks"), {"version": view["session"]["version"], "kind": "weekly", "mode": mode, **more}, expect)
    if expect == 200:
        env["stub"].drive()
    return answer


def sides(first, second, forward=0.99, back=0.99):
    """What the bench sweeps of an adapter with these КСВН at its sides 1 and 2, |S21| and |S12|."""
    def sweep(profile):
        points = grid(profile)
        return touchstone(points, *([value] * len(points) for value in (gamma(first), forward + 0j, back + 0j, gamma(second))))
    return sweep


# One value alone out of U, the others as they were: the transmission one way 0,15 дБ lower (U is 0,1 дБ), the КСВН of side 2.
LOWER = 0.99 * 10 ** (-0.15 / 20)
ONE_OUT = {"S21": (1.02, 1.02, LOWER, 0.99), "S12": (1.02, 1.02, 0.99, LOWER), "S22": (1.02, 1.06)}


def go_on(env, view, expect=200):  # noqa: F811
    """«Измерить» of today's window: a new curve it names with every connection."""
    check = view["session"]["checks"][-1]
    return post(env, session_path(view, f"/checks/{check['id']}/next"), {
        "version": view["session"]["version"], **({"mode": REFERENCE} if check["mode"] == REFERENCE else {})}, expect)


def connect(env, *values, expect=200):  # noqa: F811
    """«Измерить» once for each value: the КСВН the control adapter shows in this connection — one for both sides, or what `sides` takes."""
    for value in values:
        env["stub"].sweep = sides(*(value if isinstance(value, tuple) else (value, value)))
        answer = go_on(env, state(env), expect)
        if expect != 200:
            return answer
        env["stub"].drive()
    return state(env)["session"]["checks"][-1]


def take(env, *vswrs):  # noqa: F811
    begin(env, REFERENCE)
    return connect(env, *(vswrs or (1.020, 1.022, 1.021)))


def approve(env, reason=APPROVED, expect=200, **changes):  # noqa: F811
    card = ask(env, f"{CARD}/control-adapter")
    body = {"series": (card["waiting"] or {}).get("series") or str(uuid4()), "reason": reason, "current": card["curve"] and card["curve"]["id"], **changes}
    return send(env, f"{CARD}/reference-curve", body, expect)


def journal(env):  # noqa: F811
    with env["sessions"]() as session:
        return [(row.passed, row.reference_id, row.note) for row in session.scalars(select(VnaCheckRow).where(
            VnaCheckRow.kind == "control_standard").order_by(VnaCheckRow.recorded_at))]


def test_from_the_appointment_to_a_weekly_check_in_the_journal(weekly):
    card = ask(weekly, f"{CARD}/control-adapter")
    assert (card["applicable"], card["adapter"], card["curve"], card["waiting"]) == (True, None, None, None)
    assert card["appoint"] == {"allowed": True, "refusal": ""}
    card = appoint(weekly)
    assert card == ask(weekly, f"{CARD}/control-adapter")   # the card shows the answer without asking again
    assert (card["adapter"]["number"], card["adapter"]["appointed_by"], card["adapter"]["reason"], card["adapter"]["problems"]) == (
        "ВО.004", "Admin", APPOINTED, [])
    kit_passed(weekly)
    before = matings(weekly, weekly["ids"]["control"])

    check = take(weekly)
    assert [(p["status"], p["connection_no"], p["vswr_dev"]) for p in check["phases"]] == [
        ("passed", 1, None), ("passed", 2, pytest.approx(0.002)), ("passed", 3, pytest.approx(0, abs=1e-6))]
    assert (check["status"], check["mode"], check["number"], check["approved"], check["limits_note"]) == ("passed", REFERENCE, "ВО.004", False, LIMITS_NOTE)
    assert check["result_text"] == "кривая снята — ждёт утверждения суперадминистратора в карточке ВАЦ"
    assert {p["torque"] for p in check["phases"]} == {"0,56 Н·м"}   # the shop's cables end in SMA
    assert matings(weekly, weekly["ids"]["control"]) == before + 6   # three connections, both ends
    assert journal(weekly) == [] and state(weekly)["due"][0]["status"] == "due"   # nothing is in force yet

    waiting = ask(weekly, f"{CARD}/control-adapter")["waiting"]
    assert (waiting["measured_by"], waiting["problem"], waiting["change"]) == ("Admin", "", None)
    assert waiting["second"]["vswr_dev"] == pytest.approx(0.002) and waiting["third"]["vswr_dev"] == pytest.approx(0, abs=1e-6)
    later(weekly, hours=2)
    card = approve(weekly)
    curve = card["curve"]
    assert (curve["approved_by"], curve["reason"], curve["measured_by"], card["waiting"], card["approve"]) == ("Admin", APPROVED, "Admin", None, None)
    assert curve["ports"] == ["SMA вилка, штырь (СИ.100)", "SMA вилка, штырь (СИ.101)"] and curve["vswr_dev"] == pytest.approx(0.002)
    check = state(weekly)["session"]["checks"][-1]
    assert (check["approved"], check["result_text"]) == (True, "кривая снята и утверждена")
    [(passed, reference, note)] = journal(weekly)   # the third connection is the first weekly check by this curve
    assert (passed, str(reference), note) == (True, curve["id"], control.FIRST_ROW_NOTE)
    with weekly["sessions"]() as session:
        row = session.scalar(select(VnaCheckRow).where(VnaCheckRow.kind == "control_standard"))
        assert row.performed_at == weekly["clock"].now - timedelta(hours=2) or row.performed_at < row.recorded_at
        file = session.get(ProductionInstrumentFileRow, UUID(curve["file"]["id"]))
        assert file.instrument_id == weekly["ids"]["control"] and file.file_name.startswith("Эталонная кривая ВАЦ S50180, ")
        mean = read_touchstone(file.content, file.file_name)
        assert abs(mean.s11[0]) == pytest.approx((0.020 / 2.020 + 0.022 / 2.022) / 2)   # of the complex values, not of the КСВН
        events = [(e.event_type, e.details.get("reason")) for e in session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type.in_(("production.vna_control_adapter_appointed", "production.vna_reference_curve_approved"))).order_by(AuditEventRow.occurred_at))]
        assert events == [("production.vna_control_adapter_appointed", APPOINTED), ("production.vna_reference_curve_approved", APPROVED)]
    assert state(weekly)["due"][0]["status"] == "ok"

    begin(weekly, "compare")   # a week later the bench compares with it by itself
    check = connect(weekly, 1.023)
    assert (check["status"], check["mode"], check["phases"][0]["vswr_dev"]) == ("passed", "compare", pytest.approx(0.002, abs=1e-5))
    assert (check["kind"], check["shared"]) == ("weekly", True)   # 14.7.2: the adapter is a link of the stand too, said with every check
    assert [(passed, str(reference)) for passed, reference, _note in journal(weekly)] == [(True, curve["id"])] * 2


def test_a_drifted_vna_fails_the_weekly_check_and_stops(weekly):
    appoint(weekly)
    kit_passed(weekly)
    take(weekly)
    approve(weekly)
    begin(weekly, "compare")
    check = connect(weekly, 1.06)
    assert check["status"] == "failed" and "при U" in check["result_text"]
    assert [passed for passed, *_rest in journal(weekly)] == [True, False]
    assert state(weekly)["due"][0]["status"] == "failed"
    assert measure(weekly, state(weekly), expect=409)["detail"]["code"] == "control_failed"
    # the VNA is not made right by taking its curve again: first the measures of the kit, after the failure (14.3.1)
    refused = begin(weekly, REFERENCE, 409)["detail"]
    assert refused["message"] == "Эталонную кривую снять нельзя: после непройденной еженедельной проверки ВАЦ ещё не проверен мерами 6650F27"
    later(weekly, minutes=5)
    kit_passed(weekly)
    take(weekly, 1.060, 1.061, 1.0605)
    card = ask(weekly, f"{CARD}/control-adapter")
    assert card["waiting"]["change"]["vswr_dev"] == pytest.approx(0.0395, abs=2e-4)   # how far the new curve is from the one in force
    assert approve(weekly, expect=409, current=None)["detail"] == control.CURVE_CHANGED   # a screen that saw no curve in force
    card = approve(weekly, "переход упал, ВАЦ проверен мерами")
    assert state(weekly)["due"][0]["status"] == "ok"   # its third connection lifts the stop (14.5.3)
    [old] = card["history"]
    assert (old["what"], old["number"], old["reason"], old["closed_by"]) == ("curve", "ВО.004", APPROVED, "Admin")


def test_a_curve_measured_before_the_failure_is_not_approved_after_it(weekly):
    """It waited, the weekly check failed by the old one, the measures cleared the VNA: what it was that day nobody knows (14.3.1)."""
    appoint(weekly)
    kit_passed(weekly)
    take(weekly)
    approve(weekly)
    later(weekly, minutes=5)
    take(weekly, 1.040, 1.041, 1.0405)
    later(weekly, minutes=5)
    begin(weekly, "compare")
    assert connect(weekly, 1.06)["status"] == "failed"
    assert "ещё не проверен мерами" in ask(weekly, f"{CARD}/control-adapter")["waiting"]["problem"]
    later(weekly, minutes=5)
    kit_passed(weekly)
    problem = "её сняли раньше, чем проверили ВАЦ мерами 6650F27 после непройденной еженедельной, — снимите заново"
    assert ask(weekly, f"{CARD}/control-adapter")["waiting"]["problem"] == ask(weekly, BENCH)["waiting"]["problem"] == problem
    assert approve(weekly, expect=422)["detail"] == f"Эталонную кривую утвердить нельзя: {problem}"
    assert ask(weekly, BENCH)["reference_problem"] == ""   # a new one may be measured now
    take(weekly, 1.060, 1.061, 1.0605)
    approve(weekly)
    assert state(weekly)["due"][0]["status"] == "ok"


def test_a_window_that_does_not_know_a_new_curve_neither_goes_on_with_it_nor_shows_it_as_a_check(weekly):
    """The session is shared with the old window and with a page opened before the release. Their «Измерить» asks nobody to take the
    adapter off and turn it: three sweeps of one connection would go to the approval. And a measured curve, not approved by anyone, would
    read there as a weekly check passed."""
    def weekly_ones():
        return [one for one in state(weekly)["session"]["checks"] if one["kind"] == "weekly"]
    appoint(weekly)
    kit_passed(weekly)
    begin(weekly, REFERENCE)
    seen, before = state(weekly), matings(weekly, weekly["ids"]["control"])
    check = seen["session"]["checks"][-1]
    assert (check["kind"], check["mode"], check["status"], weekly_ones()) == (REFERENCE, REFERENCE, "pending", [])
    refused = post(weekly, session_path(seen, f"/checks/{check['id']}/next"), {"version": seen["session"]["version"]}, 409)["detail"]
    assert refused["code"] == "other_window" and "снимают в новом окне стенда" in refused["message"]
    after = state(weekly)["session"]
    assert (after["version"], [p["status"] for p in after["checks"][-1]["phases"]]) == (seen["session"]["version"], ["pending"] * 3)
    assert matings(weekly, weekly["ids"]["control"]) == before
    connect(weekly, 1.020, 1.022, 1.021)   # the window that asks for the turn goes on
    assert matings(weekly, weekly["ids"]["control"]) == before + 6
    assert (state(weekly)["session"]["checks"][-1]["approved"], weekly_ones(), state(weekly)["due"][0]["status"]) == (False, [], "due")
    approve(weekly)
    begin(weekly, "compare")
    view = state(weekly)   # the weekly check itself any window makes
    post(weekly, session_path(view, f"/checks/{view['session']['checks'][-1]['id']}/next"), {"version": view["session"]["version"]})
    weekly["stub"].drive()
    assert [one["status"] for one in weekly_ones()] == ["passed"]


@pytest.mark.parametrize("trace", ONE_OUT)
def test_one_value_out_of_its_limit_fails_the_weekly_check(weekly, trace):
    appoint(weekly)
    kit_passed(weekly)
    take(weekly)
    approve(weekly)
    begin(weekly, "compare")
    check = connect(weekly, ONE_OUT[trace])
    [made] = check["phases"]
    over = (made["vswr_dev"] > made["vswr_limit"], made["s21_dev_db"] > made["s21_limit_db"])
    assert (check["status"], over, made["reversed"]) == ("failed", (trace == "S22", trace != "S22"), False)
    assert state(weekly)["due"][0]["status"] == "failed" and [passed for passed, *_rest in journal(weekly)] == [True, False]


@pytest.mark.parametrize("number", [2, 3])
@pytest.mark.parametrize("trace", ONE_OUT)
def test_one_value_out_of_its_limit_leaves_the_curve_not_taken(weekly, trace, number):
    appoint(weekly)
    kit_passed(weekly)
    check = take(weekly, *[1.02] * (number - 1), ONE_OUT[trace])
    made = check["phases"][number - 1]
    over = (made["vswr_dev"] > made["vswr_limit"], made["s21_dev_db"] > made["s21_limit_db"])
    assert (check["status"], made["status"], over) == ("failed", "failed", (trace == "S22", trace != "S22"))
    assert f"подключение {number} отличается" in check["result_text"]
    assert ask(weekly, f"{CARD}/control-adapter")["waiting"] is None and journal(weekly) == []


@pytest.mark.parametrize(("vswrs", "number", "with_what"), [
    ((1.02, 1.06), 2, "первого"), ((1.02, 1.021, 1.06), 3, "среднего первых двух")])
def test_connections_that_disagree_give_no_curve_and_stop_nothing(weekly, vswrs, number, with_what):
    appoint(weekly)
    kit_passed(weekly)
    check = take(weekly, *vswrs)
    assert (check["status"], check["approved"]) == ("failed", None)
    assert check["result_text"] == f"кривая не снята: подключение {number} отличается от {with_what} больше погрешности ВАЦ"
    view = state(weekly)
    assert go_on(weekly, view, 409)["detail"]["message"] == "Проверка уже завершена"
    assert ask(weekly, f"{CARD}/control-adapter")["waiting"] is None and journal(weekly) == []
    assert "уже не ждёт утверждения" in approve(weekly, expect=409)["detail"]
    assert view["due"][0]["status"] == "due"
    taken_off(weekly)
    assert measure(weekly, state(weekly), expect=409)["detail"]["code"] == "no_adapter"   # what the СИ of the stand lacks here, not a stop


def test_an_adapter_put_on_the_other_way_round_is_told_from_one_that_changed(weekly):
    """Its sides differ: turned round, it is out of the limits as if the VNA had drifted. The check stays failed — which it was is a
    guess — but the window and the journal say what to look at first."""
    appoint(weekly)
    kit_passed(weekly)
    check = take(weekly, (1.02, 1.05), (1.05, 1.02))
    assert (check["status"], [p["reversed"] for p in check["phases"]]) == ("failed", [False, True, False])
    assert take(weekly, (1.02, 1.05), (1.021, 1.051), (1.05, 1.02))["phases"][2]["reversed"] is True
    take(weekly, (1.02, 1.05), (1.021, 1.051), (1.0205, 1.0505))
    approve(weekly)
    begin(weekly, "compare")
    check = connect(weekly, (1.05, 1.02))
    assert (check["status"], check["phases"][0]["reversed"], state(weekly)["due"][0]["status"]) == ("failed", True, "failed")
    begin(weekly, "compare")
    check = connect(weekly, (1.08, 1.08))   # neither way: it is not the side
    assert (check["status"], check["phases"][0]["reversed"]) == ("failed", False)
    begin(weekly, "compare")
    check = connect(weekly, (1.021, 1.05))
    assert (check["status"], check["phases"][0]["reversed"], state(weekly)["due"][0]["status"]) == ("passed", False, "ok")
    assert [(passed, note) for passed, _reference, note in journal(weekly)] == [
        (True, control.FIRST_ROW_NOTE), (False, control.checks.TURNED), (False, ""), (True, "")]


def test_a_new_attempt_takes_the_place_of_the_one_that_waited(weekly):
    appoint(weekly)
    kit_passed(weekly)
    take(weekly)
    seen = ask(weekly, f"{CARD}/control-adapter")["waiting"]["series"]
    take(weekly, 1.02)   # begun again: whatever it comes to, the first one is not to be trusted any more
    assert ask(weekly, f"{CARD}/control-adapter")["waiting"] is None
    assert approve(weekly, expect=409, series=seen)["detail"] == control.NOT_WAITING
    connect(weekly, 1.021, 1.0205)
    assert approve(weekly, expect=409, series=seen)["detail"] == control.NOT_WAITING   # not the one he looked at
    approve(weekly)
    assert approve(weekly, expect=409)["detail"] == control.NOT_WAITING
    with weekly["sessions"]() as session:
        assert session.scalar(select(func.count()).select_from(VnaReferenceCurveRow)) == 1


def test_a_calibration_in_the_middle_begins_the_curve_again_and_one_after_it_changes_nothing(weekly):
    appoint(weekly)
    kit_passed(weekly)
    take(weekly, 1.020, 1.021)
    later(weekly, minutes=5)
    calibrate_from_waiting(weekly, state(weekly))
    check = state(weekly)["session"]["checks"][-1]
    assert [p["status"] for p in check["phases"]] == ["pending"] * 3   # one calibration for all three (14.3.3)
    connect(weekly, 1.020, 1.021, 1.0205)
    later(weekly, minutes=5)
    calibrate_from_waiting(weekly, state(weekly))
    assert state(weekly)["session"]["checks"][-1]["status"] == "passed"
    assert ask(weekly, f"{CARD}/control-adapter")["waiting"]["problem"] == ""
    approve(weekly)
    assert state(weekly)["due"][0]["status"] == "ok"


def test_no_curve_under_a_calibration_kept_from_another_session(weekly):
    appoint(weekly)
    kit_passed(weekly)
    with weekly["sessions"]() as session:   # as if the session went on under one made before it (#1630)
        with evidence_unlocked(session, "production_vna_checks"):
            session.execute(update(VnaCheckRow).where(VnaCheckRow.kind == "session").values(source=f"erp-vna-bench:{uuid4()}"))
        session.commit()
    assert begin(weekly, REFERENCE, 409)["detail"]["message"] == f"Эталонную кривую снять нельзя: {OTHER_SESSION}"
    assert ask(weekly, BENCH)["reference_problem"] == f"Эталонную кривую снять нельзя: {OTHER_SESSION}"


def test_the_window_says_before_the_button_why_a_check_cannot_begin(weekly):
    def problems():
        found = ask(weekly, BENCH)
        return found["compare_problem"], found["reference_problem"]
    nobody = "Контрольный переход этого ВАЦ не назначен — его назначает суперадминистратор в карточке ВАЦ"
    assert problems() == (nobody, nobody)
    appoint(weekly)
    no_curve = "У контрольного перехода ВО.004 нет эталонной кривой — снимите её"
    assert problems() == (no_curve, "Эталонную кривую снять нельзя: ежемесячная проверка ВАЦ мерами 6650F27 ещё не проводилась")
    kit_passed(weekly)
    assert problems() == (no_curve, "")
    assert begin(weekly, "compare", 409)["detail"] == {"code": "no_reference", "message": no_curve}   # the same words after it
    take(weekly)
    awaited = "Эталонная кривая перехода ВО.004 снята и ждёт утверждения в карточке ВАЦ"
    assert problems() == (awaited, "") and begin(weekly, "compare", 409)["detail"]["message"] == awaited
    approve(weekly)
    assert problems() == ("", "")
    assert begin(weekly, "compare", 409, instrument_id=str(weekly["ids"]["standard"]))["detail"]["message"] == (
        "Контрольный переход этого ВАЦ — ВО.004: другим проверку не проводят")
    with weekly["sessions"]() as session:   # another connector on port 2: the curve is of the old one (14.3.4)
        end = session.scalar(select(RfInterfaceRow).where(RfInterfaceRow.instrument_id == weekly["ids"]["cable2"], RfInterfaceRow.series != "N"))
        end.series = "3.5mm"
        session.commit()
    assert problems()[0] == ("Эталонная кривая к этому стенду не подходит: порт 2: кривая снята на SMA вилка, штырь, сейчас 3,5 мм вилка, штырь. "
                             "Верните прежние разъёмы или снимите новую кривую")
    with weekly["sessions"]() as session:
        end = session.scalar(select(RfInterfaceRow).where(RfInterfaceRow.instrument_id == weekly["ids"]["cable2"], RfInterfaceRow.series != "N"))
        end.body, end.center = "розетка", "гнездо"
        session.get(ProductionInstrumentRow, weekly["ids"]["control"]).status = "Не используется"
        session.commit()
    assert problems()[0] == "Контрольный переход ВО.004: статус «Не используется» — назначьте другой в карточке ВАЦ"
    with weekly["sessions"]() as session:
        session.get(ProductionInstrumentRow, weekly["ids"]["control"]).status = "Действует"
        session.commit()
    assert "порт 2: кривая снята на SMA вилка, штырь, сейчас 3,5 мм розетка, гнездо" in problems()[0]
    assert problems()[1] == "Порт 2: у СИ.101 3,5 мм розетка, гнездо — контрольный переход розетка – розетка ставят на вилку 3,5 мм или SMA"


def test_the_window_asks_for_a_session_of_its_own_before_anything_else(env):  # noqa: F811
    level(env, "superadmin")
    env["ids"]["control"] = adapter(env, "ВО.004")
    appoint(env)
    assert ask(env, BENCH)["compare_problem"] == ask(env, BENCH)["reference_problem"] == "Откройте сеанс без КБ и откалибруйте АКМ"
    calibrate(env)
    with env["sessions"]() as session:   # a session for a cable assembly of a task: another grid
        row = session.scalars(select(VnaSessionRow)).one()
        row.snapshot = {**row.snapshot, "profile_kind": "assembly"}
        session.commit()
    grid = "Проверки мерами — на сетке «ОТК — переход»; откройте сеанс без КБ"
    assert ask(env, BENCH)["compare_problem"] == ask(env, BENCH)["reference_problem"] == grid
    assert begin(env, "compare", 409)["detail"] == {"code": "other_calibration", "message": grid}


def test_nothing_is_swept_yet_while_the_screen_of_the_check_is_being_set(weekly):
    appoint(weekly)
    kit_passed(weekly)
    view = state(weekly)
    post(weekly, session_path(view, "/checks"), {"version": view["session"]["version"], "kind": "weekly", "mode": REFERENCE})
    check = state(weekly)["session"]["checks"][-1]
    assert (check["status"], check["phases"][0]["status"]) == ("running", "pending")   # the adapter may already go on the ports
    weekly["stub"].drive()
    go_on(weekly, state(weekly))
    check = state(weekly)["session"]["checks"][-1]
    assert (check["status"], check["phases"][0]["status"]) == ("running", "running")


def connector(env, series):  # noqa: F811
    """The card of the cable at port 2 is corrected: its end is of this series now."""
    with env["sessions"]() as session:
        session.scalar(select(RfInterfaceRow).where(RfInterfaceRow.instrument_id == env["ids"]["cable2"], RfInterfaceRow.series != "N")).series = series
        session.commit()


OTHER = "порт 2: кривая снята на SMA вилка, штырь, сейчас 3,5 мм вилка, штырь"
CHANGED_BEFORE = {"code": "other_planes", "message": (
    f"Разъёмы стенда изменились после начала съёмки: {OTHER}. Верните прежние или снимите кривую заново")}
NOT_OF_THIS_STAND = {"code": "other_planes", "message": (
    f"Эталонная кривая к этому стенду не подходит: {OTHER}. Верните прежние разъёмы или снимите новую кривую")}


def test_the_connectors_are_read_again_before_every_connection(weekly):
    """14.3.4: the card of a cable was corrected while the check went on. What is swept after it is not of the planes of the curve."""
    appoint(weekly)
    kit_passed(weekly)
    take(weekly, 1.020)
    connector(weekly, "3.5mm")
    assert connect(weekly, 1.022, expect=409)["detail"] == CHANGED_BEFORE
    connector(weekly, "SMA")
    connect(weekly, 1.022, 1.021)
    approve(weekly)
    begin(weekly, "compare")
    connector(weekly, "3.5mm")
    assert connect(weekly, 1.021, expect=409)["detail"] == NOT_OF_THIS_STAND
    assert len(journal(weekly)) == 1
    connector(weekly, "SMA")
    assert connect(weekly, 1.021)["status"] == "passed"


def test_the_new_curve_a_refusal_advises_is_begun_over_the_check_that_waits(weekly):
    """The check of a stand its curve does not fit can only wait: the window begins the new curve instead of it."""
    appoint(weekly)
    kit_passed(weekly)
    take(weekly)
    approve(weekly)
    begin(weekly, "compare")
    connector(weekly, "3.5mm")
    assert connect(weekly, 1.021, expect=409)["detail"] == NOT_OF_THIS_STAND
    written = journal(weekly)
    begin(weekly, REFERENCE)
    left, now = state(weekly)["session"]["checks"][-2:]
    assert (left["kind"], left["refusal"]["code"], now["kind"], now["status"]) == ("weekly", "stopped", "reference", "pending")
    assert connect(weekly, 1.020, 1.022, 1.021)["approved"] is False
    assert journal(weekly) == written   # a check that was left is not a failed one


def lose_a_sweep(env, vswr):  # noqa: F811
    """«Измерить», and the instrument does not answer: what the window shows then."""
    env["stub"].sweep = sides(vswr, vswr)
    fail(env, "capture", HUNG, times=1)
    go_on(env, state(env))
    env["stub"].drive()
    heal(env)
    view = state(env)
    assert view["session"]["can_retry"] and view["session"]["failure"]["check_id"] == view["session"]["checks"][-1]["id"]
    return view


@pytest.mark.parametrize("mode", ["compare", REFERENCE])
def test_a_lost_connection_is_repeated_only_between_the_connectors_of_its_curve(weekly, mode):
    """«Повторить» sweeps as «Измерить» does: after the card of a cable was corrected the weekly verdict would be against a curve of
    another connector, a new curve would go to the approval with the connectors it was begun at."""
    appoint(weekly)
    kit_passed(weekly)
    if mode == "compare":
        take(weekly)
        approve(weekly)
        begin(weekly, "compare")
    else:
        take(weekly, 1.020)
    written, view = journal(weekly), lose_a_sweep(weekly, 1.021)
    assert view["session"]["failure"]["mode"] == (REFERENCE if mode == REFERENCE else None)
    connector(weekly, "3.5mm")
    assert retry(weekly, view, 409)["detail"] == (CHANGED_BEFORE if mode == REFERENCE else NOT_OF_THIS_STAND)
    after = state(weekly)["session"]
    assert (after["version"], after["can_retry"], journal(weekly)) == (view["session"]["version"], True, written)
    connector(weekly, "SMA")
    retry(weekly, view)
    weekly["stub"].drive()
    check = state(weekly)["session"]["checks"][-1]
    made = [p["status"] for p in check["phases"]]
    assert (check["status"], made) == (("passed", ["passed"]) if mode == "compare" else ("pending", ["passed", "passed", "pending"]))


def test_a_window_that_does_not_know_a_new_curve_does_not_repeat_its_lost_connection_either(weekly):
    appoint(weekly)
    kit_passed(weekly)
    take(weekly, 1.020)
    view = lose_a_sweep(weekly, 1.022)
    refused = retry(weekly, view, 409, mode=None)["detail"]
    assert refused["code"] == "other_window" and "снимают в новом окне стенда" in refused["message"]
    assert [p["status"] for p in state(weekly)["session"]["checks"][-1]["phases"]] == ["passed", "pending", "pending"]
    retry(weekly, view)
    weekly["stub"].drive()
    assert connect(weekly, 1.021)["status"] == "passed"


def test_a_curve_is_begun_again_from_its_first_connection_and_only_by_a_window_that_has_seen_the_last(weekly):
    """«Начать заново…» of the window: what was taken is not counted, and nothing else is left waiting."""
    appoint(weekly)
    kit_passed(weekly)
    take(weekly, 1.020)
    asked = state(weekly)
    connect(weekly, 1.022)
    body = {"version": asked["session"]["version"], "kind": "weekly", "mode": REFERENCE}
    assert post(weekly, session_path(asked, "/checks"), body, 409)["detail"]["code"] == "stale"
    check = state(weekly)["session"]["checks"][-1]
    assert (check["id"], [p["status"] for p in check["phases"]]) == (asked["session"]["checks"][-1]["id"], ["passed", "passed", "pending"])
    begin(weekly, REFERENCE)
    before, now = state(weekly)["session"]["checks"][-2:]
    assert (before["id"], before["refusal"]["code"], before["finished_at"]) == (check["id"], "stopped", None)
    assert (now["status"], [p["status"] for p in now["phases"]]) == ("pending", ["pending"] * 3)
    assert connect(weekly, 1.020, 1.022, 1.021)["approved"] is False
    assert ask(weekly, f"{CARD}/control-adapter")["waiting"]["series"] == now["id"]


def test_only_the_superadministrator_decides_and_an_administrator_learns_whom_to_ask(weekly):
    appoint(weekly)
    kit_passed(weekly)
    level(weekly, "admin")
    take(weekly)   # the bench is anybody's who works there
    card = ask(weekly, f"{CARD}/control-adapter")
    assert (card["appoint"], card["approve"]) == ({"allowed": False, "refusal": control.APPOINTS}, {"allowed": False, "refusal": control.APPROVES})
    assert appoint(weekly, expect=403)["detail"] == control.APPOINTS
    assert approve(weekly, expect=403)["detail"] == control.APPROVES
    ask(weekly, f"{CARD}/control-adapter/candidates", 403)
    level(weekly, "superadmin")
    assert ask(weekly, f"{CARD}/control-adapter")["approve"] == {"allowed": True, "refusal": ""}


def test_an_appointment_is_refused_in_words_and_nothing_is_written(weekly):
    adapter(weekly, "ВО.007", serial_number="")
    plug = adapter(weekly, "ВО.001", port(), port(male=False))
    [first, second] = ask(weekly, f"{CARD}/control-adapter/candidates")["candidates"]   # розетка – розетка only
    assert ((first["number"], first["problems"]), (second["number"], second["problems"])) == (("ВО.004", []), ("ВО.007", ["нет зав. №"]))
    for body, status, words in (
            (dict(reason="мало"), 422, "Укажите причину — от 10 до 500 знаков"),
            (dict(key=plug), 422, "ВО.001 нельзя назначить контрольным переходом: не переход 3,5 мм розетка – розетка"),
            (dict(key=second["id"]), 422, "ВО.007 нельзя назначить контрольным переходом: нет зав. №"),
            (dict(key=str(uuid4())), 404, "СИ не найдено"),
            (dict(current={"id": str(uuid4()), "version": 1}), 409, "Контрольный переход изменён другим пользователем — обновите экран")):
        assert appoint(weekly, expect=status, **body)["detail"] == words
    assert send(weekly, f"/api/production/instruments/{uuid4()}/control-adapter", {"adapter_id": str(plug), "reason": APPOINTED, "current": None}, 404)
    with weekly["sessions"]() as session:
        assert session.scalar(select(func.count()).select_from(VnaControlStandardRow)) == 0
        assert session.scalar(select(func.count()).select_from(AuditEventRow).where(AuditEventRow.event_type == "production.vna_control_adapter_appointed")) == 0


def test_another_adapter_closes_the_first_one_with_its_curve(weekly):
    spare = adapter(weekly, "ВО.008")
    first = appoint(weekly)["adapter"]
    kit_passed(weekly)
    take(weekly)
    approve(weekly)
    seen = {"id": first["appointment"], "version": first["version"]}
    assert appoint(weekly, reason="то же самое ещё раз", current=seen)["adapter"] == first   # the same one: nothing to decide
    with weekly["sessions"]() as session:
        assert session.scalar(select(func.count()).select_from(AuditEventRow).where(AuditEventRow.event_type == "production.vna_control_adapter_appointed")) == 1
    begin(weekly, "compare")   # begun by the old curve, swept after it gave way: the journal does not take it
    card = appoint(weekly, spare, "куплен второй переход", seen)
    assert (card["adapter"]["number"], card["curve"], card["waiting"]) == ("ВО.008", None, None)
    assert [(row["what"], row["number"], row["closed_reason"]) for row in card["history"]] in (
        [("adapter", "ВО.004", "куплен второй переход"), ("curve", "ВО.004", None)], [("curve", "ВО.004", None), ("adapter", "ВО.004", "куплен второй переход")])
    check = connect(weekly, 1.021)
    assert check["status"] == "refused" and "эталонную кривую заменили" in check["refusal"]["message"]
    assert len(journal(weekly)) == 1
    assert "нет эталонной кривой" in ask(weekly, BENCH)["compare_problem"]


def test_a_curve_of_a_closed_appointment_waits_for_nobody(weekly):
    """The same adapter appointed again is another appointment: what was measured for the first one is not its curve."""
    def seen(card):
        return {"id": card["adapter"]["appointment"], "version": card["adapter"]["version"]}
    spare = adapter(weekly, "ВО.008")
    first = appoint(weekly)
    kit_passed(weekly)
    take(weekly)
    assert state(weekly)["session"]["checks"][-1]["approved"] is False
    later(weekly, minutes=1)
    second = appoint(weekly, spare, "проверяем вторым переходом", seen(first))
    later(weekly, minutes=1)
    again = appoint(weekly, reason="вернули прежний переход", current=seen(second))
    check = state(weekly)["session"]["checks"][-1]
    assert (again["adapter"]["number"], again["waiting"], check["approved"], check["result_text"]) == (
        "ВО.004", None, None, "кривая снята, но контрольный переход с тех пор сменили")
    assert approve(weekly, expect=409)["detail"] == control.NOT_WAITING


def test_the_approval_judges_the_stored_sweeps_and_not_the_words_beside_them(weekly):
    appoint(weekly)
    kit_passed(weekly)
    take(weekly, 1.020, 1.021, 1.06)
    with weekly["sessions"]() as session:   # as if the row said that the third connection agreed
        third = session.scalars(select(VnaBenchItemRow).where(VnaBenchItemRow.connection_no == 3)).one()
        third.result = {**third.result, "curve_measured": True}
        session.commit()
    assert approve(weekly, expect=422)["detail"] == "Подключения расходятся больше погрешности ВАЦ — снимите кривую заново"
    assert journal(weekly) == [] and ask(weekly, f"{CARD}/control-adapter")["curve"] is None


@pytest.mark.parametrize("number", [2, 3])
@pytest.mark.parametrize("trace", ONE_OUT)
def test_the_approval_judges_every_value_of_every_stored_sweep(weekly, trace, number):
    appoint(weekly)
    kit_passed(weekly)
    take(weekly)
    with weekly["sessions"]() as session:
        row = session.scalars(select(VnaBenchItemRow).where(VnaBenchItemRow.connection_no == number)).one()
        profile = session.get(VnaSessionRow, row.session_id).snapshot["profile"]
        stored = VnaSessionRepository(session).artifact(row.command_id)
        with evidence_unlocked(session, "production_vna_artifacts"):
            stored.content = sides(*ONE_OUT[trace])(profile)
            stored.sha256 = hashlib.sha256(stored.content).hexdigest()
        session.commit()
    assert approve(weekly, expect=422)["detail"] == "Подключения расходятся больше погрешности ВАЦ — снимите кривую заново"
    assert journal(weekly) == [] and ask(weekly, f"{CARD}/control-adapter")["curve"] is None


def test_a_check_begun_before_the_release_is_refused_by_the_journal_and_the_session_goes_on(weekly):
    """The run in the session was made by the marked file (before C4b): it names no curve in force."""
    appoint(weekly)
    kit_passed(weekly)
    take(weekly)
    approve(weekly)
    begin(weekly, "compare")
    with weekly["sessions"]() as session:
        row = session.scalars(select(VnaSessionRow)).one()
        row.steps = [{**step, "item": {key: value for key, value in (step.get("item") or {}).items() if key not in ("mode", "curve_id", "stand_use")} or None}
                     for step in row.steps]
        session.commit()
    check = connect(weekly, 1.021)
    assert (check["status"], check["mode"], check["refusal"]["message"]) == ("refused", "compare", NO_REFERENCE)
    assert (check["kind"], check["shared"]) == ("weekly", False)   # it did not say how the adapter was used: nothing is claimed
    begin(weekly, "compare")
    assert connect(weekly, 1.021)["status"] == "passed"


def test_the_first_curve_needs_a_reason_like_any_other(weekly):
    appoint(weekly)
    kit_passed(weekly)
    take(weekly)
    assert approve(weekly, reason="  ", expect=422)["detail"] == "Укажите причину — от 10 до 500 знаков"
    assert approve(weekly)["curve"]["reason"] != FIRST_CURVE
    with weekly["sessions"]() as session:
        third = session.scalars(select(VnaBenchItemRow).where(VnaBenchItemRow.connection_no == 3)).one()
        assert third.recorded_file_id is not None


def test_the_cards_say_why_what_the_checks_stand_on_does_not_change(weekly):
    """The keys of 0274 hold it whoever writes; the card says it in words and not «изменил другой пользователь»."""
    def edit(changes, expect=200):
        with weekly["sessions"]() as session:
            version = session.get(ProductionInstrumentRow, UUID(S2_INSTRUMENT)).version
        response = weekly["admin"].patch(CARD, json={"version": version, **changes}, headers=_csrf(weekly["admin"]))
        assert response.status_code == expect, response.text
        return response.json()
    appoint(weekly)
    kit_passed(weekly)
    take(weekly)
    curve = approve(weekly)["curve"]
    assert edit({"vna_app": ""}, 422)["detail"] == "Этому ВАЦ назначен контрольный переход ВО.004: пока он назначен, «Программу ВАЦ» не меняют"
    assert edit({"notes": "на стенде ОТК"})["instrument"]["notes"] == "на стенде ОТК"   # the rest of the card is as it was
    address = f"/api/production/instruments/{weekly['ids']['control']}/files/{curve['file']['id']}"
    refused = weekly["admin"].delete(address, headers=_csrf(weekly["admin"]))
    assert refused.status_code == 422 and "запись журнала" in refused.json()["detail"]
