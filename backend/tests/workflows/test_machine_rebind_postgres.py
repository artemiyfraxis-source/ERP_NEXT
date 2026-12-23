"""Opt-in real PostgreSQL races of `machines_admin rebind`; isolated schema in loopback erp_stock_test only (CI job
migrations-pg — in its pytest list in check.yml).

  * two overlapping `rebind`s of one machine: the second waits for the first and is refused, one journal line;
  * two machines and one new token: the second is refused by UNIQUE;
  * a snapshot of the old agent on its way while `rebind` commits: refused, not kept, the binding stays with the new token."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
import os
import threading
import time
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

from app.modules.identity.infrastructure import IdentityApiTokenRow, IdentityUserRow
from app.modules.production import machine_writes as commands
from app.modules.production import machines as rules
from app.modules.references.infrastructure import EquipmentMachineRow, EquipmentModelRow, EquipmentUnitRow
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow, create_schema
from app.workflows import machines_admin

NOW = datetime(2026, 12, 23, 9, tzinfo=UTC)
USER = uuid4()
ACTOR = Actor(id=USER, name="Админ", department="ИТ")
HELD = 0.6


@pytest.fixture
def sessions():
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (machine token swap races not verified on PostgreSQL)")
    url = make_url(raw)
    if url.drivername not in {"postgresql", "postgresql+psycopg"} or url.host not in {"localhost", "127.0.0.1", "::1"} \
            or url.database != "erp_stock_test" or url.query:
        pytest.fail("Token swap race tests require PostgreSQL on loopback, database erp_stock_test, no URL options")
    url = url.set(drivername="postgresql+psycopg")
    schema = f"erp_rebind_{uuid4().hex}"
    options = {"connect_timeout": 5, "hostaddr": "::1" if url.host == "::1" else "127.0.0.1",
               "options": "-cstatement_timeout=15000 -clock_timeout=10000 -cidle_in_transaction_session_timeout=30000"}
    admin = create_engine(url, poolclass=NullPool, connect_args=options)
    engine = create_engine(url, poolclass=NullPool, isolation_level="READ COMMITTED",
                           connect_args={**options, "options": options["options"] + f" -csearch_path={schema}"})
    created = False
    try:
        with admin.begin() as connection:
            connection.execute(CreateSchema(schema))
        created = True
        create_schema(engine)
        yield sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    finally:
        engine.dispose()
        if created:
            with admin.begin() as connection:
                connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


@pytest.fixture
def shop(sessions):
    """ОБ.019 and ОБ.099.1 bound to «А» and «П»; free tokens «Б» and «В»; one command of ОБ.019 with a cutting run."""
    tokens = {name: uuid4() for name in "АБВП"}
    units = {"ОБ.019": uuid4(), "ОБ.099.1": uuid4()}
    with sessions.begin() as session:
        session.add(IdentityUserRow(id=USER, login="admin", email="a@example.test", name="Админ", department="ИТ", role="admin",
                                    active=True))
        session.flush()
        session.add_all([IdentityApiTokenRow(id=token, name=name, token_hash=uuid4().hex * 2, scopes=[rules.SCOPE], created_by=USER,
                                             created_at=NOW, expires_at=NOW + timedelta(days=9)) for name, token in tokens.items()])
        for inventory, unit in units.items():
            model = EquipmentModelRow(id=uuid4())
            session.add(model)
            session.flush()
            session.add(EquipmentMachineRow(id=unit, tab="ob", equipment_model_id=model.id, display_text=inventory,
                                            normalized_search="", source_sheet="", sort_key="", fields={"Инв. номер": inventory}))
            session.flush()
            session.add(EquipmentUnitRow(id=unit, catalog="ob", model_id=model.id, ob_id=unit))
        session.flush()
        for inventory, token in (("ОБ.019", "А"), ("ОБ.099.1", "П")):
            assert _report(session, units[inventory], inventory, tokens[token], 1)[1] is True
        session.add(commands.MachineWriteRow(
            id=uuid4(), equipment_id=units["ОБ.019"], purpose="transfer", status="done", payload={"run": {"kind": "cutting"}},
            summary="прогон", created_by=USER, created_by_name="Админ", created_at=NOW - timedelta(hours=1),
            taken_at=NOW - timedelta(hours=1), finished_at=NOW - timedelta(hours=1), readback={}, error=""))
    return tokens, units


def _report(session, unit, inventory, token, seq):
    return rules.report(session, equipment_id=unit, inventory=inventory, token_id=token, now=NOW,
                        info=rules.BridgeInfo(machine_id="pc", bridge_version=str(seq)),
                        snapshot=rules.Snapshot(boot="b", seq=seq, link_state="ok", registers={}))


def _overlapping(sessions, first, second):
    """`first` holds its transaction open a moment after its work; `second` starts meanwhile. → both outcomes."""
    held = threading.Event()

    def leading():
        with sessions.begin() as session:
            first(session)
            held.set()
            time.sleep(HELD)
        return "done"

    def following():
        assert held.wait(5)
        started = time.monotonic()
        try:
            with sessions.begin() as session:
                second(session)
            return "done", time.monotonic() - started
        except (rules.MachineRebindRefused, rules.MachineRefused) as error:
            return error, time.monotonic() - started

    with ThreadPoolExecutor(2) as pool:
        one, two = pool.submit(leading), pool.submit(following)
        return one.result(20), *two.result(20)


def _binding(sessions, unit):
    with sessions() as session:
        return (session.get(rules.MachineLinkRow, unit).token_id,
                session.scalar(select(func.count()).select_from(AuditEventRow).where(AuditEventRow.event_type == rules.REBOUND)),
                session.scalar(select(func.count()).select_from(commands.MachineWriteRow)))


def _swap(inventory, token):
    return lambda session: machines_admin.rebind(session, inventory, token, ACTOR, NOW)


@pytest.mark.parametrize("winner,loser", [("Б", "В"), ("В", "Б")])
def test_of_two_overlapping_swaps_one_wins(sessions, shop, winner, loser):
    tokens, units = shop
    first, second, waited = _overlapping(sessions, _swap("ОБ.019", winner), _swap("ОБ.019", loser))
    assert first == "done" and isinstance(second, rules.MachineRebindRefused) and "другая команда" in str(second)
    assert waited > HELD / 2  # it did wait for the first one
    assert _binding(sessions, units["ОБ.019"]) == (tokens[winner], 1, 1)  # and the run of the machine is still there


def test_one_token_goes_to_one_of_two_machines(sessions, shop):
    tokens, units = shop
    first, second, _waited = _overlapping(sessions, _swap("ОБ.019", "Б"), _swap("ОБ.099.1", "Б"))
    assert first == "done" and isinstance(second, rules.MachineRebindRefused) and "другому станку" in str(second)
    assert _binding(sessions, units["ОБ.019"])[:2] == (tokens["Б"], 1)
    assert _binding(sessions, units["ОБ.099.1"])[0] == tokens["П"]


def test_a_snapshot_of_the_old_agent_during_the_swap_is_refused(sessions, shop):
    tokens, units = shop
    unit = units["ОБ.019"]
    first, second, waited = _overlapping(
        sessions, _swap("ОБ.019", "Б"), lambda session: _report(session, unit, "ОБ.019", tokens["А"], 2))
    assert first == "done" and isinstance(second, rules.MachineTokenReplaced) and waited > HELD / 2
    assert _binding(sessions, unit) == (tokens["Б"], 1, 1)
    with sessions.begin() as session:
        assert session.get(rules.MachineSnapshotRow, unit).seq == 1
        with pytest.raises(rules.MachineTokenReplaced):
            _report(session, unit, "ОБ.019", tokens["А"], 3)
    with sessions.begin() as session:
        assert _report(session, unit, "ОБ.019", tokens["Б"], 4)[1:] == (False, True)


def test_a_release_erases_the_commands_and_the_old_token_still_does_not_bind(sessions, shop):
    """The cascade is PostgreSQL's (SQLite tests do not enforce it): what `rebind` keeps, `release` takes."""
    tokens, units = shop
    with sessions.begin() as session:
        _swap("ОБ.019", "Б")(session)
    with sessions.begin() as session:
        assert rules.release(session, "ОБ.019")
    with sessions.begin() as session:
        assert session.scalar(text("SELECT count(*) FROM production_machine_writes")) == 0
        with pytest.raises(rules.MachineTokenReplaced):
            _report(session, units["ОБ.019"], "ОБ.019", tokens["А"], 5)
