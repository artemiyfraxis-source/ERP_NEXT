"""ОБ.019 card, batch 08.12.2026: the job choices say what the machine already cut and what the ETK asks to mark, only
the machine's site is offered; one trial's corrections go in one all-or-nothing request; the card keeps the agent's raw
error for the engineer and says when the PLC last answered."""

from dataclasses import replace
from datetime import timedelta
from uuid import UUID

from fastapi.testclient import TestClient

from app.main import app
from app.modules.production import machine_runs as runs
from app.modules.production import machine_writes as commands
from app.modules.production import machines as rules
from app.modules.production.cutting_infrastructure import CuttingGroupRow
from app.modules.references.infrastructure import EquipmentMachineRow
from app.modules.techcards.infrastructure import SqlAlchemyTechcardRepository
from app.modules.techcards.project_cards import ProjectTechcard, TechcardStatus
from app.workflows import machine_writes_api
from tests.identity.test_api_tokens import tokens_api  # noqa: F401
from tests.workflows.test_machine_runs_api import RUN, START, Machine, _counter, _post
from tests.workflows.test_machine_writes_api import (AGENT, CARD, NEXT, _events, _issued_card, _job, _offsets,
                                                     machine_writes_api_now)
from tests.workflows.test_machines_api import LIST, WORDS, _bridge, _report, machines_api  # noqa: F401

BATCH = CARD + "/corrections"
SEEN = {"32": WORDS["32"], "33": 0, "54": 100, "55": 0}  # D32 = 325,00 мм, D54 = 1,00
RUNNER = {**AGENT, "runner_version": "1.5.1"}


def _choices(admin):
    return {(item["number"], item["length_mm"]): item for item in admin.get(CARD + "/transfer").json()["choices"]}


def _site(sessions, equipment_id, site):
    with sessions.begin() as session:
        row = session.get(EquipmentMachineRow, equipment_id)
        row.fields = {**row.fields, "Расположение": site}


# --- 1. job choices ---

def test_a_choice_says_how_many_this_machine_already_cut_of_the_job(machines_api):
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id = _job(sessions)
    choices = _choices(admin)
    assert (choices[("ГР-0007", "325")]["done"], choices[("ГР-0007", "150")]["done"]) == (0, 0)
    sent = _post(admin, RUN, {"kind": "cutting", "group_id": str(group_id), "length_mm": "325", "confirm_state": 102})
    assert sent.status_code == 200, sent.text
    assert _choices(admin)[("ГР-0007", "325")]["done"] == 0  # still writing: nothing cut yet
    machine.written(sent.json()["id"])
    machine.report(_counter(START + 5, state=103))
    assert _choices(admin)[("ГР-0007", "325")]["done"] == 5  # the open run counts
    machine.report(_counter(START + 12, state=107, alarm=5))
    run = admin.get(RUN).json()["run"]
    assert run["started_at"] == run["created_at"] is not None
    assert _post(admin, RUN + "/close", {"run_id": run["id"]}).status_code == 200
    choices = _choices(admin)
    assert (choices[("ГР-0007", "325")]["done"], choices[("ГР-0007", "150")]["done"]) == (12, 0)
    # The plan counts the same: the job is done, nothing is asked of the machine any more.
    plan = admin.get(CARD + "/transfer", params={"group_id": str(group_id), "length_mm": "325"}).json()
    assert (plan["planned"], plan["done"], plan["quantity"]) == (12, 12, 0)


def test_a_reset_counter_marks_the_count_unknown_without_wiping_it(machines_api):
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id = _job(sessions)
    sent = _post(admin, RUN, {"kind": "cutting", "group_id": str(group_id), "length_mm": "325", "confirm_state": 102})
    machine.written(sent.json()["id"])
    machine.report(_counter(0))  # the counter went back below the run's start
    choice = _choices(admin)[("ГР-0007", "325")]
    assert (choice["done"], choice["done_unknown"], choice["frozen"]) == (0, True, 0)


def test_a_choice_carries_the_etk_strip_and_laser_marking(machines_api):
    sessions, clock, admin, ob019, _ = machines_api
    _report(_bridge(admin))
    _job(sessions)
    _job(sessions, number="ГР-0008", laser={"mode": "ends", "front": "XS1", "back": "XS2", "middle": "x"})
    _job(sessions, number="ГР-0009", laser={"mode": "full", "front": "a", "middle": "Провод 1"})
    _job(sessions, number="ГР-0010", laser={"mode": "ends", "front": "XS1", "back": "XS1"})
    _job(sessions, number="ГР-0011", laser={"mode": "none", "front": "XS1"})
    choices = _choices(admin)
    plain = choices[("ГР-0007", "325")]
    assert (plain["strip_front_mm"], plain["strip_back_mm"]) == ("5", "6.5")
    assert [(choices[(number, "325")]["marking_mode"], choices[(number, "325")]["marking_text"])
            for number in ("ГР-0007", "ГР-0008", "ГР-0009", "ГР-0010", "ГР-0011")] == [
        ("none", None), ("edges", "XS1 / XS2"), ("full", "Провод 1"), ("edges", "XS1"), ("none", None)]


def test_only_the_jobs_of_the_machine_site_are_offered(machines_api):
    sessions, clock, admin, ob019, _ = machines_api
    _report(_bridge(admin))
    _job(sessions)
    other = _job(sessions, number="ГР-0020")
    with sessions.begin() as session:
        session.get(CuttingGroupRow, other).site = "ЖУК"
    # БД.ОБ does not name the machine's site: every site's jobs, as before.
    assert {number for number, _ in _choices(admin)} == {"ГР-0007", "ГР-0020"}
    _site(sessions, ob019, "ЖУК")
    assert {number for number, _ in _choices(admin)} == {"ГР-0020"}
    _site(sessions, ob019, "цар")
    assert {number for number, _ in _choices(admin)} == {"ГР-0007"}


def test_a_job_without_a_site_is_offered_to_a_machine_with_a_named_site(machines_api):
    sessions, clock, admin, ob019, _ = machines_api
    _report(_bridge(admin))
    _job(sessions)
    nameless = _job(sessions, number="ГР-0021")
    other = _job(sessions, number="ГР-0022")
    with sessions.begin() as session:
        session.get(CuttingGroupRow, nameless).site = ""
        session.get(CuttingGroupRow, other).site = "ЖУК"
    _site(sessions, ob019, "цар")
    assert {number for number, _ in _choices(admin)} == {"ГР-0007", "ГР-0021"}


def test_a_continued_run_is_not_counted_again_and_a_void_successor_keeps_its_pieces(machines_api):
    """«Передано на станок ещё раз» closes the first run as continued (it counts nothing by itself: its live counter
    would grow with the next job's pieces); the successor counts from the same start. When the successor's write turns
    void, the pieces cut before it were still cut: «Сделано» keeps them, the next transfer of the job asks only for
    the rest (not the whole job again: 5 + 12 pieces instead of 12), and another job freezes the count."""
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id = _job(sessions)
    body = {"kind": "cutting", "group_id": str(group_id), "length_mm": "325", "confirm_state": 102}
    first = _post(admin, RUN, body).json()["id"]
    machine.written(first)
    machine.report(_counter(START + 5, state=102))
    assert _choices(admin)[("ГР-0007", "325")]["done"] == 5
    second = _post(admin, RUN, body).json()["id"]  # the first run is continued into this one
    clock.now += timedelta(seconds=1)
    machine.written(second, fresh=False)
    assert _choices(admin)[("ГР-0007", "325")]["done"] == 5  # the live successor counts both
    clock.now += runs.PENDING_WAIT  # no report after the write: the successor turns void
    assert admin.get(CARD + "/control").status_code == 200
    machine.report(_counter(START + 5, state=102))
    assert admin.get(RUN).json()["run"]["stage"] == "moved"
    assert _choices(admin)[("ГР-0007", "325")]["done"] == 5  # the void successor still counts from the first start
    plan = admin.get(CARD + "/transfer", params={"group_id": str(group_id), "length_mm": "325"}).json()
    assert (plan["planned"], plan["done"], plan["quantity"]) == (12, 5, 7)
    third = _post(admin, RUN, body)
    assert third.status_code == 200, third.text
    machine.written(third.json()["id"])
    run = admin.get(RUN).json()["run"]
    assert (run["counter_start"], run["done"], run["quantity"], run["total_set"]) == (START, 5, 12, START + 5 + 7)
    assert _choices(admin)[("ГР-0007", "325")]["done"] == 5  # counted once: by the third run only


def test_another_job_freezes_the_count_of_a_void_continuation(machines_api):
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id = _job(sessions)
    other = _job(sessions, number="ГР-0008")
    body = {"kind": "cutting", "group_id": str(group_id), "length_mm": "325", "confirm_state": 102}
    machine.written(_post(admin, RUN, body).json()["id"])
    machine.report(_counter(START + 5, state=102))
    second = _post(admin, RUN, body).json()["id"]
    clock.now += timedelta(seconds=1)
    machine.written(second, fresh=False)
    clock.now += runs.PENDING_WAIT
    assert admin.get(CARD + "/control").status_code == 200  # the successor turns void
    machine.report(_counter(START + 5, state=102))
    sent = _post(admin, RUN, {**body, "group_id": str(other)})
    assert sent.status_code == 200, sent.text
    machine.written(sent.json()["id"])
    machine.report(_counter(START + 8, state=102))  # three pieces of ГР-0008
    choices = _choices(admin)
    assert (choices[("ГР-0007", "325")]["done"], choices[("ГР-0008", "325")]["done"]) == (5, 3)
    plan = admin.get(CARD + "/transfer", params={"group_id": str(group_id), "length_mm": "325"}).json()
    # The next transfer of ГР-0007 is a new run, but its five pieces were cut: it asks only for the rest.
    assert (plan["planned"], plan["done"], plan["quantity"]) == (12, 5, 7)


def _plan(admin, group_id):
    return admin.get(CARD + "/transfer", params={"group_id": str(group_id), "length_mm": "325"}).json()


def test_a_finished_job_is_refused_on_every_path_and_an_interrupted_one_asks_only_the_rest(machines_api):
    """The server, not only the screen, refuses to write a job the machine already cut: «Сделано» and the plan come
    from the same count (machine_runs.cut_by_job). A job closed at 5 of 12 is written again as 7, not 12."""
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id = _job(sessions)
    body = {"kind": "cutting", "group_id": str(group_id), "length_mm": "325", "confirm_state": 102}
    machine.written(_post(admin, RUN, body).json()["id"])
    machine.report(_counter(START + 5, state=102))
    first = admin.get(RUN).json()["run"]["id"]
    assert _post(admin, RUN + "/close", {"run_id": first}).status_code == 200  # interrupted at 5 of 12
    machine.report(_counter(START + 9, state=102))  # four pieces of something else from the pult
    plan = _plan(admin, group_id)
    assert (plan["planned"], plan["done"], plan["quantity"], plan["job"]["total_set"]) == (12, 5, 7, 7)
    resumed = _post(admin, RUN, body)
    assert resumed.status_code == 200, resumed.text
    words = machine.written(resumed.json()["id"])
    assert words["22"] | words["23"] << 16 == START + 9 + 7
    run = admin.get(RUN).json()["run"]
    machine.report(_counter(START + 16, state=107, alarm=5))
    assert _post(admin, RUN + "/close", {"run_id": run["id"]}).status_code == 200
    assert _choices(admin)[("ГР-0007", "325")]["done"] == 12
    plan = _plan(admin, group_id)
    assert (plan["planned"], plan["done"], plan["quantity"]) == (12, 12, 0)
    expected = "По станку уже сделано 12 из 12 — завершите задание"
    for path, extra in ((RUN, {}), (RUN, {"values": {"total_set": "12"}}),
                        (RUN, {"values": {"total_set": "12", "strip_front_mm": "5"}}), (CARD + "/transfer", {})):
        sent = {**body, "confirm_state": 107, **extra}
        if path != RUN:
            sent.pop("kind")
        answer = _post(admin, path, sent)
        assert (answer.status_code, answer.json()["detail"]) == (422, expected), (path, extra, answer.text)
    with sessions() as session:
        assert session.query(commands.MachineWriteRow).filter(commands.MachineWriteRow.purpose == "transfer").count() == 2


def _lost_continuation(sessions, admin, clock, machine, group_id):
    """ГР-0007: 5 pieces cut, its re-send turned void — the run holds the counter start, nothing closes it."""
    body = {"kind": "cutting", "group_id": str(group_id), "length_mm": "325", "confirm_state": 102}
    machine.written(_post(admin, RUN, body).json()["id"])
    machine.report(_counter(START + 5, state=102))
    second = _post(admin, RUN, body).json()["id"]
    clock.now += timedelta(seconds=1)
    machine.written(second, fresh=False)
    clock.now += runs.PENDING_WAIT
    assert admin.get(CARD + "/control").status_code == 200  # the successor turns void
    machine.report(_counter(START + 5, state=102))
    with sessions() as session:
        assert runs.lost_continuation(session.get(commands.MachineWriteRow, UUID(second)))
    assert _choices(admin)[("ГР-0007", "325")]["done"] == 5


def test_new_batch_freezes_a_lost_continuation(machines_api):
    """«Новый тираж» after a lost re-send: pieces cut afterwards from the pult are not the job's."""
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id = _job(sessions)
    _lost_continuation(sessions, admin, clock, machine, group_id)
    reset = admin.post(RUN + "/reset", headers=_csrf(admin), json={"expected_active_run_id": None, "confirm_state": 102})
    assert reset.status_code == 200, reset.text
    machine.written(reset.json()["id"])
    machine.report(_counter(START + 20, state=102))  # 15 pieces of another wire from the pult
    assert _choices(admin)[("ГР-0007", "325")]["done"] == 5
    assert _plan(admin, group_id)["quantity"] == 7


def test_a_total_written_from_the_settings_freezes_a_lost_continuation(machines_api):
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id = _job(sessions)
    _lost_continuation(sessions, admin, clock, machine, group_id)
    sent = _post(admin, CARD + "/write", {"values": {"total_set": "15"}, "confirm_state": 102})
    assert sent.status_code == 200, sent.text
    machine.written(sent.json()["id"])
    machine.report(_counter(START + 20, state=107, alarm=5))
    assert _choices(admin)[("ГР-0007", "325")]["done"] == 5
    assert _plan(admin, group_id)["quantity"] == 7


def test_a_counter_reset_freezes_a_lost_continuation(machines_api):
    """«Обнулить» (or «Новый тираж» with it): the count stays known, the next load does not write the full job."""
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id = _job(sessions)
    _lost_continuation(sessions, admin, clock, machine, group_id)
    TestClient(app).post(NEXT, headers=machine.bridge, json={**AGENT, "runner_version": "1.5.2"})
    reset = admin.post(CARD + "/counters/reset", headers=_csrf(admin),
                       json={"confirm_state": 102, "seen_total": START + 5, "seen_batch": 4})
    assert reset.status_code == 200, reset.text
    machine.report({**_counter(0, state=102), "645": 0})  # the runner zeroed the counters
    assert _choices(admin)[("ГР-0007", "325")]["done"] == 5
    assert _plan(admin, group_id)["quantity"] == 7


# --- 2. batch corrections ---

def _batch(admin, *items):
    return admin.post(BATCH, json={"items": list(items)}, headers=_csrf(admin))


def _csrf(client):
    from tests.identity.test_api_tokens import _csrf as csrf
    return csrf(client)


def _claim(bridge):
    return TestClient(app).post(NEXT, headers=bridge, json=RUNNER).json()["command"]


def test_one_trial_saves_the_strip_offsets_and_queues_the_length_pulse_last(machines_api):
    sessions, clock, admin, ob019, _ = machines_api
    bridge = _bridge(admin)
    assert _report(bridge, registers={**WORDS, **SEEN}).status_code == 200
    length = {"parameter": "length_mm", "case": "machine", "measured": "320", "seen": "325", "seen_correction": "1,00"}
    front = {"parameter": "strip_front_mm", "case": "machine", "measured": "4,6", "seen": "5"}
    back = {"parameter": "strip_back_mm", "case": "machine", "offset": "-0,2", "note": "проба 3 шт"}
    answer = _batch(admin, length, front, back)
    assert answer.status_code == 200, answer.text
    items = answer.json()["items"]
    assert items[0]["command"]["summary"] == "Поправка длины станка: получилось 320,00 мм"
    assert {key: items[0][key] for key in ("offset", "etk", "written", "measured")} == {
        "offset": None, "etk": [], "written": "325,00", "measured": "320,00"}
    assert items[1] == {"offset": "0,40", "etk": [], "written": "5,00", "measured": "4,60"}
    assert items[2] == {"offset": "-0,20", "etk": [], "written": None, "measured": None}
    offsets = _offsets(admin)
    assert (offsets["strip_front_mm"], offsets["strip_back_mm"]) == ("0,40", "-0,20")
    claimed = _claim(bridge)
    assert claimed["kind"] == "length_correction" and claimed["id"] == items[0]["command"]["id"]
    kinds = [kind for kind, _ in _events(sessions, ob019)]
    assert kinds.count("production.machine_offset_set") == 2 and "production.machine_write_queued" in kinds


def test_one_refused_item_saves_nothing_of_the_batch(machines_api):
    sessions, clock, admin, ob019, _ = machines_api
    bridge = _bridge(admin)
    assert _report(bridge, registers={**WORDS, **SEEN}).status_code == 200
    front = {"parameter": "strip_front_mm", "case": "machine", "offset": "0,4"}
    # The card showed another strip value than the machine holds: the single route's 409, nothing saved.
    back = {"parameter": "strip_back_mm", "case": "machine", "offset": "0,3"}
    changed = _batch(admin, back, {"parameter": "strip_front_mm", "case": "machine", "measured": "4,6", "seen": "5,3"})
    assert changed.status_code == 409 and changed.json()["detail"] == machine_writes_api.LIVE_CHANGED
    # The length shown is not the machine's any more: the offset before it is rolled back, no pulse queued.
    stale = _batch(admin, front, {"parameter": "length_mm", "case": "machine", "measured": "320", "seen": "326",
                                  "seen_correction": "1,00"})
    assert stale.status_code == 409 and "Длина на станке изменилась" in stale.json()["detail"]
    invalid = _batch(admin, front, {"parameter": "strip_back_mm", "case": "machine", "measured": "4,605"})
    assert invalid.status_code == 422
    twice = _batch(admin, front, {**front, "offset": "0,5"})
    assert twice.status_code == 422 and twice.json()["detail"] == machine_writes_api.ONE_PER_PARAMETER
    assert admin.post(BATCH, json={"items": []}, headers=_csrf(admin)).status_code == 422
    assert set(_offsets(admin).values()) == {"0,00"}
    assert _claim(bridge) is None
    assert "production.machine_offset_set" not in [kind for kind, _ in _events(sessions, ob019)]
    # No fresh machine data: the measured item is refused as in the single route.
    clock.now += timedelta(seconds=11)
    gone = _batch(admin, back, {"parameter": "strip_front_mm", "case": "machine", "measured": "4,6"})
    assert gone.status_code == 422 and gone.json()["detail"] == machine_writes_api.STALE_LIVE
    assert set(_offsets(admin).values()) == {"0,00"}


def test_a_batch_corrects_the_etk_after_the_machine_and_refuses_a_bad_size_first(machines_api, monkeypatch):
    sessions, clock, admin, ob019, _ = machines_api
    _report(_bridge(admin))
    group_id = _job(sessions)
    card_id = _issued_card(sessions)
    monkeypatch.setattr(machine_writes_api, "_etk_cards", lambda session, group: [card_id])
    front = {"parameter": "strip_front_mm", "case": "machine", "offset": "0,4"}
    both = {"parameter": "strip_back_mm", "case": "both", "offset": "-0,2", "etk_value": "7", "group_id": str(group_id)}
    bad = _batch(admin, front, {**both, "etk_value": "7,005"})
    assert bad.status_code == 422 and set(_offsets(admin).values()) == {"0,00"}
    answer = _batch(admin, front, both)
    assert answer.status_code == 200, answer.text
    first, second = answer.json()["items"]
    assert first["offset"] == "0,40" and first["etk"] == []
    assert second["offset"] == "-0,20" and second["etk"][0]["revision"] == 2


def _one_sided_card(sessions):
    """An issued ETK whose wire is stripped at the front only: its back strip cannot take a setter's size."""
    card_id = _issued_card(sessions)
    with sessions.begin() as session:
        repository = SqlAlchemyTechcardRepository(session)
        card = repository.get(card_id)
        operation = card.document["operations"][0]
        strip = {**operation["fields"]["strip"], "b": False, "lenB": ""}
        repository.save(replace(card, document={"operations": [{**operation, "fields": {**operation["fields"], "strip": strip}}]},
                                updated_at=machine_writes_api_now()))
    return card_id


def test_an_etk_the_cards_cannot_take_is_refused_before_the_machine_offset_in_both_routes(machines_api, monkeypatch):
    """«И станок, и ЭТК» with a bad ETK size or a card that does not strip that side: refused before anything is
    saved — the single route as the batch (it used to save the machine offset first and fail on the ETK after)."""
    sessions, clock, admin, ob019, _ = machines_api
    _report(_bridge(admin))
    group_id = _job(sessions)
    card_id = _one_sided_card(sessions)
    monkeypatch.setattr(machine_writes_api, "_etk_cards", lambda session, group: [card_id])
    both = {"parameter": "strip_back_mm", "case": "both", "offset": "-0,2", "etk_value": "7", "group_id": str(group_id)}
    single = admin.post(CARD + "/correction", json={**both, "etk_value": "7,005"}, headers=_csrf(admin))
    assert single.status_code == 422 and set(_offsets(admin).values()) == {"0,00"}
    side = admin.post(CARD + "/correction", json=both, headers=_csrf(admin))
    assert side.status_code == 409 and "не разделывается" in side.json()["detail"]
    batch = _batch(admin, {"parameter": "strip_front_mm", "case": "machine", "offset": "0,4"}, both)
    assert batch.status_code == 409 and "не разделывается" in batch.json()["detail"]
    assert set(_offsets(admin).values()) == {"0,00"}
    assert "production.machine_offset_set" not in [kind for kind, _ in _events(sessions, ob019)]


def test_a_length_measurement_taken_over_another_plc_correction_is_refused(machines_api):
    """The PLC accumulates its length correction D54: the card sends the D54 it showed with the measurement, and a
    repeat after a lost answer (D54 already changed by the first pulse) is refused instead of correcting twice."""
    sessions, clock, admin, ob019, _ = machines_api
    bridge = _bridge(admin)
    assert _report(bridge, registers={**WORDS, **SEEN}).status_code == 200  # D54 = 1,00
    length = {"parameter": "length_mm", "case": "machine", "measured": "320", "seen": "325"}
    changed = _batch(admin, {**length, "seen_correction": "0,40"})
    assert changed.status_code == 409 and changed.json()["detail"] == commands.LENGTH_CORRECTION_CHANGED
    assert _claim(bridge) is None
    single = admin.post(CARD + "/correction", json={**length, "seen_correction": "0,4"}, headers=_csrf(admin))
    assert single.status_code == 409 and single.json()["detail"] == commands.LENGTH_CORRECTION_CHANGED
    # An old screen that does not send the D54 it showed is refused in machine mode, in both routes.
    for missing in (length, {**length, "seen_correction": ""}):
        old = _batch(admin, missing)
        assert (old.status_code, old.json()["detail"]) == (422, machine_writes_api.STALE_CARD)
        old = admin.post(CARD + "/correction", json=missing, headers=_csrf(admin))
        assert (old.status_code, old.json()["detail"]) == (422, machine_writes_api.STALE_CARD)
    assert _claim(bridge) is None
    same = _batch(admin, {**length, "seen_correction": "1,00"})
    assert same.status_code == 200, same.text
    assert _claim(bridge)["kind"] == "length_correction"


def test_an_unknown_agent_line_is_replaced_only_on_the_ob019_card():
    """ОБ.019 shows the agent's raw line in «Подключение» and the operator a plain text; the ОБ.099 presses have no
    such place and keep the line as it came."""
    from app.modules.production import ob099
    assert rules.agent_error("mbd: unexpected frame 0x83") == rules.AGENT_ERROR_UNKNOWN
    assert rules.agent_error("mbd: unexpected frame 0x83", rules.KIND_OB019) == rules.AGENT_ERROR_UNKNOWN
    assert rules.agent_error("press: unexpected  frame 0x83", ob099.KIND) == "press: unexpected frame 0x83"
    assert rules.agent_error("no reply from PLC", ob099.KIND) == "ПЛК не отвечает"
    assert rules.agent_error("", ob099.KIND) == ""


def test_viewers_cannot_send_a_batch(machines_api):
    from app.shared.http_auth import authenticated_principal
    from tests.identity.test_level_gates import _principal

    _, _, admin, _, _ = machines_api
    _report(_bridge(admin))
    app.dependency_overrides[authenticated_principal] = lambda: _principal("operator", {"production": "view"})
    try:
        assert _batch(admin, {"parameter": "strip_front_mm", "case": "machine", "offset": "0,4"}).status_code == 403
    finally:
        app.dependency_overrides.pop(authenticated_principal, None)
    assert set(_offsets(admin).values()) == {"0,00"}


# --- 3. machine card ---

def test_the_card_keeps_the_raw_agent_error_and_when_the_plc_last_answered(machines_api):
    sessions, clock, admin, ob019, _ = machines_api
    bridge = _bridge(admin)
    assert _report(bridge).status_code == 200
    card = admin.get(f"{LIST}/{ob019}").json()
    assert card["error"] == "" and card["error_raw"] is None
    answered = card["plc_seen_at"]
    assert answered is not None
    clock.now += timedelta(seconds=3)
    raw = "mbd: unexpected  frame 0x83"
    assert TestClient(app).post("/api/production/machines/agent/report", headers=bridge, json={
        "proto": 1, "inventory": "ОБ.019", "machine_id": "guid-108", "pc_name": "PC-TEST", "ip_lan": "192.0.2.8",
        "bridge_version": "1.0.0", "service_version": "mbd 1", "boot": "boot-1", "seq": 2, "link": "no_plc",
        "error": raw, "registers": {}}).status_code == 200
    card = admin.get(f"{LIST}/{ob019}").json()
    assert card["error"] == rules.AGENT_ERROR_UNKNOWN  # the operator never reads the agent's own line
    assert card["error_raw"] == "mbd: unexpected frame 0x83"
    assert card["plc_seen_at"] == answered  # a report without words: the PLC did not answer since
    window = admin.get(f"{LIST}/card/ОБ.019").json()
    assert window["connection"]["error_raw"] == "mbd: unexpected frame 0x83"
