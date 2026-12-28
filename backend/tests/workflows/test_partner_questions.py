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
from app.modules.production.plan import PLAN_KINDS, PlanEvent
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
from tests.workflows.test_partner_projects import NOW, _events, _issue, _kb, _kitset, _project, _reconcile, _row, _state, sessions  # noqa: F401

D = Decimal
WHEN = datetime(2026, 12, 28, 15, 0)
URL = f"/api/techcards/kitsets/{PROJECT}/partner-questions"


def _poll(sessions, feed, minute=0):
    return _reconcile(sessions, feed, pp.Mode.FULL, now=NOW + timedelta(minutes=minute))


def _rows(sessions):
    with sessions() as session:
        return [(row.kind, row.item_index, row.decision) for row in session.scalars(
            select(PartnerQuestionRow).order_by(PartnerQuestionRow.asked_at, PartnerQuestionRow.item_index, PartnerQuestionRow.id))]


def _open_rows(sessions, key):
    with sessions() as session:
        return len(session.scalars(select(PartnerQuestionRow.id).where(PartnerQuestionRow.project_key == key)).all())


def _open(sessions, project=PROJECT):
    found = flow.open_questions(project, lambda: SqlAlchemyTechcardsUnitOfWork(sessions), None)
    return found["version"], {(item["kind"], item["index"]): item for item in found["questions"]}


def _decide(sessions, item, accept, version, **ports):
    return flow.decide_question(
        flow.DecideCommand(PROJECT, UUID(item["id"]), accept, version, item.get("variant", ""), BY, WHEN), lambda: SqlAlchemyTechcardsUnitOfWork(sessions),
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
    assert event["item_index"] == "КБ2" and event["rows"] == [
        "B1: на 1 шт 1 → 0", "B2: на 1 шт 1 → 0", "Z1: на 1 шт нет → 1; % брака нет → 0; тип нет → Соед; давальческий нет → нет"]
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


def _versioned(feed, version):
    feed["projects"][0]["version"] = version
    return feed


def _feed_with(index, **changes):
    feed = _case_feed(theirs=OURS)
    kb = next(item for item in feed["projects"][0]["assemblies"] if item["index"] == index)
    kb.update(changes)
    return feed


@pytest.mark.parametrize("accepted, run, note", [(0, 40, ""), (40, 40, ""), ])
def test_his_run_is_taken(sessions, accepted, run, note):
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
    assert runs == ["Тираж КБ2: 60 → 40 · причина: принят вариант ERP партнёра"]
    _poll(sessions, _feed_with("КБ2", run=40), 5)
    assert [row for row in _rows(sessions) if row[2] is None] == []


def test_a_run_below_what_is_made_stays_ours_and_alone_asks_nothing(sessions):
    _case(sessions)
    _issue(sessions, PROJECT, "КБ2")
    _good(sessions, kb="КБ2", accepted=D(50))
    _poll(sessions, _feed_with("КБ2", run=40))
    assert _rows(sessions) == []
    _poll(sessions, _feed_with("КБ2", run=40, name=_sb("205")) | {"generated_at": None}, 5)
    _poll(sessions, _versioned(_feed_with("КБ2", run=40, name=_sb("205")), "v2"), 10)
    version, items = _open(sessions)
    assert items["changed", "КБ2"]["run"] == {"before": "60", "after": "60", "note": "тираж остаётся 60: столько уже сделано"}
    _decide(sessions, items["changed", "КБ2"], True, version)
    kb = _state(sessions)[0][PROJECT].assembly("КБ2")
    assert (kb.run, kb.name) == (60, _sb("205"))


def test_a_dropped_kb_and_a_new_one(sessions):
    _asked(sessions, theirs=THEIRS, issue=OURS)
    _poll(sessions, _case_feed(), 5)
    assert _rows(sessions) == [("new", "КБ2", None), ("dropped", "КБ4", None), ("dropped", "КБ5", None)]
    version, items = _open(sessions)
    assert list(items) == [("dropped", "КБ4"), ("dropped", "КБ5"), ("new", "КБ6")]  # by the КБ, his new ones last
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
        _decide(sessions, items["new", "КБ8"], True, version)
    assert _open(sessions)[0] == version and "КБ7" not in [kb.index for kb in _state(sessions)[0][PROJECT].assemblies]
    _decide(sessions, items["new", "КБ8"], False, version)  # keeping ours always goes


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
    from app.workflows.rename_project import rename_project

    _case(sessions)
    _stage(sessions, "В работе", kb="КБ2")
    _poll(sessions, _case_feed(theirs=CHANGED))
    rename_project(sessions.kw["bind"], PROJECT, "778К.2", apply=True, now=WHEN)
    assert _open(sessions, "778К.2")[1].keys() == {("changed", "КБ2")} and _open_rows(sessions, "778К.2") == 1
    _poll(sessions, _case_feed(theirs=CHANGED), 5)  # the link followed too: the same question stands, no second one
    assert _rows(sessions) == [("changed", "КБ2", None)]
    delete_kitset("778К.2", BY, WHEN, lambda: SqlAlchemyTechcardsUnitOfWork(sessions), None, None)
    assert _rows(sessions) == []


# ── one rule: a question is a difference a person sees ──


def _his_row(art, per, **changes):
    return {**_row(art, per, type_="Соед"), **changes}


def _one_kb(sessions, ours, theirs, **history):
    """КБ1 of a calc-era card (no partner value stored) with an issued ЭТК against his rows."""
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        uow.kitsets.save(_kitset(PROJECT, "АО «Заказчик»", KitAssembly("КБ1", "Жгут", D(10), ours)))
        uow.commit()
    _issue(sessions, PROJECT, "КБ1")
    _poll(sessions, {"generated_at": None, "projects": [_project(PROJECT, "v1", [{**_kb("КБ1", *theirs), "name": "Жгут"}])]})
    return _open(sessions)


def test_another_quantity_is_asked_about_though_no_partner_value_is_stored(sessions):
    version, items = _one_kb(sessions, (KitComponent("A", "Соед", per_unit=D(1)),), [_his_row("A", 2)])
    [row] = items["changed", "КБ1"]["rows"]
    assert (row["before"], row["after"], row["change"]) == ("1", "2", "changed")
    _decide(sessions, items["changed", "КБ1"], True, version)
    [row] = _state(sessions)[0][PROJECT].assembly("КБ1").components
    assert (row.per_unit, row.src_per) == (2, 2)


def _again(sessions, theirs, version, minute):
    _poll(sessions, {"generated_at": None, "projects": [_project(PROJECT, version, [{**_kb("КБ1", *theirs), "name": "Жгут"}])]}, minute)
    return _open(sessions)


def test_scrap_alone_asks_nobody_and_writes_nothing(sessions):
    """23.12.2026: the partner set 3 % on every КБ of a calc-era project that is made and shipped."""
    ours = tuple(KitComponent(art, "Соед", per_unit=D(1), scrap_pct=D(0)) for art in ("A", "B"))
    _version, items = _one_kb(sessions, ours, [_his_row("A", 1, scrap=3), _his_row("B", 1, scrap=3)])
    assert items == {} and _rows(sessions) == [] and _events(sessions, pp.SKIPPED_EVENT) == [] and _events(sessions) == []
    card = _state(sessions)[0][PROJECT]
    # Not a version, not an editor: «Изменить тираж» or this window open on somebody's screen meets no 409.
    assert (card.version, card.updated_by, card.assembly("КБ1").components) == (1, "Технолог", ours)
    _again(sessions, [_his_row("A", 1, scrap=4), _his_row("B", 1, scrap=4)], "v2", 5)
    assert _state(sessions)[0][PROJECT] == card

    # Another reason to ask: the window shows his «% брака» too, and accepting writes it with the rest.
    version, items = _again(sessions, [_his_row("A", 1, scrap=3), _his_row("B", 2, scrap=3)], "v3", 10)
    assert [(row["art"], row["after"], row["scrap"]) for row in items["changed", "КБ1"]["rows"]] == [
        ("A", "1", {"before": "0", "after": "3"}), ("B", "2", {"before": "0", "after": "3"})]
    # It moves while the window is open: the same question, the same card version — and what was not shown is not accepted.
    now_, again = _again(sessions, [_his_row("A", 1, scrap=4), _his_row("B", 2, scrap=3)], "v4", 15)
    assert again["changed", "КБ1"]["id"] == items["changed", "КБ1"]["id"] and len(_rows(sessions)) == 1 and now_ == version == 1
    with pytest.raises(ConcurrentKitsetUpdate, match="посмотрите ещё раз"):
        _decide(sessions, items["changed", "КБ1"], True, version)
    assert _state(sessions)[0][PROJECT] == card
    _decide(sessions, again["changed", "КБ1"], True, version)
    assert [(row.per_unit, row.scrap_pct) for row in _state(sessions)[0][PROJECT].assembly("КБ1").components] == [(1, 4), (2, 3)]


def test_no_field_of_his_variant_is_accepted_unseen(sessions):
    """A new row brings its name, link and supplier: they move inside the question as well."""
    ours = (KitComponent("A", "Соед", per_unit=D(1)),)
    seen = [_his_row("A", 1), _his_row("N", 2)]
    version, items = _one_kb(sessions, ours, seen)
    for minute, change in enumerate(({"supplier": "Другой"}, {"link": "https://x.example/2"}, {"name": "Имя"}, {"in_kp": "нет"}), start=1):
        _again(sessions, [_his_row("A", 1), _his_row("N", 2, **change)], f"v{minute + 1}", 5 * minute)
        with pytest.raises(ConcurrentKitsetUpdate, match="посмотрите ещё раз"):
            _decide(sessions, items["changed", "КБ1"], True, version)
    version, now_ = _again(sessions, seen, "v9", 60)
    assert now_["changed", "КБ1"]["variant"] == items["changed", "КБ1"]["variant"]
    _decide(sessions, items["changed", "КБ1"], True, version)
    assert _rows(sessions) == [("changed", "КБ1", "accepted")]


def test_a_decision_holds_a_kb_whose_index_is_typed_with_a_latin_letter(sessions):
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        uow.kitsets.save(_kitset(PROJECT, "АО «Заказчик»", KitAssembly("KБ1", "Жгут", D(10), (KitComponent("A", "Соед", per_unit=D(1)),))))
        uow.commit()
    _stage(sessions, "В работе", kb="КБ1")
    version, items = _again(sessions, [_his_row("A", 2)], "v1", 0)
    _decide(sessions, items["changed", "KБ1"], False, version)
    _stage(sessions, "авто", kb="КБ1")
    before = _state(sessions)[0][PROJECT]
    _again(sessions, [_his_row("A", 2)], "v2", 5)
    assert _state(sessions)[0][PROJECT] == before and _rows(sessions) == [("changed", "KБ1", "kept")]


def test_scrap_asks_only_when_it_counts():
    """`SCRAP_APPLIED` on — «% брака» changes what is bought and issued: a difference in it is then a question. Turn both."""
    from app.modules.techcards import kitsets, partner_feed

    assert partner_feed.SCRAP_ASKS == kitsets.SCRAP_APPLIED


@pytest.mark.parametrize("typed", [7, 0])
def test_a_number_a_person_typed_is_an_answer_until_he_sends_another(sessions, typed):
    ours = KitComponent("A", "Соед", per_unit=D(typed), src_per=D(2), scrap_pct=D(0), src_scrap=D(0))
    rest = KitComponent("B", "Соед", per_unit=D(1), src_per=D(1), scrap_pct=D(0), src_scrap=D(0))
    _version, items = _one_kb(sessions, (ours, rest), [_his_row("A", 2), _his_row("B", 1)])
    assert items == {} and _rows(sessions) == []
    _version, items = _again(sessions, [_his_row("A", 2), _his_row("B", 1)], "v2", 5)
    assert items == {}
    check = {"generated_at": None, "projects": [_project(PROJECT, "v2", [{**_kb("КБ1", _his_row("A", 2), _his_row("B", 1)), "name": "Жгут"}])]}
    assert "Не спросим: наше число отличается от партнёрского у строки — строк 1, КБ 1" in _reconcile(
        sessions, check, pp.Mode.REPORT, dry_run=True)
    version, items = _again(sessions, [_his_row("A", 3), _his_row("B", 1)], "v3", 10)
    assert [(row["art"], row["before"], row["after"], row["typed"]) for row in items["changed", "КБ1"]["rows"]] == [
        ("A", str(typed), "3", True)]
    _decide(sessions, items["changed", "КБ1"], False, version)
    _version, items = _again(sessions, [_his_row("A", 3), _his_row("B", 1)], "v4", 15)
    assert items == {} and _state(sessions)[0][PROJECT].assembly("КБ1").components[0] == ours


def test_a_row_with_a_typed_number_he_drops_is_asked_about(sessions):
    ours = (KitComponent("A", "Соед", per_unit=D(7), src_per=D(2)), KitComponent("B", "Соед", per_unit=D(1), src_per=D(1)))
    _version, items = _one_kb(sessions, ours, [_his_row("B", 1)])
    assert [(row["art"], row["change"]) for row in items["changed", "КБ1"]["rows"]] == [("A", "removed")]


def test_another_type_is_a_question_and_a_row_in_no_kit_is_not(sessions):
    version, items = _one_kb(sessions, (
        KitComponent("B", "Соед", per_unit=D(1), scrap_pct=D(3)), KitComponent("C", "Соед", per_unit=D(0), scrap_pct=D(0)),
    ), [_his_row("B", 1, scrap=3, type="Провод"), _his_row("C", 0, scrap=9, type="Провод")])
    item = items["changed", "КБ1"]
    assert [(row["art"], row["type"]) for row in item["rows"]] == [("B", {"before": "Соед", "after": "Провод"})] and item["same"] == 0
    [event] = _events(sessions, pp.SKIPPED_EVENT)
    assert event["summary"] == "КБ1 B тип: Соед → Провод"
    _decide(sessions, item, True, version)
    assert [row.type for row in _state(sessions)[0][PROJECT].assembly("КБ1").components] == ["Провод", "Соед"]


def test_nothing_visible_is_no_question_and_accepting_writes_nothing_unseen(sessions):
    ours = KitComponent("A", "Соед", name="Имя из ERP", per_unit=D(1), scrap_pct=D(0), supplier="Наш", in_kp="да")
    _version, items = _one_kb(sessions, (ours,), [_his_row("A", 1, scrap=0, supplier="Его", in_kp="нет", link="https://x.example")])
    assert items == {} and _rows(sessions) == []
    _poll(sessions, {"generated_at": None, "projects": [_project(PROJECT, "v2", [
        {**_kb("КБ1", _his_row("A", 2, scrap=0, supplier="Его", in_kp="нет", link="https://x.example")), "name": "Жгут"}])]}, 5)
    version, items = _open(sessions)
    _decide(sessions, items["changed", "КБ1"], True, version)
    [row] = _state(sessions)[0][PROJECT].assembly("КБ1").components
    assert row == replace(ours, per_unit=D(2), src_per=D(2), src_scrap=D(0))


def test_the_calc_lines_a_kb_never_read_stay_unread_after_accepting(sessions):
    _asked(sessions)
    assert _state(sessions)[0][PROJECT].assembly("КБ2").calc_ops is None
    version, items = _open(sessions)
    _decide(sessions, items["changed", "КБ2"], True, version)
    card = _state(sessions)[0][PROJECT]
    assert card.assembly("КБ2").calc_ops is None and card.calc_source.startswith("https://")  # still read from the calculation


# ── the decision outlives the history ──


@pytest.mark.parametrize("keep", [True, False])
def test_a_kb_with_a_question_or_a_kept_answer_is_not_rewritten_when_its_history_is_gone(sessions, keep):
    _case(sessions)
    _stage(sessions, "В работе", kb="КБ2")
    _poll(sessions, _case_feed(theirs=CHANGED))
    version, items = _open(sessions)
    if keep:
        _decide(sessions, items["changed", "КБ2"], False, version)
    _stage(sessions, "авто", kb="КБ2")
    before = _state(sessions)[0][PROJECT].assembly("КБ2")
    _poll(sessions, _case_feed("v2", {**CHANGED, "КБ2": ("205", "Z1", "Z2")}), 5)
    assert _state(sessions)[0][PROJECT].assembly("КБ2") == before
    assert _rows(sessions) == [("changed", "КБ2", "kept" if keep else "withdrawn"), ("changed", "КБ2", None)]
    version, items = _open(sessions)
    assert items["changed", "КБ2"]["why"] == flow.DECIDED if keep else True
    _decide(sessions, items["changed", "КБ2"], True, version)  # his variant taken: from now on the feed leads this КБ again
    _poll(sessions, _case_feed("v3", {**CHANGED, "КБ2": ("205", "Z1", "Z3")}), 10)
    assert [row.article for row in _state(sessions)[0][PROJECT].assembly("КБ2").components if row.per_unit] == ["Z1", "Z3"]


def test_a_new_kb_never_gets_an_index_with_somebody_elses_work(sessions):
    _case(sessions)
    _good(sessions, kb="КБ6", accepted=D(5))  # a КБ the card has lost
    _issue(sessions, PROJECT, "КБ8")
    _poll(sessions, _case_feed(theirs={**OURS, "КБ6": ("601", "F1")}))
    version, items = _open(sessions)
    item = items["new", "КБ9"]
    assert item["partner_index"] == "КБ6" and item["why"] == "есть движение готовой продукции"
    assert _decide(sessions, item, True, version).index == "КБ9"
    assert [kb.index for kb in _state(sessions)[0][PROJECT].assemblies] == [*OURS, "КБ9"]


# ── a project he no longer sends, a КБ or a project out of the order ──


def _others(*numbers):
    return [_project(number, "o1", [_kb("КБ1", _row("A", 1))]) for number in numbers]


def test_questions_close_when_the_project_leaves_the_feed_and_his_old_variant_is_not_accepted(sessions):
    others = _others("101К.1", "102К.1", "103К.1", "104К.1")
    _case(sessions)
    _issue(sessions, PROJECT, "КБ2")
    feed = _case_feed(theirs=CHANGED)
    _poll(sessions, {**feed, "projects": [*feed["projects"], *others]})
    gone = {"generated_at": None, "projects": others}
    _poll(sessions, gone, 5)
    version, items = _open(sessions)
    with pytest.raises(KitsetValidationError, match="больше не присылает"):
        _decide(sessions, items["changed", "КБ2"], True, version)
    assert _open(sessions)[0] == version and _rows(sessions) == [("changed", "КБ2", None)]
    _poll(sessions, gone, 10)
    text = _poll(sessions, gone, 15)
    assert _rows(sessions) == [("changed", "КБ2", "withdrawn")] and f"вопросы закрыты — проекта нет в ленте: {PROJECT}" in text
    _poll(sessions, {**feed, "projects": [*feed["projects"], *others]}, 20)  # it is back, the difference too
    assert _rows(sessions) == [("changed", "КБ2", "withdrawn"), ("changed", "КБ2", None)]


def test_an_excluded_projects_questions_close_and_keeping_ours_always_goes(sessions, monkeypatch):
    _asked(sessions)
    version, items = _open(sessions)
    monkeypatch.setenv(pp.EXCLUDE_ENV, PROJECT)
    with pytest.raises(KitsetValidationError, match="больше не присылает"):
        _decide(sessions, items["changed", "КБ2"], True, version)
    pp.reconcile(_case_feed(theirs=CHANGED), pp.Mode.FULL, NOW + timedelta(minutes=5), sessions, False, pp.load_exclude())
    assert _rows(sessions) == [("changed", "КБ2", "withdrawn")]


def test_a_kb_off_the_order_and_a_cancelled_project_are_not_asked_about(sessions):
    _asked(sessions, issue=("КБ2", "КБ3"))
    assert _rows(sessions) == [("changed", "КБ2", None), ("changed", "КБ3", None)]
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        uow.kitsets.save(uow.kitsets.get(PROJECT).excluded("КБ2", reason="не нужна", who="Технолог", now=NOW))
        uow.commit()
    assert _open(sessions)[1].keys() == {("changed", "КБ3")}  # gone from the card at once
    _poll(sessions, _case_feed(theirs=CHANGED), 5)
    assert _rows(sessions) == [("changed", "КБ2", "withdrawn"), ("changed", "КБ3", None)]
    with SqlAlchemyProductionUnitOfWork(sessions) as uow:
        uow.plan_events.add(PlanEvent(project=PROJECT, occurred_at=NOW, who="М", kind=PLAN_KINDS["status"], value="Отменён", text="отмена"))
        uow.commit()
    before = _state(sessions)[0][PROJECT]
    _poll(sessions, _case_feed("v2", {**CHANGED, "КБ3": ("207", "C8")}), 10)
    assert [row[2] for row in _rows(sessions)] == ["withdrawn", "withdrawn"]
    assert _state(sessions)[0][PROJECT].assembly("КБ3") == before.assembly("КБ3")  # not asked, not rewritten either


# ── the check before a release ──


def test_the_dry_run_counts_the_questions_the_poll_would_open_and_writes_nothing(sessions):
    _case(sessions)
    for index in ("КБ2", "КБ4"):
        _issue(sessions, PROJECT, index)
    feed = _case_feed(theirs={key: CHANGED[key] for key in ("КБ1", "КБ2", "КБ3")})
    state = _state(sessions)
    text = _reconcile(sessions, feed, pp.Mode.REPORT, dry_run=True)
    assert ("Вопросов встанет: 2 по 1 проектам; уже открыто, ждут решения: 0 по 0 проектам\n  название / обозначение: 1 · тираж: 0 · строки состава: 1 · партнёр убрал КБ: 1 · "
            "новая КБ на занятом номере: 0\n") in text and _state(sessions) == state and _rows(sessions) == []
    _poll(sessions, feed), _poll(sessions, feed, 5)  # the КБ only ours is asked about by the second poll
    assert len(_rows(sessions)) == 2

    def said(sent=feed):
        text = _reconcile(sessions, sent, pp.Mode.REPORT, dry_run=True)
        return next(line for line in text.splitlines() if line.startswith("Вопросов встанет")), [
            line for line in text.splitlines() if line.startswith(f"  {PROJECT} — ")]

    assert said() == ("Вопросов встанет: 0 по 0 проектам; уже открыто, ждут решения: 2 по 1 проектам", [f"  {PROJECT} — КБ2 (4), КБ4 (3)"])
    version, items = _open(sessions)
    _decide(sessions, items["changed", "КБ2"], False, version)  # decided on the same variant: neither new nor open
    assert said() == ("Вопросов встанет: 0 по 0 проектам; уже открыто, ждут решения: 1 по 1 проектам", [f"  {PROJECT} — КБ4 (3)"])
    other = _case_feed("v2", {"КБ1": CHANGED["КБ1"], "КБ2": ("205", "Z2"), "КБ3": CHANGED["КБ3"]})  # and another one is new again
    assert said(other)[0] == "Вопросов встанет: 1 по 1 проектам; уже открыто, ждут решения: 1 по 1 проектам"
    assert len(_rows(sessions)) == 2


def test_the_dry_run_works_on_a_base_without_the_table_yet(sessions):
    _case(sessions)
    _issue(sessions, PROJECT, "КБ2")
    PartnerQuestionRow.__table__.drop(sessions.kw["bind"])
    assert "Вопросов встанет: 1 по 1 проектам" in _reconcile(sessions, _case_feed(theirs=CHANGED), pp.Mode.REPORT, dry_run=True)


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
    assert http.get(URL).status_code == 200 and http.post(f"{URL}/{item['id']}", json={"accept": True, "version": 2, "variant": item["variant"]}).status_code == 403
    _as(None)
    assert http.get(URL).status_code == 403
    _as("edit")
    assert http.post(f"{URL}/{item['id']}", json={"accept": "yes", "version": 2}).status_code == 422
    stale = http.post(f"{URL}/{item['id']}", json={"accept": True, "version": 1})
    assert stale.status_code == 409 and "обновите" in stale.json()["detail"]
    unseen = http.post(f"{URL}/{item['id']}", json={"accept": True, "version": 2})  # a page loaded before this field
    assert unseen.status_code == 409 and "посмотрите ещё раз" in unseen.json()["detail"]
    done = http.post(f"{URL}/{item['id']}", json={"accept": True, "version": 2, "variant": item["variant"]})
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
