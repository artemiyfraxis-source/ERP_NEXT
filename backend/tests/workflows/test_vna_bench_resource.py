"""The mating resource of a stand link (owner; 22.12.2026): the VNA bench never picks and never accepts a measurement through
an adapter whose busier side has reached its resource BEFORE the connection — the 500th mating is allowed, the 501st is not
— corrected by its file or not; the plan names it. The object under measurement is not judged: an exhausted adapter must
stay measurable for its extraordinary control (СТО ФРАК-002 10.6.2, 15.3). One rule for own assembly, СИ, КБ and the stand."""

from dataclasses import replace
from datetime import date
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, select

from app.main import app
from app.modules.production.infrastructure import ProductionInstrumentFileRow, ProductionInstrumentRow
from app.modules.production.mating_infrastructure import InstrumentMatingRow, MatingRepository
from app.modules.production.matings import resource_problem, resource_text, status_for
from app.modules.production.rf_infrastructure import RfRepository
from app.modules.production.rf_interfaces import RfDetails, RfInterface
from app.modules.production.vna_session_infrastructure import VnaBenchItemRow, VnaSessionRow
from app.workflows import vna_bench_api as api
from app.workflows import vna_plan_api, vna_stand_api, vna_stand
from tests.identity.test_api_tokens import tokens_api  # noqa: F401 — fixtures `env` depends on
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_vna_planner import asset, band_items, port as plan_port, sma_mf
from tests.warehouse.test_vna_jobs import capture  # noqa: F401
from tests.workflows.test_kit_characterization_bench import (GAMMA, env as kit_env, fixture_networks,  # noqa: F401
                                                             open_kit_session, pieces, sweep, through)
from tests.workflows.test_vna_bench_api import (  # noqa: F401 — helpers and fixtures shared with the bench tests
    ADHOC_ROWS,
    _legacy_border_adhoc,
    _legacy_border_assembly,
    _legacy_border_item,
    calibrate,
    env,
    env as bench_env,
    matings,
    port,
    post,
    session_path,
    state,
)
from tests.workflows.test_vna_bench_api_more import (_adapter_assembly, _kb_session, _real_plan, _real_plan_setup,
                                                     _run_adapters, _second_adapter, _si_grid_session, _stand_card,
                                                     _thru_file)
from tests.workflows.test_vna_bench_chain_token import only_worn, mate_on_the_card, press, shown, stored, worn_to
from tests.workflows.test_vna_bench_manual_chain import TARGET, bench  # noqa: F401 — the «своя сборка» stand
from tests.workflows.test_vna_bench_stand import _sma_mm, _sma_stand, declare, unused
from tests.workflows.test_vna_fixture_chain import card, network, profile_points
from tests.workflows.test_vna_pair_bench import pair_bench


def numbers(found):
    return [a["number"] for a in found["adapters"]]


def offered(found, port_no=1):
    return [c["number"] for c in found["adapter_choices"][f"port{port_no}"]]


# СТО ФРАК-002 10.6.2: an exhausted adapter goes to an extraordinary control; the standard restarts no count, so the
# technical department also sets the new figure on the card.
WAY = "нужен внеочередной контроль (СТО 15.3) и новый ресурс в карточке"
ANOTHER = "поставьте другой переход того же вида"


def whole(text, now=""):
    """`now` — what the operator does at once; the way back of the adapter itself is always last."""
    return f"{text}{'; ' if ' — ' in text else ' — '}{now + '; ' if now else ''}{WAY}"


def worn_out(text, now=""):
    """The refusal of an exhausted link as `/items` answers it: its own code, the number first."""
    return dict(code="adapter_uncharacterized", message=whole(text, now))


def by_name(refusal, text, now=None):
    """The same in a refused plan, with one problem per adapter for the window. `now` — None: another adapter of the kind,
    unless the text says that none is free."""
    now = ("" if " — " in text else ANOTHER) if now is None else now
    assert {key: refusal[key] for key in ("code", "message")} == worn_out(text, now), refusal
    assert "; ".join(p["text"] for p in refusal["problems"]) == whole(text, now)


# ---- the rule --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("used,limit,text", [
    (499, 500, ""), (500, 500, "ресурс исчерпан: 500 из 500"), (501, 500, "ресурс исчерпан: 501 из 500"),
    (10_000, None, ""), (None, 5, ""), (0, None, ""), (None, None, "")])
def test_the_limit_th_mating_is_allowed_and_the_next_is_not(used, limit, text):
    assert resource_problem(used, limit) == text
    assert (limit is None) == (resource_text(used, limit) == "ресурс: предел не задан")   # marked, never refused
    # The registry list («Ресурс исчерпан»), the engines and the stand mean the same thing by the same numbers.
    assert bool(text) == (status_for(used or 0, limit) == "exhausted")
    adapter = vna_stand.Adapter(instrument_id="1", number="ВО.1", faces=(), resource_used=used, resource_limit=limit)
    status = vna_stand.link_status(adapter, 6e9, date(2026, 12, 22))
    assert (status.resource_left == 0) == bool(text) and status.resource_text == resource_text(used, limit)
    assert not text or status.resource_text == text


def statements(env, action, needle=""):  # noqa: F811
    counted = []
    listener = lambda conn, cursor, statement, *rest: counted.append(statement)  # noqa: E731
    event.listen(env["sessions"].kw["bind"], "before_cursor_execute", listener)
    try:
        action()
    finally:
        event.remove(env["sessions"].kw["bind"], "before_cursor_execute", listener)
    return sum(needle in one for one in counted)


def test_usage_is_the_busier_side_and_the_stated_resource_read_in_bulk(env):  # noqa: F811
    from tests.workflows.test_vna_bench_manual_chain import face
    sma = (face("SMA", True), face("SMA", False))
    own = _stand_card(env, "ВО.701", "Переход", RfDetails(sma, "adapter", True, "Паспорт", mating_resource=7))
    series = _stand_card(env, "ВО.702", "Переход S-322", RfDetails(sma, "adapter", False))   # no-name: the series norm
    maker = _stand_card(env, "ВО.703", "Переход ADP1A-35F-35F", RfDetails((port(male=False), port(male=False)), "adapter",
                                                                          True, "Паспорт", norm_id="adp1a-35"))
    unstated = _stand_card(env, "ВО.704", "Переход", RfDetails((port(), port()), "adapter", True, "Паспорт"))
    fresh = _stand_card(env, "ВО.705", "Переход", RfDetails(sma, "adapter", True, "Паспорт", norm_id="mil-55339-55"))
    with env["sessions"]() as session:
        repository = MatingRepository(session)
        for card_id, side, count in ((own, "A", 3), (own, "B", 6), (own, "B", 1), (series, "A", 500), (maker, "B", 2),
                                     (unstated, "A", 9000)):
            repository.append(card_id, end=side, delta=count, kind="manual", note="", source=None, actor="тест",
                              now=env["clock"].now)
        session.commit()
    ids = [own, series, maker, unstated, fresh]
    with env["sessions"]() as session:
        found = MatingRepository(session).usage(ids)
        assert found == {own: (7, 7), series: (500, 500), maker: (2, 3000), unstated: (9000, None), fresh: (0, 500)}
        # The same figures as the card itself shows, and the same status as the registry list.
        for card_id, (used, limit) in found.items():
            shown_ = MatingRepository(session).snapshot(card_id)
            assert (max(end["total"] for end in shown_["ends"]), shown_["resource"]) == (used, limit)
        assert MatingRepository(session).statuses()[own] == "exhausted"
        assert MatingRepository(session).usage([]) == {}

    def read(asked):
        with env["sessions"]() as session:
            MatingRepository(session).usage(asked)
    many = ids + [_stand_card(env, f"ВО.8{n:02d}", "Переход", RfDetails(sma, "adapter", True, "Паспорт")) for n in range(25)]
    assert statements(env, lambda: read(many)) == statements(env, lambda: read(ids[:1])) == 4


# ---- own assembly ----------------------------------------------------------------------------------------------------

def test_own_assembly_skips_the_exhausted_adapter_that_sorts_first_and_offers_it_nowhere(bench):  # noqa: F811
    _sma_mm(bench, "ВО.055")
    before = shown(bench, TARGET)
    assert numbers(before) == ["ВО.050"] and "ВО.050" in offered(before)
    worn_to(bench, bench["adapters"]["Y"], 500)   # the norm of the series, MIL-PRF-55339: 500
    found = shown(bench, TARGET)
    assert found["refusal"] is None and numbers(found) == ["ВО.055"]
    assert offered(found) == [n for n in offered(before) if n != "ВО.050"]
    options = found["chain"]["ports"][0]
    assert "ВО.050" not in [o["number"] for o in (*options["adapters"][0]["options"], *options["add_options"])]


def test_own_assembly_names_the_exhausted_ones_when_nothing_else_fits(bench):  # noqa: F811
    adapters = bench["adapters"]
    for key in ("X", "B"):   # what else fits side А of the item is written off
        with bench["sessions"]() as session:
            session.get(ProductionInstrumentRow, UUID(adapters[key])).status = "Не используется"
            session.commit()
    second = _sma_mm(bench, "ВО.055")
    worn_to(bench, adapters["Y"], 5, resource=5)
    worn_to(bench, second, 9, resource=8)
    found = shown(bench, TARGET)
    by_name(found["refusal"], "ВО.050: ресурс исчерпан: 5 из 5; ВО.055: ресурс исчерпан: 9 из 8 — свободного перехода для "
                              "порта 1 в реестре нет")
    assert [(p["instrument_id"], p["port"]) for p in found["refusal"]["problems"]] == [(adapters["Y"], 1), (str(second), 1)]
    # The window marks the link it would have put there; there is nothing to «measure first», and nothing to pick instead.
    assert numbers(found) == ["ВО.050"] and found["adapter_to_measure"] is None and offered(found) == ["ВО.050"]
    assert press(bench, TARGET, expect=409)["detail"]["message"] == found["refusal"]["message"]


@pytest.mark.parametrize("how", ["item", "session"])
def test_own_assembly_refuses_the_operators_own_exhausted_choice(bench, how):  # noqa: F811
    """For this item (`port1`) or, by `/ports`, for the session: what the operator put on the port himself is named, not
    silently replaced — it stands there."""
    worn = _sma_mm(bench, "ВО.056", mating_resource=5)
    worn_to(bench, worn, 5)
    target = {**TARGET, "port1": str(worn)} if how == "item" else TARGET
    if how == "session":
        view = state(bench)
        post(bench, session_path(view, "/ports"), {"version": view["session"]["version"], "port1": str(worn)})
    found = shown(bench, target)
    by_name(found["refusal"], "ВО.056: ресурс исчерпан: 5 из 5")
    assert numbers(found) == ["ВО.056"] and {"ВО.050", "ВО.056"} <= set(offered(found))   # what stands and what may replace it
    assert found["adapters"][0]["characterized"] is False   # no «Поправка на переходы … учтена» beside the refusal
    assert found["refusal"]["problems"][0]["port"] == 1
    press(bench, target, expect=409)
    assert numbers(shown(bench, {**TARGET, "port1": bench["adapters"]["Y"]})) == ["ВО.050"]


def test_own_assembly_refuses_an_exhausted_manual_link_and_an_older_reason_goes_first(bench):  # noqa: F811
    worn_to(bench, bench["adapters"]["Y"], 5, resource=5)
    adapters = bench["adapters"]
    found = shown(bench, {**TARGET, "chain1": [adapters["Y"]], "chain2": []})
    by_name(found["refusal"], "ВО.050: ресурс исчерпан: 5 из 5")
    assert numbers(found) == ["ВО.050"] and found["adapter_to_measure"] is None and found["chain"]["manual"] is True
    # Uncorrected too: ВО.047 has no file, ВО.051 behind it stays in the result — its resource counts all the same.
    worn_to(bench, adapters["Z"], 6, resource=5)
    found = shown(bench, {**TARGET, "chain1": [adapters["X"], adapters["Z"]], "chain2": []})
    by_name(found["refusal"], "ВО.051: ресурс исчерпан: 6 из 5")
    # A chain that main refuses is refused with main's words, resource or not.
    found = shown(bench, {**TARGET, "chain1": [adapters["Y"], adapters["Y"]], "chain2": []})
    assert found["refusal"]["code"] == "no_adapter" and found["refusal"]["message"] == "Переход ВО.050 стоит в цепочке дважды"


def test_a_port_with_its_own_chain_is_not_judged_by_the_automatic_pick(bench, monkeypatch):  # noqa: F811
    """Port 1 is set by hand, port 2 left to the program: the exhausted adapter the program would have put on port 1 is not
    in the chain, so it stops nothing."""
    rows = ({**ADHOC_ROWS[0], "Тип/Серия": "SMA-female"}, {**ADHOC_ROWS[1], "Тип/Серия": "SMA-female"})
    monkeypatch.setattr(api, "_coax_refs", lambda _factory: (rows, (), ()))
    good, other = _sma_mm(bench, "ВО.055"), _sma_mm(bench, "ВО.056")
    worn_to(bench, bench["adapters"]["Y"], 5, resource=5)
    found = shown(bench, {**TARGET, "chain1": [str(other)]})
    assert found["refusal"] is None, found["refusal"]
    assert [(a["end"], a["number"]) for a in found["adapters"]] == [("A", "ВО.056"), ("B", "ВО.055")] and good
    assert "ВО.050" not in offered(found, 1) + offered(found, 2)


def test_a_port_left_to_the_program_takes_what_the_hand_chain_left_free(bench, monkeypatch):  # noqa: F811
    """Review #1580: port 1 is set by hand, so what the program would have picked for it is on no port: port 2 may take it."""
    rows = ({**ADHOC_ROWS[0], "Тип/Серия": "SMA-female"}, {**ADHOC_ROWS[1], "Тип/Серия": "SMA-female"})
    monkeypatch.setattr(api, "_coax_refs", lambda _factory: (rows, (), ()))
    _sma_mm(bench, "ВО.049")
    listed = _sma_mm(bench, "ВО.056")
    worn_to(bench, bench["adapters"]["Y"], 5, resource=5)   # ВО.050: the program's pick for port 2 beside ВО.049 on port 1
    found = shown(bench, {**TARGET, "chain1": [str(listed)]})
    assert found["refusal"] is None, found["refusal"]
    assert [(a["end"], a["number"]) for a in found["adapters"]] == [("A", "ВО.056"), ("B", "ВО.049")]


def test_a_mixed_chain_is_refused_by_the_resource_and_not_by_the_half_it_stopped_at(env, monkeypatch):  # noqa: F811
    """Review #1580: port 2 by hand, port 1 left to the program, its only free 3,5 F–F exhausted. The pick stops there, before
    the simple SMA adapter: «не стыкуется с СИ.050» was said of a chain nobody had finished."""
    ids = _sma_stand(env, monkeypatch)
    worn_to(env, ids["СИ.050"], 5, resource=5)
    listed = [str(ids["СИ.051"]), str(ids["СИ.041"])]
    found = shown(env, {**TARGET, "chain2": listed})
    by_name(found["refusal"], "СИ.050: ресурс исчерпан: 5 из 5 — свободного перехода для порта 1 в реестре нет")
    assert found["refusal"]["problems"][0]["port"] == 1
    assert [(a["end"], a["number"]) for a in found["adapters"]] == [("A", "СИ.050"), ("B", "СИ.051"), ("B", "СИ.041")]
    # What main refuses in the hand chain still goes first, in main's words.
    found = shown(env, {**TARGET, "chain2": [listed[0], listed[0]]})
    assert (found["refusal"]["code"], found["refusal"]["message"]) == ("no_adapter", "Переход СИ.051 стоит в цепочке дважды")


def test_the_simple_adapter_behind_the_ff_is_judged_too(env, monkeypatch):  # noqa: F811
    """The second stage of a port with a permanent adapter: 3,5 F–F, then a simple SMA one."""
    ids = _sma_stand(env, monkeypatch)
    worn_to(env, ids["СИ.040"], 5, resource=5)
    found = shown(env, {**TARGET, "port1": str(ids["СИ.040"])})   # the operator says it stands there
    by_name(found["refusal"], "СИ.040: ресурс исчерпан: 5 из 5")
    assert [(a["end"], a["number"], a["characterized"]) for a in found["adapters"]] == [
        ("A", "СИ.050", True), ("A", "СИ.040", False)]
    assert offered(found) == ["СИ.050", "СИ.051", "СИ.040", "СИ.041"] and found["refusal"]["problems"][0]["port"] == 1
    worn_to(env, ids["СИ.041"], 6, resource=5)   # and now no simple one is left for the program either
    found = shown(env, TARGET)
    by_name(found["refusal"], "СИ.040: ресурс исчерпан: 5 из 5; СИ.041: ресурс исчерпан: 6 из 5 — свободного перехода для "
                              "порта 1 в реестре нет")
    assert [(a["end"], a["number"]) for a in found["adapters"]] == [("A", "СИ.050"), ("A", "СИ.040")]
    assert [p["port"] for p in found["refusal"]["problems"]] == [1, 1] and found["adapter_to_measure"] is None
    press(env, TARGET, expect=409)


def test_own_assembly_with_port_adapters_judges_both_stages_and_both_ports(env, monkeypatch):  # noqa: F811
    ids = _sma_stand(env, monkeypatch)   # СИ.050/051 — 3,5 F–F, СИ.040/041 — простые SMA
    chain = lambda found: [(a["end"], a["number"]) for a in found["adapters"]]  # noqa: E731
    assert chain(shown(env, TARGET)) == [("A", "СИ.050"), ("A", "СИ.040"), ("B", "СИ.051"), ("B", "СИ.041")]
    third = _stand_card(env, "СИ.042", "Переход", RfDetails((port(), port()), "adapter", True, "Паспорт",
                                                           norm_id="adp1a-35"), thru_file=True)
    worn_to(env, ids["СИ.040"], 5, resource=5)
    assert chain(shown(env, TARGET)) == [("A", "СИ.050"), ("A", "СИ.041"), ("B", "СИ.051"), ("B", "СИ.042")] and third
    worn_to(env, ids["СИ.050"], 5, resource=5)   # one F–F is left for two ports: port 2 names the exhausted one
    found = shown(env, TARGET)
    by_name(found["refusal"], "СИ.050: ресурс исчерпан: 5 из 5 — свободного перехода для порта 2 в реестре нет")
    assert chain(found) == [("A", "СИ.051"), ("A", "СИ.041"), ("B", "СИ.050")]
    assert found["refusal"]["problems"][0]["port"] == 2


def test_the_last_allowed_mating_is_measured_and_the_next_one_is_not(bench):  # noqa: F811
    """limit − 1 before the connection passes (and becomes the limit), the limit does not; what was measured stays."""
    adapters = bench["adapters"]
    worn_to(bench, adapters["Y"], 4, resource=5)
    chain = {**TARGET, "chain1": [adapters["Y"]], "chain2": [], "chain_confirmed": True}
    press(bench, chain)
    bench["stub"].drive()
    before = state(bench)["session"]["items"][-1]
    assert before["verdict"]["code"] == "pass" and matings(bench, UUID(adapters["Y"])) == 4 + 2
    by_name(shown(bench, chain)["refusal"], "ВО.050: ресурс исчерпан: 5 из 5")
    refused = press(bench, chain, expect=409)["detail"]
    assert refused == worn_out("ВО.050: ресурс исчерпан: 5 из 5", ANOTHER)
    # Nothing stored is read anew by the rule: the item, its verdict and its sweep are what they were.
    assert state(bench)["session"]["items"][-1] == {**before, "version": state(bench)["session"]["version"]}


def test_a_mating_posted_between_the_plan_and_the_start_is_caught(bench):  # noqa: F811
    adapters = bench["adapters"]
    worn_to(bench, adapters["Y"], 4, resource=5)
    chain = {**TARGET, "chain1": [adapters["Y"]], "chain2": [], "chain_confirmed": True}
    assert shown(bench, chain)["refusal"] is None
    mate_on_the_card(bench, adapters["Y"])
    before = stored(bench)
    refused = press(bench, chain, expect=409)["detail"]
    assert refused == worn_out("ВО.050: ресурс исчерпан: 5 из 5", ANOTHER)
    assert only_worn(bench, before) and bench["stub"].poll() is None


def test_the_way_back_is_a_control_and_a_new_figure_on_the_card(bench):  # noqa: F811
    """What the refusal tells to do. СТО 10.6.2 asks for an extraordinary control and says neither that it restarts the count
    nor for how many matings more, so the control and its new file alone bring nothing back: the count is the life of the
    piece. The new figure the technical department sets on the card does."""
    y = UUID(bench["adapters"]["Y"])
    worn_to(bench, y, 500)
    chain = {**TARGET, "chain1": [str(y)], "chain2": [], "chain_confirmed": True}
    by_name(shown(bench, chain)["refusal"], "ВО.050: ресурс исчерпан: 500 из 500")
    files = lambda: _files(bench, y)  # noqa: E731
    before = files()
    press(bench, dict(kind="instrument", instrument_id=str(y)))   # the control: the adapter itself is the object
    bench["stub"].drive()
    view = state(bench)
    item = view["session"]["items"][-1]
    assert item["verdict"], item
    if files() == before:
        post(bench, session_path(view, f"/items/{item['id']}/record"), {"version": view["session"]["version"]})
    assert files() == before + 1
    by_name(shown(bench, chain)["refusal"], "ВО.050: ресурс исчерпан: 501 из 500")
    with bench["sessions"]() as session:
        registry = RfRepository(session)
        registry.save(y, replace(registry.get(y), mating_resource=700))
        session.commit()
    found = shown(bench, chain)
    assert found["refusal"] is None and "resource_warnings" not in found


def _files(env, instrument_id):  # noqa: F811
    with env["sessions"]() as session:
        return len(session.scalars(select(ProductionInstrumentFileRow.id).where(
            ProductionInstrumentFileRow.instrument_id == instrument_id)).all())


def test_a_repeat_of_an_old_own_assembly_judges_its_uncorrected_link_too(bench):  # noqa: F811
    adapters = bench["adapters"]
    chain = {**TARGET, "chain1": [adapters["X"]], "chain2": [], "chain_confirmed": True}   # ВО.047 has no file
    press(bench, chain)
    bench["stub"].drive()
    _legacy_border_adhoc(bench)
    worn_to_limit = 500 - 1
    mate_on_the_card(bench, adapters["X"], delta=worn_to_limit)
    view = state(bench)
    item = view["session"]["items"][-1]
    before = stored(bench)
    refused = post(bench, session_path(view, f"/items/{item['id']}/connections"), {"version": view["session"]["version"]}, 409)
    assert refused["detail"] == worn_out("ВО.047: ресурс исчерпан: 500 из 500")
    assert only_worn(bench, before)


# ---- СИ --------------------------------------------------------------------------------------------------------------

def test_a_si_is_never_suggested_an_exhausted_fixture_and_refuses_a_chosen_one(env):  # noqa: F811
    calibrate(env)
    points = profile_points(env)
    worn = card(env, "СИ.060", (port(), port()), data=network(points, 1.0))
    good = card(env, "СИ.061", (port(), port()), data=network(points, 2.0))
    target = dict(kind="instrument", instrument_id=str(env["ids"]["dut"]))
    suggested = shown(env, target)["fixture_suggestion"]
    assert suggested["right"] == [dict(instrument_id=str(worn), reversed=False)]   # it sorts first
    worn_to(env, worn, 5, resource=5)
    suggested = shown(env, target)["fixture_suggestion"]
    assert suggested["right"] == [dict(instrument_id=str(good), reversed=False)]
    assert [c["number"] for c in suggested["choices"]["right"]] == ["СИ.061"]
    chosen = {**target, "right": [dict(instrument_id=str(worn))]}
    refusal = shown(env, chosen)["refusal"]
    by_name(refusal, "СИ.060: ресурс исчерпан: 5 из 5")
    assert refusal["problems"][0]["instrument_id"] == str(worn)
    assert press(env, chosen, expect=409)["detail"]["code"] == "adapter_uncharacterized"
    worn_to(env, good, 7, resource=6)   # nothing is left to suggest: the side stays the operator's to fill
    suggested = shown(env, target)["fixture_suggestion"]
    assert suggested["right"] == [] and suggested["choices"]["right"] == []


def test_a_si_fixture_is_judged_again_before_a_repeat_connection(env):  # noqa: F811
    calibrate(env)
    fixture = card(env, "СИ.061", (port(), port()), data=network(profile_points(env), 1.0))
    worn_to(env, fixture, 3, resource=5)
    target = dict(kind="instrument", instrument_id=str(env["ids"]["dut"]), right=[dict(instrument_id=str(fixture))])
    env["stub"].dut_vswr = 1.065
    press(env, target)
    env["stub"].drive()
    _legacy_border_item(env)
    view = state(env)
    item = view["session"]["items"][0]
    path = session_path(view, f"/items/{item['id']}/connections")
    post(env, path, {"version": view["session"]["version"]})   # 4 of 5: the fifth connection of its busier side
    env["stub"].drive()
    before, version = stored(env), state(env)["session"]["version"]
    refused = post(env, path, {"version": version}, 409)["detail"]
    assert refused == worn_out("СИ.061: ресурс исчерпан: 5 из 5")
    assert only_worn(env, before, ends=1)


def test_an_exhausted_adapter_stays_measurable_as_the_item_and_as_the_partner_of_a_pair(env):  # noqa: F811
    pair = pair_bench(env)
    worn_to(env, env["ids"]["dut"], 9000, resource=5)
    worn_to(env, pair.a, 600)
    worn_to(env, pair.b, 700)
    target = dict(kind="instrument", instrument_id=str(env["ids"]["dut"]))
    found = shown(env, target)
    assert found["refusal"] is None and "resource_warnings" not in found
    found = shown(env, pair.target)
    assert found["refusal"] is None and [c["number"] for c in found["pair_choices"]] == ["СИ.051"]
    press(env, pair.target)
    env["stub"].drive()
    item = state(env)["session"]["items"][-1]
    assert item["verdict"]["code"] == "pass" and [h["number"] for h in item["verdict"]["halves"]] == ["СИ.050", "СИ.051"]


# ---- КБ --------------------------------------------------------------------------------------------------------------

def _simple_with_files(env, monkeypatch, count):  # noqa: F811
    names = ["СИ.054", "СИ.055", "СИ.056"][:count]
    task_id, operation_id, cards = _real_plan_setup(env, monkeypatch, [(name, 1) for name in names])
    for number, card_id in cards.items():
        _thru_file(env, card_id, number, 10e6, env["clock"].now)
    return task_id, operation_id, cards


def _planned(plan):
    return [[step["label"].split(" · ")[0] for step in one["after_calibration"]]
            for one in plan["chains"]["measurement_connections"]]


def test_the_kb_plan_takes_another_adapter_and_opens_the_session_with_it(env, monkeypatch):  # noqa: F811
    task_id, operation_id, cards = _simple_with_files(env, monkeypatch, 3)
    plan = _real_plan(env, task_id, operation_id)
    assert _planned(plan) == [["СИ.050", "СИ.054"], ["СИ.051", "СИ.055"]]
    worn_to(env, cards["СИ.054"], 500)   # MIL-PRF-55339/55: 500
    # Inside the calibration nothing is judged: the permanent adapters, a cable and the ACM over any resource.
    with env["sessions"]() as session:
        inside = [row.id for row in session.scalars(select(ProductionInstrumentRow).where(
            ProductionInstrumentRow.inventory_number.in_(("СИ.006", "СИ.007"))))]
    for card_id in (*inside, env["ids"]["cable1"], env["ids"]["acm"]):
        worn_to(env, card_id, 90_000, resource=10)
    plan = _real_plan(env, task_id, operation_id)
    assert plan["chains"]["status"] == "qualified" and "resource_refusal" not in plan["chains"]
    assert _planned(plan) == [["СИ.050", "СИ.055"], ["СИ.051", "СИ.056"]]
    _kb_session(env, task_id)
    found = shown(env, dict(kind="assembly", task_id=str(task_id), position=1))
    assert found["refusal"] is None and numbers(found) == ["СИ.050", "СИ.055", "СИ.051", "СИ.056"]


def test_the_kb_plan_names_the_exhausted_adapter_when_no_other_closes_the_chain(env, monkeypatch):  # noqa: F811
    task_id, operation_id, cards = _simple_with_files(env, monkeypatch, 2)
    worn_to(env, cards["СИ.055"], 499)
    assert _real_plan(env, task_id, operation_id)["chains"]["status"] == "qualified"   # the 500th is allowed
    mate_on_the_card(env, cards["СИ.055"])
    plan = _real_plan(env, task_id, operation_id)
    assert plan["status"] == "blocked"
    assert plan["chains"]["problems"][0] == plan["chains"]["resource_refusal"] == whole("СИ.055: ресурс исчерпан: 500 из 500")
    refused = post(env, "/sessions", {"assembly": {"task_id": str(task_id)}}, expect=409)["detail"]
    assert refused == worn_out("СИ.055: ресурс исчерпан: 500 из 500")


def test_a_kb_on_the_instrument_grid_is_refused_by_name_too(env, monkeypatch):  # noqa: F811
    """Planned anew for every start (`_grid_assembly`): with no other adapter its plan and its start name the exhausted one —
    both as an error, the way such a plan answers every refusal of its stand adapters."""
    task_id, _operation_id, cards = _simple_with_files(env, monkeypatch, 2)
    _si_grid_session(env)
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    assert numbers(shown(env, target)) == ["СИ.050", "СИ.054", "СИ.051", "СИ.055"]
    worn_to(env, cards["СИ.055"], 500)
    before = stored(env)
    said = worn_out("СИ.055: ресурс исчерпан: 500 из 500")
    assert post(env, session_path(state(env), "/plan"), {"target": target}, 409)["detail"] == said
    assert press(env, target, expect=409)["detail"] == said and only_worn(env, before)


def test_a_one_port_plan_left_by_an_exhausted_adapter_warns_and_the_bench_refuses_by_name():
    """The ОТК session may go on with one port (its method is agreed there) and sees why; the bench has no such method."""
    first, second = (sma_mf(number, quantity=1, norm_id="escc-3402-003-sma") for number in ("СИ.054", "СИ.055"))
    vna, items = band_items(first, second)
    items = (*items, asset("load", plan_port("SMA", False), label="Нагрузка SMA 50 Ом"))
    dut, text = (plan_port("SMA", True),) * 2, whole("СИ.055: ресурс исчерпан: 500 из 500")
    both = vna_plan_api._plan_within_resource(vna, dut, list(items), (0.001, 6), {})
    assert both["mode"] == "two_port" and "resource_refusal" not in both
    # One simple adapter is left for two ports: the item is turned and measured by one.
    left = vna_plan_api._plan_within_resource(vna, dut, list(items), (0.001, 6), {second.id: "ресурс исчерпан: 500 из 500"})
    assert (left["mode"], left["status"]) == ("one_port_reversal", "qualified")
    assert left["resource_refusal"] == text and left["warnings"][0] == text
    with pytest.raises(api.Refusal) as refused:
        api._refuse_plan_adapters(left)
    assert (refused.value.code, refused.value.message) == ("adapter_uncharacterized", text)
    # An exhausted adapter the chain never needed is not blamed for a plan that fails for its own reason.
    stranger = sma_mf("СИ.099", norm_id="escc-3402-003-sma")
    foreign = vna_plan_api._plan_within_resource(vna, (plan_port("TNC", True),) * 2, [*items, stranger], (0.001, 6),
                                                 {stranger.id: "ресурс исчерпан: 1 из 1"})
    assert foreign["status"] == "blocked" and "resource_refusal" not in foreign


def test_a_port_without_is_refused_by_what_its_own_chain_needs():
    """SMA вилка on both sides, every F–F and simple SMA adapter used up. On the permanent adapters the chain is both of them;
    on the cables of a session opened without — the F–F alone, and the taken-off card is not blamed though it is used up."""
    simple = sma_mf("СИ.054", norm_id="escc-3402-003-sma")
    vna, items = band_items(simple)
    ff, six = (next(a for a in items if a.label.startswith(label)) for label in ("СИ.008", "СИ.006"))
    spent = {a.id: "ресурс исчерпан: 500 из 500" for a in (ff, simple, six)}
    dut = (plan_port("SMA", True),) * 2
    said = lambda without: vna_plan_api._plan_within_resource(  # noqa: E731
        vna, dut, list(items), (0.001, 6), spent, without)["resource_refusal"]
    assert said(frozenset({1, 2})) == whole("СИ.008/009: ресурс исчерпан: 500 из 500")
    del spent[six.id]   # in its place it is never asked (`vna_plan`), and the planner needs it there
    assert said(frozenset()) == whole("СИ.008/009: ресурс исчерпан: 500 из 500; СИ.054: ресурс исчерпан: 500 из 500")


def test_an_open_kb_session_refuses_its_exhausted_adapter_until_another_is_put_on(env, monkeypatch):  # noqa: F811
    task_id, adapter_id, content, file_name, _ = _adapter_assembly(env, monkeypatch)
    other = _second_adapter(env, content, file_name)
    third = _stand_card(env, "СИ.022", "Переход", RfDetails((port(male=False), port("N")), "adapter", True, "Паспорт",
                                                            norm_id="adp1a-n-35", mating_resource=5), thru_file=True)
    worn_to(env, third, 5)
    _kb_session(env, task_id)
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    worn_to(env, adapter_id, 2999)   # ADP1A 3,5 мм – N: 3000
    found = shown(env, target)
    assert found["refusal"] is None and offered(found) == ["СИ.020", "СИ.021"]
    assert [w["text"] for w in found["resource_warnings"]] == ["СИ.020: ресурс: осталось 1 из 3000"]
    mate_on_the_card(env, adapter_id)
    before = stored(env)
    found = shown(env, target)
    by_name(found["refusal"], "СИ.020: ресурс исчерпан: 3000 из 3000")
    assert found["refusal"]["problems"][0] == dict(instrument_id=str(adapter_id), port=1, code="adapter_uncharacterized",
                                                   text=whole("СИ.020: ресурс исчерпан: 3000 из 3000", ANOTHER))
    assert numbers(found) == ["СИ.020"] and offered(found) == ["СИ.020", "СИ.021"] and found["norm_vswr"]
    assert found["adapters"][0]["characterized"] is False   # no «Поправка на переходы … учтена» beside the refusal
    refused = press(env, target, expect=409)["detail"]
    assert refused == worn_out("СИ.020: ресурс исчерпан: 3000 из 3000", ANOTHER)
    assert only_worn(env, before)
    by_name(shown(env, {**target, "port1": str(third)})["refusal"], "СИ.022: ресурс исчерпан: 5 из 5")   # chosen by hand
    view = state(env)
    post(env, session_path(view, "/ports"), {"version": view["session"]["version"], "port1": str(third)})
    by_name(shown(env, target)["refusal"], "СИ.022: ресурс исчерпан: 5 из 5")   # and for the whole session
    view = state(env)
    post(env, session_path(view, "/ports"), {"version": view["session"]["version"], "port1": str(other)})
    found = shown(env, target)
    assert found["refusal"] is None and numbers(found) == ["СИ.021"] and offered(found) == ["СИ.021"]
    assert found["adapters"][0]["characterized"] is True
    press(env, target)
    env["stub"].drive()
    assert [run[0][0] for run in _run_adapters(env)] == ["СИ.021"]
    assert state(env)["session"]["items"][0]["verdict"]["code"] == "pass"


def test_an_uncorrected_kb_adapter_is_judged_too_and_a_repeat_judges_again(env, monkeypatch):  # noqa: F811
    task_id, adapter_id, _, _, _ = _adapter_assembly(env, monkeypatch, file_stop_mhz=3000)   # its file misses the band
    _kb_session(env, task_id)
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    env["stub"].dut_vswr = 1.5
    assert "поправка на переход СИ.020 не внесена" in shown(env, target)["adapter_note"]
    press(env, target)
    env["stub"].drive()
    _legacy_border_assembly(env)
    mate_on_the_card(env, adapter_id, delta=2999)
    by_name(shown(env, target)["refusal"], "СИ.020: ресурс исчерпан: 3000 из 3000")
    view = state(env)
    item, before = view["session"]["items"][0], stored(env)
    refused = post(env, session_path(view, f"/items/{item['id']}/connections"), {"version": view["session"]["version"]}, 409)
    assert refused["detail"] == worn_out("СИ.020: ресурс исчерпан: 3000 из 3000")
    assert only_worn(env, before, ends=1)


# ---- «Характеристика мер» --------------------------------------------------------------------------------------------

def test_an_exhausted_ff_is_captured_itself_but_never_holds_a_piece(kit_env):  # noqa: F811
    ids = kit_env["ids"]
    view = open_kit_session(kit_env)
    worn_to(kit_env, ids["fa"], 5, resource=5)
    networks = fixture_networks()
    male_open = kit_env["pieces"][("OPEN", "male")]
    body = {"standard_id": male_open, "fixtures": [{"instrument_id": str(ids["fa"])}]}
    text = "СИ.908: ресурс исчерпан: 5 из 5"
    # Said in the list already, before it is connected and swept; the other F–F reads as before.
    choices = {c["number"]: c["name"] for c in state(kit_env)["session"]["characterization"]["fixture_choices"]}
    names = {c["number"]: c["name"] for c in view["session"]["characterization"]["fixture_choices"]}
    assert choices == {**names, "СИ.908": f"{names['СИ.908']} — ресурс исчерпан: 5 из 5"} and len(names) > 1
    assert sweep(kit_env, view, None, body, 422)["detail"] == worn_out(text)
    view = sweep(kit_env, view, networks["fa"], {"fixture_id": str(ids["fa"])})   # the F–F itself: measured as ever
    assert not view["session"]["error"] and view["session"]["characterization"]["fixtures"][0]["number"] == "СИ.908"
    refused = sweep(kit_env, view, through(networks["fa"], GAMMA[("OPEN", "male")]), body, 422)["detail"]
    text = "СИ.908: ресурс исчерпан: 6 из 5"   # its own capture was a mating too
    assert refused == worn_out(text)
    view = sweep(kit_env, view, networks["fb"], {"fixture_id": str(ids["fb"])})
    view = sweep(kit_env, view, through(networks["fb"], GAMMA[("OPEN", "male")]),
                 {**body, "fixtures": [{"instrument_id": str(ids["fb"])}]})
    assert "low" in pieces(view)[("OPEN", "male")]["captures"]


# ---- a card without a limit (coordinator 22.12.2026) -----------------------------------------------------------------
# Neither its own figure nor a norm's: not judged by its resource, marked for the technical department, never refused.

def _without_limit(env, card_id, *faces, norm_id=""):  # noqa: F811
    with env["sessions"]() as session:
        registry = RfRepository(session)
        registry.save(card_id, replace(registry.get(card_id), interfaces=faces, norm_id=norm_id, mating_resource=None))
        session.commit()
    worn_to(env, card_id, 100_000)


def _marked(env, target, number, card_id, port_no):  # noqa: F811
    """The plan is not refused and marks the link; it is measured, and nothing about the mark is stored."""
    found = shown(env, target)
    assert found["refusal"] is None, found["refusal"]
    assert found["resource_warnings"] == [dict(instrument_id=str(card_id), number=number, port=port_no, used=100_000, limit=None,
                                               status="unknown", text=f"{number}: ресурс: предел не задан")]
    press(env, target, found["chain_token"])
    env["stub"].drive()
    item = state(env)["session"]["items"][-1]
    assert item["verdict"] and matings(env, UUID(str(card_id))) > 100_000
    assert "resource_warnings" not in item["plan"] and "предел не задан" not in str(stored(env))


def test_an_own_assembly_link_without_a_limit_is_marked_and_measured(bench):  # noqa: F811
    y = UUID(bench["adapters"]["Y"])
    _without_limit(bench, y, port(), port())   # no norm at all, and 3,5 мм has no series norm either
    _marked(bench, {**TARGET, "chain1": [str(y)], "chain2": [], "chain_confirmed": True}, "ВО.050", y, 1)
    link = declare(bench, 1, [y])["stand"]["links"][0]["links"][0]   # the stand says the same words and stops nothing
    assert (link["status"]["resource_text"], link["status"]["resource_left"]) == ("ресурс: предел не задан", None)


def test_a_si_fixture_without_a_limit_is_marked_and_measured(env):  # noqa: F811
    """The norm of Планар C50SMNM.2 gives the VSWR and names no cycle count: its file corrects, its matings judge nothing."""
    calibrate(env)
    dut = env["ids"]["dut"]
    with env["sessions"]() as session:
        registry = RfRepository(session)
        rf = registry.get(dut)
        registry.save(dut, replace(rf, interfaces=(rf.interfaces[0], port("N", male=False)), norm_id="adp1a-n-35"))
        session.commit()
    fixture = card(env, "СИ.061", (port(), port()), data=network(profile_points(env), 1.0))
    _without_limit(env, fixture, port("N"), port("SMA"), norm_id="planar-c50smnm-2")
    target = dict(kind="instrument", instrument_id=str(dut))
    suggested = shown(env, target)
    assert suggested["fixture_suggestion"]["right"] == [dict(instrument_id=str(fixture), reversed=False)]
    assert suggested["resource_warnings"][0]["status"] == "unknown"
    _marked(env, {**target, "right": [dict(instrument_id=str(fixture))]}, "СИ.061", fixture, 2)


def test_a_kb_adapter_without_a_limit_is_marked_and_measured(env, monkeypatch):  # noqa: F811
    task_id, adapter_id, _, _, _ = _adapter_assembly(env, monkeypatch)
    _without_limit(env, adapter_id, port("SMA", male=False), port("N"), norm_id="planar-c50smnm-2")
    _kb_session(env, task_id)
    _marked(env, dict(kind="assembly", task_id=str(task_id), position=1), "СИ.020", adapter_id, 1)


# ---- the 80 % warning ------------------------------------------------------------------------------------------------

def test_the_warning_comes_with_the_plan_from_80_percent_and_is_never_stored(bench):  # noqa: F811
    adapters = bench["adapters"]
    worn_to(bench, adapters["Y"], 7, resource=10)
    assert "resource_warnings" not in shown(bench, TARGET)
    mate_on_the_card(bench, adapters["Y"])
    assert shown(bench, TARGET)["resource_warnings"] == [dict(
        instrument_id=adapters["Y"], number="ВО.050", port=1, used=8, limit=10, status="warning",
        text="ВО.050: ресурс: осталось 2 из 10")]
    press(bench, TARGET)
    bench["stub"].drive()
    assert "resource_warnings" not in str(stored(bench)[2:4])
    assert "resource_warnings" not in state(bench)["session"]["items"][-1]["plan"]


def test_the_warning_covers_a_suggested_and_a_chosen_fixture(env):  # noqa: F811
    calibrate(env)
    fixture = card(env, "СИ.061", (port(), port()), data=network(profile_points(env), 1.0))
    worn_to(env, fixture, 4, resource=5)
    target = dict(kind="instrument", instrument_id=str(env["ids"]["dut"]))
    text = dict(instrument_id=str(fixture), number="СИ.061", port=2, used=4, limit=5, status="warning",
                text="СИ.061: ресурс: осталось 1 из 5")
    assert shown(env, target)["resource_warnings"] == [text]   # the program's own suggestion
    assert shown(env, {**target, "right": [dict(instrument_id=str(fixture))]})["resource_warnings"] == [text]


# ---- the stand never contradicts the plan ----------------------------------------------------------------------------

def test_the_own_assembly_stand_says_the_program_picks_and_it_does(bench):  # noqa: F811
    worn, good = _sma_mm(bench, "ВО.056", mating_resource=5), _sma_mm(bench, "ВО.057", mating_resource=5)
    worn_to(bench, worn, 5)
    worn_to(bench, good, 4)
    view = declare(bench, 1, [good])
    link = view["stand"]["links"][0]["links"][0]
    assert link["status"]["resource_text"] == "ресурс: осталось 1 из 5" and unused(view, 1) is None
    assert numbers(shown(bench, TARGET)) == ["ВО.057"]   # «осталось 1»: used
    view = declare(bench, 1, [worn])
    assert unused(view, 1) == ("стенд не используется для замера: ВО.056: ресурс исчерпан: 5 из 5, программа подберёт сама")
    assert numbers(shown(bench, TARGET)) == ["ВО.050"]   # and it did


def _kb_stand(env, monkeypatch):  # noqa: F811
    from tests.workflows.test_vna_bench_stand import _kb_with_cable_faces
    task_id, adapter_id, other = _kb_with_cable_faces(env, monkeypatch)
    _kb_session(env, task_id)
    return dict(kind="assembly", task_id=str(task_id), position=1), adapter_id, other


def test_the_kb_stand_says_without_correction_when_the_plan_measures_so(env, monkeypatch):  # noqa: F811
    """СТО п. 12.5.4: a file past its control is no refusal — the КБ goes through the very same adapter, U widened. The
    stand used to say «не используется, программа подберёт сама» of it."""
    target, adapter_id, other = _kb_stand(env, monkeypatch)
    assert unused(declare(env, 1, [adapter_id]), 1) is None
    mate_on_the_card(env, adapter_id, delta=100)
    line = unused(state(env), 1)
    assert line.startswith("замер — без поправки на переход СИ.020: после замера перехода СИ.020 от ")
    assert line.endswith("100 сочленений, контроль — каждые 100 (СТО 15.3)") and "программа подберёт" not in line
    found = shown(env, target)
    assert found["refusal"] is None and numbers(found) == ["СИ.020"] and not found["adapters"][0]["characterized"]
    press(env, target, found["chain_token"])
    env["stub"].drive()
    assert _run_adapters(env) == [[("СИ.020", False, False)]]
    # Another adapter with such a file is not taken in place of the plan's: there the old line is the truth.
    mate_on_the_card(env, other, delta=100)
    line = unused(declare(env, 1, [other]), 1)
    assert line.startswith("стенд не используется для замера: СИ.021: ") and line.endswith(", программа подберёт сама")
    assert numbers(shown(env, target)) == ["СИ.020"]


def test_the_kb_stand_says_the_measurement_will_not_start_through_an_exhausted_adapter(env, monkeypatch):  # noqa: F811
    from tests.workflows.test_vna_bench_stand import _carry
    target, adapter_id, other = _kb_stand(env, monkeypatch)
    declare(env, 1, [adapter_id])
    worn_to(env, adapter_id, 3000)
    text = "СИ.020: ресурс исчерпан: 3000 из 3000"
    assert unused(state(env), 1) == f"замер не начнётся: {text} — поставьте другой переход того же вида"
    by_name(shown(env, target)["refusal"], text)
    view = declare(env, 1, [other])   # what the line asked for: the КБ goes through it
    assert unused(view, 1) is None and numbers(shown(env, target)) == ["СИ.021"]
    _carry(env, 1)   # yesterday's links are not used, and what the plan would use instead stops it
    assert unused(state(env), 1) == ("стенд не используется для замера: переходы из прошлого раза не подтверждены; "
                                     f"по плану {text} — замер не начнётся")
    by_name(shown(env, target)["refusal"], text)
    worn_to(env, other, 3001)
    view = declare(env, 1, [other])   # both are over: neither the declared one nor the plan's own
    assert unused(view, 1) == (f"стенд не используется для замера: СИ.021: ресурс исчерпан: 3001 из 3000; по плану {text} "
                               "— замер не начнётся")
    by_name(shown(env, target)["refusal"], text)


def test_the_kb_stand_asks_for_a_new_session_when_the_plan_has_two_links_on_the_port(env, monkeypatch):  # noqa: F811
    """`_choose_ports` replaces the one adapter of a port; a chain stays what the session opened with — so does the line."""
    task_id, _operation_id, cards = _simple_with_files(env, monkeypatch, 3)
    _kb_session(env, task_id)
    with env["sessions"]() as session:
        outer = session.scalar(select(ProductionInstrumentRow.id).where(ProductionInstrumentRow.inventory_number == "СИ.050"))
    assert unused(declare(env, 1, [outer, cards["СИ.054"]]), 1) is None
    worn_to(env, cards["СИ.054"], 500)
    text = "СИ.054: ресурс исчерпан: 500 из 500"
    assert unused(state(env), 1) == (f"замер не начнётся: {text} — нужен новый сеанс: цепочка из нескольких переходов в этом "
                                     "сеансе не меняется")
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    by_name(shown(env, target)["refusal"], text,
            "нужен новый сеанс: цепочка из нескольких переходов в этом сеансе не меняется")
    refusal = shown(env, {**target, "port1": str(cards["СИ.056"])})["refusal"]   # and the engine takes no other one here
    assert (refusal["code"], refusal["message"]) == ("invalid", "У порта 1 цепочка из переходов — выбрать один нельзя")


def test_a_longer_declared_chain_with_an_exhausted_link_never_stands_in_for_the_plans_one(env, monkeypatch):  # noqa: F811
    """Two adapters declared on a port where the plan has one: while the outer one is over its resource, the inner one alone
    is not what stands on the port — the plan keeps its own, as the line says."""
    target, _adapter_id, other = _kb_stand(env, monkeypatch)
    n_sma = _stand_card(env, "СИ.090", "Переход N розетка – N вилка", RfDetails(
        (port("N", male=False), port("N")), "adapter", True, "Паспорт", norm_id="adp1a-n", mating_resource=5), thru_file=True)
    worn_to(env, n_sma, 5)
    view = declare(env, 1, [other, n_sma])
    assert unused(view, 1) == "стенд не используется для замера: СИ.090: ресурс исчерпан: 5 из 5, программа подберёт сама"
    assert numbers(shown(env, target)) == ["СИ.020"]


def test_the_line_of_a_kb_session_costs_the_poll_nothing_more(env, monkeypatch):  # noqa: F811
    _target, adapter_id, _other = _kb_stand(env, monkeypatch)
    mate_on_the_card(env, adapter_id, delta=100)
    declare(env, 1, [adapter_id])
    state(env)   # built and kept
    cached = statements(env, lambda: state(env))
    monkeypatch.setattr(vna_stand_api, "stand_state", lambda *args: {})
    assert 0 < cached - statements(env, lambda: state(env)) <= 2


def test_a_new_file_of_the_plans_own_adapter_moves_the_line(env, monkeypatch):  # noqa: F811
    """The line of a КБ port is judged by the plan's own adapter, declared or not: its new file must not wait for the next
    command to be seen."""
    _target, adapter_id, other = _kb_stand(env, monkeypatch)
    worn_to(env, other, 3000)
    declare(env, 1, [other])
    with app.state.production_uow_factory() as uow:
        row = uow.session.scalar(select(VnaSessionRow))
        key = lambda: vna_stand_api._state_key(uow, row, [str(other)], env["clock"].now.date(), 6e9)  # noqa: E731
        before = key()
        file = ProductionInstrumentFileRow
        old = uow.session.scalar(select(file).where(file.instrument_id == adapter_id))
        uow.session.add(file(id=uuid4(), instrument_id=adapter_id, kind=old.kind, file_name=old.file_name, content=old.content,
                             uploaded_at=env["clock"].now.replace(year=2027), uploaded_by=old.uploaded_by))
        uow.session.flush()
        assert key() != before


# ---- the cost --------------------------------------------------------------------------------------------------------

def _cost(env, monkeypatch, action):  # noqa: F811
    """What the rule adds to `action`, in statements."""
    with_rule = statements(env, action)
    with monkeypatch.context() as patch:
        patch.setattr(api, "_worn", lambda uow, ids=None: {})
        patch.setattr(api, "_resource_warnings", lambda uow, links: [])
        patch.setattr(MatingRepository, "usage", lambda self, ids, *rest: {i: (0, None) for i in ids})
        return with_rule - statements(env, action)


def test_the_rule_costs_an_own_assembly_the_same_few_statements_whatever_the_registry(bench, monkeypatch):  # noqa: F811
    sma_n = RfDetails((RfInterface("SMA", "вилка", "штырь", 50, 18, True, "Паспорт"),
                       RfInterface("BNC", "вилка", "штырь", 50, 18, True, "Паспорт")), "adapter", True, "Паспорт")
    cost = lambda: _cost(bench, monkeypatch, lambda: shown(bench, TARGET))  # noqa: E731
    small = cost()
    for n in range(12):   # half of them fit the port, half do not; every other one is exhausted
        added = (_sma_mm(bench, f"ВО.6{n:02d}") if n % 2 else _stand_card(bench, f"ВО.6{n:02d}", "Переход", sma_n))
        if n % 4 < 2:
            worn_to(bench, added, 500)
    assert cost() == small == 4 + 4   # one bulk read for the pick and the pickers, one for the warnings


def test_the_rule_costs_a_si_the_same_few_statements_whatever_the_registry_and_the_chain(env, monkeypatch):  # noqa: F811
    calibrate(env)
    points = profile_points(env)
    first = card(env, "СИ.061", (port(), port()), data=network(points, 1.0))
    target = dict(kind="instrument", instrument_id=str(env["ids"]["dut"]))
    longer = [card(env, number, faces, data=network(points, 2.0)) for number, faces in (
        ("СИ.062", (port(male=False), port(male=False))), ("СИ.063", (port(), port())))]
    chains = [target, *({**target, "right": [dict(instrument_id=str(i)) for i in ids]}
                        for ids in ([first], [first, *longer]))]   # the suggestion, one fixture, three in a row
    cost = lambda: [_cost(env, monkeypatch, lambda: shown(env, one)) for one in chains]  # noqa: E731, B023
    small = cost()
    for n in range(6):
        worn_to(env, card(env, f"СИ.16{n}", (port(), port()), data=network(points, 3.0)), 500 * (n % 2) or 1, resource=500)
    # One bulk read for the links, one for the warnings; a side that does not fit is searched for the refusal as well.
    assert cost() == small == [4 + 4 + 4, 4 + 4, 4 + 4]


def test_the_rule_costs_a_kb_the_same_few_statements_whatever_the_registry(env, monkeypatch):  # noqa: F811
    task_id, operation_id, cards = _simple_with_files(env, monkeypatch, 2)
    planned = lambda: _cost(env, monkeypatch, lambda: _real_plan(env, task_id, operation_id))  # noqa: E731
    small = planned()
    sma = RfDetails((port("SMA"), port("SMA")), "adapter", True, "Паспорт", norm_id="mil-55339-55")
    for n in range(6):
        worn_to(env, _stand_card(env, f"СИ.16{n}", "Переход", sma), 500 * (n % 2) or 1)
    assert planned() == small == 1   # the planner holds the cards and their RF data already
    _kb_session(env, task_id)
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    assert len(numbers(shown(env, target))) == 4 and cards
    # The card, `_revalidate_adapters` («as the next sweep will take them») and the warnings: a bulk read each.
    assert _cost(env, monkeypatch, lambda: shown(env, target)) == 4 + 4 + 4


def test_nothing_of_the_ledger_or_the_runs_is_rewritten_by_the_rule(bench):  # noqa: F811
    adapters = bench["adapters"]
    worn_to(bench, adapters["Y"], 4, resource=5)
    press(bench, {**TARGET, "chain1": [adapters["Y"]], "chain2": [], "chain_confirmed": True})
    bench["stub"].drive()

    def rows():
        with bench["sessions"]() as session:
            ledger = [(r.id, r.seq, r.delta, r.total_after, r.kind, r.note) for r in session.scalars(
                select(InstrumentMatingRow).order_by(InstrumentMatingRow.id))]
            items = [(r.id, r.verdict, r.result, r.adhoc) for r in session.scalars(select(VnaBenchItemRow))]
            return ledger, items, session.scalar(select(VnaSessionRow.steps))
    before = rows()
    shown(bench, TARGET)
    declare(bench, 1, [adapters["Y"]])
    shown(bench, TARGET)
    press(bench, {**TARGET, "chain1": [adapters["Y"]], "chain2": []}, expect=409)
    after = rows()
    assert after[1:] == before[1:] and [row for row in after[0] if row in before[0]] == before[0]
    assert len(after[0]) == len(before[0]) + 2   # added: the two cable ends the refused assembly was on (`_book_refused`)


def test_the_series_norm_is_the_limit_of_a_no_name_adapter_on_the_bench(bench):  # noqa: F811
    """Owner 04.12.2026: a no-name SMA adapter has the resource of its series, 500 — the bench refuses by that very figure."""
    with bench["sessions"]() as session:
        registry = RfRepository(session)
        y = UUID(bench["adapters"]["Y"])
        registry.save(y, replace(registry.get(y), norm_id="", confirmed=False, source=""))
        session.commit()
    worn_to(bench, bench["adapters"]["Y"], 500)
    chain = {**TARGET, "chain1": [bench["adapters"]["Y"]], "chain2": []}
    by_name(shown(bench, chain)["refusal"], "ВО.050: ресурс исчерпан: 500 из 500")
