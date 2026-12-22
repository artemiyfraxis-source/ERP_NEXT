"""A port with its permanent adapter or without it (owner, 22.12.2026), chosen when the session opens: `without_port_adapter`.
The adapter is inside the calibration, so the choice moves the plane to the free end of the cable, holds for the whole
session, and every engine — the КБ planner, the own assembly, the СИ, the measures, the ledger — reads it from there. What
was taken off is an ordinary stand link. Nothing chosen: everything is as it was."""

from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy import select

from app.main import app
from app.modules.production.infrastructure import ProductionInstrumentRow
from app.modules.production.rf_infrastructure import RfRepository
from app.modules.production.rf_interfaces import RfDetails
from app.modules.production.vna_session_infrastructure import VnaSessionRow
from app.workflows import vna_bench_api as bench_api, vna_plan_api
from tests.identity.test_api_tokens import _csrf, tokens_api  # noqa: F401 — fixtures `env` depends on
from tests.production.test_api import production_api  # noqa: F401
from tests.warehouse.test_vna_jobs import S2_INSTRUMENT, capture  # noqa: F401
from tests.workflows import test_arinst_bench_api as arinst, test_kit_characterization_bench as kit
from tests.workflows.test_arinst_bench_api import env as arinst_env  # noqa: F401
from tests.workflows.test_kit_characterization_bench import env as kit_env  # noqa: F401
from tests.workflows.test_vna_bench_api import (ADHOC_ROWS, URL, assert_calibrated, env, env as bench_env, port,  # noqa: F401
                                                post, session_path, state)
from tests.workflows.test_vna_bench_api_more import _port_adapters, _real_plan_setup, _stand_card, _thru_file
from tests.workflows.test_vna_bench_chain_token import press, shown, worn_to
from tests.workflows.test_vna_bench_plane import cables_of, snapshot
from tests.workflows.test_vna_bench_stand import _sma_mm, declare
from tests.workflows.test_vna_fixture_chain import mating_totals

FF = RfDetails((port(male=False), port(male=False)), "adapter", True, "Паспорт", norm_id="adp1a-35")
MF = RfDetails((port(), port(male=False)), "adapter", True, "Паспорт", norm_id="adp1a-35")
FIXED = "сеанс уже открыт так — для другой настройки порта откройте новый сеанс и откалибруйте заново"
CHOICES = [(), (1,), (2,), (1, 2)]


def calibrated(env, without=(), **body):  # noqa: F811
    """A session opened with this choice and calibrated."""
    post(env, "/sessions", {**({"without_port_adapter": list(without)} if without else {}), **body})
    env["stub"].drive()
    view = state(env)
    post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
    env["stub"].drive()
    return assert_calibrated(env, state(env))


def cards(env, *numbers):  # noqa: F811
    with env["sessions"]() as session:
        found = {row.inventory_number: row.id for row in session.scalars(select(ProductionInstrumentRow).where(
            ProductionInstrumentRow.inventory_number.in_(numbers)))}
    return {number: found[number] for number in numbers}


def idle(env, *ids):  # noqa: F811
    with env["sessions"]() as session:
        for key in ids:
            session.get(ProductionInstrumentRow, key).status = "Не используется"
        session.commit()


def options(view):
    """[(number, may be with, why not, may be without, how the session works)] per port."""
    return [(one["number"], one["with"]["ok"], one["with"]["reason"], one["without"]["ok"], one["now"])
            for one in (p["port_adapter"] for p in view["stand"]["ports"])]


# ---- what the window reads before a session and during it --------------------------------------------------------------

def test_the_choice_of_each_port_is_read_before_a_session(env):  # noqa: F811
    none = "у ВАЦ в реестре нет постоянного перехода порта"
    assert options(state(env)) == [(None, False, none, True, None)] * 2
    assert state(env)["stand"]["port_adapter_problem"] is None
    assert all(p["port_adapter"][key] is None for p in state(env)["stand"]["ports"] for key in ("instrument_id", *IDENTITY))
    one, two = _port_adapters(env)
    view = state(env)
    assert options(view) == [("СИ.006", True, "", True, None), ("СИ.007", True, "", True, None)]
    assert [p["port_adapter"]["instrument_id"] for p in view["stand"]["ports"]] == [str(one), str(two)]
    idle(env, one)   # broken: its port may only work without, and a session with nothing taken off does not open
    view = state(env)
    assert options(view) == [("СИ.006", False, "СИ.006 отмечен «Не используется»", True, None), ("СИ.007", True, "", True, None)]
    assert view["stand"]["port_adapter_problem"] == (
        "У ВАЦ найден один постоянный переход порта (СИ.007); нужны два — по одному на порт")
    idle(env, two)
    assert options(state(env)) == [("СИ.006", False, "СИ.006 отмечен «Не используется»", True, None),
                                   ("СИ.007", False, "СИ.007 отмечен «Не используется»", True, None)]


def test_a_single_adapter_may_stand_on_either_port(env):  # noqa: F811
    _stand_card(env, "СИ.006", "Переход ADP1A-35M-35F", MF, parent=UUID(S2_INSTRUMENT))
    view = state(env)
    assert options(view) == [("СИ.006", True, "", True, None)] * 2
    problem = "У ВАЦ найден один постоянный переход порта (СИ.006); нужны два — по одному на порт"
    assert view["stand"]["port_adapter_problem"] == problem
    # Nothing chosen: refused with the very words of before; enough for one port when the other goes without.
    assert post(env, "/sessions", expect=409)["detail"] == dict(code="station_setup", message=problem)
    calibrated(env, (1,))
    kept = snapshot(env)["cables"]
    assert "port_adapter" not in kept[0] and kept[0]["port_adapter_off"] == dict(instrument_id=None, inventory_number=None)
    assert kept[1]["port_adapter"]["inventory_number"] == "СИ.006" and "port_adapter_off" not in kept[1]


IDENTITY = ("number", "name", "article", "serial_number", "grn", "text")


def test_the_adapter_is_read_like_a_stand_link_even_where_it_is_not_drawn(env):  # noqa: F811
    """One adapter in use, one taken off, one out of use: `permanent` is empty there, the window still names the card."""
    one, two = _port_adapters(env)
    with env["sessions"]() as session:
        for key, digit in ((one, "6"), (two, "7")):
            row = session.get(ProductionInstrumentRow, key)
            row.article, row.serial_number, row.warehouse_grn = "ADP1A-35M-35F", f"TST-00{digit}", f"FRX.26.00{digit}"
        session.commit()
    six, seven = (dict(number=f"СИ.00{digit}", name="Переход ADP1A-35M-35F", article="ADP1A-35M-35F",
                       serial_number=f"TST-00{digit}", grn=f"FRX.26.00{digit}", text="3,5 мм вилка – 3,5 мм розетка")
                  for digit in "67")
    read = lambda view: [{key: p["port_adapter"][key] for key in IDENTITY} for p in view["stand"]["ports"]]  # noqa: E731
    view = state(env)
    assert read(view) == [six, seven] == [p["permanent"][0] for p in view["stand"]["ports"]]
    idle(env, one)
    view = state(env)
    assert read(view) == [six, seven] and [p["permanent"] for p in view["stand"]["ports"]] == [[], []]
    with env["sessions"]() as session:
        session.get(ProductionInstrumentRow, one).status = "Действует"
        session.commit()
    view = calibrated(env, (1,))
    assert read(view) == [six, seven] and [len(p["permanent"]) for p in view["stand"]["ports"]] == [0, 1]
    assert [p["port_adapter"]["instrument_id"] for p in view["stand"]["ports"]] == [str(one), str(two)]


@pytest.mark.parametrize("broken, own", [(1, 2), (2, 1)])
def test_a_port_with_a_broken_adapter_opens_only_without_it(env, monkeypatch, broken, own):  # noqa: F811
    """`/state` closes «with» on that port; a client that asks for it all the same (a stale window) must not get the card of
    the other port there — its plane, hash and matings. The КБ of such a request is refused in the same words."""
    task_id, *_ = _real_plan_setup(env, monkeypatch, [])
    numbers = {1: "СИ.006", 2: "СИ.007"}
    ids = cards(env, *numbers.values())
    idle(env, ids[numbers[broken]])
    text = f"{numbers[broken]} отмечен «Не используется» — откройте сеанс без перехода на порту {broken}"
    for body in ({}, {"assembly": {"task_id": str(task_id)}}):
        answer = post(env, "/sessions", {"without_port_adapter": [own], **body}, 409)
        assert answer["detail"] == dict(code="station_setup", message=text) and state(env)["session"] is None
    calibrated(env, (broken,))
    kept = snapshot(env)["cables"]
    assert kept[own - 1]["port_adapter"]["instrument_id"] == str(ids[numbers[own]]) == kept[own - 1]["plane"]["instrument_id"]
    assert kept[broken - 1]["port_adapter_off"] == dict(instrument_id=str(ids[numbers[broken]]), inventory_number=numbers[broken])
    assert counted(env, 1, (broken,), "B")
    # The window may not close what is open, but it names both cards in the session as before it.
    assert [p["port_adapter"]["number"] for p in state(env)["stand"]["ports"]] == ["СИ.006", "СИ.007"]


def test_why_a_card_is_closed_is_a_sentence():
    unused, none = (SimpleNamespace(id="x", inventory_number="СИ.006", status=status, quantity=quantity)
                    for status, quantity in (("Не используется", 1), ("Действует", 0)))
    why = lambda card: bench_api._port_adapter_option(card, None)["with"]  # noqa: E731
    assert why(unused) == dict(ok=False, reason="СИ.006 отмечен «Не используется»")
    assert why(none) == dict(ok=False, reason="У СИ.006 количество 0")


@pytest.mark.parametrize("without", CHOICES)
def test_an_open_session_says_how_each_port_works_and_offers_no_change(env, without):  # noqa: F811
    _port_adapters(env)
    view = calibrated(env, without)
    now = ["without" if port_no in without else "with" for port_no in (1, 2)]
    assert options(view) == [("СИ.006", False, FIXED, False, now[0]), ("СИ.007", False, FIXED, False, now[1])]
    assert view["stand"]["port_adapter_problem"] is None
    # What is drawn on the port: the adapter only where it stands.
    assert [[a["number"] for a in p["permanent"]] for p in view["stand"]["ports"]] == [
        [] if port_no in without else [number] for port_no, number in ((1, "СИ.006"), (2, "СИ.007"))]


# ---- what the session keeps ---------------------------------------------------------------------------------------------

def test_nothing_chosen_keeps_the_session_of_before(env):  # noqa: F811
    one, two = _port_adapters(env)
    calibrated(env)
    kept = snapshot(env)
    assert [set(c) for c in kept["cables"]] == [{"instrument_id", "inventory_number", "end", "port_adapter", "plane"}] * 2
    assert [c["port_adapter"]["instrument_id"] for c in kept["cables"]] == [str(one), str(two)]


def test_the_choice_moves_the_plane_and_gives_the_calibration_another_hash(env):  # noqa: F811
    cables_of(env, port("N"), port("SMA"))
    ids = [str(i) for i in _port_adapters(env)]
    cables = [str(env["ids"][key]) for key in ("cable1", "cable2")]
    hashes = {}
    for without in CHOICES:
        post(env, "/sessions", {"without_port_adapter": list(without)})
        env["stub"].drive()
        kept, view = snapshot(env), state(env)
        assert [c["plane"]["instrument_id"] for c in kept["cables"]] == [
            cables[i] if i + 1 in without else ids[i] for i in (0, 1)]
        assert [(c["plane"]["series"], c["plane"]["body"]) for c in kept["cables"]] == [
            ("SMA" if port_no in without else "3.5mm", "вилка") for port_no in (1, 2)]
        assert [c.get("port_adapter_off") for c in kept["cables"]] == [
            dict(instrument_id=ids[i], inventory_number=f"СИ.00{6 + i}") if i + 1 in without else None for i in (0, 1)]
        hashes[without] = kept["calibrated_part_hash"]
        post(env, session_path(view, "/close"), {"version": view["session"]["version"]})
        env["stub"].drive()
        env["clock"].now += timedelta(minutes=1)
    assert len(set(hashes.values())) == 4   # a kept calibration of one choice never serves another (#1587)


def test_a_bench_without_such_cards_has_nothing_to_take_off(env):  # noqa: F811
    calibrated(env, (1, 2))
    assert [set(c) for c in snapshot(env)["cables"]] == [{"instrument_id", "inventory_number", "end", "plane"}] * 2


def test_only_ports_1_and_2_may_be_named(env):  # noqa: F811
    for wrong in ([3], [0], ["1"], [1, 2, 1]):
        response = env["admin"].post(URL + "/sessions", json={"without_port_adapter": wrong}, headers=_csrf(env["admin"]))
        assert response.status_code == 422, (wrong, response.text)
    assert state(env)["session"] is None


def test_an_arinst_has_no_such_choice(arinst_env):  # noqa: F811
    """It is calibrated by the kit on its own ports; a choice silently dropped would be a wrong plane."""
    answer = arinst.post(arinst_env, "/sessions", dict(instrument_id=arinst.ARINST_INSTRUMENT, without_port_adapter=[1]), 422)
    assert answer["detail"]["message"] == "Для Arinst задайте профиль; оснастку и набор выбирают в шаге SOL/THRU"
    assert arinst.state(arinst_env)["session"] is None
    arinst.open_session(arinst_env)


def test_the_acm_goes_to_the_end_that_is_there(env):  # noqa: F811
    _port_adapters(env)
    post(env, "/sessions", {"without_port_adapter": [1]})
    env["stub"].drive()
    text = bench_api.bench.connect_acm_text(snapshot(env))
    assert "порт 1 АКМ — к кабелю порта 1" in text and "порт 2 АКМ — к внешнему концу СИ.007" in text


# ---- every kind of item, the ledger ---------------------------------------------------------------------------------------

def planes(without, cable_end):
    """{(number, end): matings} the ledger must hold per connection on the plane of each port."""
    return {(("СИ.100", "СИ.101") if port_no in without else ("СИ.006", "СИ.007"))[port_no - 1]:
            cable_end if port_no in without else "A" for port_no in (1, 2)}


def counted(env, times, without, cable_end):  # noqa: F811
    """The calibration and every capture are booked on the plane of each port and on nothing else of the cables and the
    permanent adapters."""
    known = cards(env, "СИ.006", "СИ.007", "СИ.100", "СИ.101")
    return mating_totals(env, known) == {(number, end): times for number, end in planes(without, cable_end).items()}


@pytest.mark.parametrize("ends, cable_end", [((port("N"), port("SMA")), "B"), ((port("SMA"), port("N")), "A")])
@pytest.mark.parametrize("without", CHOICES)
def test_a_si_is_measured_from_the_plane_of_each_port(env, without, ends, cable_end):  # noqa: F811
    cables_of(env, *ends)
    _port_adapters(env)
    item = _stand_card(env, "СИ.199", "Переход ADP1A-35F-35F", FF)
    calibrated(env, without)
    assert counted(env, 1, without, cable_end)
    target = dict(kind="instrument", instrument_id=str(item))
    found = shown(env, target)
    at = ["кабель СИ.100" if 1 in without else "СИ.006", "кабель СИ.101" if 2 in without else "СИ.007"]
    assert found["refusal"] is None and [p["on_port"] for p in found["stand"]["ports"]] == [
        name.removeprefix("кабель ") for name in at]
    assert found["connection_hint"] == (
        "Цепочка «напрямую»: сторона 1 — к порту 1 ВАЦ, сторона 2 — к порту 2" if len(without) == 2 else
        f"порт 1 ({at[0]}) → сторона 1 изделия; сторона 2 → порт 2 ({at[1]})")
    press(env, target)
    env["stub"].drive()
    assert state(env)["session"]["items"][-1]["verdict"] and counted(env, 2, without, cable_end)


@pytest.mark.parametrize("without", CHOICES)
def test_an_own_assembly_takes_adapters_only_where_the_precision_end_is(env, monkeypatch, without):  # noqa: F811
    """SMA розетка on both sides: straight on a SMA cable, through 3,5 F–F and a simple SMA on a permanent adapter."""
    cables_of(env, port("SMA"), port("N"))
    _port_adapters(env)
    for number in ("СИ.008", "СИ.010"):
        _stand_card(env, number, "Переход ADP1A-35F-35F", FF, thru_file=True)
    for number in ("ВО.055", "ВО.056"):
        _sma_mm(env, number)
    rows = tuple({**one, "Тип/Серия": "SMA-female"} for one in ADHOC_ROWS)
    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (rows, (), ()))
    calibrated(env, without)
    target = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150)
    found = shown(env, target)
    assert found["refusal"] is None, found["refusal"]
    assert [one["plane"] for one in found["chain"]["ports"]] == list(planes(without, "A"))
    assert [len(one["adapters"]) for one in found["chain"]["ports"]] == [0 if port_no in without else 2 for port_no in (1, 2)]
    press(env, target)
    env["stub"].drive()
    assert state(env)["session"]["items"][-1]["verdict"] and counted(env, 2, without, "A")


@pytest.mark.parametrize("grid, cable_end", [("own", "B"), ("instrument", "A")])
@pytest.mark.parametrize("without", CHOICES)
def test_a_kb_is_planned_for_the_configuration_of_the_session(env, monkeypatch, without, grid, cable_end):  # noqa: F811
    """The real planner: in the КБ's own session and in one of the instrument grid. SMA розетка on both sides, the cables
    end in a 3,5 мм вилка, listed as «N – 3,5 мм» and the other way round."""
    task_id, _operation, simple = _real_plan_setup(env, monkeypatch, [("СИ.054", 1), ("СИ.055", 1)])
    for number, key in simple.items():
        _thru_file(env, key, number, 10e6, env["clock"].now)
    if cable_end == "A":
        cables_of(env, port(), port("N"))
    body = dict(assembly=dict(task_id=str(task_id))) if grid == "own" else dict(step_mhz=4.5)
    calibrated(env, without, **body)
    assert counted(env, 1, without, cable_end)
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    found = shown(env, target)
    assert found["refusal"] is None, found["refusal"]
    # Straight on the cable where the adapter is off; F–F + a simple SMA where it stands, as before.
    assert [sum(a["end"] == end for a in found["adapters"]) for end in ("A", "B")] == [
        0 if port_no in without else 2 for port_no in (1, 2)]
    press(env, target)
    env["stub"].drive()
    assert state(env)["session"]["items"][-1]["verdict"]["code"] == "pass" and counted(env, 2, without, cable_end)


# ---- the taken-off adapter is an ordinary stand link ----------------------------------------------------------------------

def test_the_adapter_taken_off_is_a_stand_link_and_an_item_like_any_other(env):  # noqa: F811
    one, two = _port_adapters(env)
    cables_of(env, port("N"), port("SMA"))
    calibrated(env, (1,))
    refused = declare(env, 2, [two], expect=422)["detail"]["message"]
    assert "СИ.007" in refused and "входит в калибровку" in refused   # still inside the calibration of port 2
    link, = declare(env, 1, [one])["stand"]["links"][0]["links"]
    assert link["number"] == "СИ.006" and link["problem"] is None and link["status"]["file_text"] == "файла снятия нет"
    declare(env, 1, [])
    # Measured as an item on the very port it was taken from: its розетка sits on the cable's вилка.
    item = dict(kind="instrument", instrument_id=str(one))
    turned = shown(env, item)   # listed вилка – розетка: side 1 does not reach the вилка of the cable
    assert turned["refusal"]["code"] == "no_adapter" and "Сторона 1 изделия (3,5 мм вилка)" in turned["refusal"]["message"]
    held = shown(env, dict(kind="instrument", instrument_id=str(two)))["refusal"]
    assert held["message"].startswith("СИ.007 стоит на порту постоянно и входит в калибровку")


def test_the_adapter_taken_off_is_asked_for_its_resource_by_every_engine(env, monkeypatch):  # noqa: F811
    """Inside the calibration nothing is judged by the resource; on a port opened without it the same card is a stand link:
    the КБ planner does not get it, the lists do not offer it, a chain set by hand is refused by its name."""
    task_id, operation_id, simple = _real_plan_setup(env, monkeypatch, [("СИ.054", 1)])
    key = cards(env, "СИ.006")["СИ.006"]
    worn_to(env, key, 500, resource=500)
    asked, planned = [], vna_plan_api._plan_within_resource
    monkeypatch.setattr(vna_plan_api, "_plan_within_resource", lambda *args: asked.append(args[4]) or planned(*args))
    plan_of = lambda *without: vna_plan_api.vna_plan(task_id, operation_id, UUID(S2_INSTRUMENT), None, env["clock"].now,  # noqa: E731
                                                     app.state.production_uow_factory, None, None, *without)["chains"]
    plan_of(), plan_of(frozenset({2})), plan_of(frozenset({1}))
    assert asked == [{}, {}, {key: "ресурс исчерпан: 500 из 500"}]   # off port 1 only: then it is an ordinary adapter
    _thru_file(env, key, "СИ.006", 10e6, env["clock"].now)
    rows = tuple({**one, "Тип/Серия": "SMA-female"} for one in ADHOC_ROWS)
    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (rows, (), ()))
    calibrated(env, (1,))
    target = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150)
    found = shown(env, {**target, "chain1": [], "chain_confirmed": True})
    offered = found["chain"]["ports"][0]["add_options"]
    assert "СИ.006" not in [one["number"] for one in offered]
    by_hand = shown(env, {**target, "chain1": [str(key)], "chain2": []})["refusal"]
    assert by_hand["code"] == "adapter_uncharacterized" and by_hand["message"].startswith(
        "СИ.006: ресурс исчерпан: 500 из 500 — поставьте другой переход того же вида"), by_hand
    status = declare(env, 1, [key])["stand"]["links"][0]["links"][0]["status"]
    assert status["resource_left"] == 0 and "ресурс исчерпан: 500 из 500" in status["resource_text"]


# ---- the measures of a kit --------------------------------------------------------------------------------------------------

def test_a_measure_characterized_with_one_port_without_names_both_real_ends(kit_env):  # noqa: F811
    """The plane text is kept with the revision of the measure, so it must name what stood on each port."""
    _port_adapters(kit_env)
    cables_of(kit_env, port("N"), port("SMA"))
    post(kit_env, "/sessions", {"characterization": {"kit_id": str(kit_env["ids"]["mf06"])}, "without_port_adapter": [1]})
    view = kit.calibrate(kit_env, state(kit_env))
    networks = kit.fixture_networks()
    piece = kit_env["pieces"][("OPEN", "female")]
    view = kit.sweep(kit_env, view, kit.piece_network("OPEN", "female", networks), {"standard_id": piece, "fixtures": []})
    text = "Вилка SMA кабеля порта 1 и внешний конец СИ.007 на порту 2 (АКМ-калибровка)"
    assert kit.pieces(view)[("OPEN", "female")]["plane"] == text
    kit.act(kit_env, view, f"/characterization/pieces/{piece}/save")
    row, _curve = kit.revision_curve(kit_env, piece)
    assert row.provenance["plane"] == text
    assert mating_totals(kit_env, cards(kit_env, "СИ.006", "СИ.007", "СИ.100", "СИ.101")) == {
        ("СИ.100", "B"): 2, ("СИ.007", "A"): 1}   # the АКМ on both, the measure on port 1
    with kit_env["sessions"]() as session:   # an ordinary card again: nothing of the choice is written into the registry
        assert RfRepository(session).get(cards(kit_env, "СИ.006")["СИ.006"]) == replace(MF, version=1)
        assert session.scalar(select(VnaSessionRow)).snapshot["cables"][0]["port_adapter_off"]["inventory_number"] == "СИ.006"
