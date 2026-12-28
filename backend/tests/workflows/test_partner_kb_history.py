"""The partner's feed never rewrites a КБ that has been worked on (28.12.2026: the first merge laid the partner's list over
ours by КБ index — issued and shipped КБ took other designations and lost their rows). Invented numbers and names."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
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
    CreateFulfillmentCommand, HoldKitReserveCommand, VersionedFulfillmentCommand, cancel_fulfillment, create_fulfillment,
    hold_kit_reserve,
)
from app.modules.fulfillment.domain import FulfillmentLine
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
from app.modules.production.domain import FinishBasis, ProductionOperation, ProductionStatus, ProductionTask
from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
from app.modules.shipping.domain import FinishedGood
from app.modules.shipping.infrastructure import FinishedGoodRow, SqlAlchemyShippingUnitOfWork
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.kitsets import KitAssembly, KitComponent
from app.modules.techcards.partner_feed import parse_feed, write_from_partner
from app.modules.techcards.partner_link_infrastructure import PartnerProjectLink, skipped_version
from app.modules.warehouse.domain import StockLot
from app.shared.persistence import create_schema
from app.workflows import partner_projects as pp
from tests.factories import Actor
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


def _random_feed(rnd, ours):
    """Our own list as the partner might hold it: КБ reordered, removed, renamed, inserted, rows changed, a run of 0."""
    kbs = [{"name": item.name, "run": int(item.run), "components": [
        _row(row.article, str(row.per_unit), type_=row.type, tolling=row.tolling) for row in item.components]}
        for item in ours.assemblies]
    for _ in range(rnd.randint(1, 5)):
        kind = rnd.choice(["reorder", "remove", "rename", "insert", "rows", "run", "tolling"])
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
        else:
            for row in kb["components"]:
                row["tolling"] = not row.get("tolling")
    feed = {"generated_at": "2026-12-04T09:00:00", "projects": [
        _project(PROJECT, "v1", [{**kb, "index": f"КБ{place}"} for place, kb in enumerate(kbs, start=1)])]}
    return parse_feed(feed).projects[0]


@pytest.mark.parametrize("first_contact", [True, False])
def test_whatever_the_partner_sends_a_kb_with_a_history_stays_as_it_is_and_the_others_change_as_before(first_contact):
    skipped_seen = 0
    for seed in range(600):
        rnd = random.Random(seed)
        ours = _random_kitset(rnd)
        partner = _random_feed(rnd, ours)
        worked = {item.index for item in ours.assemblies if rnd.random() < 0.5}
        plain = write_from_partner(partner, ours, who="П", now=NOW, first_contact=first_contact)
        merge = write_from_partner(partner, ours, who="П", now=NOW, first_contact=first_contact,
                                   protected=worked.__contains__)
        assert [item.index for item in merge.kitset.assemblies] == [item.index for item in plain.kitset.assemblies]
        skipped = {item.index for item in merge.skipped}
        assert skipped <= worked
        for before in ours.assemblies:
            after, unguarded = merge.kitset.assembly(before.index), plain.kitset.assembly(before.index)
            if before.index not in worked:
                assert after == unguarded, seed
                continue
            assert after == before, seed  # the name, every row, quantity, customer-material flag and the run
            # Nothing is dropped in silence: what the merge would have changed is named.
            if _identity(unguarded) != _identity(before):
                assert before.index in skipped, seed
        assert not {change.index for change in merge.changes} & worked  # and is not told as applied
        skipped_seen += len(skipped)
    assert skipped_seen > 300


# ── the case: the partner numbers the same КБ otherwise ──


def _sb(number):
    return f"Кабельная сборка АБВГ.001.02.00000.{number}.00"


OURS = {"КБ1": ("201", "A1", "A2"), "КБ2": ("206", "B1", "B2"), "КБ3": ("207", "C1"), "КБ4": ("208", "D1", "D2"),
        "КБ5": ("501", "E1", "E2")}
THEIRS = {"КБ1": ("201", "A1", "A2"), "КБ2": ("205", "Z1"), "КБ3": ("206", "B1", "B2"), "КБ4": ("207", "C1")}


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


def test_the_first_merge_over_a_calc_project_in_work_changes_nothing_and_says_so(sessions):
    _case(sessions)
    for index in OURS:
        _issue(sessions, PROJECT, index)
    before = _state(sessions)[0][PROJECT]

    text = _reconcile(sessions, _case_feed(), pp.Mode.FULL)
    kitsets, links, _ = _state(sessions)
    assert kitsets[PROJECT] == before  # not even a version
    assert _events(sessions) == [] and links[PROJECT].adopted_at == NOW
    [event] = _events(sessions, pp.SKIPPED_EVENT)
    assert event["kbs"] == "КБ2 (4), КБ3 (4), КБ4 (4)"
    assert "«Кабельная сборка АБВГ.001.02.00000.206.00» → «Кабельная сборка АБВГ.001.02.00000.205.00»" in event["summary"]
    assert f"Не применено: КБ с историей: {PROJECT} — КБ2 (4), КБ3 (4), КБ4 (4)" in text

    # КБ5 is only ours: kept on the first contact, and emptied by the next version before 28.12.2026.
    _reconcile(sessions, _case_feed("v2", {key: THEIRS[key] for key in ("КБ1", "КБ2")}), pp.Mode.FULL, now=LATER)
    assert _state(sessions)[0][PROJECT] == before
    assert _events(sessions, pp.SKIPPED_EVENT)[-1]["kbs"] == "КБ2 (4), КБ3 (2), КБ4 (3), КБ5 (3)"


def test_a_feed_that_agrees_with_our_kbs_skips_nothing(sessions):
    _case(sessions)
    _issue(sessions, PROJECT, "КБ1")
    before = _state(sessions)[0][PROJECT]
    text = _reconcile(sessions, _case_feed(theirs=OURS), pp.Mode.FULL)
    kitsets, links, _ = _state(sessions)
    assert kitsets[PROJECT].assembly("КБ1") == before.assembly("КБ1") and _events(sessions, pp.SKIPPED_EVENT) == []
    assert links[PROJECT].last_applied_version == "v1" and pp.NOT_APPLIED not in text


# ── what a history is ──


def _task(sessions, status=ProductionStatus.RUNNING):
    task = replace(ProductionTask.create(
        number="T-1", source_idempotency_key="t1", source_fingerprint="fp", project=PROJECT, item="КБ2", name="Жгут",
        quantity=4, fulfillment_request_id=None, deadline=None, launched_by="Мастер", created_at=NOW,
        operations=(ProductionOperation.create(position=1, code="OP", stage="Резка", description="", quantity=4,
                                               seconds_per_unit=D(60), setup_seconds=D(0)),),
    ), status=status, **({"finished_at": NOW, "finished_by": "Мастер", "finish_basis": FinishBasis.STAGES}
                         if status is ProductionStatus.DONE else {}))
    with SqlAlchemyProductionUnitOfWork(sessions) as uow:
        uow.production.add(task)
        uow.commit()


def _kit(sessions, cancel=False):
    request = create_fulfillment(CreateFulfillmentCommand(
        idempotency_key="kit", purpose=f"{PROJECT} · КБ2 · Жгут", deadline=date(2026, 12, 30), actor=BY, now=NOW,
        lines=(FulfillmentLine.create(article="B1", name="B1", unit="шт", requirement=D(60)),),
    ), SqlAlchemyFulfillmentUnitOfWork(sessions))
    if cancel:
        cancel_fulfillment(VersionedFulfillmentCommand(request_id=request.id, expected_version=request.version, actor=BY,
                                                       now=NOW), SqlAlchemyFulfillmentUnitOfWork(sessions))


def _reserve(sessions):
    stock = StockLot.create(
        warehouse="ЦАР", grn="FRX.26.0000901", package="", name="B1", item_type="Комплектующие", purpose="Склад", unit="шт",
        quantity=D(100), storage_location="1A1", source_receiving_ids=("r",), article="B1")
    with SqlAlchemyFulfillmentUnitOfWork(sessions) as uow:
        uow.warehouse.add(stock)
        hold_kit_reserve(HoldKitReserveCommand(project=PROJECT, item_index="КБ2", article="B1", lot_id=stock.id,
                                               quantity=D(10), unit="шт", actor=BY, now=NOW), uow)
        uow.commit()


def _good(sessions, **moved):
    good = FinishedGood.create(project=PROJECT, item_index="КБ2", customer="АО", article="A", name="Жгут", ordered=D(60),
                               unit="шт")
    with SqlAlchemyShippingUnitOfWork(sessions) as uow:
        uow.goods.add(good)
        if moved:
            uow.session.flush()
            uow.session.execute(update(FinishedGoodRow).values(**moved))
        uow.commit()


@pytest.mark.parametrize("work, why", [
    (lambda s: _issue(s, PROJECT, "КБ2"), "ЭТК выдана"),
    (_task, "есть задание цеха"),
    (lambda s: _task(s, ProductionStatus.DONE), "есть задание цеха"),
    (_kit, "есть заявка на комплектацию"),
    (_reserve, "есть резерв склада"),
    (lambda s: _good(s, accepted=D(1)), "есть движение готовой продукции"),
    (lambda s: _good(s, accepted=D(2), shipped=D(2), sent=D(2)), "есть движение готовой продукции"),
])
def test_every_kind_of_work_keeps_the_kb(sessions, work, why):
    _case(sessions)
    work(sessions)
    before = _state(sessions)[0][PROJECT]
    _reconcile(sessions, _case_feed(), pp.Mode.FULL)
    after = _state(sessions)[0][PROJECT]
    assert after.assembly("КБ2") == before.assembly("КБ2")
    assert after.assembly("КБ3").name == _sb("206")  # a КБ nobody has worked on follows the partner as before
    [event] = _events(sessions, pp.SKIPPED_EVENT)
    assert event["why"] == f"КБ2: {why}"


@pytest.mark.parametrize("work", [
    lambda s: _task(s, ProductionStatus.CANCELLED), lambda s: _kit(s, cancel=True), _good, lambda s: None])
def test_cancelled_work_and_an_untouched_goods_row_are_no_history(sessions, work):
    _case(sessions)
    work(sessions)
    _reconcile(sessions, _case_feed(), pp.Mode.FULL)
    assert _state(sessions)[0][PROJECT].assembly("КБ2").name == _sb("205")
    assert _events(sessions, pp.SKIPPED_EVENT) == []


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
    text = _reconcile(sessions, _case_feed(), pp.Mode.FULL, dry_run=True)
    assert f"(так сделает full): не применено: КБ с историей: {PROJECT} — КБ2 (4)" in text
    assert _state(sessions) == before


def test_the_mark_of_a_version_not_applied_whole_fits_the_column_and_tells_versions_apart():
    link = PartnerProjectLink(PROJECT, PROJECT, "v", "", None, None, NOW, NOW, NOW, adopted_at=NOW, our_project_key=PROJECT)
    long = "v" * 255
    marked = replace(link, last_applied_version=skipped_version(long))
    assert len(marked.last_applied_version) <= 255 and marked.has_skipped
    assert marked.handled(long) and not marked.handled("v") and not link.handled("v") and not link.has_skipped
    whole = replace(link, last_applied_version="v")
    assert whole.handled("v") and not whole.has_skipped  # a link written before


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
            _reconcile(postgres, _case_feed(), pp.Mode.FULL)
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
    assert after.assembly("КБ2") == before.assembly("КБ2") and after.assembly("КБ3").name == _sb("206")
    assert _events(postgres, pp.SKIPPED_EVENT)[0]["why"] == "КБ2: ЭТК выдана"
