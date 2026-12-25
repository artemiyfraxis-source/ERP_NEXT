"""«Кабели на портах» (owner, 25.12.2026: «провода наоборот стоят»): a person says which cable and which permanent adapter are on
which port of the VNA. One statement, read the same way by the skeleton of the stand, the session, the planner of a КБ, the engines
of a СИ, a pair and an own assembly, the hints and the ledger; nothing said — by inventory number, as before."""

from dataclasses import replace
from datetime import timedelta
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.main import app
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.infrastructure import ProductionInstrumentRow
from app.modules.production.vna_port_cables import PortCablesRepository, VnaPortCablesRow
from app.shared.persistence import AuditEventRow
from app.workflows import vna_bench_api as bench_api, vna_plan_api, vna_port_cables_api as api
from tests.identity.test_api_tokens import _csrf, tokens_api  # noqa: F401 — fixtures `env` depends on
from tests.production.test_api import production_api  # noqa: F401
from tests.warehouse.test_vna_jobs import S2_INSTRUMENT, capture  # noqa: F401
from tests.workflows.test_vna_bench_api import ADHOC_ROWS, URL, env, port, post, session_path, state  # noqa: F401
from tests.workflows.test_vna_bench_api_more import _port_adapters, _real_plan_setup, _stand_card, _thru_file
from tests.workflows.test_vna_bench_plan_before_session import GRID, OWN, early, in_a_session, owners_registry
from tests.workflows.test_vna_bench_plane import snapshot
from tests.workflows.test_vna_bench_port_choice import MF, calibrated, cards, idle
from tests.workflows.test_vna_fixture_chain import card, mating_totals, network

EVENT = "production.vna_port_cables_stated"
CABLES, ADAPTERS = ("СИ.100", "СИ.101"), ("СИ.006", "СИ.007")
#             what is said of the cables, of the adapters: True — the other way round; None — nothing is said at all
STATEMENTS = {"not stated": None, "as by number": (False, False), "cables with their adapters": (True, True),
              "cables only": (True, False), "adapters only": (False, True)}


def turned(pair, over):
    return tuple(reversed(pair)) if over else tuple(pair)


def say(env, cables=CABLES, adapters=ADAPTERS, version=None, expect=200):  # noqa: F811
    ids = cards(env, *CABLES, *ADAPTERS, *(adapters or ()), *cables) if adapters else cards(env, *CABLES, *cables)
    current = (state(env)["stand"].get("port_cables") or {}).get("version", 0) if version is None else version
    return post(env, "/port-cables", dict(version=current, cables=[str(ids[number]) for number in cables],
                                          adapters=[str(ids[number]) for number in adapters] if adapters else None), expect)


def drawn(view):
    return [([c["number"] for c in p["cables"]], [a["number"] for a in p["permanent"]]) for p in view["stand"]["ports"]]


def events(env):  # noqa: F811
    with env["sessions"]() as session:
        return [row.details for row in session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == EVENT)
                                                       .order_by(AuditEventRow.occurred_at))]


# ---- one pairing everywhere ---------------------------------------------------------------------------------------------

def si(env, monkeypatch):  # noqa: F811
    return owners_registry(env), {}


def pair(env, monkeypatch):  # noqa: F811
    target = owners_registry(env)
    return {**target, "pair_with": early(env, target)["pair_choices"][0]["instrument_id"]}, {}


def own_assembly(env, monkeypatch):  # noqa: F811
    _port_adapters(env)
    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (tuple(
        {**one, "Тип/Серия": kind} for one, kind in zip(ADHOC_ROWS, ("SMA-female", "SMA-male"))), (), ()))
    for number, faces in (("СИ.061", (port(), port())), ("СИ.062", (port(male=False), port(male=False))), ("СИ.063", (port(), port()))):
        card(env, number, faces, data=network(GRID, 1.0))
    return OWN, {}


def kb(env, monkeypatch):  # noqa: F811
    task_id, operation, simple = _real_plan_setup(env, monkeypatch, [("СИ.054", 1), ("СИ.055", 1)])
    for number, key in simple.items():
        _thru_file(env, key, number, 10e6, env["clock"].now)
    env["kb"] = (task_id, operation)
    return dict(kind="assembly", task_id=str(task_id), position=1), dict(assembly=dict(task_id=str(task_id)))


@pytest.mark.parametrize("without", [(), (1,)], ids=["with adapters", "port 1 without"])
@pytest.mark.parametrize("kind", [si, pair, own_assembly, kb], ids=["СИ", "pair", "own assembly", "КБ"])
@pytest.mark.parametrize("said", STATEMENTS)
def test_every_kind_of_item_is_planned_on_the_same_ports_everywhere(env, monkeypatch, said, kind, without):  # noqa: F811
    target, opens = kind(env, monkeypatch)
    over = STATEMENTS[said] or (False, False)
    cables, adapters = turned(CABLES, over[0]), turned(ADAPTERS, over[1])
    if STATEMENTS[said]:
        say(env, cables, adapters)
    assert drawn(state(env)) == [([c], [a]) for c, a in zip(cables, adapters)]   # the window before a session
    opens = {**opens, **({"without_port_adapter": list(without)} if without else {})}
    found = early(env, target, **opens)
    assert found == in_a_session(env, target, **opens)   # opened: never «Постоянные переходы … не совпадают»
    env["clock"].now += timedelta(minutes=1)
    calibrated(env, without, **{key: value for key, value in opens.items() if key != "without_port_adapter"})
    kept = snapshot(env)
    assert [c["inventory_number"] for c in kept["cables"]] == list(cables)
    at = [cables[i] if i + 1 in without else adapters[i] for i in (0, 1)]   # whose connector is the plane of the port
    assert [c["plane"]["inventory_number"] for c in kept["cables"]] == at
    assert [(c.get("port_adapter_off") or c.get("port_adapter"))["inventory_number"] for c in kept["cables"]] == list(adapters)
    hint = bench_api.bench.connect_acm_text(kept)
    assert (f"{adapters[0]} (порт 1) и {adapters[1]} (порт 2)" if not without else f"порт 2 АКМ — к внешнему концу {adapters[1]}") in hint
    # The ledger: the АКМ was mated to the plane of each port and to nothing else of what is inside the calibration.
    totals = mating_totals(env, cards(env, *CABLES, *ADAPTERS))
    assert {number: count for (number, _end), count in totals.items()} == dict.fromkeys(at, 1)
    # The engine of this very item starts the chain of each port from there.
    if target["kind"] == "instrument":
        ports = found["stand"]["ports"]
        assert ports[0]["on_port"] == at[0] and (ports[1]["on_port"] == at[1] or found["adapters"])
    elif target["kind"] == "adhoc":
        assert [one["plane"] for one in found["chain"]["ports"]] == at
    else:
        plan = vna_plan_api.vna_plan(*env["kb"], UUID(S2_INSTRUMENT), None, env["clock"].now, app.state.production_uow_factory, None,
                                     None, frozenset(without))["chains"]
        assert [(c["port_adapter"] or {}).get("label", "").split(" · ")[0] for c in plan["measurement_connections"]] == [
            "" if i + 1 in without else adapters[i] for i in (0, 1)]
        named = [[s["label"].split(" · ")[0] for s in c["steps"] if s["role"] == "test_cable"] for c in plan["measurement_connections"]]
        assert named == [[c] for c in cables]
    assert len(events(env)) == (1 if any(STATEMENTS[said] or ()) else 0)   # said what is already so — nothing to write


# ---- what may be said, and when -----------------------------------------------------------------------------------------

def test_it_is_said_once_journaled_and_read_back(env):  # noqa: F811
    _port_adapters(env)
    first = state(env)["stand"]["port_cables"]
    assert (first["version"], first["stated_at"], first["stated_by"], first["problem"]) == (0, None, None, None)
    assert [c["number"] for c in first["cables"]] == list(CABLES) and [a["number"] for a in first["adapters"]] == list(ADAPTERS)
    view = say(env, turned(CABLES, True), turned(ADAPTERS, True))
    now = view["stand"]["port_cables"]
    assert view == state(env) and (now["version"], now["stated_by"]) == (1, "Admin") and now["stated_at"]
    assert drawn(view) == [(["СИ.101"], ["СИ.007"]), (["СИ.100"], ["СИ.006"])]
    ids = {number: str(key) for number, key in cards(env, *CABLES, *ADAPTERS).items()}
    side = lambda port_no, cable, adapter: dict(port=port_no, cable=cable, cable_id=ids[cable], adapter=adapter, adapter_id=ids[adapter])  # noqa: E731
    event, = events(env)
    assert event == dict(vna=event["vna"], was=[side(1, "СИ.100", "СИ.006"), side(2, "СИ.101", "СИ.007")],
                         now=[side(1, "СИ.101", "СИ.007"), side(2, "СИ.100", "СИ.006")])
    assert say(env, turned(CABLES, True), turned(ADAPTERS, True))["stand"]["port_cables"]["version"] == 1 and len(events(env)) == 1   # the same again
    assert drawn(say(env)) == [(["СИ.100"], ["СИ.006"]), (["СИ.101"], ["СИ.007"])]   # and back
    assert [e["was"] for e in events(env)][1] == event["now"]
    assert env["stub"].poll() is None   # nothing was asked of the instrument


def test_with_a_session_open_nothing_is_taken_and_the_session_keeps_its_cables(env):  # noqa: F811
    _port_adapters(env)
    view = calibrated(env)
    before = snapshot(env)
    assert say(env, turned(CABLES, True), turned(ADAPTERS, True), 0, 409)["detail"] == dict(code="session_open", message=api.SESSION_OPEN)
    assert snapshot(env) == before and events(env) == [] and "port_cables" not in state(env)["stand"]
    post(env, session_path(view, "/close"), {"version": state(env)["session"]["version"]})
    env["stub"].drive()
    say(env, turned(CABLES, True), turned(ADAPTERS, True))
    assert snapshot(env)["cables"] == before["cables"]   # what is recorded stays as it was recorded
    assert snapshot(env)["calibrated_part_hash"] == before["calibrated_part_hash"]


def test_the_second_of_two_people_sees_what_the_first_has_said(env):  # noqa: F811
    _port_adapters(env)
    say(env, turned(CABLES, True), turned(ADAPTERS, True), 0)
    answer = say(env, turned(CABLES, True), ADAPTERS, 0, 409)["detail"]
    assert answer["code"] == "cables_changed" and "другой пользователь" in answer["message"]
    assert len(events(env)) == 1


def test_a_session_prepared_before_the_statement_is_not_opened_with_the_old_cables(env, monkeypatch):  # noqa: F811
    _port_adapters(env)
    prepared = bench_api._session_setup

    def and_then_said(*args, **kwargs):
        setup = prepared(*args, **kwargs)
        monkeypatch.setattr(bench_api, "_session_setup", prepared)
        say(env, turned(CABLES, True), turned(ADAPTERS, True))
        return setup
    monkeypatch.setattr(bench_api, "_session_setup", and_then_said)
    answer = post(env, "/sessions", expect=409)["detail"]
    assert answer["code"] == "cables_changed" and state(env)["session"] is None
    post(env, "/sessions")
    assert [c["inventory_number"] for c in snapshot(env)["cables"]] == ["СИ.101", "СИ.100"]


def test_only_the_cards_of_this_vna_each_on_one_port(env):  # noqa: F811
    one, two = _port_adapters(env)
    other = _stand_card(env, "СИ.150", "Переход", MF)   # not on this VNA
    ids = {number: str(key) for number, key in cards(env, *CABLES).items()}
    a, b = ids["СИ.100"], ids["СИ.101"]
    for cables, adapters, words in (([a, a], [one, two], "оба тестовых кабеля"), ([a, str(one)], [two, one], "оба тестовых кабеля"),
                                    ([a, b], [one, one], "два разных"), ([a, b], [one, other], "два разных"), ([a, b], None, "и постоянные переходы")):
        answer = post(env, "/port-cables", dict(version=0, cables=cables, adapters=[str(i) for i in adapters] if adapters else None), 422)
        assert words in answer["detail"]["message"], answer
    for body in (dict(version=0, cables=[a], adapters=None), dict(cables=[a, b], adapters=None), dict(version=-1, cables=[a, b], adapters=None)):
        assert env["admin"].post(URL + "/port-cables", json=body, headers=_csrf(env["admin"])).status_code == 422
    assert events(env) == []


def test_a_vna_without_permanent_adapters_says_its_cables_alone(env):  # noqa: F811
    assert state(env)["stand"]["port_cables"]["adapters"] is None
    view = say(env, turned(CABLES, True), None)
    assert drawn(view) == [(["СИ.101"], []), (["СИ.100"], [])]
    calibrated(env)
    assert [c["plane"]["inventory_number"] for c in snapshot(env)["cables"]] == ["СИ.101", "СИ.100"]


def test_a_stated_card_out_of_use_keeps_its_port_and_one_that_is_gone_must_be_said_anew(env):  # noqa: F811
    one, two = _port_adapters(env)
    third = _stand_card(env, "СИ.019", "Переход ADP1A-35M-35F", MF, parent=UUID(S2_INSTRUMENT))
    say(env, turned(CABLES, True), turned(ADAPTERS, True))
    idle(env, two)   # the adapter of port 1: the third card does not take its place
    answer = post(env, "/sessions", expect=409)["detail"]
    assert answer["message"] == "СИ.007 отмечен «Не используется» — откройте сеанс без перехода на порту 1"
    assert [p["port_adapter"]["number"] for p in state(env)["stand"]["ports"]] == ["СИ.007", "СИ.006"]
    with env["sessions"]() as session:   # and now its card has left the VNA
        session.get(ProductionInstrumentRow, two).parent_id = None
        session.commit()
    said = state(env)["stand"]["port_cables"]
    assert "На порту 1 записан постоянный переход, которого больше нет" in said["problem"] and said["version"] == 1
    assert [a["number"] for a in said["adapters"]] == ["СИ.006", "СИ.019"]   # what it starts from: by number
    assert post(env, "/sessions", expect=409)["detail"]["code"] == "cables_changed"
    view = say(env, turned(CABLES, True), ("СИ.019", "СИ.006"), 1)
    assert view["stand"]["port_cables"]["problem"] is None and drawn(view) == [(["СИ.101"], ["СИ.019"]), (["СИ.100"], ["СИ.006"])]
    assert events(env)[-1]["was"][0]["adapter"] == "СИ.007"
    calibrated(env)
    assert third and one


def test_a_replaced_cable_opens_no_session_until_it_is_said_where_it_is(env, monkeypatch):  # noqa: F811
    task_id, *_ = _real_plan_setup(env, monkeypatch, [])
    say(env, turned(CABLES, True), turned(ADAPTERS, True))
    with env["sessions"]() as session:
        old = session.get(ProductionInstrumentRow, env["ids"]["cable1"])
        details = bench_api.RfRepository(session).get(old.id)
        old.parent_id = None
        session.commit()
    _stand_card(env, "СИ.102", "Кабель C50SMNM.2", replace(details, version=0), parent=UUID(S2_INSTRUMENT))
    said = state(env)["stand"]["port_cables"]
    assert "записан кабель, которого больше нет" in said["problem"] and [c["number"] for c in said["cables"]] == ["СИ.101", "СИ.102"]
    for body in ({}, dict(assembly=dict(task_id=str(task_id)))):
        answer = post(env, "/sessions", body, 409)["detail"]
        assert answer == dict(code="cables_changed", message=said["problem"])
    say(env, ("СИ.101", "СИ.102"), turned(ADAPTERS, True), 1)
    calibrated(env)


def test_the_database_holds_no_card_in_two_places(env):  # noqa: F811
    one, two = _port_adapters(env)
    ids = cards(env, *CABLES)
    a, b, vna = ids["СИ.100"], ids["СИ.101"], UUID(S2_INSTRUMENT)
    with env["sessions"]() as session:
        user = session.scalar(select(IdentityUserRow.id))
    good = dict(vna_id=vna, version=1, cable1_id=b, cable2_id=a, adapter1_id=two, adapter2_id=one, stated_at=env["clock"].now, stated_by=user, stated_by_name="Admin")
    for wrong in (dict(cable1_id=a), dict(cable1_id=vna), dict(adapter1_id=one), dict(adapter1_id=None), dict(adapter1_id=a), dict(adapter2_id=vna),
                  dict(version=0), dict(stated_by_name=" ")):
        with env["sessions"]() as session:
            session.add(VnaPortCablesRow(**{**good, **wrong}))
            with pytest.raises(IntegrityError):
                session.flush()
    with env["sessions"]() as session:
        session.add(VnaPortCablesRow(**good))
        session.flush()
        assert PortCablesRepository(session).stated(vna).cables == (b, a)
