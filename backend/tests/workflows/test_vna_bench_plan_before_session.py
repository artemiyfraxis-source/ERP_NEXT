"""The plan of an object before there is a session (coordinator, 23.12.2026): the window advises «с переходами порта» or «без» before
anybody calibrates. Its one promise is that nothing changes when the session is opened: the same fields give the same answer, a
session that would not be opened is refused in the same words — and nothing is written, no device is asked."""

import hashlib
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import inspect, select

from app.modules.production import adapter_files
from app.modules.production.infrastructure import ProductionInstrumentRow
from app.modules.production.vna_screen_infrastructure import VnaScreenRepository, VnaScreenRow
from app.modules.production.vna_screens import LEGACY_ASSEMBLY_SPLIT, legacy_assembly_traces
from app.modules.production.vna_session_infrastructure import VnaSessionRow
from app.shared.persistence import Base
from app.workflows import vna_band_correction, vna_bench_api as bench_api
from tests.identity.test_api_tokens import tokens_api  # noqa: F401 — fixtures `env` depends on
from tests.production.test_api import production_api  # noqa: F401
from tests.warehouse.test_vna_jobs import capture  # noqa: F401
from tests.workflows.test_vna_bench_api import ADHOC_ROWS, env, port, post, session_path, state  # noqa: F401
from tests.workflows.test_vna_bench_api_more import _port_adapters, _real_plan_setup, _stand_card, _thru_file
from tests.workflows.test_vna_bench_band_correction import tnc_side
from tests.workflows.test_vna_bench_item_ports import FF, NORMS, adapter, file_of
from tests.workflows.test_vna_bench_orientation import declare, own_bench
from tests.workflows.test_vna_fixture_chain import card, network

OWN = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150)
GRID = [1e6 + (18e9 - 1e6) / 2000 * i for i in range(2001)]
WITHOUT = pytest.mark.parametrize("without", [[], [1], [2], [1, 2]], ids=lambda ports: "without " + ("-".join(map(str, ports)) or "none"))


def everything(env):  # noqa: F811
    """Every row of the database: what a plan before a session must leave as it was."""
    digest = hashlib.sha256()
    with env["sessions"]() as session:
        have = set(inspect(session.connection()).get_table_names())
        for table in Base.metadata.sorted_tables:
            if table.name in have:
                rows = sorted(json.dumps([str(value) for value in row]) for row in session.execute(select(table)))
                digest.update(json.dumps([table.name, rows]).encode())
    return digest.hexdigest()


def early(env, target, **opens):  # noqa: F811
    before = everything(env)
    found = post(env, "/plan", {**opens, "target": target})
    assert everything(env) == before and env["stub"].poll() is None
    return found


def in_a_session(env, target, **opens):  # noqa: F811
    """The session opened with the same fields, not calibrated: its own plan. Closed again: the next one may be opened."""
    post(env, "/sessions", opens)
    env["stub"].drive()
    view = state(env)
    assert not view["calibration"]["valid"]
    found = post(env, session_path(view, "/plan"), {"target": target})
    post(env, session_path(view, "/close"), {"version": view["session"]["version"]})
    env["stub"].drive()
    return found


def owners_registry(env, series="TNC"):  # noqa: F811
    """The owner's bench of 22.12.2026 without a session: СИ.006/007 on the cables, a F–F, an item SMA вилка – TNC вилка and what
    closes its other side, one of them measured → (the target, their ids by number)."""
    _port_adapters(env)
    own, closing = NORMS[series]
    ff = _stand_card(env, "СИ.008", "Переход ADP1A-35F-35F", FF)
    file_of(env, ff, "СИ.008", GRID)
    item = adapter(env, "ВО.311", (port("SMA"), port(series)), own)
    for number in ("ВО.041", "ВО.042"):
        adapter(env, number, (port("SMA", male=False), port(series, male=False)), closing)
    return dict(kind="instrument", instrument_id=item)


@WITHOUT
def test_a_si_is_planned_as_in_the_session_opened_after(env, without):  # noqa: F811
    """With and without the adapter of each port the item meets another connector: the suggestion, the refusal with what closes the
    gap, the partners of a pair, the sides — all of it is the session's own answer."""
    target = owners_registry(env)
    found = early(env, target, without_port_adapter=without)
    assert found == in_a_session(env, target, without_port_adapter=without)
    assert found["pair_series"] == "TNC" and [one["number"] for one in found["pair_choices"]] == ["ВО.041", "ВО.042"]
    # What the window reads the advice from: here every setup asks for something else on port 2, and says what.
    one, two = found["stand"]["ports"]
    assert (one["on_port"], two["on_port"]) == ("СИ.100" if 1 in without else "СИ.006", "СИ.101" if 2 in without else "СИ.007")
    named = {**target, "left": found["fixture_suggestion"]["left"] or None}
    again = early(env, named, without_port_adapter=without)
    assert again == in_a_session(env, named, without_port_adapter=without)
    if named["left"]:
        assert all(a["side_to_port"] in (1, 2) and a["reversed"] in (True, False) for a in again["adapters"])


@WITHOUT
def test_a_pair_is_planned_as_in_the_session_opened_after(env, without):  # noqa: F811
    target = owners_registry(env)
    partner = early(env, target)["pair_choices"][0]["instrument_id"]
    paired = {**target, "pair_with": partner}
    assert early(env, paired, without_port_adapter=without) == in_a_session(env, paired, without_port_adapter=without)


@WITHOUT
def test_an_own_assembly_is_planned_as_in_the_session_opened_after(env, monkeypatch, without):  # noqa: F811
    _port_adapters(env)
    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (tuple(
        {**one, "Тип/Серия": kind} for one, kind in zip(ADHOC_ROWS, ("SMA-female", "SMA-male"))), (), ()))
    for number, faces in (("СИ.061", (port(), port())), ("СИ.062", (port(male=False), port(male=False))), ("СИ.063", (port(), port()))):
        card(env, number, faces, data=network(GRID, 1.0))
    found = early(env, OWN, without_port_adapter=without)
    assert found == in_a_session(env, OWN, without_port_adapter=without)
    assert found["chain"]["ports"] and set(found["adapter_choices"]) == {"port1", "port2"}


@WITHOUT
@pytest.mark.parametrize("own_band", [True, False], ids=["own band", "СИ grid"])
def test_a_kb_is_planned_as_in_the_session_opened_after(env, monkeypatch, without, own_band):  # noqa: F811
    """The real planner. A КБ whose plan is not ready opens no session: the plan before says so with the code and the words the
    opening is refused with."""
    task_id, _operation, cards = _real_plan_setup(env, monkeypatch, [("СИ.054", 1), ("СИ.055", 1)])
    for number in ("СИ.054", "СИ.055"):
        _thru_file(env, cards[number], number, 10e6, env["clock"].now)
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    opens = dict(without_port_adapter=without, **({"assembly": {"task_id": str(task_id)}} if own_band else {"step_mhz": 4.5}))
    found = early(env, target, **opens)
    if found["band_mhz"] is None:
        refused = post(env, "/sessions", opens, expect=409)["detail"]
        assert {key: found["refusal"][key] for key in ("code", "message")} == refused and found["refusal"]["problems"]
    else:
        assert found == in_a_session(env, target, **opens)
        assert all(a["side_to_port"] in (1, 2) for a in found["adapters"] or ())   # bare cables take this КБ directly
    assert without or found["refusal"] is None


@pytest.mark.parametrize("on", [True, False])
def test_a_kb_is_planned_on_the_points_its_session_will_sweep(env, monkeypatch, on):  # noqa: F811
    """A TNC adapter without a norm, allowed to 11 ГГц by the owner, its file ends at 10 998,389 МГц: by the switch of
    `vna_band_correction` it is corrected at every point of the grid inside the band, without it the plan refuses the КБ."""
    monkeypatch.setenv(vna_band_correction.SWITCH, "1" if on else "")
    monkeypatch.setattr(adapter_files, "concession_for", lambda *_args: SimpleNamespace(fmax_ghz=11.0))
    task_id, _operation, cards = _real_plan_setup(env, monkeypatch, [("СИ.054", 1), ("СИ.055", 1)])
    for number in ("СИ.054", "СИ.055"):
        _thru_file(env, cards[number], number, 10e6, env["clock"].now)
    tnc_side(env, monkeypatch, GRID, norm_id="")
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    found = early(env, target, step_mhz=4.5)
    if on:
        assert found["refusal"] is None and found == in_a_session(env, target, step_mhz=4.5)
        assert {a["number"]: a["characterized"] for a in found["adapters"]}["СИ.020"]
    else:
        assert found["refusal"]["code"] == "adapter_uncharacterized" and "не покрыто 10,998–11 ГГц" in found["refusal"]["message"]


def test_what_was_left_on_the_ports_waits_for_a_word_before_the_session_too(env, monkeypatch):  # noqa: F811
    """The next session begins with the stand of the last one, and takes nothing from it until the operator confirms it: the side
    said yesterday of an adapter that can stand either way is not the side of today's plan — before the session or in it."""
    left = own_bench(env, monkeypatch, 1)
    declare(env, 1, (left, True))
    view = state(env)
    post(env, session_path(view, "/close"), {"version": view["session"]["version"]})
    env["stub"].drive()
    found = early(env, OWN)
    assert [(a["number"], a["reversed"]) for a in found["adapters"]] == [("СИ.061", False)]
    assert found == in_a_session(env, OWN)


def test_it_is_answered_while_another_session_runs(env):  # noqa: F811
    """An open session has its ports for good: the window asks here what the other setup would give."""
    target = owners_registry(env)
    post(env, "/sessions", {"without_port_adapter": [2]})
    env["stub"].drive()
    with env["sessions"]() as session:
        kept = session.scalar(select(VnaSessionRow)).version
    assert early(env, target)["stand"]["ports"][1]["on_port"] == "СИ.007"
    assert early(env, target, without_port_adapter=[2]) == post(env, session_path(state(env), "/plan"), {"target": target})
    with env["sessions"]() as session:
        assert session.scalar(select(VnaSessionRow)).version == kept


def test_what_would_keep_the_session_closed_is_a_refused_plan(env):  # noqa: F811
    target = owners_registry(env)
    with env["sessions"]() as session:
        session.get(ProductionInstrumentRow, env["ids"]["cable2"]).parent_id = None   # one cable is left on the card of the VNA
        session.commit()
    found = early(env, target)
    assert {key: found["refusal"][key] for key in ("code", "message")} == post(env, "/sessions", expect=409)["detail"]
    assert found["refusal"]["code"] == "station_setup" and (found["band_mhz"], found["traces"], found["points"]) == (None, [], None)


@pytest.mark.parametrize("body", [dict(characterization={"kit_id": "00000000-0000-0000-0000-000000000001"}), dict(target=None), dict(band=1)])
def test_only_an_object_and_the_fields_of_a_session_are_taken(env, body):  # noqa: F811
    target = owners_registry(env)
    before = everything(env)
    post(env, "/plan", {"target": target, **body}, expect=422)
    assert everything(env) == before


def test_an_old_default_screen_is_read_as_its_upgrade_will_leave_it(env, monkeypatch):  # noqa: F811
    """The three-graph screen of before 02.12.2026 is upgraded by the first measurement of an assembly. A plan before the session may
    not write even for a moment: it shows the new graphs, the same as the session's own plan, and the row stays as it is."""
    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (tuple(
        {**one, "Тип/Серия": kind} for one, kind in zip(ADHOC_ROWS, ("SMA-female", "SMA-male"))), (), ()))
    card(env, "СИ.061", (port(), port()), data=network(GRID, 1.0))
    with env["sessions"]() as session:
        assert VnaScreenRepository(session).ensure_seeded(env["clock"].now)
        old = session.scalar(select(VnaScreenRow).where(VnaScreenRow.purpose == "assembly"))
        old.split, old.traces = LEGACY_ASSEMBLY_SPLIT, legacy_assembly_traces()
        session.commit()

    def kept():
        with env["sessions"]() as session:
            row = session.scalar(select(VnaScreenRow).where(VnaScreenRow.purpose == "assembly"))
            return row.version, len(row.traces)
    version, graphs = kept()
    found = early(env, OWN)
    assert found["refusal"] is None and len(found["traces"]) == 4 and kept() == (version, graphs) and graphs == 3
    assert found == in_a_session(env, OWN)
