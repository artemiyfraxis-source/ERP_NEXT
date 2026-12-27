"""«Кабели на портах» (owner, 25.12.2026: «провода наоборот стоят»): a person says which cable and which permanent adapter are on
which port of the VNA. Only the ORDER is stated: which cards stand there the registry decides, as before. One statement, read the
same way by the skeleton of the stand, the session, the planner of a КБ, the engines of a СИ, a pair and an own assembly, the
hints and the ledger; nothing said, or said of other cards — by inventory number, and nothing is ever refused because of it."""

import inspect
import json
import re
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from app.main import app
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.infrastructure import ProductionInstrumentRow
from app.modules.production import vna_port_adapters as rule
from app.modules.production.mating_infrastructure import InstrumentMatingRow
from app.modules.production.vna_port_cables import SEEN_OLD, PortCablesRepository, VnaPortCablesRow
from app.modules.production.vna_session_infrastructure import VnaBenchItemRow
from app.shared.persistence import AuditEventRow
from app.workflows import vna_bench_api as bench_api, vna_plan_api, vna_port_cables_api as api
from tests.identity.test_api_tokens import _csrf, tokens_api  # noqa: F401 — fixtures `env` depends on
from tests.production.test_api import production_api  # noqa: F401
from tests.warehouse.test_vna_jobs import S2_INSTRUMENT, capture  # noqa: F401
from tests.workflows.test_vna_bench_api import ADHOC_ROWS, URL, env, port, post, session_path, state  # noqa: F401
from tests.workflows.test_vna_bench_api_more import _port_adapters, _real_plan_setup, _stand_card, _thru_file
from tests.workflows.test_vna_bench_chain_token import press, worn_to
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
    with env["sessions"]() as session:   # «as by number» is a stored row as any other
        assert (session.scalar(select(VnaPortCablesRow.version)), len(events(env))) == ((1, 1) if STATEMENTS[said] else (None, 0))


# ---- what may be said, and when -----------------------------------------------------------------------------------------

def test_it_is_said_once_journaled_and_read_back(env):  # noqa: F811
    _port_adapters(env)
    first = state(env)["stand"]["port_cables"]
    assert (first["version"], first["stated_at"], first["stated_by"], first["notice"]) == (0, None, None, None)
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
    said_at = env["clock"].now
    for later, when in ((timedelta(minutes=5), f"в {said_at:%H:%M}"), (timedelta(days=1), f"{said_at:%d.%m} в {said_at:%H:%M}")):
        env["clock"].now = said_at + later
        for cables, adapters in ((CABLES, ADAPTERS), (turned(CABLES, True), turned(ADAPTERS, True))):   # even the very same said again
            assert say(env, cables, adapters, 0, 409)["detail"] == dict(
                code="cables_changed", message=f"Расстановку уже изменил Admin {when} — проверьте схему")
    assert len(events(env)) == 1 and drawn(state(env))[0] == (["СИ.101"], ["СИ.007"])


def test_a_session_is_opened_only_with_the_ports_the_screen_showed(env, monkeypatch):  # noqa: F811
    task_id, *_ = _real_plan_setup(env, monkeypatch, [])
    say(env, turned(CABLES, True), turned(ADAPTERS, True), 0)
    for body in ({}, dict(assembly=dict(task_id=str(task_id)))):
        for seen in (0, 2):
            assert post(env, "/sessions", {**body, "cables_version": seen}, 409)["detail"] == dict(
                code="cables_changed", message="Расстановку кабелей изменили — проверьте схему")
    assert state(env)["session"] is None
    post(env, "/sessions", dict(cables_version=1))
    assert [c["inventory_number"] for c in snapshot(env)["cables"]] == ["СИ.101", "СИ.100"]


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


def test_only_the_order_of_the_cards_that_stand_there_is_taken(env):  # noqa: F811
    one, two = _port_adapters(env)
    third = _stand_card(env, "СИ.019", "Переход ADP1A-35M-35F", MF, parent=UUID(S2_INSTRUMENT))   # on the VNA, but not chosen
    ids = {number: str(key) for number, key in cards(env, *CABLES).items()}
    a, b, cable, adapter = ids["СИ.100"], ids["СИ.101"], "оба кабеля", "оба постоянных перехода"
    for cables, adapters, words in (([a, a], [one, two], cable), ([a, str(one)], [two, one], cable), ([a, b], [one, one], adapter),
                                    ([a, b], [one, third], adapter), ([a, b], None, adapter)):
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


# ---- the statement is of other cards: as if nothing had been said ---------------------------------------------------------

def put(env, cables, adapters):  # noqa: F811
    """The row as it was once written, whatever stands on the VNA now."""
    with env["sessions"]() as session:
        session.execute(delete(VnaPortCablesRow))
        if cables:
            user = session.scalar(select(IdentityUserRow.id))
            session.add(VnaPortCablesRow(vna_id=UUID(S2_INSTRUMENT), version=1, cable1_id=cables[0], cable2_id=cables[1], stated_at=env["clock"].now,
                                         adapter1_id=adapters and adapters[0], adapter2_id=adapters and adapters[1], stated_by=user, stated_by_name="Admin"))
        session.commit()


def everything_of(env, target, opens):  # noqa: F811
    """The skeleton, the plan before the session and in it, what the session keeps and a measurement writes down, the ledger. The
    ids and the moments of this very session and the number of the attempt are taken out; the counters start anew for the next one."""
    with env["sessions"]() as session:
        session.execute(delete(VnaBenchItemRow))
        session.execute(delete(InstrumentMatingRow))
        session.commit()
        registry = {str(key) for key in session.scalars(select(ProductionInstrumentRow.id))}
    skeleton = {key: value for key, value in state(env)["stand"].items() if key != "port_cables"}
    found = early(env, target, **opens)
    assert found == in_a_session(env, target, **opens)
    calibrated(env, opens.get("without_port_adapter", ()), **{key: value for key, value in opens.items() if key != "without_port_adapter"})
    if not found["refusal"]:
        press(env, target)
        env["stub"].drive()
    kept, view = snapshot(env), state(env)
    with env["sessions"]() as session:
        items = [{column.key: getattr(row, column.key) for column in VnaBenchItemRow.__table__.columns} for row in session.scalars(select(VnaBenchItemRow))]
        ledger = sorted((str(row.instrument_id), row.side, row.delta) for row in session.scalars(select(InstrumentMatingRow)))
    post(env, session_path(view, "/close"), {"version": view["session"]["version"]})
    env["stub"].drive()
    text = json.dumps([skeleton, found, kept, view["session"]["items"], items, ledger], ensure_ascii=False, default=str, sort_keys=True)
    text = re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", lambda m: m[0] if m[0] in registry else "id", text)
    text = re.sub(r'"attempt": \d+', '"attempt": 0', text)
    return json.loads(re.sub(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d[^\"]*", "moment", text)), bool(items)


@pytest.mark.parametrize("without", [(), (1,)], ids=["with adapters", "port 1 without"])
@pytest.mark.parametrize("kind", [si, pair, own_assembly, kb], ids=["СИ", "pair", "own assembly", "КБ"])
def test_off_and_void_are_identical(env, monkeypatch, kind, without):  # noqa: F811
    """Every statement of the enumeration above × no row; a row of the cards that stand there; a row whose cables, then whose
    adapters, then both are others. The part that is void is as by number to the last field, the other part keeps its order."""
    target, opens = kind(env, monkeypatch)
    opens = {**opens, **({"without_port_adapter": list(without)} if without else {})}
    ids, stranger = cards(env, *CABLES, *ADAPTERS), _stand_card(env, "СИ.900", "Снятая карточка", MF)
    ordered = lambda numbers, turn: [ids[number] for number in turned(numbers, turn)]  # noqa: E731

    def with_row(cables, adapters):
        put(env, cables, adapters)
        return everything_of(env, target, opens), state(env)["stand"]["port_cables"]["notice"]
    with_row(None, None)   # the first measurement: every next one is a repeated one
    by_number = with_row(None, None)
    assert by_number[1] is None and drawn(state(env)) == [(["СИ.100"], ["СИ.006"]), (["СИ.101"], ["СИ.007"])]
    assert with_row(ordered(CABLES, False), ordered(ADAPTERS, False)) == by_number
    cables_only, adapters_only = with_row(ordered(CABLES, True), ordered(ADAPTERS, False)), with_row(ordered(CABLES, False), ordered(ADAPTERS, True))
    assert by_number[0] != cables_only[0] != adapters_only[0] != by_number[0] and cables_only[1] is adapters_only[1] is None
    for turn in (False, True):
        assert with_row([ids["СИ.100"], stranger], ordered(ADAPTERS, turn)) == (
            (adapters_only if turn else by_number)[0], "Состав кабелей на портах изменился — порты снова взяты по номерам, проверьте")
        assert with_row(ordered(CABLES, turn), [stranger, ids["СИ.007"]]) == (
            (cables_only if turn else by_number)[0], "Состав переходов на портах изменился — переходы снова взяты по номерам, проверьте")
    assert with_row([ids["СИ.100"], stranger], None) == (
        by_number[0], "Состав кабелей и переходов на портах изменился — порты снова взяты по номерам, проверьте")


@pytest.mark.parametrize("worn", ADAPTERS)
@pytest.mark.parametrize("over", [False, True], ids=["as by number", "the other way round"])
def test_a_worn_adapter_taken_off_opens_the_kb_session_under_a_statement_as_without_one(env, monkeypatch, over, worn):  # noqa: F811
    """Review of 25.12.2026: 500 matings of 500, port 1 opened without its adapter."""
    target, opens = kb(env, monkeypatch)
    worn_to(env, cards(env, worn)[worn], 500, resource=500)
    opens = {**opens, "without_port_adapter": [1]}
    alone = early(env, target, **opens)
    assert alone["refusal"] is None
    say(env, turned(CABLES, over), turned(ADAPTERS, over))
    found = early(env, target, **opens)
    assert found["refusal"] is None and (over or found == alone)
    assert found == in_a_session(env, target, **opens)
    held = [(c.get("port_adapter") or {}).get("inventory_number") for c in snapshot(env)["cables"]]
    assert held == [None, turned(ADAPTERS, over)[1]]


def test_the_adapters_are_by_number_again_and_the_scheme_says_so(env):  # noqa: F811
    """Review of 25.12.2026: stated; one adapter out of use and the cables stated again; then a third adapter came."""
    one, _two = _port_adapters(env)
    say(env, turned(CABLES, True), turned(ADAPTERS, True))
    idle(env, one)
    said = state(env)["stand"]["port_cables"]   # one in use: there is no order and nothing to say
    assert said["adapters"] is None and said["notice"] is None
    assert say(env, turned(CABLES, True), None)["stand"]["port_cables"]["notice"] is None
    _stand_card(env, "СИ.019", "Переход ADP1A-35M-35F", MF, parent=UUID(S2_INSTRUMENT))
    view = state(env)
    assert drawn(view) == [(["СИ.101"], ["СИ.007"]), (["СИ.100"], ["СИ.019"])]
    assert view["stand"]["port_cables"]["notice"] == "Состав переходов на портах изменился — переходы снова взяты по номерам, проверьте"
    calibrated(env)
    assert [c["port_adapter"]["inventory_number"] for c in snapshot(env)["cables"]] == ["СИ.007", "СИ.019"]
    post(env, session_path(state(env), "/close"), {"version": state(env)["session"]["version"]})
    env["stub"].drive()
    view = say(env, turned(CABLES, True), ("СИ.019", "СИ.007"))
    assert view["stand"]["port_cables"]["notice"] is None and drawn(view) == [(["СИ.101"], ["СИ.019"]), (["СИ.100"], ["СИ.007"])]
    assert events(env)[-1]["was"][0]["adapter"] == "СИ.007"   # what stood there, not what had once been said


def test_a_replaced_cable_stops_nothing(env, monkeypatch):  # noqa: F811
    _target, opens = kb(env, monkeypatch)
    say(env, turned(CABLES, True), turned(ADAPTERS, True))
    with env["sessions"]() as session:
        old = session.get(ProductionInstrumentRow, env["ids"]["cable1"])
        details = bench_api.RfRepository(session).get(old.id)
        old.parent_id = None
        session.commit()
    two = "В карточке ВАЦ должно быть два тестовых кабеля — по одному на порт; сейчас их 1 (СИ.101). Добавьте кабель в карточку ВАЦ"
    assert post(env, "/sessions", expect=409)["detail"] == dict(code="station_setup", message=two)
    assert state(env)["stand"] == dict(source="card", ports=[], cables_problem=two)   # the scheme and the refusal: the same words
    _stand_card(env, "СИ.102", "Кабель C50SMNM.2", replace(details, version=0), parent=UUID(S2_INSTRUMENT))
    view = state(env)
    assert drawn(view) == [(["СИ.101"], ["СИ.007"]), (["СИ.102"], ["СИ.006"])] and "Состав кабелей" in view["stand"]["port_cables"]["notice"]
    calibrated(env, **opens)


def cable_of(env, number):  # noqa: F811
    """One more test cable on the card of the VNA, with the connectors of СИ.100."""
    with env["sessions"]() as session:
        details = bench_api.RfRepository(session).get(env["ids"]["cable1"])
    _stand_card(env, number, "Кабель C50SMNM.2", replace(details, version=0), parent=UUID(S2_INSTRUMENT))


@pytest.mark.parametrize("said", [False, True], ids=["by number", "stated"])
def test_a_cable_out_of_use_is_not_on_a_port_and_the_new_one_takes_its_place(env, monkeypatch, said):  # noqa: F811
    """Walkthrough 26.12.2026: the written-off cable stayed on the scheme, the new one emptied it. Now the plan of a КБ, the
    session and the scheme see the same pair — also when a person has said the order of the new one."""
    target, opens = kb(env, monkeypatch)
    idle(env, cards(env, "СИ.101")["СИ.101"])
    one = "В карточке ВАЦ должно быть два тестовых кабеля — по одному на порт; сейчас их 1 (СИ.100); не используются: СИ.101. Добавьте кабель в карточку ВАЦ"
    assert state(env)["stand"] == dict(source="card", ports=[], cables_problem=one)
    assert post(env, "/sessions", expect=409)["detail"] == dict(code="station_setup", message=one)
    assert post(env, "/port-cables", dict(version=0, cables=[str(uuid) for uuid in cards(env, *CABLES).values()], adapters=None), 409)["detail"]["code"] == "station_setup"
    cable_of(env, "СИ.102")
    pair_ = ("СИ.102", "СИ.100") if said else ("СИ.100", "СИ.102")
    if said:
        say(env, pair_, ADAPTERS)
    view = state(env)
    assert "cables_problem" not in view["stand"] and [cable for (cable,), _ in drawn(view)] == list(pair_)
    plan = vna_plan_api.vna_plan(*env["kb"], UUID(S2_INSTRUMENT), None, env["clock"].now, app.state.production_uow_factory, None, None, frozenset())["chains"]
    assert [[s["label"].split(" · ")[0] for s in c["steps"] if s["role"] == "test_cable"] for c in plan["measurement_connections"]] == [[c] for c in pair_]
    calibrated(env, **opens)
    assert [c["inventory_number"] for c in snapshot(env)["cables"]] == list(pair_)
    idle(env, cards(env, pair_[0])[pair_[0]])   # written off while the session is open: it keeps what it was opened with
    assert [cable for (cable,), _ in drawn(state(env))] == list(pair_)


def test_three_cables_or_none_in_use_say_which(env):  # noqa: F811
    cable_of(env, "СИ.102")
    many = ("В карточке ВАЦ должно быть два тестовых кабеля — по одному на порт; сейчас их 3 (СИ.100, СИ.101, СИ.102). "
            "Лишнему поставьте «Не используется» или уберите его из карточки ВАЦ")
    assert state(env)["stand"]["cables_problem"] == many
    assert post(env, "/sessions", expect=409)["detail"]["message"] == many
    ids = cards(env, "СИ.100", "СИ.101", "СИ.102")
    idle(env, *ids.values())
    none = state(env)["stand"]["cables_problem"]
    assert "сейчас ни одного; не используются: СИ.100, СИ.101, СИ.102" in none
    # Named by the caller, a written-off cable opens nothing either.
    chosen = [dict(instrument_id=str(ids[number]), end="B") for number in CABLES]
    assert post(env, "/sessions", dict(cables=chosen), 409)["detail"]["message"] == "Тестовый кабель СИ.100, СИ.101 отмечен «Не используется»"


def test_nothing_is_refused_because_of_the_statement_but_an_open_session_and_an_old_version():
    """Every text about the order of the ports in the code of the VNA, and the functions that read it."""
    app_dir = Path(rule.__file__).parents[2]
    texts = [text for path in sorted([*app_dir.glob("modules/production/vna_*.py"), *app_dir.glob("workflows/vna_*.py")])
             for text in re.findall(r'"([^"\n]*)"', path.read_text(encoding="utf-8"))
             if re.search(r"[Рр]асстановк|изменился — (порты|переходы)|на каком порту|кабели на портах", text)]
    assert sorted(texts) == sorted([SEEN_OLD, api.SESSION_OPEN, "Расстановку уже изменил {row.stated_by_name} {day}в {when:%H:%M} — проверьте схему",
                                    *bench_api.PORTS_VOID.values()])
    source = inspect.getsource(bench_api)
    assert source.count("PORTS_VOID") == 2 and "notice=PORTS_VOID.get(" in source   # said on the scheme, refuses nothing
    assert source.count('Refusal("cables_changed", SEEN_OLD)') == source.count("cables_changed") == 2
    for function in (rule.cables_in_order, rule.adapters_turned, rule.select_in_order, vna_plan_api._port_order, bench_api._port_cables):
        assert "raise" not in inspect.getsource(function)


# ---- the table ------------------------------------------------------------------------------------------------------------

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
