"""Связи проектов с ERP партнёра (0242): репозиторий в UoW техкарт и ограничения таблицы."""

from dataclasses import replace
from datetime import date, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.partner_link_infrastructure import _FIELDS, PartnerProjectLink, PartnerProjectRow
from app.shared.persistence import create_schema

NOW = datetime(2026, 12, 4, 10, 0)


def _link(**changes) -> PartnerProjectLink:
    link = PartnerProjectLink(
        project_key="708К.1", partner_number="708К.", version="hash-1", stage="Производство",
        invoiced_at=date(2026, 11, 20), paid_at=None, last_seen_at=NOW, created_at=NOW, updated_at=NOW,
    )
    return replace(link, **changes)


@pytest.fixture()
def sessions():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    engine.dispose()


def _put(sessions, link: PartnerProjectLink) -> None:
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        uow.partner_projects.put(link)
        uow.commit()


def test_put_adds_a_project_and_overwrites_it_by_project_key(sessions):
    _put(sessions, _link())
    later = NOW + timedelta(minutes=5)
    missing = _link(version="hash-2", paid_at=later, missing_polls=2, missing_since=later, adopted_at=later,
                    last_applied_version="hash-2", last_seen_at=later, updated_at=later)
    _put(sessions, missing)
    _put(sessions, _link(project_key="591К.3", partner_number="591К.3"))

    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        assert uow.partner_projects.get("708К.1") == missing
        assert uow.partner_projects.get("000К.1") is None
        assert [link.project_key for link in uow.partner_projects.list()] == ["591К.3", "708К.1"]


@pytest.mark.parametrize("changes", [
    {"missing_polls": -1},
    {"missing_polls": 1},  # нет в ленте, но с какого момента — неизвестно
    {"missing_since": NOW},  # «нет в ленте с …» при нулевом счётчике
    {"last_applied_version": "hash-1"},  # состав применён, а проект не взят на ведение
    {"partner_number": ""},
    {"version": ""},
])
def test_table_refuses_inconsistent_links(sessions, changes):
    with pytest.raises(IntegrityError):
        _put(sessions, _link(**changes))


def test_one_row_per_project_key(sessions):
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        uow.partner_projects.put(_link())
        uow.partner_projects.flush()
        link = _link(partner_number="708К.1")
        uow.session.add(PartnerProjectRow(id=uuid4(), **{field: getattr(link, field) for field in _FIELDS}))
        with pytest.raises(IntegrityError):
            uow.session.flush()
