"""`machines_admin rebind`: a machine gets a new token and keeps everything it recorded; the token it had is refused like
a revoked one and does not bind again. Two overlapping calls — test_machine_rebind_postgres.py."""

import sys
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import app
from app.modules.production import machine_control
from app.modules.production import machine_writes as commands
from app.modules.production import machines as rules
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow
from app.workflows import machines_admin
from app.workflows.goods_item_correction_cli import Usage
from app.workflows.machine_channel import SIGNED_ONLY_ENV
from tests.identity.test_api_tokens import ADMIN_ID, _bearer, _csrf, _issue, tokens_api  # noqa: F401
from tests.workflows.test_machine_channel import EVENTS, Agent
from tests.workflows.test_machine_runs_api import RUN, START, Machine, _counter, _job, _post
from tests.workflows.test_machine_writes_api import AGENT, CARD, NEXT
from tests.workflows.test_machines_api import LIST, _report, _unit, machines_api  # noqa: F401

ADMIN = Actor(id=ADMIN_ID, name="Admin", department="ИТ")
INVALID = {"detail": "Токен API недействителен"}


def _new(admin, name="Мост 2", scopes=("machine:report",)):
    return _issue(admin, scopes=scopes, name=name, days=365)


def _rebind(sessions, clock, token, inventory="ОБ.019"):
    with sessions.begin() as session:
        return machines_admin.rebind(session, inventory, token, ADMIN, clock())


def _result_of(bearer, command):
    return TestClient(app).post(f"{NEXT.rsplit('/', 1)[0]}/{command}/result", headers=bearer, json={**AGENT, "ok": True})


def _kept(sessions, equipment_id):
    """Everything of the machine that `release` would take with the binding."""
    with sessions() as session:
        link = session.get(rules.MachineLinkRow, equipment_id)
        snapshot = session.get(rules.MachineSnapshotRow, equipment_id)
        rows = session.scalars(select(commands.MachineWriteRow).order_by(commands.MachineWriteRow.id)).all()
        return [(link.machine_id, link.bound_at, link.pc_name), (snapshot.boot, snapshot.seq, snapshot.registers),
                [(row.id, row.status, row.payload, row.readback, row.error) for row in rows]]


def test_the_runs_are_handed_in_the_same_before_and_after_a_new_token(machines_api):
    sessions, clock, admin, ob019, _ = machines_api
    machine = Machine(admin, clock)
    group_id = _job(sessions)
    body = {"kind": "cutting", "group_id": str(group_id), "length_mm": "325"}
    first = _post(admin, RUN, body).json()["id"]
    machine.written(first)
    machine.report(_counter(START + 5, state=107, alarm=5))
    assert _post(admin, RUN + "/close", {"run_id": first}).status_code == 200  # cut, closed, not handed in
    second = _post(admin, RUN, body).json()["id"]
    machine.written(second)
    machine.report(_counter(START + 7, state=103))  # and a job open on the machine
    _new(admin, "Рано")
    with pytest.raises(rules.MachineRebindRefused, match="станок в работе — дождитесь конца цикла"):
        _rebind(sessions, clock, "Рано")
    machine.report(_counter(START + 7, state=102))  # it stands, the job is still open
    hand_in = f"/api/production/machines/runs/cutting/{group_id}"
    before, kept, run = admin.get(hand_in).json(), _kept(sessions, ob019), admin.get(RUN).json()["run"]
    assert [item["count"] for item in before["runs"]] == [5] and run["done"] == 2 and run["stage"] not in ("closed", "finished")

    new = _new(admin)
    said = _rebind(sessions, clock, "Мост 2")
    assert "ОБ.019" in said and new["token"] not in said
    assert "«Стоп» с карточки не проходит" in said
    assert admin.get(hand_in).json() == before and _kept(sessions, ob019) == kept

    # The same PC with the new token goes on with the same job; a new start of the agent is a new boot.
    machine.bridge, machine.seq = _bearer(new["token"]), 0
    machine.report(_counter(START + 12, state=107, alarm=5), boot="boot-2")
    run = admin.get(RUN).json()["run"]
    assert (run["id"], run["stage"], run["done"]) == (second, "finished", 7)
    assert _post(admin, RUN + "/close", {"run_id": second}).status_code == 200
    assert [item["count"] for item in admin.get(hand_in).json()["runs"]] == [12]


def test_the_old_token_is_refused_like_a_revoked_one_and_never_binds_again(machines_api, monkeypatch):
    sessions, clock, admin, ob019, _ = machines_api
    old_token = _new(admin, "Мост 1")
    old = _bearer(old_token["token"])
    assert _report(old).status_code == 200
    new = _new(admin)
    _rebind(sessions, clock, new["id"])
    signed = Agent(old_token["token"], clock)

    def refused_everywhere():
        for answer in (_report(old, seq=9), TestClient(app).post(NEXT, headers=old, json=AGENT), _result_of(old, uuid4())):
            assert (answer.status_code, answer.json(), answer.headers["www-authenticate"]) == (401, INVALID, "Bearer")
        for answer in (signed.report(seq=9), signed.post(NEXT, AGENT),
                       signed.post(f"{NEXT.rsplit('/', 1)[0]}/{uuid4()}/result", {**AGENT, "ok": True})):
            assert (answer.status_code, answer.json(), answer.signed) == (401, INVALID, True)

    refused_everywhere()
    monkeypatch.setenv(SIGNED_ONLY_ENV, "ОБ.019")
    refused_everywhere()
    monkeypatch.delenv(SIGNED_ONLY_ENV)
    with sessions() as session:
        link = session.get(rules.MachineLinkRow, ob019)
        assert (str(link.token_id), session.get(rules.MachineSnapshotRow, ob019).seq) == (new["id"], 1)
    # Even when the machine is released later the old agent does not take it back; the new token does.
    with sessions.begin() as session:
        assert rules.release(session, "ОБ.019")
    refused_everywhere()
    with sessions() as session:
        assert session.get(rules.MachineLinkRow, ob019) is None
    assert _report(_bearer(new["token"])).json()["bound"] is True
    # The same words as for a token revoked in «Доступы».
    revoked = _new(admin, "Отозванный")
    assert admin.post(f"/api/auth/api-tokens/{revoked['id']}/revoke", headers=_csrf(admin)).status_code == 200
    answer = _report(_bearer(revoked["token"]))
    assert (answer.status_code, answer.json(), answer.headers["www-authenticate"]) == (401, INVALID, "Bearer")
    # A token no `rebind` ever touched is told what it was told before.
    assert "не привязан" in _report(_bearer(_new(admin, "Чужой")["token"])).json()["detail"]
    # The way back: only by `rebind`.
    _rebind(sessions, _later(clock), old_token["id"])
    assert _report(old, seq=20).status_code == 200
    assert _report(_bearer(new["token"]), seq=21).status_code == 401


def _later(clock):
    clock.now += timedelta(seconds=1)
    return clock


def test_a_machine_that_works_keeps_its_agent_and_a_silent_one_does_not_hold_the_token(machines_api):
    sessions, clock, admin, ob019, _ = machines_api
    old = _new(admin, "Мост 1")
    _new(admin)
    for seq, state in enumerate(sorted(machine_control.IN_CYCLE), 1):
        assert _report(_bearer(old["token"]), seq=seq, registers={"766": state}).status_code == 200
        with pytest.raises(rules.MachineRebindRefused, match="станок в работе"):
            _rebind(sessions, clock, "Мост 2")
    with sessions() as session:
        assert str(session.get(rules.MachineLinkRow, ob019).token_id) == old["id"]
    clock.now += rules.STALE_AFTER + timedelta(seconds=1)  # the agent is gone: «Стоп» has no way to it already
    _rebind(sessions, clock, "Мост 2")


def test_the_press_events_answer_the_old_token_the_same_bound_or_released(machines_api):
    sessions, clock, admin, _ob019, _ = machines_api
    with sessions.begin() as session:
        _unit(session, "ОБ.099.1", "Пресс")
    old, new = _new(admin, "Пресс 1"), _new(admin, "Пресс 2")
    signed = Agent(old["token"], clock)
    events = {"proto": 1, "inventory": "ОБ.099.1", "machine_id": "guid-108"}
    send = lambda token: TestClient(app).post(EVENTS, headers=_bearer(token["token"]), json=events)  # noqa: E731
    assert send(old).status_code == 409  # never bound, never replaced: a snapshot first
    assert _report(_bearer(old["token"]), inventory="ОБ.099.1", registers={}).status_code == 200
    assert send(old).status_code == 200
    _rebind(sessions, clock, "Пресс 2", inventory="ОБ.099.1")
    assert send(new).status_code == 200
    for released in (False, True):
        if released:
            with sessions.begin() as session:
                assert rules.release(session, "ОБ.099.1")
            assert send(new).status_code == 409
        answer = send(old)
        assert (answer.status_code, answer.json(), answer.headers["www-authenticate"]) == (401, INVALID, "Bearer")
        answer = signed.post(EVENTS, events)
        assert (answer.status_code, answer.json(), answer.signed) == (401, INVALID, True)


def test_the_token_goes_there_and_back_as_often_as_needed(machines_api):
    sessions, clock, admin, ob019, _ = machines_api
    tokens = {name: _new(admin, name) for name in "АБ"}
    assert _report(_bearer(tokens["А"]["token"])).status_code == 200
    for seq, (now, before) in enumerate((("Б", "А"), ("А", "Б"), ("Б", "А")), 2):
        _rebind(sessions, _later(clock), now)
        assert _report(_bearer(tokens[before]["token"]), seq=50 + seq).status_code == 401
        assert _report(_bearer(tokens[now]["token"]), seq=seq).json() == {"ok": True, "accepted": True, "bound": False}
    with sessions() as session:
        assert str(session.get(rules.MachineLinkRow, ob019).token_id) == tokens["Б"]["id"]
        journal = session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == rules.REBOUND)
                                  .order_by(AuditEventRow.occurred_at)).all()
    ids = {item["id"]: name for name, item in tokens.items()}
    assert [ids[row.details["old_token_id"]] + ids[row.details["new_token_id"]] for row in journal] == ["АБ", "БА", "АБ"]


def test_the_new_token_serves_only_this_machine_on_this_pc(machines_api):
    sessions, clock, admin, _ob019, _ = machines_api
    with sessions.begin() as session:
        _unit(session, "ОБ.099.1", "Пресс")
    assert _report(_bearer(_new(admin, "Мост 1")["token"])).status_code == 200
    new = _new(admin)
    _rebind(sessions, clock, "Мост 2")
    bearer = _bearer(new["token"])
    assert _report(bearer, inventory="ОБ.099.1", registers={}).status_code == 403
    assert _report(bearer, machine="guid-other", seq=2).status_code == 403
    assert _report(bearer, seq=2).json() == {"ok": True, "accepted": True, "bound": False}


def test_the_journal_names_who_when_and_both_token_ids_never_the_tokens(machines_api):
    sessions, clock, admin, ob019, _ = machines_api
    old, new = _new(admin, "Мост 1"), _new(admin)
    assert _report(_bearer(old["token"])).status_code == 200
    _rebind(sessions, clock, "Мост 2")
    with sessions() as session:
        [event] = session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == rules.REBOUND))
        assert (event.aggregate_id, event.actor_id, event.actor_name) == (ob019, ADMIN_ID, "Admin")
        assert (event.details["old_token_id"], event.details["new_token_id"], event.details["inventory"]) == \
            (old["id"], new["id"], "ОБ.019")
        assert "erp_" not in str(event.details)
    texts = [item["text"] for item in admin.get(CARD).json()["journal"]]
    assert "Токен агента заменён: «Мост 1» → «Мост 2», записи станка сохранены" in texts


def test_what_cannot_be_rebound_changes_nothing(machines_api):
    sessions, clock, admin, ob019, _ = machines_api
    with sessions.begin() as session:
        _unit(session, "ОБ.099.1", "Пресс")
    old, press = _new(admin, "Мост 1"), _new(admin, "Пресс 1")
    _new(admin)
    with pytest.raises(rules.MachineRebindRefused, match="привязки нет"):
        _rebind(sessions, clock, "Мост 2")
    assert _report(_bearer(old["token"])).status_code == 200
    assert _report(_bearer(press["token"]), inventory="ОБ.099.1", registers={}).status_code == 200
    _new(admin, "Печать", scopes=("labels:print",))
    _new(admin, "Двойник"), _new(admin, "Двойник")
    revoked = _new(admin, "Отозванный")
    admin.post(f"/api/auth/api-tokens/{revoked['id']}/revoke", headers=_csrf(admin))
    for token, error, words in (
            ("Мост 1", rules.MachineRebindRefused, "уже привязан к этому"), ("Пресс 1", rules.MachineRebindRefused, "другому станку"),
            ("Печать", Usage, "нет действующего"), ("Отозванный", Usage, "нет действующего"), ("Нет такого", Usage, "нет действующего"),
            ("Двойник", Usage, "укажите id"), (old["token"], Usage, "не сам токен")):
        with pytest.raises(error, match=words) as caught:
            _rebind(sessions, clock, token)
        assert old["token"] not in str(caught.value)
    # A command the old agent holds: its answer would be refused, so the token waits.
    queued = admin.post(CARD + "/write", json={"values": {"length_mm": "400"}, "confirm_state": 102}, headers=_csrf(admin))
    assert queued.status_code == 200
    assert TestClient(app).post(NEXT, headers=_bearer(old["token"]), json=AGENT).json()["command"]["id"] == queued.json()["id"]
    with pytest.raises(rules.MachineRebindRefused, match="ещё не ответил"):
        _rebind(sessions, clock, "Мост 2")
    with sessions() as session:
        assert str(session.get(rules.MachineLinkRow, ob019).token_id) == old["id"]
        assert not session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == rules.REBOUND)).all()
    # The wait counts from the moment it was taken, not queued: a late take has its whole time for the answer.
    with sessions.begin() as session:
        session.get(commands.MachineWriteRow, UUID(queued.json()["id"])).taken_at = clock() + timedelta(seconds=5)
    clock.now += machines_admin.ANSWERED_WITHIN + timedelta(seconds=4)
    with pytest.raises(rules.MachineRebindRefused, match="ещё не ответил"):
        _rebind(sessions, clock, "Мост 2")
    clock.now += timedelta(seconds=2)  # no answer came: the command is lost anyway
    _rebind(sessions, clock, "Мост 2")


def test_a_snapshot_checked_before_the_swap_is_not_kept_after_it(machines_api, monkeypatch):
    """The old agent's report read the binding, then `rebind` won: the report is refused and its snapshot dropped."""
    sessions, clock, admin, ob019, _ = machines_api
    old, new = _new(admin, "Мост 1"), _new(admin)
    assert _report(_bearer(old["token"])).status_code == 200
    checked = rules._clean

    def between(value, limit):
        if limit == 500:  # the error line: after the binding was checked, before the snapshot is stored
            current = SESSION[0]
            current.connection().exec_driver_sql("UPDATE production_machine_links SET token_id = ?", (UUID(new["id"]).hex,))
            current.add(AuditEventRow(id=uuid4(), aggregate_id=ob019, event_type=rules.REBOUND, actor_id=ADMIN_ID, actor_name="A",
                                      actor_department="", occurred_at=clock(), details={
                                          "old_token_id": old["id"], "new_token_id": new["id"]}))
        return checked(value, limit)

    SESSION, original = [], rules.report

    def spy(session, **kwargs):
        SESSION.append(session)
        return original(session, **kwargs)

    monkeypatch.setattr(rules, "report", spy)
    monkeypatch.setattr(rules, "_clean", between)
    assert _report(_bearer(old["token"]), seq=2).status_code == 401
    with sessions() as session:
        assert session.get(rules.MachineSnapshotRow, ob019).seq == 1


def test_the_command_line(machines_api, monkeypatch, capsys):
    sessions, _clock, admin, ob019, _ = machines_api
    old, new = _new(admin, "Мост 1"), _new(admin)
    assert _report(_bearer(old["token"])).status_code == 200
    engine = sessions.kw["bind"]
    monkeypatch.setenv("ERP_DATABASE_URL", "sqlite://")
    monkeypatch.setattr(machines_admin, "build_engine", lambda _url: engine)
    monkeypatch.setattr(engine, "dispose", lambda *args, **kwargs: None)

    def run(*args):
        monkeypatch.setattr(sys, "argv", ["machines_admin", *args])
        try:
            machines_admin.main()
        except SystemExit as error:
            return error.code
        return 0

    assert run("rebind", "ОБ.019", "--token", "Мост 2", "--actor", "нет такого") == 2
    assert run("rebind", "ОБ.019", "--token", "Мост 3", "--actor", "admin") == 2
    assert run("rebind", "об.019", "--token", "Мост 2", "--actor", "admin") == 0
    out = capsys.readouterr()
    assert old["id"] in out.out and "erp_" not in out.out + out.err and "сотрудник не найден" in out.err
    with sessions() as session:
        assert str(session.get(rules.MachineLinkRow, ob019).token_id) == new["id"]
    assert run("--help") == 0
    help_text = " ".join(capsys.readouterr().out.split())
    assert "ERASES" in help_text and "cutting runs" in help_text and "rebind" in help_text
    assert admin.get(f"{LIST}/{ob019}").status_code == 200
