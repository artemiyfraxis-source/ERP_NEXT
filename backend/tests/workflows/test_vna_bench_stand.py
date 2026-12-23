"""T4b (21.12.2026): what is mounted on the VNA ports is kept on the server — `POST …/stand`, `snapshot["stand"]`, carried
over to the next session of the same VNA, `/state.stand.links`; КБ, СИ and «своя сборка» prefer the mounted links that
still fit. PARITY: with the declared links equal to an engine's own pick the plan (adapters, order, texts) is identical."""

import hashlib
from dataclasses import replace
from types import SimpleNamespace
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.modules.production.infrastructure import ProductionInstrumentFileRow, ProductionInstrumentRow
from app.modules.production.rf_infrastructure import RfRepository
from app.modules.production.rf_interfaces import RfDetails, RfInterface
from app.modules.production.vna_session_infrastructure import VnaSessionRow
from app.main import app
from app.workflows import vna_bench_api as api, vna_stand_api as stand_api
from app.workflows.vna_stand import Face
from app.workflows.vna_bench_api import _assembly_matings
from tests.identity.test_api_tokens import tokens_api  # noqa: F401 — fixtures `env` depends on
from tests.production.test_api import production_api  # noqa: F401
from tests.warehouse.test_vna_jobs import S2_INSTRUMENT, capture  # noqa: F401
from tests.workflows.test_vna_bench_api import (  # noqa: F401 — helpers and fixtures shared with the bench tests
    ADHOC_ROWS,
    _legacy_border_adhoc,
    calibrate,
    calibrate_from_waiting,
    connect_next,
    env,
    measure,
    port,
    post,
    session_path,
    state,
)
from tests.workflows.test_vna_bench_api_more import (_adapter_assembly, _kb_session, _port_adapters, _run_adapters,
                                                     _second_adapter, _stand_card)
from tests.workflows.test_vna_bench_manual_chain import TARGET, bench  # noqa: F401 — the «своя сборка» stand
from tests.workflows.test_vna_fixture_chain import card, mating_totals, network, profile_points


def declare(env, port_no, ids, expect=200, view=None, **extra):
    view = view or state(env)
    body = {"version": view["session"]["version"], "port": port_no,
            "links": [{"instrument_id": str(i), "source": "picked"} for i in ids], **extra}
    return post(env, session_path(view, "/stand"), body, expect)


def links(view, port_no):
    return [one["number"] for one in view["stand"]["links"][port_no - 1]["links"]]


def plan(env, target):
    return post(env, session_path(state(env), "/plan"), {"target": target})


# ---- the endpoint ----------------------------------------------------------------------------------------------------

def test_a_declared_port_is_stored_with_its_status_and_refusals_are_in_words(env):
    ff = RfDetails((port(male=False), port(male=False)), "adapter", True, "Паспорт", norm_id="adp1a-35")
    good = _stand_card(env, "СИ.150", "Переход 3,5 мм F-F", ff, thru_file=True)
    unused = _stand_card(env, "СИ.151", "Переход 3,5 мм F-F", ff)
    sma_ff = _stand_card(env, "СИ.152", "SMA f-f", RfDetails(
        (RfInterface("SMA", "розетка", "гнездо", 50, 18, True, "Паспорт"),) * 2, "adapter", True, "Паспорт"))
    with env["sessions"]() as session:
        session.get(ProductionInstrumentRow, unused).status = "Не используется"
        session.commit()
    view = calibrate(env)
    assert view["stand"]["links"] == [dict(port=1, links=[], unused=None), dict(port=2, links=[], unused=None)]
    assert not view["stand"]["stored"]
    refused = declare(env, 1, [unused, sma_ff], expect=422)["detail"]   # #1548: reasons one by one beside the text
    assert [(p["instrument_id"], p["port"], p["code"]) for p in refused["problems"]] == [
        (str(unused), 1, "stand_refused"), (str(sma_ff), 1, "stand_refused")]
    assert refused["message"] == "; ".join(p["text"] for p in refused["problems"])
    for ids, words in (([unused], "СИ.151: снят с использования"),
                       ([sma_ff], "SMA розетка – розетка"),
                       ([env["ids"]["cable1"]], "не переход"),
                       ([uuid4()], "не найден"),
                       ([good, good], "дважды"),
                       ([good] * 4, "не больше 3 переходов")):
        refused = declare(env, 1, ids, expect=422)
        assert words in refused["detail"]["message"], (words, refused)
    stale = declare(env, 1, [good], expect=409, view={**view, "session": {**view["session"],
                                                                         "version": view["session"]["version"] - 1}})
    assert stale["detail"]["code"] == "stale"
    view = declare(env, 1, [good])
    assert links(view, 1) == ["СИ.150"] and links(view, 2) == [] and view["stand"]["stored"]
    shown = view["stand"]["links"][0]["links"][0]
    assert shown["text"] == "3,5 мм розетка – 3,5 мм розетка" and shown["confirmed"] and shown["set_at"]
    assert shown["problem"] is None and not shown["carried_over"] and shown["source"] == "picked"
    assert shown["status"]["file_text"] == "поправка учтётся" and shown["status"]["frequency_ok"]
    assert shown["f_max_ghz"] and shown["control_due"] and "resource_used" in shown and "resource_limit" in shown
    assert view["stand"]["version"] == view["session"]["version"]
    # The same adapter on the other port too is refused on the port being declared.
    assert "обоих портах" in declare(env, 2, [good], expect=422)["detail"]["message"]
    view = post(env, session_path(view, "/stand"), {"version": view["session"]["version"], "mode": "one_port"})
    assert view["stand"]["mode"] == "one_port" and links(view, 1) == ["СИ.150"]


def test_the_stand_is_not_changed_while_a_command_runs(env):
    view = post(env, "/sessions")   # «сохранение настроек оператора» is queued, the agent has not answered yet
    refused = declare(env, 1, [], expect=409, view=view)
    assert refused["detail"]["code"] == "device_busy"


def test_an_old_snapshot_with_only_ports_is_read_and_a_broken_stand_never_breaks_the_state(env):
    view = calibrate(env)
    adapter = card(env, "СИ.061", (port(), port()))
    with env["sessions"]() as session:
        row = session.scalar(select(VnaSessionRow))
        row.snapshot = {**row.snapshot, "ports": {"port2": str(adapter)}}
        session.commit()
    view = state(env)
    assert links(view, 2) == ["СИ.061"] and view["stand"]["stored"] is False and view["stand"]["problem"] is None
    assert stand_api.stored_links(dict(ports={"port2": str(adapter)})) == {1: (), 2: ()}   # shown, never steering
    with env["sessions"]() as session:
        row = session.scalar(select(VnaSessionRow))
        row.snapshot = {**row.snapshot, "stand": {"mode": "two_port", "ports": {"1": [{"instrument_id": "мусор"}]}}}
        session.commit()
    view = state(env)
    assert view["stand"]["problem"].startswith("Состояние стенда не читается") and links(view, 1) == []
    with pytest.raises(stand_api.StandReadError):
        stand_api.read_stand({"stand": {"mode": "три порта"}})
    # A broken stand is written over by the next declaration.
    view = declare(env, 2, [adapter])
    assert links(view, 2) == ["СИ.061"] and view["stand"]["problem"] is None


def _close(env):
    view = state(env)
    post(env, session_path(view, "/close"), {"version": view["session"]["version"]})
    env["stub"].drive()
    with env["sessions"]() as session:   # the next session is opened later (the carry takes the newest)
        for row in session.scalars(select(VnaSessionRow)):
            row.created_at -= timedelta(minutes=5)
        session.commit()


def test_a_new_session_carries_the_stand_of_the_last_one_of_the_same_vna_only(env):
    adapter = card(env, "СИ.061", (port(), port()))
    calibrate(env)
    declare(env, 2, [adapter])
    _close(env)
    view = post(env, "/sessions")
    env["stub"].drive()
    view = state(env)
    carried = view["stand"]["links"][1]["links"]
    assert [(c["number"], c["source"], c["confirmed"], c["carried_over"]) for c in carried] == [
        ("СИ.061", "carried-over", False, True)]
    assert view["stand"]["carried_over"] and view["stand"]["carried_from"]
    # Confirming the very same links keeps «стоит с» and drops «из прошлого раза».
    confirmed = declare(env, 2, [adapter])["stand"]["links"][1]["links"][0]
    assert confirmed["confirmed"] and not confirmed["carried_over"] and confirmed["set_at"] == carried[0]["set_at"]
    _close(env)
    # The previous session now belongs to another VNA: nothing is carried.
    other = uuid4()
    with env["sessions"]() as session:
        session.add(ProductionInstrumentRow(id=other, version=1, inventory_number="СИ.900", name="ВАЦ другой",
                    instrument_type="Оснастка", kind="Принадлежность", status="Действует", serial_number="X1"))
        session.flush()
        for row in session.scalars(select(VnaSessionRow)):
            row.instrument_id = other
        session.commit()
    post(env, "/sessions")
    env["stub"].drive()
    view = state(env)
    assert links(view, 2) == [] and not view["stand"]["stored"]


# ---- selection: «своя сборка» ----------------------------------------------------------------------------------------

def _sma_mm(env, number, **extra):
    """A SMA вилка – вилка adapter for the «своя сборка» stand, with an ideal-thru file of today."""
    from tests.workflows.test_vna_bench_manual_chain import face
    details = RfDetails((face("SMA", True), face("SMA", True)), "adapter", True, "Паспорт", norm_id="mil-55339-55", **extra)
    return _stand_card(env, number, f"Переход {number}", details, thru_file=True)


def _carry(env, port_no):
    """What `open_session` does to yesterday's links: «из прошлого раза», not confirmed (written straight into the stand)."""
    with env["sessions"]() as session:
        row = session.scalar(select(VnaSessionRow).where(VnaSessionRow.state == "ready"))
        stand = dict(row.snapshot["stand"])
        stand["ports"] = {**stand["ports"], str(port_no): [dict(one, source="carried-over", confirmed=False)
                                                          for one in stand["ports"][str(port_no)]]}
        row.snapshot, row.version = {**row.snapshot, "stand": stand}, row.version + 1   # as every `_change` does
        session.commit()


def unused(view, port_no):
    return view["stand"]["links"][port_no - 1]["unused"]


def test_own_assembly_takes_the_mounted_link_and_the_proposal_declared_changes_nothing(bench):  # noqa: F811
    other = _sma_mm(bench, "ВО.055")
    automatic = plan(bench, TARGET)
    assert [a["number"] for a in automatic["adapters"]] == ["ВО.050"]
    view = declare(bench, 1, [bench["adapters"]["Y"]])
    assert plan(bench, TARGET) == automatic and unused(view, 1) is None   # PARITY: the proposal declared
    declare(bench, 1, [other])   # ВО.055 is mounted: the program does not re-propose ВО.050
    assert [a["number"] for a in plan(bench, TARGET)["adapters"]] == ["ВО.055"]
    # BLOCKER of review #1548: carried over and not confirmed — shown, but the program picks as on main.
    _carry(bench, 1)
    view = state(bench)
    assert plan(bench, TARGET) == automatic and view["stand"]["carried_over"]
    assert unused(view, 1) == "стенд не используется для замера: переходы из прошлого раза не подтверждены, программа подберёт сама"
    view = declare(bench, 1, [other])   # one action confirms the whole port
    assert [a["number"] for a in plan(bench, TARGET)["adapters"]] == ["ВО.055"] and unused(view, 1) is None
    # ВО.051 (вилка – розетка) fits the cable but its розетка does not take the item's SMA розетка: the program picks.
    declare(bench, 1, [bench["adapters"]["Z"]])
    assert plan(bench, TARGET) == automatic


def test_a_declared_link_that_will_not_be_used_is_accepted_and_says_why(bench):  # noqa: F811
    """Review #1548 (3): the operator states a fact — accepted; the stand line says why the program picks itself."""
    from app.modules.production.mating_infrastructure import InstrumentMatingRow
    from app.modules.production.infrastructure import ProductionInstrumentFileRow
    worn = _sma_mm(bench, "ВО.056", mating_resource=5)
    old = _sma_mm(bench, "ВО.057")
    second = _sma_mm(bench, "ВО.058")
    with bench["sessions"]() as session:
        session.add(InstrumentMatingRow(id=uuid4(), instrument_id=worn, side="A", seq=1, delta=5, total_after=5,
                                        kind="initial", note="тест", source=None, actor="тест", created_at=bench["clock"].now))
        file = session.scalar(select(ProductionInstrumentFileRow).where(ProductionInstrumentFileRow.instrument_id == old))
        day = bench["clock"].now - timedelta(days=400)
        file.file_name = f"Замер ВАЦ S50180, АКМ, {day:%d.%m.%Y}, ВО.057.s2p"
        file.measured_local = day.replace(tzinfo=None)      # день замера хранится штампом (0271), имя файла его не меняет
        session.commit()
    adapters = bench["adapters"]
    automatic = plan(bench, TARGET)
    # No item in `/state`: the frequency is judged softly (the plan judges it at the item's own top).
    for ids, words in (([adapters["X"]], "ВО.047: файла снятия нет"),
                       ([adapters["B"]], "ВО.070: файла снятия нет"),
                       ([adapters["Y"], second], "ВО.058: не стыкуется с ВО.050 (SMA вилка)"),
                       ([worn], "ВО.056: ресурс исчерпан: 5 из 5"),
                       ([old], "ВО.057: контроль просрочен")):
        view = declare(bench, 1, ids)
        line = unused(view, 1)
        assert line.startswith(f"стенд не используется для замера: {words}"), (words, line)
        assert line.endswith(", программа подберёт сама") and "годен до" not in line
        if words.startswith("ВО.056"):
            shown = view["stand"]["links"][0]["links"][0]
            assert (shown["resource_used"], shown["resource_limit"], shown["f_max_ghz"]) == (5, 5, 26.5)
        # The plan does not take the link: the program's own pick (for [ВО.050, ВО.058] ВО.050 is kept — the same).
        assert plan(bench, TARGET) == automatic, words


def test_a_written_off_or_empty_adapter_is_never_proposed_and_the_refusal_says_so(bench):  # noqa: F811
    adapters = bench["adapters"]
    with bench["sessions"]() as session:
        session.get(ProductionInstrumentRow, UUID(adapters["Y"])).status = "Не используется"
        session.commit()
    found = plan(bench, TARGET)
    assert "ВО.050" not in [a["number"] for a in found["adapters"]]
    assert "ВО.050" not in [c["number"] for c in found["adapter_choices"]["port1"]]
    assert "снят с использования" in declare(bench, 1, [adapters["Y"]], expect=422)["detail"]["message"]
    with bench["sessions"]() as session:   # every adapter that fits side А is out now: the refusal names them
        for key in ("X", "B"):
            session.get(ProductionInstrumentRow, UUID(adapters[key])).status = "Не используется"
        session.commit()
    refusal = plan(bench, TARGET)["refusal"]["message"]
    found = plan(bench, TARGET)
    refusal = found["refusal"]["message"]
    assert "Переход ВО.050 подходит к порту 1, но отмечен «Не используется»" in refusal
    assert "Переход ВО.060 подходит к порту 1, но отмечен «Не используется»" in refusal and "В реестре нет" not in refusal
    # #1548: the same reasons one by one, each with its adapter and port; the text stays as it is.
    problems = {p["text"]: p for p in found["refusal"]["problems"]}
    assert "; ".join(problems) == refusal
    assert problems["Переход ВО.050 подходит к порту 1, но отмечен «Не используется»"] == dict(
        instrument_id=adapters["Y"], port=1, code="no_adapter", text="Переход ВО.050 подходит к порту 1, но отмечен «Не используется»")
    # The registry forbids quantity 0 / empty (CHECK quantity >= 1); a plain record says it in words all the same.
    from app.workflows.vna_bench_api import _not_offered_text, _offered
    assert _offered(SimpleNamespace(status="Действует", quantity=None))
    assert not _offered(SimpleNamespace(status="Действует", quantity=0))
    assert _not_offered_text([SimpleNamespace(status="Действует", quantity=0, inventory_number="ВО.1")]) == (
        "Переход ВО.1 подходит, но его количество 0")


def _sma_stand(env, monkeypatch):
    from app.workflows import vna_bench_api as bench_api

    rows = ({**ADHOC_ROWS[0], "Тип/Серия": "SMA-female"}, {**ADHOC_ROWS[1], "Тип/Серия": "SMA-female"})
    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (rows, (), ()))
    _port_adapters(env)
    ff = RfDetails((port(male=False), port(male=False)), "adapter", True, "Паспорт", norm_id="adp1a-35")
    mm = RfDetails((port(), port()), "adapter", True, "Паспорт", norm_id="adp1a-35")
    ids = {number: _stand_card(env, number, "Переход", details, thru_file=True)
           for number, details in (("СИ.050", ff), ("СИ.051", ff), ("СИ.040", mm), ("СИ.041", mm))}
    calibrate(env)
    return ids


def test_two_mounted_links_per_port_parity_and_a_swap(env, monkeypatch):
    ids = _sma_stand(env, monkeypatch)
    target = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150)
    automatic = plan(env, target)
    assert [(a["end"], a["number"]) for a in automatic["adapters"]] == [
        ("A", "СИ.050"), ("A", "СИ.040"), ("B", "СИ.051"), ("B", "СИ.041")]
    declare(env, 1, [ids["СИ.050"], ids["СИ.040"]])
    declare(env, 2, [ids["СИ.051"], ids["СИ.041"]])
    assert plan(env, target) == automatic   # PARITY with 3,5 F–F + a simple SMA adapter on each port
    declare(env, 2, [])
    declare(env, 1, [ids["СИ.051"], ids["СИ.041"]])   # the other pair on port 1: port 2 takes what is left
    swapped = plan(env, target)
    assert [(a["end"], a["number"]) for a in swapped["adapters"]] == [
        ("A", "СИ.051"), ("A", "СИ.041"), ("B", "СИ.050"), ("B", "СИ.040")]
    # A lone 3,5 F–F declared: it stays, the SMA stage is picked by the program (rule of 03.12.2026).
    declare(env, 1, [ids["СИ.051"]])
    lone = plan(env, target)
    assert [(a["end"], a["number"]) for a in lone["adapters"] if a["end"] == "A"] == [("A", "СИ.051"), ("A", "СИ.040")]
    with app.state.production_uow_factory() as uow:
        row = uow.session.scalar(select(VnaSessionRow))
        result, _ = stand_api.combine(uow, row, [Face("SMA", "розетка"), None], today=env["clock"].now.date(),
                                      top_hz=18e9)
    # Only the mounted links are judged here (the engine proposes the rest): СИ.051 fits, the stand still asks.
    assert result[1].needs_confirmation and [link.state for link in result[1].links] == ["kept"]


# ---- selection: КБ ---------------------------------------------------------------------------------------------------

def _kb_with_cable_faces(env, monkeypatch):
    """`_adapter_assembly` plans the cable of port 1 with a 3,5 мм вилка end (СИ.020's розетка goes on it): the registry
    says the same here, so the stand walks from that plane."""
    task_id, adapter_id, content, file_name, _ = _adapter_assembly(env, monkeypatch)
    with env["sessions"]() as session:
        registry = RfRepository(session)
        registry.save(env["ids"]["cable1"], replace(registry.get(env["ids"]["cable1"]), interfaces=(port("N"), port())))
        session.commit()
    other = _second_adapter(env, content, file_name)
    return task_id, adapter_id, other


def test_a_kb_takes_the_mounted_adapter_of_its_kind_and_the_planned_one_declared_changes_nothing(env, monkeypatch):
    task_id, adapter_id, other = _kb_with_cable_faces(env, monkeypatch)
    _kb_session(env, task_id)
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    automatic = plan(env, target)
    assert [a["number"] for a in automatic["adapters"]] == ["СИ.020"]
    declare(env, 1, [adapter_id])
    assert plan(env, target) == automatic   # PARITY: the planned adapter declared — no `ports`, same plan
    view = state(env)
    with env["sessions"]() as session:   # the old `/ports` choice does not override what the stand says
        row = session.scalar(select(VnaSessionRow))
        row.snapshot = {**row.snapshot, "ports": {"port1": str(other)}}
        session.commit()
    assert plan(env, target) == automatic
    declare(env, 1, [other])
    assert [a["number"] for a in plan(env, target)["adapters"]] == ["СИ.021"]
    _carry(env, 1)   # yesterday's, not confirmed: the plan is main's (no `ports` either — the stand holds that port)
    with env["sessions"]() as session:
        row = session.scalar(select(VnaSessionRow))
        row.snapshot = {k: v for k, v in row.snapshot.items() if k != "ports"}
        session.commit()
    assert plan(env, target) == automatic
    view = declare(env, 1, [other])   # confirmed
    assert unused(view, 1) is None   # a same-kind replacement the plan takes (the view reads the plan's own records)
    assert [a["number"] for a in plan(env, target)["adapters"]] == ["СИ.021"]
    measure(env, view, target)
    env["stub"].drive()
    assert _run_adapters(env)[0][0][0] == "СИ.021"
    assert state(env)["session"]["items"][0]["verdict"]["code"] == "pass"


# ---- selection: СИ ---------------------------------------------------------------------------------------------------

def test_a_si_suggestion_takes_the_mounted_links_and_the_suggested_one_declared_changes_nothing(env):
    view = calibrate(env)
    points = profile_points(env)
    unmeasured = card(env, "СИ.060", (port(), port()))
    measured = card(env, "СИ.061", (port(), port()), data=network(points, 1.0))
    other = card(env, "СИ.062", (port(), port()), data=network(points, 3.0))
    target = dict(kind="instrument", instrument_id=str(env["ids"]["dut"]))
    automatic = plan(env, target)["fixture_suggestion"]
    assert automatic["right"] == [dict(instrument_id=str(measured), reversed=False)]
    declare(env, 2, [measured], view=view)
    assert plan(env, target)["fixture_suggestion"] == automatic   # PARITY
    view = declare(env, 2, [unmeasured])   # no characterization file: not a fixture (review #1548)
    assert plan(env, target)["fixture_suggestion"] == automatic
    assert "СИ.060: файла снятия нет" in view["stand"]["links"][1]["unused"]
    declare(env, 2, [other])
    mounted = plan(env, target)["fixture_suggestion"]
    assert mounted["right"] == [dict(instrument_id=str(other), reversed=False)] and mounted["left"] == []
    _carry(env, 2)   # yesterday's, not confirmed: as on main
    assert plan(env, target)["fixture_suggestion"] == automatic


# ---- matings of a КБ through 2–3 links per side (10.7) ----------------------------------------------------------------

def _entry(instrument_id, end):
    return dict(instrument_id=instrument_id, end=end, delta=1, kind="measurement")


@pytest.mark.parametrize("count", [2, 3])
def test_assembly_matings_count_every_joint_of_a_chain_once_at_the_first_connection(count):
    left = [dict(side="left", order=k, instrument_id=f"L{k}", reversed=False) for k in range(count)]
    right = [dict(side="right", order=k, instrument_id=f"R{k}", reversed=k == 1) for k in range(count)]
    row = SimpleNamespace(snapshot={"assembly": {"adapters": left + right}})
    cable = lambda index: _entry(f"cable{index}", "B")  # noqa: E731

    def side(prefix, outer):   # outer(k) — the end toward the КБ
        inner = {"A": "B", "B": "A"}
        entries = [_entry(f"{prefix}{count - 1}", outer(count - 1)), cable(0 if prefix == "L" else 1)]
        for k in range(count):
            entries.append(_entry(f"{prefix}{k}", inner[outer(k)]))
            if k:
                entries.append(_entry(f"{prefix}{k - 1}", outer(k - 1)))
        return entries

    first = _assembly_matings(row, {"connection_no": 1}, cable)
    assert first == side("L", lambda k: "B") + side("R", lambda k: "B" if k == 1 else "A")
    # Every joint: cable–link 0, link k–link k+1, the last link–КБ; each link end exactly once.
    ends = [(e["instrument_id"], e["end"]) for e in first if e["instrument_id"].startswith("L")]
    assert sorted(ends) == sorted({(f"L{k}", end) for k in range(count) for end in "AB"})
    again = _assembly_matings(row, {"connection_no": 2}, cable)
    assert again == [_entry(f"L{count - 1}", "B"), _entry(f"R{count - 1}", "B" if count - 1 == 1 else "A")]


def test_the_ends_of_a_declared_symmetric_link_are_counted_as_it_stands():
    """`stand` — what only the declaration knows (`declared_orientation`); a link it does not name keeps the end of its plan."""
    link = lambda i, side: dict(side=side, order=0, instrument_id=i, reversed=False)  # noqa: E731
    row = SimpleNamespace(snapshot={"cables": [dict(instrument_id="c1", end="B"), dict(instrument_id="c2", end="B")]})
    adapters = [link("L", "left"), link("R", "right")]
    for item in (dict(kind="assembly", assembly=dict(adapters=adapters)), dict(kind="adhoc", adhoc=dict(adapters=adapters))):
        ends = lambda stand: {e["instrument_id"]: e["end"] for e in api._capture_entries(  # noqa: E731
            row, {**item, "connection_no": 2}, stand)[1] if e["instrument_id"] in "LR"}   # the ends toward the item
        assert ends(None) == ends({}) == {"L": "B", "R": "A"} and ends({"L": True}) == {"L": "A", "R": "A"}


@pytest.mark.parametrize("turned", [False, True])
def test_the_ledger_takes_the_orientation_of_a_symmetric_link_from_the_stand(bench, turned):  # noqa: F811
    """SMA вилка – вилка: mating cannot tell which end is on the cable and the plan of an own assembly always says «as measured» —
    the stand knows (#1598). The end toward the item is mated at every connection, the end on the cable with the first."""
    link = _sma_mm(bench, "ВО.055")
    view = state(bench)
    post(bench, session_path(view, "/stand"), {"version": view["session"]["version"], "port": 1, "links": [
        {"instrument_id": str(link), "reversed": turned, "source": "picked"}]})
    measure(bench, state(bench), TARGET)
    bench["stub"].drive()
    _legacy_border_adhoc(bench)   # a series of the old rule: the second connection of the same item
    connect_next(bench, state(bench)["session"]["items"][0])
    toward, cable = ("A", "B") if turned else ("B", "A")
    assert mating_totals(bench, {"ВО.055": link}) == {("ВО.055", toward): 2, ("ВО.055", cable): 1}


def test_a_cleared_stand_is_not_carried_and_an_older_one_never_comes_back(env):
    adapter = card(env, "СИ.061", (port(), port()))
    calibrate(env)
    declare(env, 2, [adapter])
    _close(env)
    post(env, "/sessions")
    env["stub"].drive()
    declare(env, 2, [])   # the operator took everything off
    _close(env)
    post(env, "/sessions")
    env["stub"].drive()
    view = state(env)   # review #1548 r4/r5: nothing carried, no older stand comes back, no `stand` key at all
    assert links(view, 2) == [] and not view["stand"]["stored"] and not view["stand"]["carried_over"]
    with env["sessions"]() as session:
        newest = max(session.scalars(select(VnaSessionRow)), key=lambda row: row.created_at)
        assert "stand" not in newest.snapshot


def test_snyat_is_a_stand_declaration_with_fewer_links(bench):  # noqa: F811
    """#1548 (d): «снять» = `POST …/stand {version, port, links: <the port's links without it>}` ([] — nothing on the
    port)."""
    other = _sma_mm(bench, "ВО.055")
    automatic = plan(bench, TARGET)
    declare(bench, 1, [other])
    assert [a["number"] for a in plan(bench, TARGET)["adapters"]] == ["ВО.055"]
    view = declare(bench, 1, [])
    assert links(view, 1) == [] and plan(bench, TARGET) == automatic
    # Review #1548 r5: an emptied stand still owns the session — an old `ports` never comes back into the plan.
    with bench["sessions"]() as session:
        row = session.scalar(select(VnaSessionRow).where(VnaSessionRow.state == "ready"))
        row.snapshot, row.version = {**row.snapshot, "ports": {"port1": str(other)}}, row.version + 1
        session.commit()
    assert plan(bench, TARGET) == automatic


def test_an_empty_port_refusal_names_the_port_and_a_refused_plan_keeps_the_norm(env, monkeypatch):
    from app.workflows import vna_bench_api as bench_api
    rows = ({**ADHOC_ROWS[0], "Тип/Серия": "SMA-female"}, {**ADHOC_ROWS[1], "Тип/Серия": "SMA-female"})
    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (rows, (), ()))
    _port_adapters(env)
    ff = RfDetails((port(male=False), port(male=False)), "adapter", True, "Паспорт", norm_id="adp1a-35")
    _stand_card(env, "СИ.050", "3,5 мм F-F", ff, thru_file=True)
    _stand_card(env, "СИ.051", "3,5 мм F-F", ff, thru_file=True)
    calibrate(env)
    target = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150)
    refusal = plan(env, target)["refusal"]
    assert refusal["code"] == "no_adapter"
    assert refusal["problems"][0] == dict(instrument_id=None, port=1, code="no_adapter", text=refusal["message"])
    # A СИ refused for its fixture (here it does not mate the plane) still carries its norm (the window's top line).
    unmeasured = card(env, "СИ.060", (port(), port()))
    refused = plan(env, dict(kind="instrument", instrument_id=str(env["ids"]["dut"]),
                             right=[dict(instrument_id=str(unmeasured))]))
    assert refused["refusal"] and refused["norm_vswr"] and refused["norm_source"]
    assert refused["refusal"]["problems"][0]["instrument_id"] == str(unmeasured)


def test_a_poll_with_a_declared_stand_costs_two_statements_once_built(env, monkeypatch):
    from sqlalchemy import event

    from app.workflows import vna_bench_api
    calibrate(env)
    adapter = card(env, "СИ.061", (port(), port()), data=network(profile_points(env), 1.0))
    declare(env, 2, [adapter])
    engine = env["sessions"].kw["bind"]

    def statements():
        counted = []
        listener = lambda conn, cursor, statement, *rest: counted.append(statement)  # noqa: E731
        event.listen(engine, "before_cursor_execute", listener)
        try:
            state(env)
        finally:
            event.remove(engine, "before_cursor_execute", listener)
        return len(counted)

    statements()   # builds the view once
    cached = statements()
    monkeypatch.setattr(vna_bench_api.stand_api, "stand_state", lambda *args: {})
    assert 0 < cached - statements() <= 2


# ---- review #1548 round 2 ------------------------------------------------------------------------------------------

def _ports(env, **ports):
    view = state(env)
    return post(env, session_path(view, "/ports"), {"version": view["session"]["version"], **ports})


def test_port_1_does_not_take_a_link_the_stand_has_on_port_2(env, monkeypatch):
    ids = _sma_stand(env, monkeypatch)
    declare(env, 2, [ids["СИ.050"], ids["СИ.040"]])   # what port 1 would pick by itself
    target = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150)
    assert [(a["end"], a["number"]) for a in plan(env, target)["adapters"]] == [
        ("A", "СИ.051"), ("A", "СИ.041"), ("B", "СИ.050"), ("B", "СИ.040")]


def test_a_mating_posted_on_the_card_shows_on_the_next_poll(bench):  # noqa: F811
    from app.modules.production.mating_infrastructure import InstrumentMatingRow
    worn = _sma_mm(bench, "ВО.056", mating_resource=10)
    view = declare(bench, 1, [worn])
    assert view["stand"]["links"][0]["links"][0]["resource_used"] in (0, None) and unused(view, 1) is None
    with bench["sessions"]() as session:   # as `POST /instruments/{id}/matings`: no version moves
        session.add(InstrumentMatingRow(id=uuid4(), instrument_id=worn, side="A", seq=1, delta=10, total_after=10,
                                        kind="initial", note="тест", source=None, actor="тест",
                                        created_at=bench["clock"].now))
        session.commit()
    view = state(bench)
    assert view["stand"]["links"][0]["links"][0]["resource_used"] == 10
    assert "ВО.056: ресурс исчерпан: 10 из 10" in unused(view, 1)


def test_an_unreadable_file_says_so_in_russian_and_is_never_cached(bench, monkeypatch):  # noqa: F811
    declare(bench, 1, [bench["adapters"]["Y"]])

    def broken(*_args, **_kwargs):
        raise RuntimeError("boom: internal detail")
    original = stand_api.adapter_file_problem
    monkeypatch.setattr(stand_api, "adapter_file_problem", broken)
    with bench["sessions"]() as session:   # a new key, as a new file would make
        row = session.scalar(select(VnaSessionRow).where(VnaSessionRow.state == "ready"))
        row.version += 1
        session.commit()
    view = state(bench)
    assert view["stand"]["problem"] == "Файлы снятия переходов не прочитаны — статус файла и контроля неизвестен"
    assert unused(view, 1) == "стенд не используется для замера: файлы снятия не прочитаны, программа подберёт сама"
    assert "boom" not in str(view["stand"]) and view["stand"]["links"][0]["links"][0]["status"] is None
    monkeypatch.setattr(stand_api, "adapter_file_problem", original)
    view = state(bench)   # the same key: the broken view was not kept
    assert view["stand"]["problem"] is None and unused(view, 1) is None


def test_a_permanent_port_adapter_is_refused_and_never_carried_over(env):
    one, _two = _port_adapters(env)
    calibrate(env)
    refused = declare(env, 1, [one], expect=422)["detail"]
    assert "стоит на порту постоянно" in refused["message"] and refused["problems"][0]["instrument_id"] == str(one)
    adapter = card(env, "СИ.061", (port(), port()))
    declare(env, 1, [adapter])
    with env["sessions"]() as session:
        carried = stand_api.carried_stand(session, UUID(S2_INSTRUMENT), {str(adapter)}, env["clock"].now)
    assert carried is None   # it is now a permanent adapter: dropped — and an emptied stand is not carried


def test_the_plane_of_the_stand_is_the_free_cable_end(env):
    """Parity run 22.12.2026: C50SMNM.2 is listed «SMA вилка – N вилка» and the snapshot keeps the default end «B» (the
    N end, on the VNA); the КБ planner measured through the free SMA end, so the stand must judge from it too. Since
    22.12.2026 every engine starts from it."""
    with env["sessions"]() as session:
        registry = RfRepository(session)
        registry.save(env["ids"]["cable1"], replace(registry.get(env["ids"]["cable1"]), interfaces=(port(), port("N"))))
        session.commit()
    calibrate(env)
    ff = card(env, "СИ.008", (port(male=False), port(male=False)), data=network(profile_points(env), 1.0))
    view = declare(env, 1, [ff])
    assert unused(view, 1) is None, unused(view, 1)   # no item chosen: no fit judgement an engine could contradict
    # A СИ through the stand: its engine reads the free SMA end too (22.12.2026; it read the N end, on the VNA), so the
    # declared link reaches the item.
    item = card(env, "СИ.199", (port(), port()), name="Переход 3,5 мм вилка – вилка")
    plan_ = plan(env, dict(kind="instrument", instrument_id=str(item)))
    assert plan_["fixture_suggestion"]["left"] == [dict(instrument_id=str(ff), reversed=False)]
    assert plan_["stand"]["ports"][0]["port_face"] == "3,5 мм вилка"
    with app.state.production_uow_factory() as uow:
        row = uow.session.scalar(select(VnaSessionRow))
        assert row.snapshot["cables"][0]["end"] == "B" and row.snapshot["cables"][0]["plane"]["end"] == "A"
        assert stand_api.plane_for(uow, row.snapshot, row.instrument_id) == [
            (Face("3.5mm", "вилка", "штырь"), "СИ.100"), (Face("3.5mm", "розетка", "гнездо"), "СИ.101")]


def test_a_refusal_for_another_task_carries_no_norm_of_the_session_kb(env, monkeypatch):
    task_id, _adapter_id, _other = _kb_with_cable_faces(env, monkeypatch)
    _kb_session(env, task_id)
    own = plan(env, dict(kind="assembly", task_id=str(task_id), position=1))
    assert own["norm_vswr"]
    foreign = plan(env, dict(kind="assembly", task_id=str(uuid4()), position=1))
    assert foreign["refusal"]["code"] == "other_calibration" and foreign["norm_vswr"] is None


def test_refusal_problems_keep_one_refusal_whole_and_skip_numbers_in_brackets(bench):  # noqa: F811
    message = ("В реестре нет перехода 3,5 мм розетка – розетка для порта 1 (СИ.006 → сторона А, SMA-C174P); "
               "Переход ВО.047: годен до 3 ГГц; в цепочке дважды; Сторона Б (SMA-C316F) не стыкуется с ВО.050; "
               "«ВО.050» — проверьте; 2 перехода не подходят")
    with app.state.production_uow_factory() as uow:
        problems = stand_api.refusal_problems(uow, None, "no_adapter", message)
    assert [(p["instrument_id"], p["port"]) for p in problems] == [
        (None, 1), (bench["adapters"]["X"], None), (bench["adapters"]["Y"], 2), (bench["adapters"]["Y"], None),
        (None, None)]   # a piece starting with «« » or a digit is a refusal of its own
    assert problems[1]["text"] == "Переход ВО.047: годен до 3 ГГц; в цепочке дважды"


# ---- review #1548 round 3 ------------------------------------------------------------------------------------------

def test_ports_is_refused_in_a_session_with_a_stand_and_touches_nothing(env, monkeypatch):
    ids = _sma_stand(env, monkeypatch)
    declare(env, 1, [ids["СИ.051"], ids["СИ.041"]])
    with env["sessions"]() as session:
        before = session.scalar(select(VnaSessionRow)).snapshot
    view = state(env)
    refused = post(env, session_path(view, "/ports"), {"version": view["session"]["version"], "port1": None,
                                                       "port2": str(ids["СИ.040"])}, expect=409)["detail"]
    assert refused == dict(code="stand_owned", message="Стенд этого сеанса задан окном стенда — меняйте переходы там")
    with env["sessions"]() as session:
        row = session.scalar(select(VnaSessionRow))
        assert row.snapshot == before and row.version == view["session"]["version"]


def _declare_raw(env, port_no, links):
    view = state(env)
    return post(env, session_path(view, "/stand"), {"version": view["session"]["version"], "port": port_no, "links": links})


def test_a_si_to_6_ghz_takes_the_mounted_12_ghz_link(env):
    """Review #1548 r2/r3: the suggestion judges the mounted link at the item's own top, not the grid's 18 ГГц."""
    calibrate(env)
    points = profile_points(env)
    card(env, "СИ.061", (port(), port()), data=network(points, 1.0))
    slow = card(env, "СИ.062", (port(maximum=12), port(maximum=12)), data=network(points, 3.0))
    declare(env, 2, [slow])
    to_6 = plan(env, dict(kind="instrument", instrument_id=str(env["ids"]["dut"]), fmax_ghz=6))["fixture_suggestion"]
    assert to_6["right"] == [dict(instrument_id=str(slow), reversed=False)]
    to_18 = plan(env, dict(kind="instrument", instrument_id=str(env["ids"]["dut"])))["fixture_suggestion"]
    assert to_18["right"] != [dict(instrument_id=str(slow), reversed=False)]   # the same link refused by frequency


def test_a_kb_link_refused_by_frequency_is_named_and_not_taken(env, monkeypatch):
    task_id, _adapter_id, _other = _kb_with_cable_faces(env, monkeypatch)
    slow = _stand_card(env, "СИ.022", "Переход 3,5 мм розетка – N вилка",
                       RfDetails((port(male=False, maximum=3), port("N", maximum=3)), "adapter", True, "Паспорт",
                                 norm_id="adp1a-n-35"), thru_file=True)
    _kb_session(env, task_id)
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    automatic = plan(env, target)
    view = declare(env, 1, [slow])
    assert unused(view, 1).startswith("стенд не используется для замера: СИ.022: годен до 3 ГГц, а норма до 6 ГГц")
    assert plan(env, target) == automatic


def _key(env):
    with app.state.production_uow_factory() as uow:
        row = uow.session.scalar(select(VnaSessionRow))
        stand = stand_api.read_stand(row.snapshot)
        ids = [one.instrument_id for links in stand["ports"].values() for one in links]
        today, top, _ = stand_api._context(row, env["clock"].now)
        return stand_api._state_key(uow, row, ids, today, top)


def _mate(env, instrument_id, total=1):
    from app.modules.production.mating_infrastructure import InstrumentMatingRow
    with env["sessions"]() as session:
        session.add(InstrumentMatingRow(id=uuid4(), instrument_id=instrument_id, side="A", seq=1, delta=total,
                                        total_after=total, kind="initial", note="тест", source=None, actor="тест",
                                        created_at=env["clock"].now))
        session.commit()


def test_the_cache_key_follows_the_plane_ledgers_and_concessions_and_ignores_the_rest(env):
    from app.modules.production.instrument_concession_infrastructure import InstrumentConcessionRow
    calibrate(env)
    adapter = card(env, "СИ.061", (port(), port()), data=network(profile_points(env), 1.0))
    declare(env, 2, [adapter])
    key = _key(env)
    _mate(env, env["ids"]["cable2"])
    assert _key(env) != key   # a cable of the plane
    key = _key(env)
    with env["sessions"]() as session:
        file_id = session.scalar(select(ProductionInstrumentFileRow.id).where(
            ProductionInstrumentFileRow.instrument_id == adapter))
        concession = InstrumentConcessionRow(
            id=uuid4(), instrument_id=adapter, file_id=file_id, fmax_ghz=20.0, worst_vswr=1.1, worst_vswr_ghz=10.0,
            max_loss_db=0.1, max_loss_ghz=10.0, granted_at=env["clock"].now, granted_by=uuid4(), granted_by_name="тест")
        session.add(concession)
        session.commit()
    assert _key(env) != key   # a concession granted
    key = _key(env)
    with env["sessions"]() as session:
        withdrawn = session.get(InstrumentConcessionRow, concession.id)
        withdrawn.withdrawn_at, withdrawn.withdrawn_by, withdrawn.withdrawn_by_name = env["clock"].now, uuid4(), "тест"
        session.commit()
    assert _key(env) != key   # and withdrawn


def test_the_key_query_reads_the_ledgers_of_the_keyed_cards_only(env):
    from sqlalchemy import event
    calibrate(env)
    adapter = card(env, "СИ.061", (port(), port()))
    declare(env, 2, [adapter])
    engine = env["sessions"].kw["bind"]
    counted = []
    listener = lambda conn, cursor, statement, *rest: counted.append(statement)  # noqa: E731
    event.listen(engine, "before_cursor_execute", listener)
    try:
        _key(env)
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    key_sql = next(one for one in counted if "production_instrument_matings" in one)
    assert key_sql.count("production_instrument_matings.instrument_id IN") == 1
    assert key_sql.count("production_instrument_concessions.instrument_id IN") == 1


# ---- review #1548 round 4 ------------------------------------------------------------------------------------------

def _kb_outcome(env, monkeypatch):
    task_id, adapter_id, _other = _kb_with_cable_faces(env, monkeypatch)
    _kb_session(env, task_id)
    points = profile_points(env)
    ff = card(env, "СИ.071", (port(male=False), port(male=False)), data=network(points, 2.0))
    mm = card(env, "СИ.070", (port(), port()), data=network(points, 1.0))
    return dict(kind="assembly", task_id=str(task_id), position=1), adapter_id, ff, mm


def test_a_kb_line_says_when_the_plan_does_not_take_the_declared_chain(env, monkeypatch):
    target, planned, ff, mm = _kb_outcome(env, monkeypatch)
    automatic = plan(env, target)
    view = declare(env, 2, [mm])   # the plan has no adapter on side Б
    assert unused(view, 2) == ("стенд не используется для этого изделия: по плану на стороне Б переходов 0, объявлено 1, "
                               "замер — через переходы плана")
    assert plan(env, target) == automatic
    declare(env, 2, [])
    view = declare(env, 1, [ff])   # it fits the plane, but is not of СИ.020's kind
    assert unused(view, 1) == ("стенд не используется для этого изделия: звено СИ.071 не того вида, что СИ.020 по плану, "
                               "замер — через переходы плана")
    assert plan(env, target) == automatic
    view = declare(env, 1, [planned])
    assert unused(view, 1) is None


def test_a_kb_line_says_a_chain_of_the_plan_is_not_replaced(env, monkeypatch):
    target, planned, ff, mm = _kb_outcome(env, monkeypatch)
    with env["sessions"]() as session:   # a plan with two adapters on side А, each with its own file (the line asks the engine)
        row = session.scalar(select(VnaSessionRow))
        assembly = dict(row.snapshot["assembly"])
        first = dict(assembly["adapters"][0])
        content = session.scalar(select(ProductionInstrumentFileRow.content).where(ProductionInstrumentFileRow.instrument_id == ff))
        assembly["adapters"] = [dict(first, instrument_id=str(ff), inventory_number="СИ.071", order=0,
                                     sha256=hashlib.sha256(content).hexdigest()), dict(first, order=1)]
        row.snapshot, row.version = {**row.snapshot, "assembly": assembly}, row.version + 1
        session.commit()
    view = declare(env, 1, [ff, mm])
    assert unused(view, 1) == ("стенд не используется для этого изделия: по плану на стороне А цепочка СИ.071 → СИ.020, "
                               "звенья цепочки из нескольких переходов не заменяются, замер — через переходы плана")


# ---- review #1548 round 5: one source of truth per session -------------------------------------------------------

def test_the_first_stand_takes_over_ports_and_clears_them_so_nothing_comes_back(env, monkeypatch):
    """Scenario (a): `/ports` X → POST /stand on port 2 → everything taken off: the plan must not correct by X."""
    ids = _sma_stand(env, monkeypatch)
    target = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150)
    automatic = plan(env, target)
    view = state(env)
    post(env, session_path(view, "/ports"), {"version": view["session"]["version"], "port1": str(ids["СИ.051"])})
    view = declare(env, 2, [])
    assert links(view, 1) == ["СИ.051"]   # taken over from `ports`
    with env["sessions"]() as session:
        assert "ports" not in session.scalar(select(VnaSessionRow)).snapshot   # cleared in the same write
    declare(env, 1, [])
    assert plan(env, target) == automatic


def test_an_empty_stand_owns_the_session_and_refuses_ports(env, monkeypatch):
    """Scenario (b): an empty stand → `/ports` is refused (409) instead of being silently dropped by the next declaration."""
    ids = _sma_stand(env, monkeypatch)
    declare(env, 1, [])
    view = state(env)
    refused = post(env, session_path(view, "/ports"), {"version": view["session"]["version"], "port1": str(ids["СИ.041"])},
                   expect=409)["detail"]
    assert refused["code"] == "stand_owned"


def test_ports_in_a_session_without_a_stand_is_main_and_creates_no_stand(env, monkeypatch):
    ids = _sma_stand(env, monkeypatch)
    view = state(env)
    view = post(env, session_path(view, "/ports"), {"version": view["session"]["version"], "port1": str(ids["СИ.041"])})
    assert view["session"]["ports"] == {"port1": str(ids["СИ.041"])} and not view["stand"]["stored"]
    with env["sessions"]() as session:
        assert "stand" not in session.scalar(select(VnaSessionRow)).snapshot
    target = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150)
    assert [a["number"] for a in plan(env, target)["adapters"] if a["end"] == "A"] == ["СИ.050", "СИ.041"]


def test_a_declared_link_is_judged_from_the_free_cable_end_without_an_item(env, monkeypatch):
    """C50SMNM.2 «SMA вилка – N вилка», end «B»: every engine starts from the free 3,5 мм вилка, so with no item chosen the
    link that sits only on the N end (it is on the VNA) is already said to be of no use."""
    with env["sessions"]() as session:
        registry = RfRepository(session)
        registry.save(env["ids"]["cable1"], replace(registry.get(env["ids"]["cable1"]), interfaces=(port(), port("N"))))
        session.commit()
    calibrate(env)
    monkeypatch.setattr(stand_api, "adapter_file_problem", lambda *_args, **_kwargs: "")   # the files are not under test
    on_n = _stand_card(env, "СИ.081", "Переход N розетка – N вилка",
                       RfDetails((port("N", male=False), port("N")), "adapter", True, "Паспорт"), thru_file=True)
    on_35 = _stand_card(env, "СИ.082", "Переход 3,5 мм розетка – розетка",
                        RfDetails((port(male=False), port(male=False)), "adapter", True, "Паспорт"), thru_file=True)
    assert unused(declare(env, 1, [on_35]), 1) is None
    line = unused(declare(env, 1, [on_n]), 1)
    assert line and "СИ.081" in line and "не стыкуется" in line, line


def _two_vilka_item(env):
    return card(env, "СИ.199", (port(), port()), name="Переход 3,5 мм вилка – вилка")


def test_a_si_suggestion_keeps_the_side_said_of_an_adapter_that_stands_either_way(env, monkeypatch):
    """Both ports: «3,5 мм розетка – 3,5 мм розетка» keeps the side said of it (the planner's ВО.004), and so does «3,5 мм розетка
    – SMA розетка» (review of #1624; in #1548 a flag could not be told from a default, so it was oriented by mating — which it
    still is when nothing is said)."""
    _port_adapters(env)   # the plane: the outer 3,5 мм вилка of СИ.006 / СИ.007
    calibrate(env)
    points = profile_points(env)
    sma_f = RfInterface("SMA", "розетка", "гнездо", 50, 18, True, "Паспорт")
    true_ff = card(env, "СИ.063", (port(male=False), port(male=False)), data=network(points, 2.0))
    mixed = _stand_card(env, "СИ.064", "Переход 3,5 мм розетка – SMA розетка",
                        RfDetails((port(male=False), sma_f), "adapter", True, "Паспорт"), thru_file=True)
    item = _two_vilka_item(env)   # both sides 3,5 мм вилка: each port needs a розетка – розетка
    target = dict(kind="instrument", instrument_id=str(item))
    # The mixed card has no norm, so its file's applicability is not set; orientation is under test here, not the file.
    monkeypatch.setattr(stand_api, "adapter_file_problem", lambda *_args, **_kwargs: "")
    for port_no, side in ((1, "left"), (2, "right")):
        _declare_raw(env, port_no, [dict(instrument_id=str(true_ff), reversed=True)])
        assert plan(env, target)["fixture_suggestion"][side] == [dict(instrument_id=str(true_ff), reversed=True)]
        for said, stands in ((True, True), (False, False), (None, False)):
            _declare_raw(env, port_no, [])
            _declare_raw(env, port_no, [dict(instrument_id=str(mixed), reversed=said)])
            assert plan(env, target)["fixture_suggestion"][side] == [dict(instrument_id=str(mixed), reversed=stands)]
        _declare_raw(env, port_no, [])


def test_an_edit_of_the_plans_adapter_faces_moves_the_kb_line(env, monkeypatch):
    target, planned, ff, mm = _kb_outcome(env, monkeypatch)
    view = declare(env, 1, [ff])
    assert "не того вида" in unused(view, 1)
    with env["sessions"]() as session:   # СИ.020's card now says 3,5 мм розетка – розетка, the kind of СИ.071
        registry = RfRepository(session)
        registry.save(planned, replace(registry.get(planned), interfaces=(port(male=False), port(male=False)),
                                              norm_id="adp1a-35"))
        session.commit()
    assert unused(state(env), 1) is None
