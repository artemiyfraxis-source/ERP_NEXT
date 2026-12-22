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

from app.modules.production.infrastructure import ProductionInstrumentFileRow, ProductionInstrumentRow
from app.modules.production.mating_infrastructure import InstrumentMatingRow
from app.modules.production.rf_infrastructure import RfRepository
from app.modules.production.vna_session_infrastructure import VnaBenchItemRow, VnaSessionRow
from app.shared.persistence import AuditEventRow
from app.workflows import vna_bench_api as api
from tests.identity.test_api_tokens import _csrf, tokens_api  # noqa: F401 — fixtures `env` depends on
from tests.production.test_api import production_api  # noqa: F401
from tests.warehouse.test_vna_jobs import capture  # noqa: F401
from tests.workflows.test_vna_bench_api import (  # noqa: F401 — helpers and fixtures shared with the bench tests
    REMEASURE,
    _legacy_border_assembly,
    _legacy_border_item,
    calibrate,
    env,
    matings,
    port,
    post,
    session_path,
    state,
)
from tests.workflows.test_vna_bench_api_more import _adapter_assembly, _kb_session, _second_adapter
from tests.workflows.test_vna_bench_manual_chain import TARGET, bench  # noqa: F401 — the «своя сборка» stand
from tests.workflows.test_vna_bench_stand import _sma_mm
from tests.workflows.test_vna_fixture_chain import card, network, profile_points

CHANGED = "Состав переходов изменился после показа плана: {} — обновите план и проверьте, что стоит на портах"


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


def refused(env, before, answer):  # noqa: F811
    """The refusal in the envelope of every bench refusal; nothing stored, nothing for the agent."""
    assert set(answer) == {"detail"} and set(answer["detail"]) == {"code", "message"}
    assert answer["detail"]["code"] == "chain_changed"
    assert stored(env) == before and env["stub"].poll() is None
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
                                                         "chain_token": plan["chain_token"]}, 409))
    assert message == CHANGED.format("порт 2: СИ.061 → СИ.061 с другим файлом замера")
    post(env, path, {"version": view["session"]["version"], "chain_token": fresh})
    env["stub"].drive()
    assert [c["no"] for c in state(env)["session"]["items"][0]["connections"]][:2] == [1, 2]


def test_a_lost_sweep_is_repeated_only_with_the_chain_on_the_screen(env):  # noqa: F811
    calibrate(env)
    fixture = card(env, "СИ.061", (port(), port()), data=network(profile_points(env), 1.0))
    direct = dict(kind="instrument", instrument_id=str(env["ids"]["dut"]))
    chained = {**direct, "right": [dict(instrument_id=str(fixture))]}
    token, other = shown(env, chained)["chain_token"], shown(env, direct)["chain_token"]
    env["stub"].errors["capture"] = "ВАЦ не ответил за 120 с на «capture»"
    press(env, chained, token)
    env["stub"].drive()
    del env["stub"].errors["capture"]
    view, before = state(env), stored(env)
    answer = post(env, session_path(view, "/retry"), {"version": view["session"]["version"], "chain_token": other}, 409)
    assert answer["detail"]["code"] == "chain_changed" and stored(env) == before   # the lost sweep is not counted yet
    assert answer["detail"]["message"] == CHANGED.format("порт 2: напрямую → СИ.061")
    post(env, session_path(view, "/retry"), {"version": view["session"]["version"], "chain_token": token})
    env["stub"].drive()
    assert state(env)["session"]["items"][0]["verdict"] is not None
    assert matings(env, fixture) == 2 * 2   # the lost sweep and its repeat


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
                                                         "chain_token": plan["chain_token"]}, 409))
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
