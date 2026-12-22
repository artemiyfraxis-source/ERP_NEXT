"""T4b (21.12.2026): what is mounted on the VNA ports is kept on the server — `POST …/stand`, `snapshot["stand"]`, carried
over to the next session of the same VNA, `/state.stand.links`; КБ, СИ and «своя сборка» prefer the mounted links that
still fit. PARITY: with the declared links equal to an engine's own pick the plan (adapters, order, texts) is identical."""

from dataclasses import replace
from types import SimpleNamespace
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.modules.production.infrastructure import ProductionInstrumentRow
from app.modules.production.rf_infrastructure import RfRepository
from app.modules.production.rf_interfaces import RfDetails, RfInterface
from app.modules.production.vna_session_infrastructure import VnaSessionRow
from app.main import app
from app.workflows import vna_stand_api as stand_api
from app.workflows.vna_stand import Face
from app.workflows.vna_bench_api import _assembly_matings
from tests.identity.test_api_tokens import tokens_api  # noqa: F401 — fixtures `env` depends on
from tests.production.test_api import production_api  # noqa: F401
from tests.warehouse.test_vna_jobs import S2_INSTRUMENT, capture  # noqa: F401
from tests.workflows.test_vna_bench_api import (  # noqa: F401 — helpers and fixtures shared with the bench tests
    ADHOC_ROWS,
    calibrate,
    calibrate_from_waiting,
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
from tests.workflows.test_vna_fixture_chain import card, network, profile_points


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
        session.commit()
    adapters = bench["adapters"]
    automatic = plan(bench, TARGET)
    for ids, words in (([adapters["X"]], "ВО.047: файла снятия нет"),
                       ([adapters["B"]], "ВО.070: годен до 3 ГГц"),
                       ([adapters["Y"], second], "ВО.058: не стыкуется с ВО.050"),
                       ([worn], "ВО.056: ресурс исчерпан: 5 из 5"),
                       ([old], "ВО.057: контроль просрочен")):
        view = declare(bench, 1, ids)
        line = unused(view, 1)
        assert line, (words, view["stand"]["links"][0]["links"])
        assert line.startswith("стенд не используется для замера: ") and words in line, (words, line)
        assert line.endswith(", программа подберёт сама")
        if words.startswith("ВО.056"):
            shown = view["stand"]["links"][0]["links"][0]
            assert (shown["resource_used"], shown["resource_limit"], shown["f_max_ghz"]) == (5, 5, 26.5)
        assert plan(bench, TARGET)["adapters"][0]["number"] != "ВО.070"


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


def test_ports_after_a_stand_declares_that_link_on_the_stand(env, monkeypatch):
    """Review #1548 (2): `/ports` always has an effect — with a stand of its own it is a confirmed declaration there."""
    task_id, adapter_id, other = _kb_with_cable_faces(env, monkeypatch)
    _kb_session(env, task_id)
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    declare(env, 1, [adapter_id])
    _carry(env, 1)
    view = state(env)
    view = post(env, session_path(view, "/ports"), {"version": view["session"]["version"], "port1": str(other)})
    shown = view["stand"]["links"][0]["links"]
    assert [(c["number"], c["confirmed"], c["carried_over"]) for c in shown] == [("СИ.021", True, False)]
    assert view["session"]["ports"] == {"port1": str(other)} and view["stand"]["links"][0]["unused"] is None
    assert [a["number"] for a in plan(env, target)["adapters"]] == ["СИ.021"]


def test_a_cleared_stand_is_carried_as_empty_and_an_older_one_never_comes_back(env):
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
    view = state(env)
    assert links(view, 2) == [] and view["stand"]["stored"] and view["stand"]["carried_from"]
    assert not view["stand"]["carried_over"]


def test_snyat_is_a_stand_declaration_with_fewer_links_and_the_old_ports_never_come_back(bench):  # noqa: F811
    """#1548 (d): «снять» = `POST …/stand {version, port, links: <the port's links without it>}` ([] — nothing on the
    port); with a stand of its own the session no longer reads the old `ports`."""
    other = _sma_mm(bench, "ВО.055")
    automatic = plan(bench, TARGET)
    declare(bench, 1, [other])
    assert [a["number"] for a in plan(bench, TARGET)["adapters"]] == ["ВО.055"]
    view = declare(bench, 1, [])
    assert links(view, 1) == [] and view["stand"]["stored"]
    with bench["sessions"]() as session:
        row = session.scalar(select(VnaSessionRow).where(VnaSessionRow.state == "ready"))
        row.snapshot = {**row.snapshot, "ports": {"port1": str(other)}}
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
