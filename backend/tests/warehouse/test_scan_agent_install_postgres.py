"""Opt-in real PostgreSQL races of the agent install; isolated schema in loopback erp_stock_test only."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
import os
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

from app.modules.identity.infrastructure import IdentityApiTokenRow, IdentityUserRow
from app.modules.warehouse.devices import VnaBindingRow
from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseUnitOfWork
from app.modules.warehouse.scan_agents import (
    InstallRefused, ScanAgentInstallRow, ScanAgentRow, agent_list, issue_install, redeem_install,
)
from app.modules.warehouse.scan_jobs import AgentMachineRefused, AgentTokenRow, enroll_agent
from app.shared.persistence import Base
from app.workflows.scan_agent_install import renew_agent_key

NOW = datetime(2026, 12, 23, 8, tzinfo=UTC)


@pytest.fixture
def sessions():
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (agent install races not verified)")
    url = make_url(raw)
    if url.host not in {"localhost", "127.0.0.1", "::1"} or url.database != "erp_stock_test" or url.query:
        pytest.fail("Agent install tests require PostgreSQL on loopback, database erp_stock_test, no URL options")
    url = url.set(drivername="postgresql+psycopg")
    schema = f"erp_agents_{uuid4().hex}"
    options = "-cstatement_timeout=15000 -clock_timeout=10000 -cidle_in_transaction_session_timeout=30000"
    admin = create_engine(url, poolclass=NullPool, connect_args={"connect_timeout": 5, "options": options})
    engine = create_engine(url, poolclass=NullPool,
                           connect_args={"connect_timeout": 5, "options": f"{options} -csearch_path={schema}"})
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    try:
        Base.metadata.create_all(engine, tables=[row.__table__ for row in (
            IdentityUserRow, IdentityApiTokenRow, ScanAgentRow, ScanAgentInstallRow, AgentTokenRow, VnaBindingRow)])
        yield sessionmaker(bind=engine, expire_on_commit=False)
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def _race(*jobs):
    start = Barrier(len(jobs))

    def run(job):
        start.wait()
        try:
            return job()
        except (InstallRefused, AgentMachineRefused) as refusal:
            return refusal

    with ThreadPoolExecutor(len(jobs)) as pool:
        return list(pool.map(run, jobs))


def _token(sessions):
    token_id = uuid4()
    with sessions.begin() as session:
        session.add(IdentityApiTokenRow(id=token_id, name="Агент ПК", token_hash=uuid4().hex, scopes=[], created_at=NOW,
                                        expires_at=NOW + timedelta(days=90)))
    return token_id


def _redeemed(sessions, machine):
    secret, _ = issue_install(SqlAlchemyWarehouseUnitOfWork(sessions), created_by=uuid4(), created_by_name="Кладовщик",
                              pc_name="PC", now=NOW)
    return redeem_install(SqlAlchemyWarehouseUnitOfWork(sessions), secret, machine, "PC", NOW)


def test_one_command_repeated_at_once_gives_one_key(sessions):
    """The same machine asks twice at the same moment: one key is bound, the other request is told to ask again."""
    from sqlalchemy import update
    from sqlalchemy.exc import IntegrityError

    from app.modules.warehouse.scan_jobs import InstallAlreadySpent, key_of_install

    install, tokens = _redeemed(sessions, "m-1"), [_token(sessions), _token(sessions)]

    def give(token_id):
        def arm(session):
            session.execute(update(IdentityApiTokenRow).where(IdentityApiTokenRow.id == token_id).values(token_hash="a" * 64))
        try:
            return enroll_agent(SqlAlchemyWarehouseUnitOfWork(sessions), token_id, "m-1", lambda _id: None,
                                install_id=install.id, may_replace=True, arm=arm)
        except (InstallAlreadySpent, IntegrityError) as spent:
            return spent

    answers = _race(*[lambda token=token: give(token) for token in tokens])
    assert answers.count(None) == 1 and isinstance(next(answer for answer in answers if answer), InstallAlreadySpent)
    winner = tokens[answers.index(None)]
    assert key_of_install(SqlAlchemyWarehouseUnitOfWork(sessions), winner, "m-1") == (winner, True)
    with sessions() as session:
        assert [row.id for row in session.query(IdentityApiTokenRow).filter_by(token_hash="a" * 64)] == [winner]
        assert session.query(AgentTokenRow).count() == 1


def test_one_command_pressed_twice_at_once_is_spent_once(sessions):
    secret, _ = issue_install(SqlAlchemyWarehouseUnitOfWork(sessions), created_by=uuid4(), created_by_name="Кладовщик",
                              pc_name="PC", now=NOW)
    answers = _race(*[lambda machine=machine: redeem_install(SqlAlchemyWarehouseUnitOfWork(sessions), secret, machine, "PC", NOW)
                      for machine in ("m-1", "m-2")])
    assert sum(isinstance(answer, InstallRefused) for answer in answers) == 1


def test_two_installs_of_one_new_pc_leave_the_first_key_and_refuse_the_second(sessions):
    tokens = [_token(sessions), _token(sessions)]
    installs = [_redeemed(sessions, "m-1"), _redeemed(sessions, "m-1")]
    revoked = []
    answers = _race(*[lambda pair=pair: enroll_agent(
        SqlAlchemyWarehouseUnitOfWork(sessions), pair[0], "m-1", revoked.append, install_id=pair[1].id, may_replace=False)
        for pair in zip(tokens, installs)])
    assert sum(isinstance(answer, AgentMachineRefused) for answer in answers) == 1 and revoked == []
    winner = tokens[answers.index(None)]
    with sessions.begin() as session:
        assert [(row.token_id, row.retired) for row in session.query(AgentTokenRow)] == [(winner, False)]
        assert session.get(ScanAgentInstallRow, winner) is not None
        session.add(ScanAgentRow(machine_id="m-1", pc_name="PC", legacy=False, first_seen=NOW, last_seen=NOW))
    assert [pc.old_key for pc in agent_list(SqlAlchemyWarehouseUnitOfWork(sessions), now=NOW)] == [False]

    later = NOW + timedelta(days=2)
    renew_agent_key(SqlAlchemyWarehouseUnitOfWork(sessions), winner, later)
    with sessions() as session:
        assert session.get(IdentityApiTokenRow, winner).expires_at == later + timedelta(days=90)
        other = next(token for token in tokens if token != winner)
        assert session.get(IdentityApiTokenRow, other).expires_at == NOW + timedelta(days=90)
