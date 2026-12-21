"""The bench screen's chain (owner 04.12.2026): a read-only suggestion of the stand adapters for a СИ in the plan
response, and the port cables in the session view. Never part of the stored plan of a measurement."""

from tests.identity.test_api_tokens import tokens_api  # noqa: F401
from tests.production.test_api import production_api  # noqa: F401
from tests.warehouse.test_vna_jobs import capture  # noqa: F401
from tests.workflows.test_vna_bench_api import calibrate, env, port, post, session_path, state  # noqa: F401
from tests.workflows.test_vna_fixture_chain import card, network, profile_points


def dut(env, **chain):
    return dict(kind="instrument", instrument_id=str(env["ids"]["dut"]), **chain)


def test_a_side_that_does_not_mate_gets_the_measured_adapter_first_and_a_mating_side_none(env):
    """The cables end in 3,5 мм розетка; СИ.035 is вилка (А) – розетка (Б): side А mates port 1, side Б needs a
    вилка – вилка. Measured СИ.061 is the pick, unmeasured СИ.060 is listed after it; a розетка – розетка never fits."""
    view = calibrate(env)
    points = profile_points(env)
    unmeasured = card(env, "СИ.060", (port(), port()))
    measured = card(env, "СИ.061", (port(), port()), data=network(points, 1.0))
    card(env, "СИ.063", (port(male=False), port(male=False)), data=network(points, 2.0))
    plan = post(env, session_path(view, "/plan"), {"target": dut(env)})
    suggestion = plan["fixture_suggestion"]
    assert suggestion["left"] == [] and suggestion["choices"]["left"] == []
    assert suggestion["right"] == [dict(instrument_id=str(measured), reversed=False)]
    assert [(c["number"], c["measured"], c["reversed"]) for c in suggestion["choices"]["right"]] == [
        ("СИ.061", True, False), ("СИ.060", False, False)]
    assert suggestion["choices"]["right"][1]["instrument_id"] == str(unmeasured)
    assert suggestion["choices"]["right"][0]["text"] == "3,5 мм вилка – 3,5 мм вилка"


def test_no_suggestion_once_the_operator_chose_a_chain_or_a_pair(env):
    view = calibrate(env)
    points = profile_points(env)
    fixture = card(env, "СИ.061", (port(), port()), data=network(points, 1.0))
    chosen = post(env, session_path(view, "/plan"), {"target": dut(env, right=[dict(instrument_id=str(fixture))])})
    assert "fixture_suggestion" not in chosen
    pair = post(env, session_path(view, "/plan"), {"target": dut(env, pair_with=str(fixture))})
    assert "fixture_suggestion" not in pair


def test_a_suggested_chain_plans_like_a_chosen_one(env):
    view = calibrate(env)
    points = profile_points(env)
    card(env, "СИ.061", (port(), port()), data=network(points, 1.0))
    suggestion = post(env, session_path(view, "/plan"), {"target": dut(env)})["fixture_suggestion"]
    plan = post(env, session_path(view, "/plan"), {"target": dut(env, left=suggestion["left"] or None,
                                                                 right=suggestion["right"])})
    assert plan["refusal"] is None, plan
    assert "СИ.061" in plan["connection_hint"]


def test_with_port_adapters_the_plane_is_their_outer_end(env):
    """СИ.006/007 put a 3,5 мм вилка on the plane: side А (вилка) needs a розетка – розетка, side Б (розетка) mates."""
    from tests.workflows.test_vna_bench_api_more import _port_adapters
    _port_adapters(env)
    view = calibrate(env)
    points = profile_points(env)
    ff = card(env, "СИ.063", (port(male=False), port(male=False)), data=network(points, 2.0))
    card(env, "СИ.061", (port(), port()), data=network(points, 1.0))
    suggestion = post(env, session_path(view, "/plan"), {"target": dut(env)})["fixture_suggestion"]
    assert suggestion["left"] == [dict(instrument_id=str(ff), reversed=False)]
    assert suggestion["right"] == [] and suggestion["choices"]["right"] == []


def test_the_session_view_draws_the_port_cables_and_port_adapters(env):
    from tests.workflows.test_vna_bench_api_more import _port_adapters
    _port_adapters(env)
    calibrate(env)
    cables = state(env)["session"]["cables"]
    assert [(c["port"], c["cable"]["number"], c["adapter"]["number"]) for c in cables] == [
        (1, "СИ.100", "СИ.006"), (2, "СИ.101", "СИ.007")]
    assert cables[0]["cable"]["text"] == "N вилка – 3,5 мм розетка"
