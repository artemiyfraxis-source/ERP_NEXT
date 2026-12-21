"""RQ-15 (21.12.2026): a customer project's new requests are numbered «614К.1.001», not «Коммерческий проект.001».

Everything that reads a project out of a request number must treat the new numbers as that project and keep the old
ones as they were: the project keys of `RequestRow` and `for_project` (projects' «Заявки»), the techcard's
`request_matches_project`, the procurement line's project chain (`line_project`, «Заявки» закупщика / «Сегодня»), the
search box, and the frontend's `projectFromDesignation` (RequestsPage.test / projectNumber tests).
"""

from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.modules.procurement.domain import line_project
from app.modules.requests.application import CreateRequestsCommand, create_requests
from app.modules.requests.domain import RequestDraft
from app.modules.requests.infrastructure import SqlAlchemyUnitOfWork, create_schema
from app.shared.project_number import project_from_purpose
from app.workflows.project_kitset import request_matches_project
from tests.factories import Actor

NOW = datetime(2026, 12, 21, 10, 0)


class Purposes:
    def purposes(self):
        return ["RND", "Обеспечение производства"]

    def open_projects(self):
        return None


def draft(name, purpose="Коммерческий проект", project="614К.1"):
    return RequestDraft(
        purpose=purpose, delivery_point=None, name=name, item_type=None, quantity=Decimal("1"), unit="шт",
        quality_document=None, procurement_deadline=date(2026, 12, 28), planned_date=date(2027, 1, 10),
        project_reference=project,
    )


@pytest.fixture()
def uow():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    yield lambda: SqlAlchemyUnitOfWork(sessions)
    engine.dispose()


def file(uow, key, *drafts):
    return create_requests(CreateRequestsCommand(creation_key=key, drafts=drafts, actor=Actor(
        name="Орлова", department="Инженеры"), now=NOW), uow(), Purposes())


def test_new_numbers_are_per_project_and_the_project_filters_find_them_with_the_old_ones(uow):
    new = file(uow, "new", draft("А"), draft("Б", project="621К.2"), draft("В", purpose="RND", project=None))
    assert [item.designation for item in new] == ["614К.1.001", "621К.2.001", "RND.001"]
    with uow() as work:  # an old number, filed before 21.12: the purpose's own series
        old = new[0].__class__(**{**new[0].__dict__, "id": new[0].id.__class__(int=7), "legacy_id": "SM-OLD-1",
                                   "designation": "Коммерческий проект.001", "creation_key": "old"})
        work.requests.add(old)
        work.commit()
    with uow() as work:
        project = {item.name for item in work.requests.for_project("614К.1")}
        other = {item.name for item in work.requests.for_project("621К.2")}
        nothing = work.requests.for_project("Коммерческий проект")
        searched = {item.name for item in work.requests.recent(50, "614К.1")}
    assert project == {"А"} | {old.name} and other == {"Б"} and nothing == []
    assert searched == {"А", old.name}


@pytest.mark.parametrize(("designation", "project"), [
    ("614К.1.001", "614К.1"), ("621К.2.012", "621К.2"), ("Коммерческий проект.001", ""), ("RND.003", ""),
])
def test_every_parser_reads_the_project_of_a_number(designation, project):
    """`project_from_purpose` takes the first token («Коммерческий проект.001» → «КОММЕРЧЕСКИЙ», «RND.003» → «RND»:
    never a project number, so no project key matches it); the procurement line chain keeps only project numbers."""
    if project:
        assert project_from_purpose(designation) == project
    line = line_project(None, designation, "Коммерческий проект")
    assert (line.key if line.kind == "project" else "") == project


def test_techcard_matches_requests_by_the_new_number_and_by_the_old_reference(uow):
    (new,) = file(uow, "k", draft("А"))
    old = new.__class__(**{**new.__dict__, "designation": "Коммерческий проект.001"})
    assert request_matches_project("614К.1", new) and request_matches_project("614К.1", old)
    assert not request_matches_project("621К.2", new)
