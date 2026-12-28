"""«Партнёр изменил КБ, по которой уже работали»: one open question per КБ, what accepting and keeping write, refusals, the
HTTP routes, deletion and rename. Invented numbers and names."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
import threading
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select, update

from app.main import app
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
from app.modules.shipping.infrastructure import FinishedGoodRow, SqlAlchemyShippingUnitOfWork
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.kitsets import KitAssembly, KitComponent, KitsetValidationError
from app.modules.techcards.partner_question_infrastructure import PartnerQuestionRow
from app.shared.clock import shop_now
from app.shared.http_auth import Principal, authenticated_principal
from app.workflows import partner_projects as pp
from app.workflows import partner_questions as flow
from app.workflows.kitset_reserve import ConcurrentKitsetUpdate
from app.workflows.project_kitset import delete_kitset
from tests.workflows.test_partner_kb_history import (  # noqa: F401
    BY, CHANGED, OURS, PROJECT, THEIRS, _case, _case_feed, _good, _reserve, _sb, _stage, postgres,
)
from tests.workflows.test_partner_projects import NOW, _events, _issue, _kb, _project, _reconcile, _row, _state, sessions  # noqa: F401

D = Decimal
WHEN = datetime(2026, 12, 28, 15, 0)
URL = f"/api/techcards/kitsets/{PROJECT}/partner-questions"


def _poll(sessions, feed, minute=0):
    return _reconcile(sessions, feed, pp.Mode.FULL, now=NOW + timedelta(minutes=minute))


def _rows(sessions):
    with sessions() as session:
        return [(row.kind, row.item_index, row.decision) for row in session.scalars(
            select(PartnerQuestionRow).order_by(PartnerQuestionRow.asked_at, PartnerQuestionRow.item_index, PartnerQuestionRow.id))]


def _open(sessions):
    found = flow.open_questions(PROJECT, lambda: SqlAlchemyTechcardsUnitOfWork(sessions), None)
    return found["version"], {(item["kind"], item["index"]): item for item in found["questions"]}


def _decide(sessions, item, accept, version, **ports):
    return flow.decide_question(
        flow.DecideCommand(PROJECT, UUID(item["id"]), accept, version, BY, WHEN), lambda: SqlAlchemyTechcardsUnitOfWork(sessions),
        lambda: SqlAlchemyFulfillmentUnitOfWork(sessions), lambda: SqlAlchemyShippingUnitOfWork(sessions), **ports)


def _asked(sessions, theirs=CHANGED, issue=("КБ2",)):
    _case(sessions)
    for index in issue:
        _issue(sessions, PROJECT, index)
    _poll(sessions, _case_feed(theirs=theirs))


# ── the poll ──


def test_a_question_is_asked_once_and_closes_when_the_difference_is_gone(sessions):
    _asked(sessions)
    assert _rows(sessions) == [("changed", "КБ2", None)]
    for minute in (5, 10):
        _poll(sessions, _case_feed(theirs=CHANGED), minute)
    _poll(sessions, _case_feed("v2", {**CHANGED, "КБ1": ("201", "A1", "A2", "A3")}), 15)  # another КБ of his moved
    assert _rows(sessions) == [("changed", "КБ2", None)] and len(_events(sessions, pp.SKIPPED_EVENT)) == 1

    _poll(sessions, _case_feed("v3", {**CHANGED, "КБ2": ("205", "Z1", "Z2")}), 20)  # this one: the old question is another
    assert _rows(sessions) == [("changed", "КБ2", "withdrawn"), ("changed", "КБ2", None)]
    _poll(sessions, _case_feed("v4", OURS), 25)  # he put it back
    assert _rows(sessions) == [("changed", "КБ2", "withdrawn")] * 2 and _open(sessions)[1] == {}


def test_what_a_person_kept_is_not_asked_again_until_he_sends_something_else(sessions):
    _asked(sessions)
    version, items = _open(sessions)
    result = _decide(sessions, items["changed", "КБ2"], False, version)
    assert (result.accepted, result.kitset.version, result.errors) == (False, version, [])
    before = _state(sessions)[0][PROJECT]
    for minute, name in ((5, "v1"), (10, "v2")):  # the same version, and one with another КБ changed
        _poll(sessions, _case_feed(name, CHANGED), minute)
    # His list in another order asks nothing new either.
    moved = {f"КБ{place}": CHANGED[key] for place, key in enumerate(("КБ1", "КБ2", "КБ5", "КБ4", "КБ3"), start=1)}
    _poll(sessions, _case_feed("v3", moved), 15)
    assert _rows(sessions) == [("changed", "КБ2", "kept")] and _state(sessions)[0][PROJECT].assembly("КБ2") == before.assembly("КБ2")
    assert "Не применено" not in _reconcile(sessions, _case_feed("v3", moved), pp.Mode.FULL, dry_run=True)
    _poll(sessions, _case_feed("v4", {**CHANGED, "КБ2": ("205", "Z1", "Z9")}), 20)
    assert _rows(sessions) == [("changed", "КБ2", "kept"), ("changed", "КБ2", None)]


def test_a_kb_worked_on_after_the_merge_is_asked_about_without_a_new_version(sessions):
    _case(sessions)
    _poll(sessions, _case_feed(theirs={key: OURS[key] for key in ("КБ1", "КБ2", "КБ3", "КБ4")}))
    _poll(sessions, _case_feed(theirs={key: OURS[key] for key in ("КБ1", "КБ2", "КБ3", "КБ4")}), 5)
    assert _rows(sessions) == []  # КБ5, only ours: nobody has worked on it, his next version decides
    _stage(sessions, "В работе", kb="КБ5")
    _poll(sessions, _case_feed(theirs={key: OURS[key] for key in ("КБ1", "КБ2", "КБ3", "КБ4")}), 10)
    assert _rows(sessions) == [("dropped", "КБ5", None)]
    _stage(sessions, "авто", kb="КБ5")  # the history is gone, the difference is not: the question stands
    with sessions() as session:
        session.execute(update(PartnerQuestionRow).values(why="этап"))
        session.commit()
    _poll(sessions, _case_feed(theirs={key: OURS[key] for key in ("КБ1", "КБ2", "КБ3", "КБ4")}), 15)
    assert _rows(sessions) == [("dropped", "КБ5", None)]


def test_a_new_kb_of_his_on_a_taken_index_waits_even_in_a_project_nobody_worked_on(sessions):
    _case(sessions)
    _poll(sessions, _case_feed())
    assert _rows(sessions) == [("new", "КБ2", None)]
    _version, items = _open(sessions)
    item = items["new", "КБ6"]  # КБ1–КБ5 are taken
    assert item["why"] == flow.INDEX_TAKEN and item["partner_index"] == "КБ2" and item["name"] == {"before": None, "after": _sb("205")}


def test_a_failure_of_one_projects_questions_leaves_the_poll_going(sessions, monkeypatch):
    _asked(sessions)
    monkeypatch.setattr(pp, "_ask_again", lambda *args: (_ for _ in ()).throw(RuntimeError("boom")))
    text = _poll(sessions, _case_feed(theirs=CHANGED), 5)
    assert f"проект {PROJECT}: вопросы — RuntimeError" in text and _state(sessions)[1][PROJECT].last_seen_at == NOW + timedelta(minutes=5)


# ── the decision ──


def test_the_card_shows_both_variants_and_accepting_writes_his(sessions):
    _asked(sessions)
    version, items = _open(sessions)
    item = items["changed", "КБ2"]
    assert item["name"] == {"before": _sb("206"), "after": _sb("205")} and item["why"] == "ЭТК выдана"
    assert [(row["art"], row["before"], row["after"], row["change"]) for row in item["rows"]] == [
        ("B1", "1", "0", "removed"), ("B2", "1", "0", "removed"), ("Z1", "0", "1", "added")]
    before = _state(sessions)[0][PROJECT]
    result = _decide(sessions, item, True, version)
    ours = _state(sessions)[0][PROJECT]
    assert result.errors == [] and ours.version == version + 1 and ours.updated_by == BY.name
    kb = ours.assembly("КБ2")
    assert kb.name == _sb("205") and [(row.article, row.per_unit) for row in kb.components] == [("B1", 0), ("B2", 0), ("Z1", 1)]
    assert [ours.assembly(index) for index in ("КБ1", "КБ3", "КБ4", "КБ5")] == [
        before.assembly(index) for index in ("КБ1", "КБ3", "КБ4", "КБ5")]
    [event] = _events(sessions, "techcards.partner_change_accepted")
    assert event["item_index"] == "КБ2" and event["rows"] == ["B1: 1 → 0", "B2: 1 → 0", "Z1: нет → 1"]
    with SqlAlchemyProductionUnitOfWork(sessions) as uow:
        assert [item.text for item in uow.plan_events.of_project(PROJECT)] == ["КБ2: принят вариант ERP партнёра"]
    _poll(sessions, _case_feed("v2", CHANGED), 5)
    assert _rows(sessions) == [("changed", "КБ2", "accepted")]  # nothing is left to ask


def test_accepting_takes_his_numbers_over_ours_and_leaves_what_people_added(sessions):
    _case(sessions)
    _issue(sessions, PROJECT, "КБ3")
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        card = uow.kitsets.get(PROJECT)
        kb = replace(card.assembly("КБ3"), components=(
            KitComponent("C1", "Соед", per_unit=D(4)), KitComponent("РУЧН", "Соед", per_unit=D(2), manual=True)))
        uow.kitsets.save(replace(card, version=2, assemblies=tuple(kb if item.index == "КБ3" else item for item in card.assemblies)))
        uow.commit()
    # He says 1 of C1, we have 4: a merge keeps ours; a person who takes his variant takes his number.
    _poll(sessions, _case_feed(theirs={**OURS, "КБ3": ("207", "C1", "C9")}))
    version, items = _open(sessions)
    assert [(row["art"], row["before"], row["after"]) for row in items["changed", "КБ3"]["rows"]] == [("C1", "4", "1"), ("C9", "0", "1")]
    _decide(sessions, items["changed", "КБ3"], True, version)
    assert [(row.article, row.per_unit) for row in _state(sessions)[0][PROJECT].assembly("КБ3").components] == [
        ("C1", 1), ("РУЧН", 2), ("C9", 1)]


def _feed_with(index, **changes):
    feed = _case_feed(theirs=OURS)
    kb = next(item for item in feed["projects"][0]["assemblies"] if item["index"] == index)
    kb.update(changes)
    return feed


@pytest.mark.parametrize("accepted, run, note", [(0, 40, ""), (40, 40, ""), (50, 60, "тираж остаётся 60: столько уже сделано")])
def test_his_run_is_taken_but_never_below_what_is_made(sessions, accepted, run, note):
    _case(sessions)
    _issue(sessions, PROJECT, "КБ2")
    _good(sessions, kb="КБ2", accepted=D(accepted))
    _poll(sessions, _feed_with("КБ2", run=40))
    version, items = _open(sessions)
    assert items["changed", "КБ2"]["run"] == {"before": "60", "after": str(run), "note": note}
    _decide(sessions, items["changed", "КБ2"], True, version)
    assert _state(sessions)[0][PROJECT].assembly("КБ2").run == run
    with SqlAlchemyShippingUnitOfWork(sessions) as uow:
        assert next(item.ordered for item in uow.goods.for_project(PROJECT) if item.item_index == "КБ2") == run
    with SqlAlchemyProductionUnitOfWork(sessions) as uow:
        runs = [item.text for item in uow.plan_events.of_project(PROJECT) if item.field == "run"]
    assert runs == ([] if run == 60 else ["Тираж КБ2: 60 → 40 · причина: принят вариант ERP партнёра"])
    _poll(sessions, _feed_with("КБ2", run=40), 5)
    assert [row for row in _rows(sessions) if row[2] is None] == []  # decided: the run that stayed ours asks nothing again


def test_a_dropped_kb_and_a_new_one(sessions):
    _asked(sessions, theirs=THEIRS, issue=OURS)
    _poll(sessions, _case_feed(), 5)
    assert _rows(sessions) == [("new", "КБ2", None), ("dropped", "КБ4", None), ("dropped", "КБ5", None)]
    version, items = _open(sessions)
    _decide(sessions, items["dropped", "КБ4"], True, version)
    named = []
    result = _decide(sessions, items["new", "КБ6"], True, version + 1, enqueue_names=named.append)
    ours = _state(sessions)[0][PROJECT]
    assert result.index == "КБ6" and [(kb.index, kb.name) for kb in ours.assemblies][-1] == ("КБ6", _sb("205"))
    assert [row.per_unit for row in ours.assembly("КБ4").components] == [0, 0] and named == []
    with SqlAlchemyShippingUnitOfWork(sessions) as uow:
        assert "КБ6" in {item.item_index for item in uow.goods.for_project(PROJECT)}
    _poll(sessions, _case_feed("v2"), 10)  # found again by its designation: no second КБ, no question
    assert _state(sessions)[0][PROJECT].assemblies == ours.assemblies
    assert [row for row in _rows(sessions) if row[2] is None] == [("dropped", "КБ5", None)]


def test_a_new_kb_that_could_not_be_told_from_another_is_not_added(sessions):
    _case(sessions)
    feed = _case_feed(theirs=OURS)
    feed["projects"][0]["assemblies"][1]["name"] = _sb("999")  # our КБ2 takes the index …
    feed["projects"][0]["assemblies"].append(_kb("КБ7", _row("Q", 1)) | {"name": ""})
    _stage(sessions, "В работе", kb="КБ7")  # … and КБ7 has work of its own, but no card
    _poll(sessions, feed)
    version, items = _open(sessions)
    with pytest.raises(KitsetValidationError, match="нет своего обозначения"):
        _decide(sessions, items["new", "КБ7"], True, version)
    assert _open(sessions)[0] == version and "КБ7" not in [kb.index for kb in _state(sessions)[0][PROJECT].assemblies]
    _decide(sessions, items["new", "КБ7"], False, version)  # keeping ours always goes


def test_a_stale_card_or_a_closed_question_is_refused_and_writes_nothing(sessions):
    _asked(sessions)
    version, items = _open(sessions)
    item = items["changed", "КБ2"]
    state = _state(sessions)
    with pytest.raises(ConcurrentKitsetUpdate):
        _decide(sessions, item, True, version - 1)
    with pytest.raises(ConcurrentKitsetUpdate, match="уже закрыт"):
        _decide(sessions, {"id": str(uuid4())}, True, version)
    assert _state(sessions) == state and _rows(sessions) == [("changed", "КБ2", None)]
    _decide(sessions, item, False, version)
    with pytest.raises(ConcurrentKitsetUpdate, match="уже закрыт"):
        _decide(sessions, item, True, version)
    assert _rows(sessions) == [("changed", "КБ2", "kept")] and _state(sessions)[0] == state[0]


def test_the_reserves_follow_an_accepted_change(sessions):
    _case(sessions)
    _reserve(sessions, kb="КБ2")
    _poll(sessions, _case_feed(theirs=CHANGED))
    version, items = _open(sessions)
    assert "есть резерв склада" in items["changed", "КБ2"]["why"]
    _decide(sessions, items["changed", "КБ2"], True, version)
    with SqlAlchemyFulfillmentUnitOfWork(sessions) as uow:
        assert not [item for item in uow.kit_reserves.for_project(PROJECT) if item.active]


def test_deleting_the_card_takes_its_questions_and_a_rename_moves_them(sessions):
    from app.workflows.rename_project import POLICIES

    _case(sessions)
    _stage(sessions, "В работе", kb="КБ2")
    _poll(sessions, _case_feed(theirs=CHANGED))
    assert POLICIES["techcard_partner_questions"] == {"project": "p", "project_key": "k"}
    delete_kitset(PROJECT, BY, WHEN, lambda: SqlAlchemyTechcardsUnitOfWork(sessions), None, None)
    assert _rows(sessions) == []


# ── HTTP ──


@pytest.fixture()
def http(sessions):
    names = {"techcards_uow_factory": SqlAlchemyTechcardsUnitOfWork, "fulfillment_uow_factory": SqlAlchemyFulfillmentUnitOfWork,
             "shipping_uow_factory": SqlAlchemyShippingUnitOfWork, "production_uow_factory": SqlAlchemyProductionUnitOfWork}
    for name, unit in names.items():
        setattr(app.state, name, lambda unit=unit: unit(sessions))
    app.dependency_overrides[shop_now] = lambda: WHEN
    _as("edit")
    yield TestClient(app)
    app.dependency_overrides.clear()
    for name in names:
        delattr(app.state, name)


def _as(level):
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=BY, email="t@example.test", roles=frozenset({"engineer"}), permissions={"projects": level} if level else {})


def test_the_routes_read_and_decide_with_the_rights_of_the_card(sessions, http):
    _asked(sessions)
    body = http.get(URL).json()
    [item] = body["questions"]
    assert body["version"] == 2 and item["index"] == "КБ2" and item["asked_at"].startswith("2026-12-04T12:00")
    _as("view")
    assert http.get(URL).status_code == 200 and http.post(f"{URL}/{item['id']}", json={"accept": True, "version": 2}).status_code == 403
    _as(None)
    assert http.get(URL).status_code == 403
    _as("edit")
    assert http.post(f"{URL}/{item['id']}", json={"accept": "yes", "version": 2}).status_code == 422
    stale = http.post(f"{URL}/{item['id']}", json={"accept": True, "version": 1})
    assert stale.status_code == 409 and "обновите" in stale.json()["detail"]
    done = http.post(f"{URL}/{item['id']}", json={"accept": True, "version": 2})
    assert done.status_code == 200 and done.json() == {"project": PROJECT, "version": 3, "index": "КБ2", "accepted": True, "errors": []}
    assert http.get(URL).json() == {"project": PROJECT, "version": 3, "questions": []}
    assert http.get(URL.replace(PROJECT, "999К.1")).status_code == 404


# ── two people, a person and the poll ──


def test_two_decisions_at_once_leave_one(postgres):  # noqa: F811
    _asked(postgres)
    version, items = _open(postgres)
    failed, barrier = [], threading.Barrier(2)

    def go(accept):
        barrier.wait(10)
        try:
            _decide(postgres, items["changed", "КБ2"], accept, version)
        except ConcurrentKitsetUpdate as error:
            failed.append(error)

    threads = [threading.Thread(target=go, args=(accept,)) for accept in (True, False)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    [(_, _, decision)] = _rows(postgres)
    assert len(failed) == 1 and decision in ("accepted", "kept")
    assert (_state(postgres)[0][PROJECT].assembly("КБ2").name == _sb("205")) == (decision == "accepted")


def test_a_decision_waits_for_the_poll_and_is_refused_when_he_sent_another_variant(postgres):  # noqa: F811
    _asked(postgres)
    version, items = _open(postgres)
    with SqlAlchemyTechcardsUnitOfWork(postgres) as uow:  # the poll's transaction: the lock, the new question, not committed yet
        from app.shared.advisory_lock import lock_project_run

        lock_project_run(uow.session, PROJECT)
        uow.partner_questions.decide(UUID(items["changed", "КБ2"]["id"]), "withdrawn", "ERP партнёра", WHEN)
        failed = []

        def person():
            try:
                _decide(postgres, items["changed", "КБ2"], True, version)
            except ConcurrentKitsetUpdate as error:
                failed.append(error)

        thread = threading.Thread(target=person)
        thread.start()
        thread.join(3)
        assert thread.is_alive()
        uow.commit()
    thread.join(30)
    assert len(failed) == 1 and _state(postgres)[0][PROJECT].version == version
