"""The chain the screen showed (22.12.2026). `/plan` and «Измерить» are two requests and the second one plans again: when a
link drops out in between, the sweep would be corrected by the file of an adapter that is not on the port. The plan answer
carries `chain_token` — what its correction will use; a capture sent with it starts only through that very chain, else
`chain_changed` before anything is queued. Without a token the capture is what it was."""

import copy
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.modules.production.infrastructure import (ProductionInstrumentFileRow, ProductionInstrumentRow,
                                                   ProductionOperationRow, ProductionTaskRow)
from app.modules.production.mating_infrastructure import InstrumentMatingRow
from app.modules.production.rf_infrastructure import RfRepository
from app.modules.production.vna_session_infrastructure import VnaBenchItemRow, VnaSessionRow
from app.shared.persistence import AuditEventRow
from app.workflows import vna_bench_api as api
from app.workflows import vna_plan_api
from tests.identity.test_api_tokens import _csrf, tokens_api  # noqa: F401 — fixtures `env` depends on
from tests.production.test_api import production_api  # noqa: F401
from tests.warehouse.test_vna_jobs import capture  # noqa: F401
from tests.workflows.test_coax_vswr_api import NORM
from tests.workflows.test_vna_bench_api import (  # noqa: F401 — helpers and fixtures shared with the bench tests
    REMEASURE,
    _events,
    _legacy_border_assembly,
    _legacy_border_item,
    calibrate,
    env,
    matings,
    port,
    post,
    retry,
    session_path,
    state,
    straight,
)
from tests.workflows.test_vna_bench_api_more import (_adapter_assembly, _kb_session, _real_plan_setup, _second_adapter,
                                                     _si_grid_session, _thru_file)
from tests.workflows.test_vna_bench_manual_chain import TARGET, bench  # noqa: F401 — the «своя сборка» stand
from tests.workflows.test_vna_bench_stand import _sma_mm, declare
from tests.workflows.test_vna_fixture_chain import card, network, profile_points

CHANGED = "Состав переходов изменился после показа плана: {} — обновите план и проверьте, что стоит на портах"
RETRY = "Прерванный замер шёл через другие переходы, чем показывает план: {} — повторить его нельзя: начните новый замер"
REPLACED = ("Состав переходов изменился после прошлого замера: {} — замените переход на порту и обновите страницу: план "
            "покажет новый состав")
NOTE = "После прошлого замера состав переходов другой: {} — поставьте на порты то, что показывает план"


def worn_to(env, instrument_id, total, resource=None):  # noqa: F811
    """The card's counter as entered once («начальное значение») and, when given, its own mating resource."""
    with env["sessions"]() as session:
        session.add(InstrumentMatingRow(id=uuid4(), instrument_id=UUID(str(instrument_id)), side="A", seq=1, delta=total,
                                        total_after=total, kind="initial", note="тест", source=None, actor="тест",
                                        created_at=env["clock"].now - timedelta(days=30)))
        if resource is not None:
            registry = RfRepository(session)
            registry.save(UUID(str(instrument_id)), replace(registry.get(UUID(str(instrument_id))), mating_resource=resource))
        session.commit()


def mate_on_the_card(env, instrument_id, delta=1):  # noqa: F811
    """«+1 сочленение» on the instrument card: nothing of the bench session moves."""
    response = env["admin"].post(f"/api/production/instruments/{instrument_id}/matings",
                                 json={"end": "A", "delta": delta, "kind": "manual"}, headers=_csrf(env["admin"]))
    assert response.status_code == 200, response.text


def shown(env, target):  # noqa: F811
    return post(env, session_path(state(env), "/plan"), {"target": target})


def press(env, target, token=None, expect=200, reason=REMEASURE):  # noqa: F811
    """«Измерить» with the token of the plan the screen shows (None — a screen that does not send it)."""
    view = state(env)
    body = {"version": view["session"]["version"], "target": target, "reason": reason}
    return post(env, session_path(view, "/items"), body if token is None else {**body, "chain_token": token}, expect)


def stored(env):  # noqa: F811
    """Everything a capture could have written: the session row, the ledger, the items, the journal."""
    with env["sessions"]() as session:
        row = session.scalar(select(VnaSessionRow))
        return (row.version, row.state, copy.deepcopy(row.steps), copy.deepcopy(row.snapshot),
                *(session.scalar(select(func.count()).select_from(table))
                  for table in (InstrumentMatingRow, VnaBenchItemRow, AuditEventRow)))


def only_worn(env, before, ends=2) -> bool:  # noqa: F811
    """A refused press has left nothing but the wear of the cable ends: the object was on them and comes off (`_book_refused`) — once
    for the same object. `ends` is 1 for a repeated connection through an adapter: the adapter stays on its cable, as in an accepted one."""
    now, note = stored(env), api.REFUSED_BOOKED
    bare = lambda snapshot: {k: v for k, v in snapshot.items() if k != note}  # noqa: E731
    assert now[:3] == before[:3] and now[5] == before[5] and bare(now[3]) == bare(before[3])
    assert now[4] - before[4] == (0 if now[3][note] == before[3].get(note) else ends)
    return True


def refused(env, before, answer, ends=2):  # noqa: F811
    """The refusal in the envelope of every bench refusal; nothing for the agent."""
    assert set(answer) == {"detail"} and set(answer["detail"]) == {"code", "message"}
    assert answer["detail"]["code"] == "chain_changed"
    assert only_worn(env, before, ends) and env["stub"].poll() is None
    return answer["detail"]["message"]


# ---- own assembly: the automatic chain -------------------------------------------------------------------------------

def test_the_shown_chain_is_measured_and_the_token_stays_out_of_the_run(bench):  # noqa: F811
    plan = shown(bench, TARGET)
    assert isinstance(plan["chain_token"], str) and [a["number"] for a in plan["adapters"]] == ["ВО.050"]
    press(bench, TARGET, plan["chain_token"])
    bench["stub"].drive()
    item = state(bench)["session"]["items"][-1]
    assert item["verdict"]["code"] == "pass" and "chain_token" not in item["plan"]
    assert matings(bench, UUID(bench["adapters"]["Y"])) == 2
    assert "chain_token" not in str(stored(bench)[2:4])
    refused_plan = shown(bench, {**TARGET, "chain1": [], "chain2": []})   # side А does not mate the cable directly
    assert refused_plan["refusal"] and "chain_token" not in refused_plan   # nothing would be measured


def test_a_mating_that_exhausts_the_shown_adapter_refuses_the_start(bench):  # noqa: F811
    other = _sma_mm(bench, "ВО.055")
    worn_to(bench, bench["adapters"]["Y"], 4, resource=5)
    plan = shown(bench, TARGET)
    assert [a["number"] for a in plan["adapters"]] == ["ВО.050"]
    mate_on_the_card(bench, bench["adapters"]["Y"])   # the 5th of 5: allowed, and the last one
    before = stored(bench)
    message = refused(bench, before, press(bench, TARGET, plan["chain_token"], expect=409))
    assert message == CHANGED.format("порт 1: ВО.050 (ресурс исчерпан: 5 из 5) → ВО.055")
    again = shown(bench, TARGET)
    assert again["chain_token"] != plan["chain_token"] and [a["number"] for a in again["adapters"]] == ["ВО.055"]
    press(bench, TARGET, again["chain_token"])   # the operator put ВО.055 on and refreshed the plan
    bench["stub"].drive()
    assert state(bench)["session"]["items"][-1]["verdict"]["code"] == "pass" and matings(bench, other) == 2


def test_a_file_that_reaches_its_control_limit_refuses_the_start_and_a_screen_without_the_token_goes_on(bench):  # noqa: F811
    other = _sma_mm(bench, "ВО.055")
    plan = shown(bench, TARGET)
    mate_on_the_card(bench, bench["adapters"]["Y"], delta=100)   # СТО 15.3: 100 matings since the measurement
    before = stored(bench)
    message = refused(bench, before, press(bench, TARGET, plan["chain_token"], expect=409))
    assert message == CHANGED.format("порт 1: ВО.050 → ВО.055")
    press(bench, TARGET)   # the released screen: as on main, through what the program picks now
    bench["stub"].drive()
    assert state(bench)["session"]["items"][-1]["verdict"]["code"] == "pass"
    assert matings(bench, other) == 2 and matings(bench, UUID(bench["adapters"]["Y"])) == 100


def test_a_manual_link_that_lost_its_correction_refuses_the_start(bench):  # noqa: F811
    """The same adapter on the port, but its reflection would stay in the result: the operator has not seen that."""
    chain = {**TARGET, "chain1": [bench["adapters"]["Y"]], "chain2": [], "chain_confirmed": True}
    plan = shown(bench, chain)
    assert plan["refusal"] is None and not any("Поправка" in w for w in plan["chain"]["warnings"])
    mate_on_the_card(bench, bench["adapters"]["Y"], delta=100)
    message = refused(bench, stored(bench), press(bench, chain, plan["chain_token"], expect=409))
    assert message == CHANGED.format("порт 1: ВО.050 → ВО.050 без поправки")


def test_a_token_that_is_not_one_and_a_token_of_another_plane_are_refused(bench):  # noqa: F811
    plan = shown(bench, TARGET)
    before = stored(bench)
    message = refused(bench, before, press(bench, TARGET, "мусор", expect=409))
    assert message == CHANGED.format("показанный состав не прочитан → порт 1: ВО.050; порт 2: напрямую")
    foreign = ".".join(["0" * 64, *plan["chain_token"].split(".")[1:]])   # the same links on another plane
    message = refused(bench, before, press(bench, TARGET, foreign, expect=409))
    assert message == CHANGED.format("другая плоскость калибровки")
    view = state(bench)
    body = {"version": view["session"]["version"], "target": TARGET, "chain_token": ""}
    post(bench, session_path(view, "/items"), body, expect=422)   # an empty string is not «no token»


# ---- СИ: the chain is the operator's, its files are the server's -----------------------------------------------------

def test_a_si_fixture_with_a_new_file_refuses_the_start_and_the_repeat(env):  # noqa: F811
    calibrate(env)
    points = profile_points(env)
    fixture = card(env, "СИ.061", (port(), port()), data=network(points, 1.0))
    target = dict(kind="instrument", instrument_id=str(env["ids"]["dut"]), right=[dict(instrument_id=str(fixture))])
    plan = shown(env, target)
    assert plan["refusal"] is None, plan["refusal"]
    turned = shown(env, {**target, "right": [dict(instrument_id=str(fixture), reversed=True)]})
    assert turned["chain_token"] != plan["chain_token"]
    message = refused(env, stored(env), press(env, target, turned["chain_token"], expect=409))
    assert message == CHANGED.format("порт 2: СИ.061 (обратно) → СИ.061")

    def new_file(seed):
        with env["sessions"]() as session:
            old = session.scalar(select(ProductionInstrumentFileRow).where(
                ProductionInstrumentFileRow.instrument_id == fixture).order_by(ProductionInstrumentFileRow.uploaded_at.desc()))
            session.add(ProductionInstrumentFileRow(id=uuid4(), instrument_id=fixture, kind=old.kind, file_name=old.file_name,
                        content=bytes(old.content) + f"! {seed}\n".encode(), uploaded_by=old.uploaded_by,
                        uploaded_at=old.uploaded_at.replace(tzinfo=env["clock"].now.tzinfo) + timedelta(minutes=1)))
            session.commit()
    new_file("новый замер")
    message = refused(env, stored(env), press(env, target, plan["chain_token"], expect=409))
    assert message == CHANGED.format("порт 2: СИ.061 → СИ.061 с другим файлом замера")
    fresh = shown(env, target)["chain_token"]
    env["stub"].dut_vswr = 1.065
    press(env, target, fresh)
    env["stub"].drive()
    _legacy_border_item(env)   # an old series «на границе»: its repeat connection takes the chain of the run
    view = state(env)
    item = view["session"]["items"][0]
    path = session_path(view, f"/items/{item['id']}/connections")
    message = refused(env, stored(env), post(env, path, {"version": view["session"]["version"],
                                                         "chain_token": plan["chain_token"]}, 409), ends=1)
    assert message == CHANGED.format("порт 2: СИ.061 → СИ.061 с другим файлом замера")
    post(env, path, {"version": view["session"]["version"], "chain_token": fresh})
    env["stub"].drive()
    assert [c["no"] for c in state(env)["session"]["items"][0]["connections"]][:2] == [1, 2]


def test_a_lost_sweep_is_repeated_only_with_the_chain_on_the_screen(env):  # noqa: F811
    straight(env)
    calibrate(env)
    fixture = card(env, "СИ.061", (port(), port(male=False)), data=network(profile_points(env), 1.0))
    direct = dict(kind="instrument", instrument_id=str(env["ids"]["dut"]))
    chained = {**direct, "right": [dict(instrument_id=str(fixture))]}
    token, other = shown(env, chained)["chain_token"], shown(env, direct)["chain_token"]
    env["stub"].errors["capture"] = "ВАЦ не ответил за 120 с на «capture»"
    press(env, chained, token)
    env["stub"].drive()
    del env["stub"].errors["capture"]
    view, before = state(env), stored(env)
    answer = retry(env, view, 409, chain_token=other)
    assert answer["detail"]["code"] == "chain_changed" and stored(env) == before   # the lost sweep is not counted yet
    # No plan brings the stored chain back, so it does not send for a new plan: it names both and says what works.
    assert answer["detail"]["message"] == RETRY.format("порт 2: СИ.061, в плане напрямую")
    retry(env, view, chain_token=token)
    env["stub"].drive()
    assert state(env)["session"]["items"][0]["verdict"] is not None
    assert matings(env, fixture) == 2   # both its sides once: the lost sweep and its repeat are one connection


def test_the_reading_before_a_repeat_does_not_hide_the_chain_of_the_lost_sweep(env):  # noqa: F811
    """«Повторить» reads the device first; that reading gets no answer either. The second «Повторить» runs the same sweep:
    the chain is compared again, though the step the session stands on has none."""
    straight(env)
    calibrate(env)
    fixture = card(env, "СИ.061", (port(), port(male=False)), data=network(profile_points(env), 1.0))
    direct = dict(kind="instrument", instrument_id=str(env["ids"]["dut"]))
    chained = {**direct, "right": [dict(instrument_id=str(fixture))]}
    token, other = shown(env, chained)["chain_token"], shown(env, direct)["chain_token"]
    env["stub"].errors["capture"] = "ВАЦ не ответил за 120 с на «capture»"
    press(env, chained, token)
    env["stub"].drive()
    env["stub"].errors = {"device_status": "ВАЦ: The operation has timed out."}
    view = state(env)
    retry(env, view, chain_token=token)
    env["stub"].drive()
    env["stub"].errors = {}
    view, before = state(env), stored(env)
    assert view["session"]["can_retry"] is True
    answer = retry(env, view, 409, chain_token=other)
    assert answer["detail"]["code"] == "chain_changed" and stored(env) == before
    retry(env, view, chain_token=token)
    env["stub"].drive()
    assert state(env)["session"]["items"][0]["verdict"] is not None and matings(env, fixture) == 2


def test_a_lost_sweep_whose_adapter_is_used_up_is_measured_anew(bench):  # noqa: F811
    """The advice of that refusal works: a new measurement goes through the plan's own chain — in the same session since
    22.12.2026, on the calibration it has (before, only a stop and a new session were left)."""
    y, second = UUID(bench["adapters"]["Y"]), _sma_mm(bench, "ВО.055")
    worn_to(bench, y, 499)
    press(bench, TARGET, shown(bench, TARGET)["chain_token"])
    bench["stub"].errors["capture"] = "ВАЦ не ответил за 120 с на «capture»"
    bench["stub"].drive()
    del bench["stub"].errors["capture"]
    mate_on_the_card(bench, y)
    plan = shown(bench, TARGET)   # read again while the session waits: the 500th is used up, the plan takes another
    assert [a["number"] for a in plan["adapters"]] == ["ВО.055"]
    view, before = state(bench), stored(bench)
    answer = retry(bench, view, 409, chain_token=plan["chain_token"])
    assert answer["detail"] == dict(code="chain_changed", message=RETRY.format(
        "порт 1: ВО.050 (ресурс исчерпан: 500 из 500), в плане ВО.055")) and stored(bench) == before
    press(bench, TARGET, plan["chain_token"])
    bench["stub"].drive()
    view = state(bench)
    assert view["session"]["items"][-1]["verdict"]["code"] == "pass" and matings(bench, second) == 2
    assert view["calibration"]["valid"] and len(view["session"]["items"]) == 2


def test_the_page_opened_again_after_a_lost_sweep_decides_nothing(bench):  # noqa: F811
    """Review of #1587: the page posts `/preview` by itself after every plan. After a lost 500th sweep the plan still shows the
    used-up adapter; counted, left and replaced behind it, «Измерить» would sweep through that adapter and correct by the file of
    another one. The automatic request changes nothing: the lost sweep waits for the operator, whose start is refused in words."""
    y, second = UUID(bench["adapters"]["Y"]), _sma_mm(bench, "ВО.055")
    worn_to(bench, y, 499)
    assert look(bench, TARGET) == ["ВО.050"]
    press(bench, TARGET)
    bench["stub"].errors["capture"] = "ВАЦ не ответил за 120 с на «capture»"
    bench["stub"].drive()
    del bench["stub"].errors["capture"]
    before = stored(bench)
    assert look(bench, TARGET) == ["ВО.050"]
    assert stored(bench) == before and state(bench)["session"]["can_retry"] is True
    answer = press(bench, TARGET, expect=409)
    assert answer["detail"] == dict(code="chain_changed", message=REPLACED.format(
        "порт 1: ВО.050 (ресурс исчерпан: 500 из 500) → ВО.055"))
    assert matings(bench, y) == 499 + 2 and matings(bench, second) == 0
    assert look(bench, TARGET) == ["ВО.055"]   # now the operator decided: the plan shows what the next sweep needs
    press(bench, TARGET)
    bench["stub"].drive()
    assert through(bench) == ["ВО.055"] and state(bench)["session"]["items"][-1]["verdict"]["code"] == "pass"


def test_after_a_lost_sweep_used_the_adapter_up_the_old_chain_cannot_come_back(bench):  # noqa: F811
    """A screen without the token, the lost sweep was the 500th: the next start is refused with «замените переход на порту».
    From here «Повторить» would correct the new adapter by the file of the old one, and the plan would go on showing the old
    one if the lost sweep were not counted — so the refusal leaves the lost step behind and keeps its matings."""
    y, second = UUID(bench["adapters"]["Y"]), _sma_mm(bench, "ВО.055")
    worn_to(bench, y, 499)
    assert look(bench, TARGET) == ["ВО.050"]
    press(bench, TARGET)
    bench["stub"].errors["capture"] = "ВАЦ не ответил за 120 с на «capture»"
    bench["stub"].drive()
    del bench["stub"].errors["capture"]
    assert state(bench)["session"]["can_retry"] is True and matings(bench, y) == 499
    answer = press(bench, TARGET, expect=409)
    assert answer["detail"] == dict(code="chain_changed", message=REPLACED.format(
        "порт 1: ВО.050 (ресурс исчерпан: 500 из 500) → ВО.055"))
    view = state(bench)
    assert view["session"]["state"] == "ready" and view["session"]["can_retry"] is False and view["calibration"]["valid"]
    assert matings(bench, y) == 499 + 2
    retry(bench, view, 409)
    assert look(bench, TARGET) == ["ВО.055"]   # what the refusal says works: the plan shows the new adapter
    press(bench, TARGET)
    bench["stub"].drive()
    assert through(bench) == ["ВО.055"] and matings(bench, second) == 2 and matings(bench, y) == 499 + 2
    assert state(bench)["session"]["items"][-1]["verdict"]["code"] == "pass"


# ---- a screen that sends no token ------------------------------------------------------------------------------------
# The screen before the stand window starts on a plan it read earlier: «Перемерить» posts `/items` with the same target, and
# the plan of the next object may be read while the last sweep still runs. The adapter of that sweep is still on the port;
# when the sweep used up its resource, the pick takes another one by itself.

def look(env, target):  # noqa: F811
    """What that screen does when the page is opened again: the plan, and at once its screen on the instrument."""
    plan = shown(env, target)
    view = state(env)
    post(env, session_path(view, "/preview"), {"version": view["session"]["version"], "target": target})
    env["stub"].drive()
    return [a["number"] for a in plan["adapters"]]


def through(env):  # noqa: F811
    """The adapters the last run of the session is corrected by."""
    with env["sessions"]() as session:
        row = session.scalar(select(VnaSessionRow))
        run = api._runs(row)[-1]
        found = run["adhoc"]["adapters"] if run["kind"] == "adhoc" else run["assembly"]["adapters"]
        return [a.get("number") or a["inventory_number"] for a in found]


def test_a_repeat_without_the_token_never_corrects_by_an_adapter_that_is_not_on_the_port(bench):  # noqa: F811
    y, second = UUID(bench["adapters"]["Y"]), _sma_mm(bench, "ВО.055")
    worn_to(bench, y, 499)
    assert look(bench, TARGET) == ["ВО.050"]
    press(bench, TARGET)   # the 500th mating is allowed
    bench["stub"].drive()
    for number in (None, "FRX.M.2"):   # the number of the next piece is typed without a new plan either
        message = refused(bench, stored(bench), press(bench, {**TARGET, "factory_number": number}, expect=409))
        assert message == REPLACED.format("порт 1: ВО.050 (ресурс исчерпан: 500 из 500) → ВО.055")
    # What it says works: the page is opened again, the plan shows the new chain and says what it replaced.
    assert shown(bench, TARGET)["adapter_note"] == NOTE.format("порт 1: ВО.050 (ресурс исчерпан: 500 из 500) → ВО.055")
    assert look(bench, TARGET) == ["ВО.055"]
    # Another adapter does not make another assembly: this is a re-measure (СТО 12.4.1) and needs its reason.
    assert press(bench, TARGET, expect=409, reason="")["detail"]["code"] == "remeasure_reason"
    press(bench, TARGET)
    bench["stub"].drive()
    assert through(bench) == ["ВО.055"] and matings(bench, second) == 2 and matings(bench, y) == 499 + 2
    item = state(bench)["session"]["items"][-1]
    assert item["verdict"]["code"] == "pass" and item["remeasure_reason"] == REMEASURE
    assert _events(bench, "production.vna_bench_remeasure") == 1
    assert "adapter_note" not in item["plan"] and "adapter_note" not in shown(bench, TARGET)   # said by that plan only
    press(bench, TARGET)   # its own repeat goes on as before
    bench["stub"].drive()
    assert matings(bench, second) == 4


@pytest.mark.parametrize("how", ["item", "session", "stand", "hand"])
def test_an_adapter_the_operator_named_himself_starts_at_once(bench, how):  # noqa: F811
    """He says what stands on the port now: for this item, by `/ports`, on the stand, or the whole chain by hand."""
    y, second = UUID(bench["adapters"]["Y"]), _sma_mm(bench, "ВО.055")
    worn_to(bench, y, 499)
    press(bench, TARGET)
    bench["stub"].drive()
    press(bench, TARGET, expect=409)
    target = TARGET
    if how == "item":
        target = {**TARGET, "port1": str(second)}
    elif how == "session":
        view = state(bench)
        post(bench, session_path(view, "/ports"), {"version": view["session"]["version"], "port1": str(second)})
    elif how == "stand":
        declare(bench, 1, [second])
    else:
        target = {**TARGET, "chain1": [str(second)], "chain2": [], "chain_confirmed": True}
    press(bench, target)
    bench["stub"].drive()
    assert through(bench) == ["ВО.055"]


def test_the_next_assembly_is_held_until_its_plan_is_read_after_the_sweep(bench):  # noqa: F811
    """Re-review #1580: the plan of the next assembly is read while the sweep of this one runs. Its matings are booked with
    the result, so that plan still shows the adapter — and the bench is busy, so no `/preview` follows it."""
    worn_to(bench, bench["adapters"]["Y"], 499)
    _sma_mm(bench, "ВО.055")
    other = {**TARGET, "length_mm": 151}
    press(bench, TARGET)
    assert [a["number"] for a in shown(bench, other)["adapters"]] == ["ВО.050"]
    bench["stub"].drive()
    message = refused(bench, stored(bench), press(bench, other, expect=409))
    assert message == REPLACED.format("порт 1: ВО.050 (ресурс исчерпан: 500 из 500) → ВО.055")
    assert look(bench, other) == ["ВО.055"]
    press(bench, other)
    bench["stub"].drive()
    assert through(bench) == ["ВО.055"]
    press(bench, TARGET)   # ВО.055 is on the port now, whatever the first assembly went through
    bench["stub"].drive()
    assert through(bench) == ["ВО.055"]


def test_an_assembly_planned_during_the_sweep_of_an_instrument_is_held_too(bench):  # noqa: F811
    """Whatever the last sweep measured, its adapter is what stands on the port: here the fixture of a СИ."""
    y = bench["adapters"]["Y"]
    worn_to(bench, y, 499)
    _sma_mm(bench, "ВО.055")
    press(bench, dict(kind="instrument", instrument_id=str(bench["ids"]["dut"]), right=[dict(instrument_id=y)]))
    assert [a["number"] for a in shown(bench, TARGET)["adapters"]] == ["ВО.050"]
    bench["stub"].drive()
    message = refused(bench, stored(bench), press(bench, TARGET, expect=409))
    assert message == REPLACED.format("порт 1: напрямую → ВО.055; порт 2: ВО.050 (ресурс исчерпан: 500 из 500) → напрямую")
    assert look(bench, TARGET) == ["ВО.055"]
    press(bench, TARGET)
    bench["stub"].drive()
    assert through(bench) == ["ВО.055"]


def test_the_next_task_scanned_during_a_sweep_is_held_too(env, monkeypatch):  # noqa: F811
    """The same for two КБ tasks on the instrument grid, where the plan is made anew for every start."""
    task_id, _operation_id, cards = _real_plan_setup(env, monkeypatch, [(n, 1) for n in ("СИ.054", "СИ.055", "СИ.056")])
    for number, card_id in cards.items():
        _thru_file(env, card_id, number, 10e6, env["clock"].now)
    second_task = uuid4()
    with env["sessions"]() as session:
        session.add(ProductionTaskRow(id=second_task, number="VNA-S", source_idempotency_key="vna-s", source_fingerprint="x",
                    version=1, created_at=env["clock"].now, project="Тест", item="КБ-2", name="Кабель 2", quantity=1,
                    status="Запущено", launched_by="Admin"))
        session.flush()
        session.add(ProductionOperationRow(id=uuid4(), task_id=second_task, position=1, code="VSWR", stage="Контроль",
                    description="Контроль КСВН", seconds_per_unit=1, setup_seconds=1, norm_seconds=2))
        session.commit()
    _si_grid_session(env)
    first, scanned = (dict(kind="assembly", task_id=str(i), position=1) for i in (task_id, second_task))
    worn_to(env, cards["СИ.054"], 499)
    assert look(env, first) == ["СИ.050", "СИ.054", "СИ.051", "СИ.055"]
    press(env, first)
    assert [a["number"] for a in shown(env, scanned)["adapters"]] == ["СИ.050", "СИ.054", "СИ.051", "СИ.055"]
    env["stub"].drive()
    message = refused(env, stored(env), press(env, scanned, expect=409))
    assert "СИ.054 (ресурс исчерпан: 500 из 500) → СИ.050 + СИ.055" in message
    assert look(env, scanned) == ["СИ.050", "СИ.055", "СИ.051", "СИ.056"]
    press(env, scanned)
    env["stub"].drive()
    assert through(env) == ["СИ.050", "СИ.055", "СИ.051", "СИ.056"]


def test_a_kb_on_the_instrument_grid_is_repeated_through_the_same_adapter_or_not_at_all(env, monkeypatch):  # noqa: F811
    """The other chain picked anew at every start (`_grid_assembly`). Here a link may stay uncorrected: S2VNA then removes the
    same adapters before and after, so the new plan is known by its step and not by its de-embedding."""
    task_id, _operation_id, cards = _real_plan_setup(env, monkeypatch, [(n, 1) for n in ("СИ.054", "СИ.055", "СИ.056")])
    for module in (vna_plan_api, api):   # from 10 МГц: the file of an adapter past its control still bounds its reflection
        monkeypatch.setattr(module, "task_norm", lambda *args: {**NORM, "bandMhz": [10, 3000]})
    for number, card_id in cards.items():
        _thru_file(env, card_id, number, 10e6, env["clock"].now - timedelta(days=400))
    _si_grid_session(env)
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    assert look(env, target) == ["СИ.050", "СИ.054", "СИ.051", "СИ.055"]
    worn_to(env, cards["СИ.054"], 499)
    press(env, target)
    env["stub"].drive()
    before = stored(env)
    message = refused(env, before, press(env, target, expect=409))
    assert message == REPLACED.format(
        "порт 1: СИ.050 + СИ.054 без поправки (ресурс исчерпан: 500 из 500) → СИ.050 + СИ.055 без поправки; "
        "порт 2: СИ.051 (обратно) + СИ.055 (обратно) без поправки → СИ.051 (обратно) + СИ.056 (обратно) без поправки")
    assert look(env, target) == ["СИ.050", "СИ.055", "СИ.051", "СИ.056"]
    press(env, target)
    env["stub"].drive()
    assert through(env) == ["СИ.050", "СИ.055", "СИ.051", "СИ.056"]


def test_an_assembly_refused_for_its_adapter_was_connected_through_it(bench):  # noqa: F811
    """«Замените переход на порту»: the assembly comes off with the used-up adapter. The same assembly accepted next is another
    connection — unlike a refusal about the request itself (an old page), after which it stays."""
    y, second, cable = UUID(bench["adapters"]["Y"]), _sma_mm(bench, "ВО.055"), bench["ids"]["cable1"]
    worn_to(bench, y, 499)
    before = shown(bench, TARGET)["chain_token"]
    press(bench, TARGET, before)
    bench["stub"].drive()
    start = matings(bench, cable)
    other = {**TARGET, "length_mm": 151}   # the next assembly, screwed to the adapter that is on the port
    for _ in range(2):
        assert press(bench, other, before, expect=409)["detail"]["code"] == "chain_changed"
    assert matings(bench, cable) == start + 1   # at once, and once
    press(bench, other, shown(bench, other)["chain_token"])
    bench["stub"].drive()
    assert state(bench)["session"]["items"][-1]["verdict"]["code"] == "pass" and matings(bench, second) == 2
    assert matings(bench, cable) == start + 2


@pytest.mark.parametrize("number", ["FRX.M.1", None])
def test_a_lost_sweep_that_used_the_adapter_up_is_one_joint_for_the_refused_press(bench, number):  # noqa: F811
    """The sweep hangs on the last mating of the adapter; pressed again with the old plan — «замените переход». The lost connection is
    counted for good, and the refused press was about the very same one, however often it is pressed; an assembly without a number may
    be the next of the batch."""
    y, target, ends = UUID(bench["adapters"]["Y"]), {**TARGET, "factory_number": number}, [bench["ids"][k] for k in ("cable1", "cable2")]
    _sma_mm(bench, "ВО.055")   # the plan takes it instead
    worn_to(bench, y, 499)
    token = shown(bench, target)["chain_token"]
    start = [matings(bench, cable) for cable in ends]
    press(bench, target, token)
    bench["stub"].errors["capture"] = "ВАЦ не ответил за 120 с на «capture»"
    bench["stub"].drive()
    del bench["stub"].errors["capture"]
    for _ in range(2):   # the window reads the session again after a refusal, not the plan: it can be pressed again as it is
        assert press(bench, target, token, expect=409)["detail"]["code"] == "chain_changed"
        assert [matings(bench, cable) - count for cable, count in zip(ends, start)] == ([1, 1] if number else [2, 2])
    assert matings(bench, y) == 499 + 2   # both its ends, for the lost connection


def test_a_session_where_nothing_was_used_up_keeps_its_steps_as_they_were(bench):  # noqa: F811
    """The mark is written only when a used-up adapter was replaced: any other preview stores what it stored."""
    look(bench, TARGET)
    press(bench, TARGET)
    bench["stub"].drive()
    look(bench, TARGET)
    _sma_mm(bench, "ВО.049")   # another adapter sorts first now: main's own switch, not this rule's
    look(bench, TARGET)
    press(bench, TARGET)
    bench["stub"].drive()
    assert through(bench) == ["ВО.049"]
    with bench["sessions"]() as session:
        items = [step.get("item") or {} for step in session.scalar(select(VnaSessionRow.steps))]
    assert any(item.get("preview") for item in items) and not any("shown_chain" in item for item in items)


# ---- КБ: judged again before every sweep -----------------------------------------------------------------------------

def test_a_kb_adapter_that_loses_its_correction_refuses_the_start_and_the_new_plan_says_so(env, monkeypatch):  # noqa: F811
    task_id, adapter_id, content, file_name, _ = _adapter_assembly(env, monkeypatch)
    other = _second_adapter(env, content, file_name)
    _kb_session(env, task_id)
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    plan = shown(env, target)
    assert "поправку вносит ERP" in plan["connection_hint"] and plan["adapters"][0]["characterized"]
    elsewhere = shown(env, {**target, "port1": str(other)})["chain_token"]
    message = refused(env, stored(env), press(env, target, elsewhere, expect=409))
    assert message == CHANGED.format("порт 1: СИ.021 → СИ.020")
    mate_on_the_card(env, adapter_id, delta=100)
    message = refused(env, stored(env), press(env, target, plan["chain_token"], expect=409))
    assert message == CHANGED.format("порт 1: СИ.020 → СИ.020 без поправки")
    again = shown(env, target)   # «обновите план»: the card says it too, not what the session opened with
    assert again["adapters"][0]["characterized"] is False and "100 сочленений" in again["adapter_note"]
    assert "поправка на переход СИ.020 не внесена" in again["connection_hint"] and again["refusal"] is None
    env["stub"].dut_vswr = 1.5   # exactly the norm: the old rule stored such a measurement «на границе»
    press(env, target, again["chain_token"])
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    assert item["verdict"] and "поправка на переход СИ.020 не внесена" in item["verdict"]["reason"]
    _legacy_border_assembly(env)   # the repeat of an old «на границе» compares the chain it judges again
    view = state(env)
    path = session_path(view, f"/items/{item['id']}/connections")
    message = refused(env, stored(env), post(env, path, {"version": view["session"]["version"],
                                                         "chain_token": plan["chain_token"]}, 409), ends=1)
    assert message == CHANGED.format("порт 1: СИ.020 → СИ.020 без поправки")
    post(env, path, {"version": view["session"]["version"], "chain_token": again["chain_token"]})


# ---- the token itself ------------------------------------------------------------------------------------------------

A, B, C = ("11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222",
           "33333333-3333-4333-8333-333333333333")
CABLE = "44444444-4444-4444-8444-444444444444"


def _row(end="B", plane=CABLE):
    return SimpleNamespace(snapshot={"cables": [{"instrument_id": plane, "inventory_number": "СИ.100", "end": end},
                                                {"instrument_id": plane, "inventory_number": "СИ.101", "end": end}]})


def _link(instrument_id, side="left", order=0, **changes):
    return {**dict(side=side, order=order, instrument_id=instrument_id, number="ВО.050", name="Переход", reversed=False,
                   file_id=f"файл {instrument_id}", sha256=instrument_id.replace("-", "") * 2, correction=True), **changes}


def _token(*links, row=None):
    return api._chain_token(row or _row(), dict(kind="adhoc", adhoc=dict(adapters=list(links))))


def _decides(*links, row=None):
    """The part the start is refused by (`_refuse_changed_chain`); the short links behind it only name what was shown."""
    return _token(*links, row=row).split(".")[0]


def test_the_token_is_stable_and_moves_with_everything_the_correction_uses():
    chain = [_link(A), _link(B, order=1), _link(C, side="right")]
    token, decides = _token(*chain), _decides(*chain)
    assert _token(*copy.deepcopy(chain)) == token
    assert _token(*reversed(chain)) == token   # the order is the chain's own, not the list's
    assert _token(*(dict(reversed(list(one.items()))) for one in chain)) == token   # nor the keys'
    assert _token(*(dict(one, number="СИ.900", name="Другое имя", text="x", problem="") for one in chain)) == token
    changed = {
        "another adapter": [_link("55555555-5555-4555-8555-555555555555", file_id=chain[0]["file_id"], sha256=chain[0]["sha256"]),
                            *chain[1:]],
        "another order": [dict(chain[0], order=1), dict(chain[1], order=0), chain[2]],
        "another side": [chain[0], chain[1], dict(chain[2], side="left", order=2)],
        "another orientation": [dict(chain[0], reversed=True), *chain[1:]],
        "another file": [dict(chain[0], file_id="файл 2"), *chain[1:]],
        "another content of the file": [dict(chain[0], sha256="f" * 64), *chain[1:]],
        "no correction": [dict(chain[0], correction=False), *chain[1:]],
        "one link less": chain[:2]}
    found = {name: _decides(*links) for name, links in changed.items()}
    assert len({decides, *found.values()}) == len(found) + 1, found
    assert _decides(*chain, row=_row(end="A")) != decides and _decides(*chain, row=_row(plane=C)) != decides
    # A run stored before the chains had an order and a correction mark reads as one corrected link per port.
    old = [{k: v for k, v in one.items() if k not in ("order", "correction")} for one in (chain[0], chain[2])]
    assert _token(*old) == _token(chain[0], chain[2])
    # An uncorrected link is marked as such: which file does not correct it is not the correction's business.
    loose = [dict(chain[0], correction=False), *chain[1:]]
    assert _token(dict(loose[0], file_id="файл 2", sha256="f" * 64), *loose[1:]) == _token(*loose)


def test_a_permanent_port_adapter_is_the_plane_and_the_token_fits_the_request():
    bare = _row()
    held = copy.deepcopy(bare)
    held.snapshot["cables"][0]["port_adapter"] = dict(instrument_id=B, inventory_number="СИ.006", end="B")
    assert _decides(_link(A), row=held) != _decides(_link(A), row=bare)
    longest = _token(*(_link(A, side=side, order=k) for side in ("left", "right") for k in range(4)))
    assert len(longest) <= api.ChainInput.model_fields["chain_token"].metadata[1].max_length
    assert api._shown_links(longest) and len(api._shown_links(longest)[0]) == 4
    assert api._shown_links(_token()) == [[], []]


@pytest.mark.parametrize("broken", ["", "мусор", "ab.cd", "0" * 64, "0" * 64 + ".x.y", "a.b.c.d"])
def test_a_broken_token_is_never_read_as_a_chain(broken):
    assert api._shown_links(broken) is None


def test_the_names_of_the_refusal_come_from_the_registry_not_from_the_token(bench):  # noqa: F811
    """The token is the client's text: only card ids are taken from it, and an unknown one is said to be unknown."""
    plan = shown(bench, TARGET)
    head, first, second = plan["chain_token"].split(".")
    forged = ".".join(["0" * 64, uuid4().hex + first[32:], second])
    message = press(bench, TARGET, forged, expect=409)["detail"]["message"]
    assert message == CHANGED.format("порт 1: переход не из реестра СИ → ВО.050")
    with bench["sessions"]() as session:
        assert session.get(ProductionInstrumentRow, UUID(bench["adapters"]["Y"])) is not None and head


def test_a_lost_own_assembly_is_repeated_only_through_the_chain_the_person_has_set(bench):  # noqa: F811
    """«Сменить» on the screen after the lost sweep: the other adapter stands on the port, the step corrects by the first one."""
    y, second = bench["adapters"]["Y"], str(_sma_mm(bench, "ВО.055"))
    manual = {**TARGET, "chain1": [y], "chain2": [], "chain_confirmed": True}
    press(bench, manual)
    bench["stub"].errors["capture"] = "ВАЦ не ответил за 120 с на «capture»"
    bench["stub"].drive()
    del bench["stub"].errors["capture"]
    view, before = state(bench), stored(bench)
    failed = view["session"]["failure"]
    assert (failed["target"]["chain1"], failed["target"]["chain2"], failed["through"]) == ([y], [], "через ВО.050 (порт 1)")
    for chain, words in ((dict(chain1=[second], chain2=[]), "через ВО.055 (порт 1)"), (dict(chain1=[], chain2=[y]), "через ВО.050 (порт 2)"),
                         (dict(chain1=[y]), "через ВО.050 (порт 1)"), ({}, "через переходы автоподбора")):
        answer = retry(bench, view, 409, target={**TARGET, **chain})["detail"]
        assert answer["code"] == "other_target" and f"а на экране выбрано {failed['name']} {words} — верните прежние" in answer["message"], chain
    assert stored(bench) == before and bench["stub"].poll() is None
    retry(bench, view, target=manual)
    bench["stub"].drive()
    assert state(bench)["session"]["items"][-1]["verdict"]["code"] == "pass" and through(bench) == ["ВО.050"]


@pytest.mark.parametrize("said", ["the plan's token", "no token yet"])
def test_a_lost_kb_through_the_adapter_of_the_session_is_repeated_as_the_screen_shows_it(env, monkeypatch, said):  # noqa: F811
    """«заменить ▾» (`/ports`) puts СИ.021 on port 1 for the whole session: the screen draws it, but the КБ of a scan or a tile
    does not name it — and the step remembers it (review of #1613). Changing `/ports` leaves the failed step behind anyway."""
    task_id, planned, content, file_name, _ = _adapter_assembly(env, monkeypatch)
    other = _second_adapter(env, content, file_name)
    view, target = _kb_session(env, task_id), dict(kind="assembly", task_id=str(task_id), position=1)
    first = shown(env, target)["chain_token"]
    post(env, session_path(view, "/ports"), {"version": state(env)["session"]["version"], "port1": str(other)})
    press(env, target)
    env["stub"].errors["capture"] = "ВАЦ не ответил за 120 с на «capture»"
    env["stub"].drive()
    del env["stub"].errors["capture"]
    view, before = state(env), stored(env)
    failed, plan = view["session"]["failure"], shown(env, target)
    assert failed["through"] == "через СИ.021 (порт 1)" and failed["chain_token"] == plan["chain_token"] != first
    assert retry(env, view, 409, target=target, chain_token=first)["detail"]["code"] == "chain_changed"
    another = retry(env, view, 409, target={**target, "port1": str(planned)})["detail"]   # the screen names СИ.020 for this port
    assert another["code"] == "other_target" and (
        f"через СИ.021 (порт 1), а на экране выбрано {failed['name']} через СИ.020 (порт 1)" in another["message"]), another
    assert stored(env) == before and env["stub"].poll() is None
    retry(env, view, target=target, **({"chain_token": plan["chain_token"]} if said == "the plan's token" else {}))
    env["stub"].drive()
    assert state(env)["session"]["items"][-1]["verdict"] is not None and through(env) == ["СИ.021"]


def test_a_lost_automatic_chain_is_repeated_until_the_person_sets_another(bench):  # noqa: F811
    y, second = bench["adapters"]["Y"], str(_sma_mm(bench, "ВО.055"))
    press(bench, TARGET)
    bench["stub"].errors["capture"] = "ВАЦ не ответил за 120 с на «capture»"
    bench["stub"].drive()
    del bench["stub"].errors["capture"]
    view = state(bench)
    failed = view["session"]["failure"]
    assert "chain1" not in failed["target"] and failed["chain_token"] == shown(bench, TARGET)["chain_token"]
    for change in (dict(port1=second), dict(chain1=[second], chain2=[])):
        assert retry(bench, view, 409, target={**TARGET, **change})["detail"]["code"] == "other_target", change
    retry(bench, view, target={**TARGET, "port1": y})   # the very adapter of the step, named by hand
    bench["stub"].drive()
    assert state(bench)["session"]["items"][-1]["verdict"]["code"] == "pass"


def test_the_adapter_named_for_a_port_may_be_the_second_of_its_chain():
    """3,5 F–F on the cable, then the SMA adapter: `port1` names the SMA one."""
    first, second, other = (str(uuid4()) for _ in range(3))
    adapters = [dict(side="left", order=n, instrument_id=i, reversed=False, file_id=None, sha256=None) for n, i in enumerate((first, second))]
    row = SimpleNamespace(snapshot={})
    lost = dict(kind="adhoc", adhoc=dict(adapters=adapters, ports={"port1": second}))
    same = lambda **ports: api._same_links(row, lost, api.Target(**{**TARGET, **ports}))  # noqa: E731
    assert same(port1=second) and same(port1=first) and same(chain1=[first, second], chain2=[])
    assert not same(port1=other) and not same(port2=second) and not same(chain1=[second], chain2=[])
    assert not same()   # named by hand for the step: the screen must say it …
    row.snapshot = {"ports": {"port1": second}}
    assert same()       # … unless it is the adapter of the session, which every object takes
