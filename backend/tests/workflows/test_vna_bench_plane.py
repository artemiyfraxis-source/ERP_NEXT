"""One calibration plane for the whole VNA bench (22.12.2026): the outer end of the permanent adapter that stays on the port,
else the end of the port cable that is not on the VNA. A session keeps it (`cables[i]["plane"]`) with a hash of everything
inside its calibration (`calibrated_part_hash`)."""

from dataclasses import replace
from datetime import timedelta

from sqlalchemy import select

from app.modules.production.rf_infrastructure import RfRepository
from app.modules.production.vna_port_adapters import calibrated_part_hash
from app.modules.production.vna_session_infrastructure import VnaSessionRow
from tests.identity.test_api_tokens import tokens_api  # noqa: F401 — fixtures `env` depends on
from tests.production.test_api import production_api  # noqa: F401
from tests.warehouse.test_vna_jobs import capture  # noqa: F401
from tests.workflows.test_vna_bench_api import env, port, post, session_path, state  # noqa: F401
from tests.workflows.test_vna_bench_api_more import _port_adapters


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
