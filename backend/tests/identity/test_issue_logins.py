"""Short logins and passwords for everybody (owner 01.10.2026: «давай на логины перейдём… список логинов и паролей»)."""

import csv
from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.modules.identity.application import (
    LOGIN_FAIL_LIMIT,
    AuthenticationError,
    AuthenticationRateLimited,
    login,
    login_with_pin,
    resolve_session,
)
from app.modules.identity.domain import ADMIN_MODE_EMAIL, IdentityUser, hash_password, hash_pin
from app.modules.identity.infrastructure import (
    IdentityLoginThrottleRow,
    IdentitySessionRow,
    IdentityUserRow,
    SqlAlchemyIdentityUnitOfWork,
    provision_user,
)
from app.modules.identity.issue_logins import issue, short_login, translit
from app.shared.persistence import AuditEventRow, create_schema

NOW = datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def sessions():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    create_schema(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def add(sessions, name: str, email: str, role: str = "staff") -> None:
    with sessions() as session:
        user = IdentityUser(id=uuid4(), login=email, email=email, name=name, department="Цех", role=role, site=None, active=True)
        provision_user(session, user, hash_password("старый-пароль-xx"))
        session.commit()


def test_translit_and_clashes():
    assert translit("Щукина") == "shchukina"
    assert translit("Васильев") == "vasilev"
    taken = {"ivanov"}
    assert short_login("Иванов Пётр", taken) == "ivanovp"
    taken |= {"ivanovp"}
    assert short_login("Иванов Павел", taken) == "ivanovp2"


def test_issues_short_logins_and_passwords_that_sign_in(sessions, tmp_path):
    add(sessions, "Безменов Никита", "bezmenov.nikita@fraxis.local")
    add(sessions, "Васильев Артемий", "artemiyfraxis@gmail.com", role="admin")
    with sessions() as session:
        rows = issue(session, reset=False)
        session.commit()
    by_name = {row["ФИО"]: row for row in rows}
    assert by_name["Безменов Никита"]["Логин"] == "bezmenov"
    assert by_name["Васильев Артемий"]["Логин"] == "vasilev"
    password = by_name["Безменов Никита"]["Пароль"]
    assert len(password) == 10

    uow = SqlAlchemyIdentityUnitOfWork(sessions)
    assert login("bezmenov", password, NOW, uow, client_key="t").principal.email == "bezmenov.nikita@fraxis.local"
    # The e-mail still works as a login.
    assert login("bezmenov.nikita@fraxis.local", password, NOW, SqlAlchemyIdentityUnitOfWork(sessions), client_key="t2")

    # A second run keeps logins, passwords and open sessions; --reset changes only the passwords and ends the sessions.
    signed_in = login("bezmenov", password, NOW, SqlAlchemyIdentityUnitOfWork(sessions), client_key="t").session_token
    with sessions() as session:
        again = issue(session, reset=False)
        session.commit()
    assert {row["Пароль"] for row in again} == {"(прежний)"}
    assert resolve_session(signed_in, NOW, SqlAlchemyIdentityUnitOfWork(sessions)) is not None
    with sessions() as session:
        reset = issue(session, reset=True)
        session.commit()
    assert resolve_session(signed_in, NOW, SqlAlchemyIdentityUnitOfWork(sessions)) is None
    assert [row["Логин"] for row in reset] == [row["Логин"] for row in rows]
    assert all(row["Пароль"] != "(прежний)" for row in reset)


def test_the_list_opens_with_cyrillic(sessions, tmp_path, monkeypatch):
    from app.modules.identity import issue_logins

    add(sessions, "Безменов Никита", "bezmenov.nikita@fraxis.local")
    engine = sessions.kw["bind"]
    monkeypatch.setattr(issue_logins, "build_engine", lambda url: engine)
    monkeypatch.setattr(engine, "dispose", lambda: None)
    monkeypatch.setenv("ERP_DATABASE_URL", "sqlite://")
    out = tmp_path / "logins.csv"
    monkeypatch.setattr("sys.argv", ["issue_logins", "--out", str(out)])
    issue_logins.main()
    raw = out.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM: Excel and Notepad show Cyrillic as is
    rows = list(csv.DictReader(out.open(encoding="utf-8-sig"), delimiter=";"))
    assert rows[0]["ФИО"] == "Безменов Никита" and rows[0]["Логин"] == "bezmenov"


def test_a_run_without_new_logins_keeps_the_list(sessions, tmp_path, monkeypatch):
    """update.sh runs the command after every deploy: the list with real passwords must survive."""
    from app.modules.identity import issue_logins

    add(sessions, "Безменов Никита", "bezmenov.nikita@fraxis.local")
    engine = sessions.kw["bind"]
    monkeypatch.setattr(issue_logins, "build_engine", lambda url: engine)
    monkeypatch.setattr(engine, "dispose", lambda: None)
    monkeypatch.setenv("ERP_DATABASE_URL", "sqlite://")
    out = tmp_path / "logins.csv"
    monkeypatch.setattr("sys.argv", ["issue_logins", "--out", str(out)])
    issue_logins.main()
    first = out.read_bytes()
    issue_logins.main()
    assert out.read_bytes() == first

    add(sessions, "Иванов Пётр", "ivanov@fraxis.local")
    issue_logins.main()
    kept = [p for p in tmp_path.iterdir() if p.name.startswith("logins-")]
    assert len(kept) == 1 and kept[0].read_bytes() == first
    assert "ivanov" in out.read_text(encoding="utf-8-sig")


def test_the_demo_preview_account_is_switched_off(sessions):
    """A local base moved to the server brings the «preview» admin with the password printed in scripts/demo."""
    with sessions() as session:
        user = IdentityUser(id=uuid4(), login="preview", email="preview@example.com", name="Артемий",
                            department="Руководство", role="admin", site=None, active=True)
        provision_user(session, user, hash_password("Preview-2026!"))
        session.commit()
    with sessions() as session:
        rows = issue(session, reset=False)
        session.commit()
    assert "preview" not in {r["Логин"] for r in rows}
    with pytest.raises(Exception):
        login("preview", "Preview-2026!", NOW, SqlAlchemyIdentityUnitOfWork(sessions), client_key="t")


def test_the_command_saves_the_switch_off_even_without_new_logins(sessions, tmp_path, monkeypatch):
    """Server 01.10: the list existed, nothing new was issued, and the early exit dropped preview's active=False."""
    from app.modules.identity import issue_logins

    engine = sessions.kw["bind"]
    monkeypatch.setattr(issue_logins, "build_engine", lambda url: engine)
    monkeypatch.setattr(engine, "dispose", lambda: None)
    monkeypatch.setenv("ERP_DATABASE_URL", "sqlite://")
    out = tmp_path / "logins.csv"
    out.write_text("old list", encoding="utf-8")
    with sessions() as session:
        user = IdentityUser(id=uuid4(), login="preview", email="preview@example.com", name="Артемий",
                            department="Руководство", role="admin", site=None, active=True)
        provision_user(session, user, hash_password("Preview-2026!"))
        session.commit()
    monkeypatch.setattr("sys.argv", ["issue_logins", "--out", str(out)])
    issue_logins.main()
    assert out.read_text(encoding="utf-8") == "old list"
    with pytest.raises(Exception):
        login("preview", "Preview-2026!", NOW, SqlAlchemyIdentityUnitOfWork(sessions), client_key="t")


def test_a_new_password_is_not_closed_by_what_was_tried_on_the_old_one(sessions):
    add(sessions, "Безменов Никита", "bezmenov.nikita@fraxis.local")

    def tried(who: str) -> None:
        for _ in range(LOGIN_FAIL_LIMIT):
            with pytest.raises(AuthenticationError):
                login(who, "wrong-password", NOW, SqlAlchemyIdentityUnitOfWork(sessions), client_key="t")
        with pytest.raises(AuthenticationRateLimited):
            login(who, "wrong-password", NOW, SqlAlchemyIdentityUnitOfWork(sessions), client_key="t")

    for who, reset in (("bezmenov.nikita@fraxis.local", False), ("bezmenov", True)):  # the first list, then --reset
        tried(who)
        with sessions() as session:
            [row] = issue(session, reset=reset)
            session.commit()
        assert login("bezmenov", row["Пароль"], NOW, SqlAlchemyIdentityUnitOfWork(sessions), client_key="t")
        with sessions() as session:  # nothing is left behind under the old login either
            assert not [key for key in session.scalars(select(IdentityLoginThrottleRow.key)) if "bezmenov" in key]


def test_the_run_after_an_update_ends_what_administrators_opened_by_pin_once(sessions, tmp_path, monkeypatch):
    """Sessions of the version before: a PIN opened them for administrators too. The rest go on, whoever's they are."""
    from app.modules.identity import issue_logins

    engine = sessions.kw["bind"]
    monkeypatch.setattr(issue_logins, "build_engine", lambda url: engine)
    monkeypatch.setattr(engine, "dispose", lambda: None)
    monkeypatch.setenv("ERP_DATABASE_URL", "sqlite://")
    out = tmp_path / "logins.csv"
    out.write_text("old list", encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["issue_logins", "--out", str(out)])
    now = datetime.now(UTC)
    opened: dict[tuple[str, str], str] = {}
    for name, email, level in (
        ("boss", "boss@example.test", "superadmin"), ("mode", ADMIN_MODE_EMAIL, "operator"),
        ("fitter", "fitter@example.test", "operator"),
    ):
        user = IdentityUser(id=uuid4(), login=name, email=f"{name}@before.test", name=name, department="Цех", role="staff",
                            site=None, active=True, access_level="operator")
        with sessions() as session:
            provision_user(session, user, hash_password(f"{name}-password"), pin_hash=hash_pin("739164"))
            session.commit()
        for how, moment in (("pin", now - timedelta(days=3)), ("password", now - timedelta(days=2))):
            uow = SqlAlchemyIdentityUnitOfWork(sessions)
            result = login_with_pin(str(user.id), "739164", moment, uow, client_key="t") if how == "pin" \
                else login(name, f"{name}-password", moment, uow, client_key="t")
            opened[name, how] = result.session_token
        with sessions() as session:  # an administrator all along: only now, or the PIN would not have been let in
            row = session.get(IdentityUserRow, user.id)
            row.email, row.access_level = email, level
            session.commit()

    def alive() -> set[tuple[str, str]]:
        return {key for key, token in opened.items()
                if resolve_session(token, now, SqlAlchemyIdentityUnitOfWork(sessions)) is not None}

    assert alive() == set(opened)
    issue_logins.main()
    left = alive()
    assert left == set(opened) - {("boss", "pin"), ("mode", "pin")}
    with sessions() as session:
        before = {row.id: row.revoked_at for row in session.scalars(select(IdentitySessionRow))}
    issue_logins.main()
    with sessions() as session:
        assert {row.id: row.revoked_at for row in session.scalars(select(IdentitySessionRow))} == before
    assert alive() == left and out.read_text(encoding="utf-8") == "old list"
    with sessions() as session:  # one record of both, and none of the run that found nothing
        [record] = session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == "identity.admin_pin_sessions_ended"))
    assert record.details == {"sessions": "2", "reason": "администраторы входят только по логину и паролю"}
    assert record.aggregate_id == UUID(int=0) and record.actor_name == "Identity"
