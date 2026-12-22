"""One calibration plane for the whole VNA bench (22.12.2026): the outer end of the permanent adapter that stays on the port,
else the end of the port cable that is not on the VNA. A session keeps it (`cables[i]["plane"]`) with a hash of everything
inside its calibration (`calibrated_part_hash`)."""

from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.modules.production.rf_infrastructure import RfRepository
from app.modules.production.rf_interfaces import RfDetails
from app.modules.production.vna_port_adapters import calibrated_part_hash
from app.modules.production.vna_session_infrastructure import VnaSessionRow
from app.workflows import vna_bench_api as bench_api
from tests.identity.test_api_tokens import tokens_api  # noqa: F401 — fixtures `env` depends on
from tests.production.test_api import production_api  # noqa: F401
from tests.warehouse.test_vna_jobs import capture  # noqa: F401
from tests.workflows.test_vna_bench_api import ADHOC_ROWS, calibrate, env, port, post, session_path, state  # noqa: F401
from tests.workflows.test_vna_bench_api_more import _port_adapters, _stand_card
from tests.workflows.test_vna_bench_chain_token import press, shown
from tests.workflows.test_vna_fixture_chain import mating_totals


def snapshot(env):  # noqa: F811
    """What the newest session keeps of its stand."""
    with env["sessions"]() as session:
        return session.scalar(select(VnaSessionRow).order_by(VnaSessionRow.created_at.desc()).limit(1)).snapshot


def opened(env):  # noqa: F811
    """A session opened and closed again: only what it keeps is asked."""
    post(env, "/sessions")
    env["stub"].drive()
    kept, view = snapshot(env), state(env)
    post(env, session_path(view, "/close"), {"version": view["session"]["version"]})
    env["stub"].drive()
    env["clock"].now += timedelta(minutes=1)
    return kept


def cables_of(env, *ends):  # noqa: F811
    """Both port cables of the bench with these ends (side A, side B) in the registry."""
    with env["sessions"]() as session:
        registry = RfRepository(session)
        for key in ("cable1", "cable2"):
            registry.save(env["ids"][key], replace(registry.get(env["ids"][key]), interfaces=ends))
        session.commit()


def test_a_session_keeps_the_plane_of_each_port_and_a_hash_of_what_is_calibrated(env):  # noqa: F811
    first = opened(env)
    ids = [str(env["ids"][key]) for key in ("cable1", "cable2")]
    # The bench cables of the tests are N вилка – 3,5 мм розетка: the N end is on the VNA.
    assert [c["plane"] for c in first["cables"]] == [
        dict(instrument_id=i, inventory_number=number, end="B", series="3.5mm", body="розетка", center="гнездо")
        for i, number in zip(ids, ("СИ.100", "СИ.101"))]
    assert first["calibrated_part_hash"] == calibrated_part_hash(first["cables"]) == opened(env)["calibrated_part_hash"]
    permanent = _port_adapters(env)
    held = opened(env)
    assert [c["plane"]["instrument_id"] for c in held["cables"]] == [str(i) for i in permanent]
    assert held["calibrated_part_hash"] not in (None, first["calibrated_part_hash"])


def test_the_plane_is_the_free_end_whichever_way_the_registry_lists_the_cable(env):  # noqa: F811
    """C50SMNM.2 is listed «SMA вилка – N вилка» on production: its side B, the default of a session, is on the VNA."""
    cables_of(env, port("SMA"), port("N"))
    kept = opened(env)
    assert [(c["plane"]["end"], c["plane"]["series"], c["plane"]["body"]) for c in kept["cables"]] == [
        ("A", "SMA", "вилка")] * 2


@pytest.mark.parametrize("kind", ["adhoc", "instrument"])
@pytest.mark.parametrize("ends, free", [((port("SMA"), port("N")), "A"), ((port("N"), port("SMA")), "B")])
def test_an_item_starts_from_the_free_end_and_the_ledger_counts_that_side(env, monkeypatch, ends, free, kind):  # noqa: F811
    """No permanent adapters. The own assembly and the СИ read side B of the cable whatever it was; listed «SMA – N» that is
    the N end on the VNA, and its matings were counted there too."""
    cables_of(env, *ends)
    calibrate(env)
    cables = {"СИ.100": env["ids"]["cable1"], "СИ.101": env["ids"]["cable2"]}
    assert mating_totals(env, cables) == {(number, free): 1 for number in cables}   # the АКМ
    rows = tuple({**one, "Тип/Серия": "SMA-female"} for one in ADHOC_ROWS)
    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (rows, (), ()))
    if kind == "adhoc":
        target = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150)
        plane = lambda found: [one["plane"] for one in found["chain"]["ports"]]  # noqa: E731
    else:
        item = _stand_card(env, "СИ.199", "Переход ADP1A-35F-35F", RfDetails(
            (port(male=False), port(male=False)), "adapter", True, "Паспорт", norm_id="adp1a-35"))
        target = dict(kind="instrument", instrument_id=str(item))
        plane = lambda found: [one["on_port"] for one in found["stand"]["ports"]]  # noqa: E731
    found = shown(env, target)   # SMA розетка on both ends: it sits on both cables by itself
    assert found["refusal"] is None and not found.get("adapters") and plane(found) == ["СИ.100", "СИ.101"]
    press(env, target)
    env["stub"].drive()
    assert state(env)["session"]["items"][-1]["verdict"]
    assert mating_totals(env, cables) == {(number, free): 2 for number in cables}


def test_a_session_of_the_old_shape_counts_the_side_its_calibration_was_booked_on(env):  # noqa: F811
    """Opened before the plane was kept: the ledger of one session never changes sides half way."""
    cables_of(env, port("SMA"), port("N"))
    calibrate(env)
    with env["sessions"]() as session:
        row = session.scalar(select(VnaSessionRow))
        row.snapshot = {**row.snapshot, "cables": [{key: value for key, value in one.items() if key != "plane"}
                                                   for one in row.snapshot["cables"]]}
        session.commit()
        assert [bench_api._plane_end(one)["end"] for one in row.snapshot["cables"]] == ["B", "B"]
