"""The partner's feed never rewrites a КБ that has been worked on (28.12.2026: the first merge laid the partner's list over
ours by КБ index — issued and shipped КБ took other designations and lost their rows). Invented numbers and names."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from functools import partial
import os
import random
import threading
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, update
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

import app.main  # noqa: F401 — the whole schema
from app.modules.fulfillment.application import (
    CreateFulfillmentCommand, VersionedFulfillmentCommand, cancel_fulfillment, create_fulfillment,
)
from app.modules.fulfillment.domain import FulfillmentLine
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
from app.modules.production.domain import MARKS_ISSUED_EVENT, FinishBasis, ProductionOperation, ProductionStatus, ProductionTask
from app.modules.production.infrastructure import ProductionTaskDeliveryRow, SqlAlchemyProductionUnitOfWork
from app.modules.production.plan import KIT_STAGES, PLAN_KINDS, KbProgress, PlanEvent
from app.modules.requests.application import CreateRequestsCommand, create_requests
from app.modules.requests.domain import DEFAULT_CATEGORY, DELIVERY_POINTS, RequestDraft, RequestStatus
from app.modules.requests.infrastructure import RequestRow, SqlAlchemyUnitOfWork as SqlAlchemyRequestsUnitOfWork
from app.modules.shipping.domain import FinishedGood
from app.modules.shipping.infrastructure import FinishedGoodRow, SqlAlchemyShippingUnitOfWork
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.kitsets import KitAssembly, KitComponent, KitLot
from app.modules.techcards.partner_feed import MOVED, accepted_assembly, pair_assemblies, parse_feed, write_from_partner
from app.modules.warehouse.domain import StockLot
from app.shared.events import AuditEvent
from app.shared.persistence import create_schema
from app.workflows import kitset_reserve
from app.workflows import partner_projects as pp
from tests.factories import Actor
from tests.workflows.fixtures import partner_merge_as_main as as_main
from tests.workflows.test_partner_projects import (  # noqa: F401
    LATER, NOW, _events, _issue, _kitset, _project, _reconcile, _row, _state, sessions,
)

D = Decimal
PROJECT = "777К.2"
BY = Actor(name="Технолог", department="Производство")


# ── any feed, any contact ──


def _live(assembly):
    return {(row.article, row.per_unit, row.tolling) for row in assembly.components if row.per_unit > 0}


def _identity(assembly):
    return assembly.name, assembly.run, _live(assembly)


def _random_kitset(rnd):
    assemblies = []
    for number in range(1, rnd.randint(2, 7)):
        rows = []
        for place in range(rnd.randint(0, 5)):
            per = D(rnd.choice(["0", "1", "2", "0.5"]))
            src = rnd.choice([None, per, D("9")])
            rows.append(KitComponent(f"A{number}-{place % 4}", rnd.choice(["Соед", "Провод"]), per_unit=per, src_per=src,
                                     src_scrap=src and D("0"), manual=rnd.random() < 0.2, tolling=rnd.random() < 0.1))
        assemblies.append(KitAssembly(f"КБ{number}", f"Сборка АБВГ.{number:03d}", D(rnd.choice([10, 60])), tuple(rows),
                                      run_manual=rnd.random() < 0.2))
    return _kitset(PROJECT, "АО «Заказчик»", *assemblies)


def _raw_feed(rnd, ours, number=PROJECT, version="v1"):
    """Our own list as the partner might hold it: КБ reordered, removed, renamed, inserted, rows changed, a run of 0."""
    kbs = [{"name": item.name, "run": int(item.run), "components": [
        _row(row.article, str(row.per_unit), type_=row.type, tolling=row.tolling) for row in item.components]}
        for item in ours.assemblies]
    for _ in range(rnd.randint(1, 5)):
        kind = rnd.choice(["reorder", "remove", "rename", "insert", "rows", "run", "tolling", "scrap"])
        kb = rnd.choice(kbs) if kbs else None
        if kind == "insert":
            kbs.insert(rnd.randint(0, len(kbs)), {"name": f"Сборка Н.{rnd.randint(1, 9)}", "run": 5,
                                                  "components": [_row("NEW", 1)]})
        elif kb is None:
            continue
        elif kind == "reorder":
            rnd.shuffle(kbs)
        elif kind == "remove":
            kbs.remove(kb)
        elif kind == "rename":
            kb["name"] = f"Сборка П.{rnd.randint(1, 9)}"
        elif kind == "rows":
            kb["components"] = [*kb["components"][1:], _row(f"X{rnd.randint(1, 3)}", rnd.choice(["1", "3"]))]
        elif kind == "run":
            kb["run"] = rnd.choice([0, 7])
        elif kind == "scrap":
            for row in kb["components"]:
                row["scrap"] = 3
        else:
            for row in kb["components"]:
                row["tolling"] = not row.get("tolling")
    return _project(number, version, [{**kb, "index": f"КБ{place}"} for place, kb in enumerate(kbs, start=1)])


def _random_feed(rnd, ours):
    return parse_feed({"generated_at": "2026-12-04T09:00:00", "projects": [_raw_feed(rnd, ours)]}).projects[0]


def _renumbered(ours, partner):
    """His list under our indexes, as `pair_assemblies` reads it, and the КБ of his that find no place of their own."""
    pairs = pair_assemblies(ours.assemblies, partner.assemblies)
    mine = {place: ours.assemblies[number].index for number, place in pairs.items()}
    taken = {item.index for item in ours.assemblies}
    homeless = {item.index for place, item in enumerate(partner.assemblies) if place not in mine and item.index in taken}
    return replace(partner, assemblies=tuple(
        replace(item, index=mine.get(place, item.index)) for place, item in enumerate(partner.assemblies)
        if place in mine or item.index not in taken)), homeless


@pytest.mark.parametrize("first_contact", [True, False])
def test_whatever_the_partner_sends_a_kb_with_a_history_stays_as_it_is_and_the_others_change_as_before(first_contact):
    held_seen = homeless_seen = moved = 0
    for seed in range(600):
        rnd = random.Random(seed)
        ours = _random_kitset(rnd)
        partner = _random_feed(rnd, ours)
        worked = {item.index for item in ours.assemblies if rnd.random() < 0.5}
        his, homeless = _renumbered(ours, partner)
        plain = as_main.write_from_partner(his, ours, who="П", now=NOW, first_contact=first_contact)
        same = write_from_partner(partner, ours, who="П", now=NOW, first_contact=first_contact)
        # No history — the merge main had, over his list read under our numbers, changes and all.
        assert same.kitset == plain.kitset and {(item.kind, item.index) for item in same.held} == {("new", i) for i in homeless}
        assert [vars(item) for item in same.changes if item.kind != MOVED] == [vars(item) for item in plain.changes], seed
        merge = write_from_partner(partner, ours, who="П", now=NOW, first_contact=first_contact,
                                   protected=worked.__contains__)
        assert [item.index for item in merge.kitset.assemblies] == [item.index for item in plain.kitset.assemblies]
        held = {item.index for item in merge.held if item.kind != "new"}
        assert held <= worked and {item.index for item in merge.held if item.kind == "new"} == homeless
        for before in ours.assemblies:
            after, unguarded = merge.kitset.assembly(before.index), plain.kitset.assembly(before.index)
            if before.index not in worked:
                assert after == unguarded, seed
                continue
            assert after == before, seed  # the whole КБ: nothing of the feed is noted in it
            # Nothing is dropped in silence: what the merge would have changed is held.
            if _identity(unguarded) != _identity(before):
                assert before.index in held, seed
        assert not {change.index for change in merge.changes} & worked  # and is not told as applied
        # There is a question exactly while accepting would change something: accepted, he has nothing left to ask.
        accepted = replace(ours, assemblies=tuple(
            accepted_assembly(item, next(held.partner for held in merge.held if held.index == item.index and held.kind != "new"),
                              index=item.index) if item.index in held else item for item in ours.assemblies))
        again = write_from_partner(partner, accepted, who="П", now=NOW, first_contact=first_contact, protected=worked.__contains__)
        renamed = {item.index for item in accepted.assemblies} if pair_assemblies(accepted.assemblies, partner.assemblies) != (
            pair_assemblies(ours.assemblies, partner.assemblies)) else set()  # his name may make it another КБ of the list
        assert renamed or not [item for item in again.held if item.kind != "new"], seed
        held_seen, homeless_seen = held_seen + len(held), homeless_seen + len(homeless)
        moved += sum(item.kind == MOVED for item in same.changes)
    assert held_seen > 200 and homeless_seen > 50 and moved > 200


def test_a_list_in_another_order_is_the_same_list():
    for seed in range(200):
        rnd = random.Random(seed)
        ours = replace(_random_kitset(rnd), calc_source=f"partner:{PROJECT}")
        kbs = list(_raw_feed(random.Random(0), ours)["assemblies"])
        plain = [{"name": item.name, "run": int(item.run), "components": [
            _row(row.article, str(row.per_unit), type_=row.type, tolling=row.tolling) for row in item.components]}
            for item in ours.assemblies]
        rnd.shuffle(plain)
        feed = {"generated_at": "2026-12-04T09:00:00", "projects": [_project(PROJECT, "v1", [
            {**kb, "index": f"КБ{place}"} for place, kb in enumerate(plain, start=1)])]}
        merge = write_from_partner(parse_feed(feed).projects[0], ours, who="П", now=NOW, protected=lambda index: True)
        assert merge.held == () and merge.kitset.assemblies == ours.assemblies, (seed, len(kbs))


@pytest.mark.parametrize("ours, theirs, pairs", [
    # his list has one КБ more in front: every КБ of ours is found under its new number
    ([("КБ1", "АБВГ.001.02.00000.206.00"), ("КБ2", "АБВГ.001.02.00000.207.00")],
     [("КБ1", "АБВГ.001.02.00000.205.00"), ("КБ2", "АБВГ.001.02.00000.206.00"), ("КБ3", "АБВГ.001.02.00000.207.00")], {0: 1, 1: 2}),
    # the designation decides, not the words around it; the execution belongs to it
    ([("КБ1", "Жгут НСАМ.685621.028")], [("КБ1", "Кабель НСАМ.685621.028-01"), ("КБ2", "Кабель НСАМ.685621.028")], {0: 1}),
    # no designation: the whole name, spaces and case aside
    ([("КБ1", "Кабель  кулера"), ("КБ2", "Шлейф Т01")], [("КБ1", "шлейф т01"), ("КБ2", "Кабель кулера")], {0: 1, 1: 0}),
    # a name that stands twice tells nothing: the index
    ([("КБ1", "Кабельная сборка"), ("КБ2", "Кабельная сборка")], [("КБ1", "Кабельная сборка"), ("КБ2", "Кабельная сборка")], {0: 0, 1: 1}),
    ([("КБ1", "А"), ("КБ2", "Б"), ("КБ3", "Б")], [("КБ1", "Б"), ("КБ2", "В")], {0: 0, 1: 1}),
    # neither side knows the other's designation: a renamed КБ, the index
    ([("КБ1", "АБВГ.001.02.00000.206.00")], [("КБ1", "АБВГ.001.02.00000.999.00")], {0: 0}),
    # an index typed with Latin letters, in either list
    ([("КБ5", "")], [("KБ5", "Новое имя")], {0: 0}), ([("KБ5", "")], [("КБ5", "Новое имя")], {0: 0}),
    ([("КБ1", "А")], [], {}), ([], [("КБ1", "А")], {}),
])
def test_a_kb_is_paired_by_what_it_is_and_only_then_by_its_index(ours, theirs, pairs):
    project = parse_feed({"generated_at": None, "projects": [_project(PROJECT, "v1", [
        {"index": index, "name": name, "run": 1, "components": []} for index, name in theirs])]}).projects[0]
    assert pair_assemblies([KitAssembly(index, name, D(1)) for index, name in ours], project.assemblies) == pairs


# ── the case: the partner numbers the same КБ otherwise ──


def _sb(number):
    return f"Кабельная сборка АБВГ.001.02.00000.{number}.00"


OURS = {"КБ1": ("201", "A1", "A2"), "КБ2": ("206", "B1", "B2"), "КБ3": ("207", "C1"), "КБ4": ("208", "D1", "D2"),
        "КБ5": ("501", "E1", "E2")}
THEIRS = {"КБ1": ("201", "A1", "A2"), "КБ2": ("205", "Z1"), "КБ3": ("206", "B1", "B2"), "КБ4": ("207", "C1")}


# The same list with КБ2 replaced by another КБ and КБ3 rebuilt: no designation of ours stands elsewhere.
CHANGED = {**OURS, "КБ2": ("205", "Z1"), "КБ3": ("207", "C9")}


def _case(sessions, **assemblies):
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        uow.kitsets.save(_kitset(PROJECT, "АО «Заказчик»", *(
            KitAssembly(index, _sb(number), D(60), tuple(KitComponent(art, "Соед", per_unit=D(1)) for art in arts))
            for index, (number, *arts) in OURS.items())))
        uow.commit()


def _case_feed(version="v1", theirs=THEIRS):
    return {"generated_at": "2026-12-23T09:00:00", "projects": [_project(PROJECT, version, [
        {"index": index, "name": _sb(number), "run": 60, "components": [_row(art, 1, type_="Соед") for art in arts]}
        for index, (number, *arts) in theirs.items()])]}


def test_the_first_merge_over_a_calc_project_in_work_changes_nothing_and_asks_what_it_must(sessions):
    _case(sessions)
    for index in OURS:
        _issue(sessions, PROJECT, index)
    before = _state(sessions)[0][PROJECT]

    # His 206 and 207 are our КБ2 and КБ3 whatever their numbers: nothing to ask. His 205 is a КБ we do not have.
    text = _reconcile(sessions, _case_feed(), pp.Mode.FULL)
    kitsets, links, _ = _state(sessions)
    assert kitsets[PROJECT] == before  # not even a version
    assert _events(sessions) == [] and links[PROJECT].adopted_at == NOW
    [event] = _events(sessions, pp.SKIPPED_EVENT)
    assert event["kbs"] == "новая КБ2 (1)" and _sb("205") in event["summary"] and event["why"] == "КБ2: под этим индексом у нас другая КБ"
    assert f"Не применено: КБ с историей: {PROJECT} — новая КБ2 (1)" in text

    # The next poll of the same version asks about 208 and 501: he does not have them, and used to empty them here.
    _reconcile(sessions, _case_feed(), pp.Mode.FULL, now=LATER)
    assert _state(sessions)[0][PROJECT] == before
    assert _events(sessions, pp.SKIPPED_EVENT)[-1]["kbs"] == "КБ4 (3), КБ5 (3)"


def test_a_feed_that_agrees_with_our_kbs_skips_nothing(sessions):
    _case(sessions)
    _issue(sessions, PROJECT, "КБ1")
    before = _state(sessions)[0][PROJECT]
    text = _reconcile(sessions, _case_feed(theirs=OURS), pp.Mode.FULL)
    kitsets, links, _ = _state(sessions)
    assert kitsets[PROJECT].assembly("КБ1") == before.assembly("КБ1") and _events(sessions, pp.SKIPPED_EVENT) == []
    assert links[PROJECT].last_applied_version == "v1" and pp.NOT_APPLIED not in text


# ── what a history is ──


def _task(sessions, status=ProductionStatus.RUNNING, project=PROJECT, kb="КБ2"):
    task = replace(ProductionTask.create(
        number=f"T-{project}-{kb}", source_idempotency_key=f"t-{project}-{kb}", source_fingerprint="fp", project=project,
        item=kb, name="Жгут",
        quantity=4, fulfillment_request_id=None, deadline=None, launched_by="Мастер", created_at=NOW,
        operations=(ProductionOperation.create(position=1, code="OP", stage="Резка", description="", quantity=4,
                                               seconds_per_unit=D(60), setup_seconds=D(0)),),
    ), status=status, **({"finished_at": NOW, "finished_by": "Мастер", "finish_basis": FinishBasis.STAGES}
                         if status is ProductionStatus.DONE else {}))
    with SqlAlchemyProductionUnitOfWork(sessions) as uow:
        uow.production.add(task)
        uow.commit()


def _reported(sessions):
    _task(sessions, ProductionStatus.CANCELLED)
    with SqlAlchemyProductionUnitOfWork(sessions) as uow:
        [task] = uow.production.for_project(PROJECT)
        uow.session.add(ProductionTaskDeliveryRow(id=uuid4(), task_id=task.id, quantity=1, delivered_at=NOW,
                                                  delivered_by="Мастер", site="ЖУК"))
        uow.commit()


def _printed(sessions):
    """The marks went out to the ЭТК screen, nobody began the work, the task was cancelled."""
    _task(sessions, ProductionStatus.CANCELLED)
    with SqlAlchemyProductionUnitOfWork(sessions) as uow:
        [task] = uow.production.for_project(PROJECT)
        uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=task.id, event_type=MARKS_ISSUED_EVENT, actor=BY, occurred_at=NOW,
                                 details={"first": 1, "last": 4}))
        uow.commit()


def _lot(sessions):
    """A ГРН in a row, nothing held: the lot is gone or taken by another."""
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        card = uow.kitsets.get(PROJECT)
        kb = card.assembly("КБ2")
        lot = KitLot(lot_id=None, warehouse="ЦАР", grn="ГРН-77")
        uow.kitsets.save(replace(card, version=card.version + 1, assemblies=tuple(
            replace(kb, components=(replace(kb.components[0], lot=lot), *kb.components[1:])) if item is kb else item
            for item in card.assemblies)))
        uow.commit()


def _kit(sessions, cancel=False, project=PROJECT, kb="КБ2"):
    request = create_fulfillment(CreateFulfillmentCommand(
        idempotency_key=f"kit-{project}-{kb}", purpose=f"{project} · {kb} · Жгут", deadline=date(2026, 12, 30), actor=BY, now=NOW,
        lines=(FulfillmentLine.create(article="B1", name="B1", unit="шт", requirement=D(60)),),
    ), SqlAlchemyFulfillmentUnitOfWork(sessions))
    if cancel:
        cancel_fulfillment(VersionedFulfillmentCommand(request_id=request.id, expected_version=request.version, actor=BY,
                                                       now=NOW), SqlAlchemyFulfillmentUnitOfWork(sessions))


def _reserve(sessions, project=PROJECT, kb="КБ2"):
    """A technologist picks the ГРН of the first row that takes one: the card and the reserve, as the screen does it."""
    cards, stock = (lambda: SqlAlchemyTechcardsUnitOfWork(sessions)), (lambda: SqlAlchemyFulfillmentUnitOfWork(sessions))
    with cards() as uow:
        rows = uow.kitsets.get(project).assembly(kb).components
    place = next(place for place, row in enumerate(rows) if _takes_a_lot(rows, place))
    lot = StockLot.create(
        warehouse="ЦАР", grn=f"FRX.26.{uuid4().int % 10**7:07d}", package="", name="Партия", item_type="Комплектующие",
        purpose="Склад", unit=rows[place].unit, quantity=D(100000), storage_location="1A1", source_receiving_ids=("r",),
        article=rows[place].article)
    with stock() as uow:
        uow.warehouse.add(lot)
        uow.commit()
    kitset_reserve.save_rows(project, [{
        "index": kb, "art": rows[place].article, "pos": place, "lot": {"lot_id": str(lot.id), "warehouse": "ЦАР", "grn": lot.grn},
    }], BY, NOW, cards, stock)
    with stock() as uow:
        assert [item.item_index for item in uow.kit_reserves.for_project(project) if item.active and item.grn == lot.grn] == [kb]


def _takes_a_lot(rows, place):
    first = next(at for at, row in enumerate(rows) if row.article == rows[place].article)
    return place == first and rows[place].per_unit > 0 and not rows[place].tolling


def _ordered(sessions, article="B2", cancel=False):
    """«Заказать недостающее»: the purchase names the project and the article, not a КБ."""
    [request] = create_requests(CreateRequestsCommand(
        creation_key="p", actor=BY, now=NOW, designation_base=PROJECT, to_procurement=True, drafts=(RequestDraft(
            purpose="Обеспечение производства", delivery_point=DELIVERY_POINTS[0], name="Разъём", item_type="Соед", quantity=D(60),
            unit="шт", quality_document="Нет", procurement_deadline=date(2027, 1, 30), planned_date=date(2027, 1, 30),
            project_reference=PROJECT, category=DEFAULT_CATEGORY, design_article=article, comment=""),),
    ), SqlAlchemyRequestsUnitOfWork(sessions))
    if cancel:
        with sessions() as session:
            session.execute(update(RequestRow).where(RequestRow.id == request.id).values(status=RequestStatus.CANCELLED.value))
            session.commit()


def _good(sessions, project=PROJECT, kb="КБ2", **moved):
    good = FinishedGood.create(project=project, item_index=kb, customer="АО", article=project + kb, name="Жгут", ordered=D(60),
                               unit="шт")
    with SqlAlchemyShippingUnitOfWork(sessions) as uow:
        uow.goods.add(good)
        if moved:
            uow.session.flush()
            uow.session.execute(update(FinishedGoodRow).where(FinishedGoodRow.id == good.id).values(**moved))
        uow.commit()


def _stage(sessions, *values, project=PROJECT, kb="КБ2", progress=None):
    """The project journal as the stage window (and the import of the shop's old plan) writes it."""
    with SqlAlchemyProductionUnitOfWork(sessions) as uow:
        for minute, value in enumerate(values):
            uow.plan_events.add(PlanEvent(project=project, occurred_at=NOW + timedelta(minutes=minute), who="Мастер",
                                          kind=PLAN_KINDS["stage"], item_index=kb, value=value, text=value))
        if progress is not None:
            uow.plan_events.add(PlanEvent(project=project, occurred_at=NOW, who="Мастер", kind=PLAN_KINDS["progress"],
                                          item_index=kb, progress=progress, text="Количество"))
        uow.commit()


@pytest.mark.parametrize("work, why", [
    (lambda s: _issue(s, PROJECT, "КБ2"), "ЭТК выдана"),
    (_task, "есть задание цеха"),
    (lambda s: _task(s, ProductionStatus.DONE), "есть задание цеха"),
    (lambda s: _reported(s), "есть отменённое задание, по которому работали"),
    (lambda s: _printed(s), "есть отменённое задание с выданными метками или номерами"),
    (_kit, "есть заявка на комплектацию"),
    (_reserve, "в составе выбран ГРН, есть резерв склада"),
    (lambda s: _lot(s), "в составе выбран ГРН"),
    (_ordered, "материал заказан"),
    (lambda s: _stage(s, "В работе", kb="KБ2"), "этап отмечен вручную"),
    (lambda s: _good(s, accepted=D(1)), "есть движение готовой продукции"),
    (lambda s: _good(s, accepted=D(2), shipped=D(2), sent=D(2)), "есть движение готовой продукции"),
    *((lambda s, stage=stage: _stage(s, stage), "этап отмечен вручную") for stage in KIT_STAGES[1:]),
    (lambda s: _stage(s, progress=KbProgress(run=60, started=5)), "этап отмечен вручную"),
])
def test_every_kind_of_work_keeps_the_kb(sessions, work, why):
    _case(sessions)
    work(sessions)
    before = _state(sessions)[0][PROJECT]
    _reconcile(sessions, _case_feed(theirs=CHANGED), pp.Mode.FULL)
    after = _state(sessions)[0][PROJECT]
    assert after.assembly("КБ2") == before.assembly("КБ2")
    assert [row.article for row in after.assembly("КБ3").components if row.per_unit] == ["C9"]  # nobody has worked on it
    [event] = _events(sessions, pp.SKIPPED_EVENT)
    assert event["why"] == f"КБ2: {why}"


@pytest.mark.parametrize("work", [
    lambda s: _task(s, ProductionStatus.CANCELLED), lambda s: _kit(s, cancel=True), _good, lambda s: None,
    lambda s: _stage(s, "Новый"), lambda s: _stage(s, "Отгружено", "авто"), lambda s: _stage(s, "В работе", "Новый"),
    lambda s: _stage(s, "Отгружено", kb="КБ3"), lambda s: _stage(s, "Отгружено", kb=""),
    lambda s: _stage(s, progress=KbProgress(run=60, started=0)),
    lambda s: _ordered(s, cancel=True), lambda s: _ordered(s, "ДРУГОЕ")])
def test_cancelled_work_a_cleared_stage_and_an_untouched_goods_row_are_no_history(sessions, work):
    _case(sessions)
    work(sessions)
    _reconcile(sessions, _case_feed(theirs=CHANGED), pp.Mode.FULL)
    assert _state(sessions)[0][PROJECT].assembly("КБ2").name == _sb("205")
    assert not [event for event in _events(sessions, pp.SKIPPED_EVENT) if "КБ2" in event["kbs"]]


WORK = {
    "issue": lambda s, project, kb: _issue(s, project, kb),
    "task": lambda s, project, kb: _task(s, project=project, kb=kb),
    "kit": lambda s, project, kb: _kit(s, project=project, kb=kb),
    "reserve": lambda s, project, kb: _reserve(s, project=project, kb=kb),
    "goods": lambda s, project, kb: _good(s, project=project, kb=kb, accepted=D(1)),
    "stage": lambda s, project, kb: _stage(s, random.Random(project + kb).choice(KIT_STAGES[1:]), project=project, kb=kb),
}


def test_poll_after_poll_no_kb_with_any_kind_of_history_changes(sessions):
    """The whole way, database included: random projects, a random kind of work on random КБ, four random versions of each
    project one after another — the first contact and the later ones."""
    rnd = random.Random(28122026)
    worked: dict[str, dict[str, object]] = {}
    kinds = {}
    for number in range(40):
        project = f"{700 + number}К.1"
        kitset = replace(_random_kitset(rnd), project=project)
        with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
            uow.kitsets.save(kitset)
            uow.commit()
        worked[project] = {}
        for assembly in kitset.assemblies:
            if rnd.random() < 0.5:
                kind = rnd.choice(list(WORK))
                if kind == "reserve" and not any(map(partial(_takes_a_lot, assembly.components), range(len(assembly.components)))):
                    kind = "issue"
                WORK[kind](sessions, project, assembly.index)
                worked[project][assembly.index] = _state(sessions)[0][project].assembly(assembly.index)
                kinds[project, assembly.index] = kind
    assert set(kinds.values()) == set(WORK)
    changed = 0
    for poll in range(1, 5):
        before = _state(sessions)[0]
        projects = [_raw_feed(rnd, before[project], project, f"v{poll}") for project in worked]
        _reconcile(sessions, {"generated_at": "2026-12-04T09:00:00", "projects": projects}, pp.Mode.FULL,
                   now=NOW + timedelta(minutes=5 * poll))
        after = _state(sessions)[0]
        for project, assemblies in worked.items():
            for index, assembly in assemblies.items():
                assert after[project].assembly(index) == assembly, (poll, project, index, kinds[project, index])
            changed += after[project].assemblies != before[project].assemblies
    assert changed > 40 and len(_events(sessions, pp.SKIPPED_EVENT)) > 40


def test_a_kb_taken_off_the_order_does_not_return_with_the_partners_change(sessions):
    _case(sessions)
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        uow.kitsets.save(uow.kitsets.get(PROJECT).excluded("КБ5", reason="не нужна", who="Технолог", now=NOW))
        uow.commit()
    _reconcile(sessions, _case_feed(theirs={**THEIRS, "КБ6": ("601", "F1")}), pp.Mode.FULL)
    with SqlAlchemyShippingUnitOfWork(sessions) as uow:
        goods = {good.item_index for good in uow.goods.for_project(PROJECT)}
    assert "КБ6" in goods and "КБ5" not in goods


def test_the_dry_run_names_the_kbs_it_would_leave_alone_and_writes_nothing(sessions):
    _case(sessions)
    _issue(sessions, PROJECT, "КБ2")
    before = _state(sessions)
    text = _reconcile(sessions, _case_feed(theirs=CHANGED), pp.Mode.FULL, dry_run=True)
    assert f"Не применено: КБ с историей, проектов 1:\n  {PROJECT} — КБ2 (4)" in text
    assert _state(sessions) == before


def test_the_release_before_this_rule_applies_nothing_skipped_after_a_rollback(sessions):
    """`last_applied_version` holds the partner's version itself: that is all the older code compares."""
    _case(sessions)
    _issue(sessions, PROJECT, "КБ2")
    _reconcile(sessions, _case_feed("v" * 255), pp.Mode.FULL)
    assert _events(sessions, pp.SKIPPED_EVENT) and _state(sessions)[1][PROJECT].last_applied_version == "v" * 255


def test_a_kb_the_card_lost_is_not_added_over_its_work(sessions):
    """Before 26.12.2026 «Обновить из расчёта» dropped a КБ from the card and left its request, ЭТК and goods row."""
    _case(sessions)
    _good(sessions, kb="КБ7")
    _issue(sessions, PROJECT, "КБ7")
    theirs = {**OURS, "КБ6": ("601", "F1"), "КБ7": ("701", "G1")}
    _reconcile(sessions, _case_feed(theirs=theirs), pp.Mode.FULL)
    ours = _state(sessions)[0][PROJECT]
    assert ours.assembly("КБ6") is not None and ours.assembly("КБ7") is None
    [event] = _events(sessions, pp.SKIPPED_EVENT)
    assert event["kbs"] == "новая КБ7 (1)" and event["why"] == "КБ7: ЭТК выдана" and _sb("701") in event["summary"]
    with SqlAlchemyShippingUnitOfWork(sessions) as uow:
        good = next(item for item in uow.goods.for_project(PROJECT) if item.item_index == "КБ7")
    assert (good.name, good.ordered) == ("Жгут", 60)
    _reconcile(sessions, _case_feed("v2", theirs), pp.Mode.FULL, now=LATER)
    assert _state(sessions)[0][PROJECT].assembly("КБ7") is None


def test_a_deleted_project_with_work_left_is_not_created_again_and_is_told_once(sessions, caplog):
    _good(sessions, accepted=D(5))
    with caplog.at_level("WARNING", logger=pp.__name__):
        text = _reconcile(sessions, _case_feed(), pp.Mode.FULL)
        assert f"{PROJECT}: не заведён — по этим КБ у нас уже есть работа: новая КБ2 (1)" in text
        _reconcile(sessions, _case_feed(), pp.Mode.FULL, now=LATER)
    kitsets, links, _ = _state(sessions)
    assert PROJECT not in kitsets and links[PROJECT].adopted_at is None
    [event] = _events(sessions, pp.SKIPPED_EVENT)
    assert event["why"] == "КБ2: есть движение готовой продукции"
    assert caplog.messages == [f"Не применено: КБ с историей: {PROJECT} — КБ 1: новая КБ2 (1)"]
    assert f"  {PROJECT} — новая КБ2 (1)" in _reconcile(sessions, _case_feed(), pp.Mode.FULL, dry_run=True)
    _reconcile(sessions, _case_feed("v2"), pp.Mode.FULL, now=LATER)
    assert len(_events(sessions, pp.SKIPPED_EVENT)) == 2


def test_work_of_other_kbs_does_not_hold_a_new_project(sessions):
    _good(sessions, kb="КБ9", accepted=D(5))
    _reconcile(sessions, _case_feed(), pp.Mode.FULL)
    assert PROJECT in _state(sessions)[0]


@pytest.mark.parametrize("mode", [pp.Mode.REPORT, pp.Mode.LINK, pp.Mode.FULL])
def test_only_the_check_a_person_runs_compares_every_project(sessions, monkeypatch, mode):
    _case(sessions)
    _issue(sessions, PROJECT, "КБ2")
    asked = []
    monkeypatch.setattr(pp, "_not_applied_preview", lambda *args: asked.append(mode) or ["сравнение"])
    assert "сравнение" not in _reconcile(sessions, _case_feed(), mode) and asked == []
    assert "сравнение" in _reconcile(sessions, _case_feed(), mode, dry_run=True)


def test_the_worker_log_says_what_was_not_applied_without_the_customer(sessions, caplog):
    _case(sessions)
    _issue(sessions, PROJECT, "КБ2")
    with caplog.at_level("WARNING", logger=pp.__name__):
        _reconcile(sessions, _case_feed(theirs=CHANGED), pp.Mode.FULL)
    assert caplog.messages == [f"Не применено: КБ с историей: {PROJECT} — КБ 1: КБ2 (4)"]
    assert "Заказчик" not in caplog.text


@pytest.mark.parametrize("work, why", [(_kit, "есть заявка на комплектацию"), (_ordered, "материал заказан")])
def test_work_written_while_the_poll_rewrote_its_kb_is_a_line_in_the_log(sessions, monkeypatch, caplog, work, why):
    """Committed before the check that follows the poll's commit. B2 is bought for the КБ2 there was: his has only Z1."""
    _case(sessions)
    check, states = pp._log_worked_meanwhile, []

    def after_the_commit(rewritten, factory):
        work(sessions)
        states.append((_state(sessions), len(_events(sessions))))
        check(rewritten, factory)
        states.append((_state(sessions), len(_events(sessions))))

    monkeypatch.setattr(pp, "_log_worked_meanwhile", after_the_commit)
    with caplog.at_level("WARNING", logger=pp.__name__):
        _reconcile(sessions, _case_feed(theirs=CHANGED), pp.Mode.FULL)
    assert caplog.messages == [f"{pp.WORKED_MEANWHILE}: {PROJECT} — КБ2 ({why})"]  # КБ3 is rewritten too: no work, no word
    assert "Заказчик" not in caplog.text and states[0] == states[1]


def test_a_poll_nobody_raced_or_whose_check_failed_goes_on(sessions, monkeypatch, caplog):
    _case(sessions)
    _kit(sessions, kb="КБ1")  # a КБ with work that the poll has not touched
    with caplog.at_level("WARNING", logger=pp.__name__):
        _reconcile(sessions, _case_feed(theirs=CHANGED), pp.Mode.FULL)
    assert caplog.messages == [] and _state(sessions)[0][PROJECT].assembly("КБ2").name == _sb("205")

    asked, read = [], pp.kb_history

    def broken(session, project, kitset=None):
        asked.append(project)
        if len(asked) > 1:  # the first is the merge's own
            raise RuntimeError("no connection")
        return read(session, project, kitset)

    monkeypatch.setattr(pp, "kb_history", broken)
    _reconcile(sessions, _case_feed("v2", {**CHANGED, "КБ2": ("205", "Z2")}), pp.Mode.FULL, now=LATER)
    assert len(asked) == 2 and caplog.messages == [f"partner project {PROJECT}: check after the merge failed"]
    rows = _state(sessions)[0][PROJECT].assembly("КБ2").components
    assert [row.article for row in rows if row.per_unit] == ["Z2"]


# ── two writers ──


@pytest.fixture()
def postgres():
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (the poll against an issue is not verified on PostgreSQL)")
    url = make_url(raw)
    if url.host not in {"localhost", "127.0.0.1", "::1"} or url.database != "erp_stock_test" or url.query:
        pytest.fail("PostgreSQL tests require loopback database erp_stock_test without URL options")
    url = url.set(drivername="postgresql+psycopg")
    schema = f"erp_partner_history_{uuid4().hex}"
    admin = create_engine(url, poolclass=NullPool)
    engine = create_engine(url, poolclass=NullPool, connect_args={
        "options": f"-cstatement_timeout=30000 -clock_timeout=20000 -csearch_path={schema}"})
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    try:
        create_schema(engine)
        yield sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def test_an_issue_that_is_being_written_while_the_poll_runs_keeps_its_kb(postgres):
    """The ЭТК of КБ2 is saved (the project lock is taken) but not committed: the poll waits for it, then sees it."""
    from app.modules.techcards.project_cards import ProjectTechcard, TechcardStatus

    _case(postgres)
    before = _state(postgres)[0][PROJECT]
    card = replace(ProjectTechcard.create(project=PROJECT, item_index="КБ2", product_name="Жгут", source_calculation="",
                                          deadline=None, now=datetime(2026, 12, 23, 9, 0)),
                   status=TechcardStatus.ISSUED, revision=1, document={"operations": []})
    failed = []

    def poll():
        try:
            _reconcile(postgres, _case_feed(theirs=CHANGED), pp.Mode.FULL)
        except BaseException as error:  # noqa: BLE001
            failed.append(error)

    thread = threading.Thread(target=poll)
    with SqlAlchemyTechcardsUnitOfWork(postgres) as uow:
        uow.techcards.save(card)
        uow.session.flush()
        thread.start()
        thread.join(3)
        assert thread.is_alive()  # it waits for the project lock
        uow.commit()
    thread.join(30)
    assert not thread.is_alive() and failed == []
    after = _state(postgres)[0][PROJECT]
    assert after.assembly("КБ2") == before.assembly("КБ2") and [
        row.article for row in after.assembly("КБ3").components if row.per_unit] == ["C9"]
    assert _events(postgres, pp.SKIPPED_EVENT)[0]["why"] == "КБ2: ЭТК выдана"


def test_a_kit_request_typed_by_hand_while_the_poll_writes_waits_for_nobody_and_counts_from_the_next_poll(postgres, monkeypatch, caplog):
    """`POST /api/issues` takes no project lock: here it is committed inside the poll's transaction, right after the poll has
    read the history. What is left is what «the poll first, the request after» leaves — and nothing is changed under it since."""
    _case(postgres)
    read, done = pp._guard, []

    def raced(uow, kitset, *rest):
        found = read(uow, kitset, *rest)
        if not done:
            done.append(True)
            _kit(postgres)  # the same thread: waiting for the poll's lock would end in a lock timeout
        return found

    monkeypatch.setattr(pp, "_guard", raced)
    with caplog.at_level("WARNING", logger=pp.__name__):
        _reconcile(postgres, _case_feed(theirs=CHANGED), pp.Mode.FULL)
    assert caplog.messages == [f"{pp.WORKED_MEANWHILE}: {PROJECT} — КБ2 (есть заявка на комплектацию)"]
    monkeypatch.undo()
    written = _state(postgres)[0][PROJECT]
    assert done == [True] and written.assembly("КБ2").name == _sb("205") and _events(postgres, pp.SKIPPED_EVENT) == []

    _reconcile(postgres, _case_feed("v2", {**CHANGED, "КБ2": ("205", "Z2")}), pp.Mode.FULL, now=LATER)
    assert _state(postgres)[0][PROJECT].assembly("КБ2") == written.assembly("КБ2")
    assert _events(postgres, pp.SKIPPED_EVENT)[0]["why"] == "КБ2: есть заявка на комплектацию"
