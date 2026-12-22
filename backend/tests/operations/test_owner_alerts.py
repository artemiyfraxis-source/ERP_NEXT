"""OP-4 daily digest, disposal escalation and OP-5 failure alert (OwnerTick.gs)."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import JSON, Boolean, Date, DateTime, Integer, Numeric, Uuid, create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.operations.application import dispatch_next_notification
from app.modules.operations.infrastructure import SqlAlchemyOperationsUnitOfWork
from app.modules.procurement.infrastructure import ProcurementLineRow
from app.modules.receiving.infrastructure import ReceivingLineRow
from app.modules.requests.infrastructure import RequestRow
from app.shared.persistence import OutboxMessageRow, create_schema
from app.workflows.owner_alerts import (
    alert_on_dead_letters,
    daily_overdue_digest,
    digest_parts,
    done_for,
    quarantine_escalations,
)

NOW = datetime(2026, 9, 29, 9, 0)
TODAY = NOW.date()


@pytest.fixture()
def sessions():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    create_schema(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    engine.dispose()


def _row(model, **values):
    """Fills every NOT NULL column the test does not name."""
    for column in model.__table__.columns:
        if column.name in values or column.nullable:
            continue
        kind = column.type
        if isinstance(kind, Uuid):
            values[column.name] = uuid4()
        elif isinstance(kind, Boolean):
            values[column.name] = False
        elif isinstance(kind, Integer):
            values[column.name] = 1
        elif isinstance(kind, Numeric):
            values[column.name] = Decimal("1")
        elif isinstance(kind, DateTime):
            values[column.name] = NOW
        elif isinstance(kind, Date):
            values[column.name] = TODAY
        elif isinstance(kind, JSON):
            values[column.name] = []
        else:
            values[column.name] = f"x-{uuid4().hex[:8]}"
    return model(**values)


def _add(sessions, *rows):
    with sessions() as session:
        session.add_all(rows)
        session.commit()


def _request(legacy_id, deadline, status="Новый", name="Резистор"):
    return _row(
        RequestRow, legacy_id=legacy_id, procurement_deadline=deadline, status=status, name=name,
        designation=f"DES-{legacy_id}",
    )


def _receiving(legacy_id, status, inspected_on, *, warehouse="ЦАР", nonconformities=()):
    return _row(
        ReceivingLineRow, legacy_id=legacy_id, status=status, inspected_on=inspected_on, name="Разъём",
        warehouse=warehouse, nonconformities=list(nonconformities),
    )


def _outbox(sessions, topic="notification.requested"):
    with sessions() as session:
        return list(session.scalars(
            select(OutboxMessageRow).where(OutboxMessageRow.topic == topic).order_by(OutboxMessageRow.created_at)
        ))


def _user(level, email):
    return _row(IdentityUserRow, access_level=level, email=email, active=True)


def test_digest_lists_overdue_requests_and_stuck_receiving(sessions):
    done = _request("SM-3", TODAY - timedelta(days=2))
    _add(
        sessions,
        _request("SM-1", TODAY - timedelta(days=3)),
        _request("SM-2", TODAY - timedelta(days=10), name=""),
        done,
        _request("SM-4", TODAY - timedelta(days=5), status="Отменено"),
        _request("SM-5", TODAY),
        _receiving("SM-7", "Ожидание", date(2026, 9, 28)),
        _receiving("SM-8", "Карантин", TODAY - timedelta(days=90), nonconformities=["Брак"]),
        _receiving("SM-9", "Карантин", TODAY - timedelta(days=4), warehouse="ЖУК"),
        _receiving("SM-10", "Принято", TODAY - timedelta(days=200)),
    )
    # A purchase line «Готово» closes its request (PURCHASE_TO_REQUEST_STATUS).
    _add(sessions, _row(ProcurementLineRow, source_request_id=done.id, status="Готово"))
    with sessions() as session:
        parts = digest_parts(session, TODAY)
    # SHELL-19 + review of #1316: one short notification per part, each with the screen that lists its items.
    assert [(part.title, part.body, part.link) for part in parts] == [
        ("Сводка: просрочен срок закупки — 2 заявки",
         "Дольше всех: SM-2 DES-SM-2 (срок 19.09.2026, 10 дн., Новый), SM-1 Резистор (срок 26.09.2026, 3 дн., Новый).\n"
         "Весь список — «Заявки», сортировка по столбцу «Дедлайн».", {"section": "requests"}),
        ("Сводка: ждут решения по несоответствию — 1",
         "SM-7 Разъём (ЦАР, 1 из 2 р.д.).\nСписок — «Приёмка», статус «Ожидание».", {"section": "receiving"}),
        ("Сводка: в карантине — 2",
         "Дольше 3 мес — 1, нужно решение об утилизации.\nSM-8 Разъём (ЦАР, 90 дн.), SM-9 Разъём (ЖУК, 4 дн.).\n"
         "Список — «Приёмка», статус «Карантин».", {"section": "receiving"}),
    ]


def test_digest_names_the_first_three_and_counts_the_rest(sessions):
    _add(sessions, *[_request(f"SM-{n}", TODAY - timedelta(days=n)) for n in range(1, 89)])
    with sessions() as session:
        [part] = digest_parts(session, TODAY)
    assert part.title == "Сводка: просрочен срок закупки — 88 заявок"
    assert part.body.startswith("Дольше всех: SM-88 Резистор")
    assert "и ещё 85." in part.body
    assert "•" not in part.body and "ПРОСРОЧ" not in part.body


def test_digest_goes_to_admins_once_a_day_and_not_when_clean(sessions):
    _add(sessions, _user("admin", "owner@example.test"), _user("tech_lead", "buyer@example.test"))
    assert daily_overdue_digest(NOW, sessions) is False  # nothing burning → no message, day closed
    _add(sessions, _request("SM-1", TODAY - timedelta(days=1)))
    assert daily_overdue_digest(NOW + timedelta(hours=1), sessions) is False  # the day gate holds
    assert daily_overdue_digest(NOW + timedelta(days=1), sessions) is True
    assert daily_overdue_digest(NOW + timedelta(days=1, minutes=1), sessions) is False
    [message] = _outbox(sessions)
    assert message.payload["recipient_audiences"] == "technologist"
    assert message.payload["type"] == "digest"
    assert message.payload["title"] == "Сводка: просрочен срок закупки — 1 заявка"
    assert message.payload["link"] == "section=requests"  # SHELL-10: the overdue part leads to the requests list
    assert dispatch_next_notification(NOW, SqlAlchemyOperationsUnitOfWork(sessions)) == 1
    with SqlAlchemyOperationsUnitOfWork(sessions) as uow:
        assert uow.notifications.unread_count("owner@example.test") == 1
        assert uow.notifications.unread_count("buyer@example.test") == 0


def test_the_digest_is_not_sent_twice_when_the_shop_day_steps_back(sessions):
    # Переход пояса цеха на запад (Москва → Берлин, 22.12.2026): сводка ушла в 23:10 «23-го» по прежнему поясу, после
    # перехода те же часы показывают 22:10 «22-го». `==` отправил бы «22-е» второй раз; `>=` — нет.
    _add(sessions, _user("admin", "owner@example.test"), _request("SM-1", TODAY - timedelta(days=1)))
    assert daily_overdue_digest(NOW + timedelta(days=1), sessions) is True           # 30.09 отмечен
    assert daily_overdue_digest(NOW, sessions) is False                              # день откатился на 29.09
    assert daily_overdue_digest(NOW + timedelta(days=1, hours=1), sessions) is False  # снова 30.09 — уже был
    assert daily_overdue_digest(NOW + timedelta(days=2), sessions) is True            # 01.10 — следующая
    assert len(_outbox(sessions)) == 2


def test_the_quarantine_escalation_gate_does_not_repeat_a_stepped_back_day(sessions):
    _add(sessions, _receiving("R-1", "Карантин", TODAY - timedelta(days=200)))
    assert quarantine_escalations(NOW + timedelta(days=1), sessions) == 1
    _add(sessions, _receiving("R-2", "Карантин", TODAY - timedelta(days=200)))
    assert quarantine_escalations(NOW, sessions) == 0                 # шаг назад: день уже пройден
    assert quarantine_escalations(NOW + timedelta(days=2), sessions) == 1


@pytest.mark.parametrize("mark,done", [
    (None, False), ("", False), ("не дата", False),
    ("2026-09-28", False),   # вчера — сегодня ещё нет
    ("2026-09-29", True), ("2026-09-30", True),   # сегодня или завтрашний (день откатился) — уже было
    ("2026-10-01", False),   # дальше завтрашнего — не настоящий день (сбитые часы): лучше отправить
])
def test_the_day_gate_reads_a_mark_of_today_or_tomorrow_as_done(mark, done):
    assert done_for(mark, TODAY) is done


def test_disposal_escalation_is_sent_once_per_quarantine_stay(sessions):
    line = _receiving("SM-8", "Карантин", TODAY - timedelta(days=91), nonconformities=["Недостача"])
    _add(sessions, line, _receiving("SM-9", "Карантин", TODAY - timedelta(days=80)))
    assert quarantine_escalations(NOW, sessions) == 1
    assert quarantine_escalations(NOW + timedelta(hours=2), sessions) == 0  # day gate
    assert quarantine_escalations(NOW + timedelta(days=1), sessions) == 0  # already notified
    [message] = _outbox(sessions)
    assert message.payload["type"] == "disposal"
    assert message.payload["reference"] == "SM-8"
    assert set(message.payload["recipient_audiences"].split(",")) == {"technologist", "supply"}
    assert message.payload["title"] == "Карантин ≥3 мес — нужно решение об утилизации — SM-8"
    assert "В Карантине 91 дн. (с 30.06.2026)." in message.payload["body"]
    assert "Характер несоответствия: Недостача" in message.payload["body"]
    assert message.payload["link"] == "section=receiving"

    # Left quarantine → the mark is dropped; a new stay is announced again.
    with sessions() as session:
        session.get(ReceivingLineRow, line.id).status = "Ожидание"
        session.commit()
    assert quarantine_escalations(NOW + timedelta(days=2), sessions) == 0
    with sessions() as session:
        session.get(ReceivingLineRow, line.id).status = "Карантин"
        session.commit()
    assert quarantine_escalations(NOW + timedelta(days=3), sessions) == 1


def _dead(sessions, topic, error):
    _add(sessions, OutboxMessageRow(
        id=uuid4(), topic=topic, idempotency_key=f"k-{uuid4()}", created_at=NOW, payload={},
        attempt_count=5, last_error=error, dead_lettered_at=NOW,
    ))


def _drop_dead(sessions, topic):
    with sessions() as session:
        for row in session.scalars(select(OutboxMessageRow).where(OutboxMessageRow.topic == topic)):
            session.delete(row)
        session.commit()


def test_failure_alert_seeds_first_then_alerts_new_signatures_once(sessions):
    _dead(sessions, "receiving.expected", "old failure")
    assert alert_on_dead_letters(NOW, sessions) == 0  # the first run only seeds history
    assert _outbox(sessions) == []

    _dead(sessions, "warehouse.received", "Нет такого склада")
    _dead(sessions, "warehouse.received", "Нет такого склада")
    assert alert_on_dead_letters(NOW + timedelta(minutes=1), sessions) == 1
    [alert] = _outbox(sessions)
    assert alert.payload["type"] == "error"
    assert alert.payload["recipient_audiences"] == "technologist"
    assert alert.payload["title"] == "Ошибки фоновых задач (1)"
    assert "warehouse.received (×2): Нет такого склада" in alert.payload["body"]
    assert alert.payload["link"] == "section=operations"
    assert "old failure" not in alert.payload["body"]

    # Still present → re-stamped on every run, never announced again.
    assert alert_on_dead_letters(NOW + timedelta(hours=2), sessions) == 0
    assert len(_outbox(sessions)) == 1


def test_failure_alert_repeats_a_signature_only_after_the_cooldown(sessions):
    assert alert_on_dead_letters(NOW, sessions) == 0
    _dead(sessions, "procurement.requested", "boom")
    assert alert_on_dead_letters(NOW + timedelta(minutes=1), sessions) == 1
    _drop_dead(sessions, "procurement.requested")
    _dead(sessions, "procurement.requested", "boom")
    assert alert_on_dead_letters(NOW + timedelta(hours=3), sessions) == 0  # within 6 h
    _drop_dead(sessions, "procurement.requested")
    assert alert_on_dead_letters(NOW + timedelta(hours=4), sessions) == 0
    _dead(sessions, "procurement.requested", "boom")
    assert alert_on_dead_letters(NOW + timedelta(hours=10), sessions) == 1  # 7 h since the last stamp
    assert len(_outbox(sessions)) == 2
