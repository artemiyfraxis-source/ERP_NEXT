"""SH-08: the daily digest is one live state per part, not a new unread copy every day.

On prod the 22:00 digest «Сводка: просрочен срок закупки — 88 заявок» piled up for 22 days, all unread, and the bell
said 22. Now the day's first run marks the earlier unread digests read and publishes today's: one unread per part and
recipient; what was already read stays read with its own time; other kinds of notifications are not touched.
"""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.modules.operations.application import dispatch_next_notification
from app.modules.operations.domain import Notification
from app.modules.operations.infrastructure import NotificationRow, SqlAlchemyJobMarks, SqlAlchemyOperationsUnitOfWork
from app.modules.receiving.infrastructure import ReceivingLineRow
from app.modules.requests.infrastructure import RequestRow
from app.shared.persistence import OutboxMessageRow
from app.workflows import owner_alerts
from app.workflows.owner_alerts import daily_overdue_digest, retire_stale_digests
from tests.operations.test_owner_alerts import NOW, TODAY, _add, _receiving, _request, _user, sessions  # noqa: F401

OWNER = "owner@example.test"
DEPUTY = "deputy@example.test"


def _deliver(sessions, now):
    uow = SqlAlchemyOperationsUnitOfWork(sessions)
    while dispatch_next_notification(now, uow) is not None:
        pass


def _digests(sessions, email):
    with sessions() as session:
        return list(session.scalars(
            select(NotificationRow)
            .where(NotificationRow.recipient_email == email, NotificationRow.kind == "digest")
            .order_by(NotificationRow.created_at, NotificationRow.title)
        ))


def _unread(sessions, email):
    with SqlAlchemyOperationsUnitOfWork(sessions) as uow:
        return uow.notifications.unread_count(email)


def _burning(sessions):
    _add(
        sessions,
        _user("admin", OWNER), _user("admin", DEPUTY),
        *[_request(f"SM-{n}", TODAY - timedelta(days=n)) for n in range(1, 89)],
        _receiving("SM-200", "Карантин", TODAY - timedelta(days=4)),
    )


def test_two_days_of_digests_leave_one_unread_per_part_and_recipient(sessions):
    _burning(sessions)
    assert daily_overdue_digest(NOW, sessions) is True
    _deliver(sessions, NOW)
    assert _unread(sessions, OWNER) == 2  # «просрочен срок закупки» and «в карантине»

    day2 = NOW + timedelta(days=1)
    assert daily_overdue_digest(day2, sessions) is True
    _deliver(sessions, day2)

    for email in (OWNER, DEPUTY):
        rows = _digests(sessions, email)
        assert len(rows) == 4  # history stays (read), nothing is deleted
        unread = [row for row in rows if row.read_at is None]
        assert sorted(row.title for row in unread) == [
            "Сводка: в карантине — 1", "Сводка: просрочен срок закупки — 88 заявок",
        ]
        assert {row.created_at for row in unread} == {day2}
        assert all(row.read_at == day2 for row in rows if row.created_at == NOW)
        assert _unread(sessions, email) == 2

    # The same day again: the gate holds, nothing is retired or added.
    assert daily_overdue_digest(day2 + timedelta(hours=1), sessions) is False
    assert _unread(sessions, OWNER) == 2


def test_a_read_digest_keeps_its_read_time_and_is_not_resurrected(sessions):
    _burning(sessions)
    daily_overdue_digest(NOW, sessions)
    _deliver(sessions, NOW)
    read_at = NOW + timedelta(hours=2)
    with SqlAlchemyOperationsUnitOfWork(sessions) as uow:
        assert uow.notifications.mark_read(OWNER, (), read_at) == 0  # unread left
        uow.commit()

    day2 = NOW + timedelta(days=1)
    daily_overdue_digest(day2, sessions)
    _deliver(sessions, day2)

    old = [row for row in _digests(sessions, OWNER) if row.created_at == NOW]
    assert len(old) == 2 and all(row.read_at == read_at for row in old)
    assert _unread(sessions, OWNER) == 2  # today's two, not four


def test_a_quiet_day_retires_yesterdays_digest_without_a_new_one(sessions):
    _burning(sessions)
    daily_overdue_digest(NOW, sessions)
    _deliver(sessions, NOW)
    with sessions() as session:
        for row in session.scalars(select(RequestRow)):
            row.status = "Закрыто"
        for row in session.scalars(select(ReceivingLineRow)):
            row.status = "Принято"
        session.commit()

    assert daily_overdue_digest(NOW + timedelta(days=1), sessions) is False  # nothing burning → no new digest
    assert _unread(sessions, OWNER) == 0  # and yesterday's «88 заявок» is no longer news


def test_other_notifications_and_later_digests_are_not_touched(sessions):
    _add(sessions, _user("admin", OWNER))
    with SqlAlchemyOperationsUnitOfWork(sessions) as uow:
        for kind, created_at in (("digest", NOW - timedelta(days=1)), ("disposal", NOW - timedelta(days=1)),
                                 ("status", NOW - timedelta(days=3)), ("digest", NOW + timedelta(minutes=5))):
            uow.notifications.add(Notification.create(
                recipient_email=OWNER, created_at=created_at, kind=kind, reference="", title=f"{kind} {created_at}",
                body="", dedupe_key=f"{kind}:{created_at.isoformat()}",
            ))
        uow.commit()

    with sessions() as session:
        assert retire_stale_digests(session, NOW) == 1
        session.commit()

    with sessions() as session:
        unread = sorted((row.kind, row.created_at) for row in session.scalars(
            select(NotificationRow).where(NotificationRow.read_at.is_(None))))
    assert unread == [
        ("digest", NOW + timedelta(minutes=5)),  # delivered after this run: it is the new one
        ("disposal", NOW - timedelta(days=1)),
        ("status", NOW - timedelta(days=3)),
    ]


def test_a_failed_publish_retires_nothing_and_the_same_day_tries_again(sessions, monkeypatch):
    """Review of SH-08: the day mark, retiring and publishing are one commit — a failure leaves yesterday's warning
    unread and no new one, and the day is not closed: the next run of the same day sends it."""
    _burning(sessions)
    daily_overdue_digest(NOW, sessions)
    _deliver(sessions, NOW)
    day2 = NOW + timedelta(days=1)

    def broken(*args, **kwargs):
        raise RuntimeError("outbox down")

    monkeypatch.setattr(owner_alerts, "publish_notification", broken)
    with pytest.raises(RuntimeError):
        daily_overdue_digest(day2, sessions)
    assert _unread(sessions, OWNER) == 2
    assert all(row.read_at is None for row in _digests(sessions, OWNER))
    with sessions() as session:
        assert len(list(session.scalars(select(OutboxMessageRow)))) == 2  # day 1's two parts only
        assert SqlAlchemyJobMarks(session).get("last_overdue_digest") == TODAY.isoformat()  # day 2 not closed

    monkeypatch.undo()
    assert daily_overdue_digest(day2 + timedelta(minutes=1), sessions) is True  # the next tick of the same day
    _deliver(sessions, day2 + timedelta(minutes=1))
    assert _unread(sessions, OWNER) == 2
    assert sum(row.read_at is None for row in _digests(sessions, OWNER)) == 2
    assert all(row.read_at is not None for row in _digests(sessions, OWNER) if row.created_at == NOW)
