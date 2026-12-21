"""VNA-T1: `state.stand` — the cable skeleton the window draws before and during a session."""

from sqlalchemy import select

from app.modules.production.infrastructure import ProductionInstrumentRow
from tests.identity.test_api_tokens import tokens_api  # noqa: F401 — fixtures `env` depends on
from tests.production.test_api import production_api  # noqa: F401
from tests.warehouse.test_vna_jobs import capture  # noqa: F401
from tests.workflows.test_vna_bench_api import calibrate, env, state  # noqa: F401 — the shared fixtures and helpers
from tests.workflows.test_vna_bench_api_more import _port_adapters


def _skeleton(view):
    return [(p["port"], [c["number"] for c in p["cables"]], [a["number"] for a in p["permanent"]]) for p in view["stand"]["ports"]]


def test_without_a_session_the_stand_is_the_cables_of_the_card(env):
    view = state(env)
    assert view["session"] is None and view["stand"]["source"] == "card"
    assert _skeleton(view) == [(1, ["СИ.100"], []), (2, ["СИ.101"], [])]


def test_the_card_skeleton_carries_the_permanent_adapters_with_real_series_and_identity(env):
    one, two = _port_adapters(env)
    with env["sessions"]() as session:
        for card_id, serial, article in ((one, "N8B006", "ADP1A-35M-35F"), (two, "N8B007", "ADP1A-35M-35F")):
            row = session.get(ProductionInstrumentRow, card_id)
            row.serial_number, row.article, row.warehouse_grn = serial, article, "FRX.26.00" + serial[-1]
        session.commit()
    view = state(env)
    assert _skeleton(view) == [(1, ["СИ.100"], ["СИ.006"]), (2, ["СИ.101"], ["СИ.007"])]
    adapter = view["stand"]["ports"][0]["permanent"][0]
    assert adapter["article"] == "ADP1A-35M-35F" and adapter["serial_number"] == "N8B006" and adapter["grn"] == "FRX.26.006"
    assert adapter["text"] == "3,5 мм вилка – 3,5 мм розетка"   # the real series, never the mating key «SMA»
    assert set(view["stand"]["ports"][0]) == {"port", "cables", "permanent"}


def test_an_unused_adapter_is_not_drawn(env):
    one, two = _port_adapters(env)
    with env["sessions"]() as session:
        session.get(ProductionInstrumentRow, one).status = "Не используется"
        session.commit()
    # one adapter is left: a session would be refused, the skeleton shows the cables and offers no adapter at all
    view = state(env)
    assert _skeleton(view) == [(1, ["СИ.100"], []), (2, ["СИ.101"], [])]
    assert "СИ.006" not in str(view["stand"])


def test_with_a_session_the_stand_is_its_snapshot(env):
    _port_adapters(env)
    view = calibrate(env)
    assert view["stand"]["source"] == "session"
    assert _skeleton(view) == [(1, ["СИ.100"], ["СИ.006"]), (2, ["СИ.101"], ["СИ.007"])]
    # the old key stays as it was: the same blocks
    assert [(c["port"], c["cable"]["number"], c["adapter"]["number"]) for c in view["session"]["cables"]] == [
        (1, "СИ.100", "СИ.006"), (2, "СИ.101", "СИ.007")]


def test_a_session_without_port_adapters_has_empty_permanent_lists(env):
    view = calibrate(env)
    assert _skeleton(view) == [(1, ["СИ.100"], []), (2, ["СИ.101"], [])]


def test_a_card_with_one_cable_gives_an_empty_skeleton(env):
    with env["sessions"]() as session:
        cable = session.scalar(select(ProductionInstrumentRow).where(ProductionInstrumentRow.inventory_number == "СИ.101"))
        cable.parent_id = None
        session.commit()
    assert state(env)["stand"] == dict(source="card", ports=[])
