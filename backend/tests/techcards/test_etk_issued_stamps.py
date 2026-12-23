"""Выпущенная ревизия ЭТК и утверждённый комплект ТД показывают и печатают время, с которым выпущены (0271): новая строка
получает штамп — стенные часы цеха, — старая, выпущенная по прежнему поясу, сохраняет свой."""

from datetime import UTC, datetime
from uuid import UUID

import pytest
from sqlalchemy import select, update

from app.main import app
from app.modules.techcards.infrastructure import ProjectTechcardRow, TechcardRevisionRow
from app.modules.techcards.td_issues_infrastructure import TdIssueRow
from app.shared.clock import shop_now

from .test_etk_edit_revisions import _issued_api, _revisions, _save
from .test_project_cards import project_techcards_api  # noqa: F401
from .test_td_issues import _activate, _card, _move, _open, td  # noqa: F401

NIGHT = datetime(2026, 12, 15, 23, 30, tzinfo=UTC)          # 00:30 шестнадцатого по часам цеха
STAMP = "2026-12-16T00:30:00"


@pytest.fixture
def clock():
    """Часы сервера теста; прежняя подмена возвращается."""
    before = app.dependency_overrides.get(shop_now)
    app.dependency_overrides[shop_now] = lambda: NIGHT
    yield lambda moment: app.dependency_overrides.__setitem__(shop_now, lambda: moment)
    if before is None:
        app.dependency_overrides.pop(shop_now, None)
    else:
        app.dependency_overrides[shop_now] = before


# --- ЭТК -------------------------------------------------------------------------------------------------------------


def test_a_new_revision_and_the_card_keep_the_shop_clock_of_the_issue(project_techcards_api, clock):  # noqa: F811
    client = project_techcards_api
    card = _issued_api(client)
    assert card["issued_local"] == STAMP
    [first] = _revisions(client, card)
    assert first["issued_local"] == STAMP
    [listed] = client.get("/api/techcards/projects").json()["items"]
    assert listed["issued_local"] == STAMP

    clock(datetime(2026, 12, 17, 9, 5, tzinfo=UTC))
    saved = _save(client, card, "Отрезать провод по КД").json()
    assert saved["issued_local"] == STAMP                       # первый выпуск карты — прежний
    assert [item["issued_local"] for item in _revisions(client, card)] == [STAMP, "2026-12-17T10:05:00"]


def test_an_old_revision_shows_its_own_stamp_and_later_saves_do_not_touch_it(project_techcards_api, clock):  # noqa: F811
    client = project_techcards_api
    card = _issued_api(client)
    old = datetime(2026, 12, 16, 2, 30)                         # те же 23:30 UTC по часам прежнего пояса
    with app.state.techcards_uow_factory() as uow:
        uow.session.execute(update(TechcardRevisionRow).values(issued_local=old))
        uow.session.execute(update(ProjectTechcardRow).values(issued_local=old))
        uow.commit()
    [first] = _revisions(client, card)
    assert (first["issued_local"], first["occurred_at"][:16]) == ("2026-12-16T02:30:00", "2026-12-15T23:30")
    # Вторая правка на старой версии: отказ называет время, с которым ревизия выпущена.
    refused = client.put(f"/api/techcards/projects/{card['id']}/etk", json={"version": card["version"] - 1, "document": card["document"]})
    assert refused.status_code == 422 and "16.12.2026 02:30" in refused.json()["detail"], refused.text

    clock(datetime(2026, 12, 17, 9, 5, tzinfo=UTC))
    assert _save(client, card, "Отрезать провод по КД").status_code == 200
    with app.state.techcards_uow_factory() as uow:
        assert uow.session.scalar(select(ProjectTechcardRow.issued_local)) == old
        stamps = uow.session.scalars(select(TechcardRevisionRow.issued_local).order_by(TechcardRevisionRow.revision)).all()
    assert stamps == [old, datetime(2026, 12, 17, 10, 5)]


def test_the_card_carries_the_stamp_of_its_current_revision_without_the_journal(project_techcards_api, clock):  # noqa: F811
    """Монтажнику журнал ревизий не открыт: дату листа он берёт с самой карты — ту же, что печатает технолог."""
    client = project_techcards_api
    card = _issued_api(client)
    draft = client.post("/api/techcards/projects", json={"project": "P-300", "item_index": "КБ2", "product_name": "Жгут"}).json()
    read = lambda one: client.get(f"/api/techcards/projects/{one['id']}").json()  # noqa: E731
    assert card["revision_local"] == read(card)["revision_local"] == STAMP
    assert draft["revision_local"] is None and read(draft)["revision_local"] is None
    with app.state.techcards_uow_factory() as uow:
        uow.session.execute(update(TechcardRevisionRow).values(issued_local=datetime(2026, 12, 16, 2, 30)))
        uow.commit()
    assert read(card)["revision_local"] == "2026-12-16T02:30:00"
    clock(datetime(2026, 12, 17, 9, 5, tzinfo=UTC))
    saved = _save(client, card, "Отрезать провод по КД").json()
    assert (saved["revision"], saved["revision_local"], saved["issued_local"]) == (2, "2026-12-17T10:05:00", STAMP)
    with app.state.techcards_uow_factory() as uow:
        cards = uow.techcards.for_project("P-300")
        assert uow.techcards.revision_stamps(cards) == {UUID(card["id"]): datetime(2026, 12, 17, 10, 5)}
        assert uow.techcards.revision_stamps([]) == {}


# --- комплект ТД ------------------------------------------------------------------------------------------------------


def test_a_td_issue_keeps_the_shop_clock_of_the_approval(td, clock):  # noqa: F811
    client, _engine = td
    draft = _open(client, _card(client)).json()
    assert draft["approved_local"] is None
    active = _activate(client, draft)
    assert active["approved_local"] == STAMP
    with app.state.techcards_uow_factory() as uow:              # выпуск, утверждённый до смены пояса
        uow.session.execute(update(TdIssueRow).values(approved_local=datetime(2026, 12, 16, 2, 30)))
        uow.commit()
    printed = client.get(f"/api/techcards/td-issues/{active['id']}/print").json()
    assert printed["issue"]["approved_local"] == printed["changes"][0]["approved_local"] == "2026-12-16T02:30:00"
    clock(datetime(2026, 12, 17, 9, 5, tzinfo=UTC))
    annulled = _move(client, active, "annulled").json()
    assert annulled["approved_local"] == "2026-12-16T02:30:00" and annulled["annulled_at"]
