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
        for card_id, serial, article in ((one, "TST-006", "ADP1A-35M-35F"), (two, "TST-007", "ADP1A-35M-35F")):
            row = session.get(ProductionInstrumentRow, card_id)
            row.serial_number, row.article, row.warehouse_grn = serial, article, "FRX.26.00" + serial[-1]
        session.commit()
    view = state(env)
    assert _skeleton(view) == [(1, ["СИ.100"], ["СИ.006"]), (2, ["СИ.101"], ["СИ.007"])]
    adapter = view["stand"]["ports"][0]["permanent"][0]
    assert adapter["article"] == "ADP1A-35M-35F" and adapter["serial_number"] == "TST-006" and adapter["grn"] == "FRX.26.006"
    assert adapter["text"] == "3,5 мм вилка – 3,5 мм розетка"   # the real series, never the mating key «SMA»
    assert set(view["stand"]["ports"][0]) == {"port", "cables", "permanent", "port_adapter"}


def test_an_unused_adapter_is_not_drawn(env):
    one, two = _port_adapters(env)
    with env["sessions"]() as session:
        session.get(ProductionInstrumentRow, one).status = "Не используется"
        session.commit()
    # one adapter is left: a session would be refused, the skeleton shows the cables and offers no adapter at all
    view = state(env)
    assert _skeleton(view) == [(1, ["СИ.100"], []), (2, ["СИ.101"], [])]
    assert [p["port_adapter"]["with"]["reason"] for p in view["stand"]["ports"]] == ["СИ.006 отмечен «Не используется»", ""]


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
    said = state(env)["stand"]
    assert said.pop("cables_problem") == ("В карточке ВАЦ должно быть два тестовых кабеля — по одному на порт; сейчас их 1 (СИ.100). "
                                          "Добавьте кабель в карточку ВАЦ")
    assert said == dict(source="card", ports=[])


def _statements(env, monkeypatch):
    """How many SQL statements one GET /state takes (the window polls it every 2 s)."""
    from sqlalchemy import event
    engine = env["sessions"].kw["bind"]
    counted = []
    listener = lambda conn, cursor, statement, *rest: counted.append(statement)  # noqa: E731
    event.listen(engine, "before_cursor_execute", listener)
    try:
        state(env)
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    return len(counted)


def test_the_poll_costs_a_small_fixed_number_of_statements_more_than_without_the_stand(env, monkeypatch):
    from app.workflows import vna_bench_api
    _port_adapters(env)
    with_stand = _statements(env, monkeypatch)
    monkeypatch.setattr(vna_bench_api, "_stand", lambda *args, **kwargs: dict(source="card", ports=[]))
    without = _statements(env, monkeypatch)
    # four statements read the children and their RF data once; the old way (`_accessories` + `_find_port_adapters` + views) took a dozen
    assert 0 < with_stand - without <= 6, (with_stand, without)


def test_with_a_session_the_stand_adds_no_statement_and_builds_the_cables_once(env, monkeypatch):
    from app.workflows import vna_bench_api
    _port_adapters(env)
    calibrate(env)
    calls = []
    original = vna_bench_api._bench_cables
    monkeypatch.setattr(vna_bench_api, "_bench_cables", lambda *args: calls.append(1) or original(*args))
    with_stand = _statements(env, monkeypatch)
    assert len(calls) == 1
    monkeypatch.setattr(vna_bench_api, "_stand", lambda *args, **kwargs: dict(source="session", ports=[]))
    assert _statements(env, monkeypatch) == with_stand


def test_the_card_skeleton_is_the_very_stand_a_new_session_opens_with(env):
    _port_adapters(env)
    before = _skeleton(state(env))
    after = _skeleton(calibrate(env))
    assert before == after == [(1, ["СИ.100"], ["СИ.006"]), (2, ["СИ.101"], ["СИ.007"])]
