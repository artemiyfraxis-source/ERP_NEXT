"""«КБ снята с заказа» (владелец 10.12.2026, 663К.3 КБ4): КБ с открытой строкой снятия выпадает из каждого чтения
бэкенда — не запускается, не планируется, не считается в этапах проекта, не держит резерв, не ждётся приёмкой.
Форма 663К.3: КБ1–КБ3 в заказе, КБ4 снята; тот же проект без снятия показывает КБ4 (обе стороны закреплены)."""

from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from app.main import app
from app.modules.production.plan import PlanProjectSnapshot
from app.modules.shipping.application import ProjectAssembly
from app.modules.techcards.kitsets import KitAssembly, KitComponent, Kitset, KitLot
from app.workflows import fulfillment_links, kitset_reserve, project_kitset, project_now
from app.workflows.production_intake import IntakeFacts, intake_rows
from app.workflows.production_intake_packing import read_packing_order
from app.workflows.production_plan import excluded_indexes, plan_projects, project_kits
from app.workflows.project_kitset import closed_kb_keys, excluded_kb_keys, kitset_facts, kitset_stages
from app.workflows.techcards_all import Report, generation_scope
from tests.factories import Actor
from tests.production.test_api import issue_card, production_api  # noqa: F401  (fixture)

NOW = datetime(2026, 12, 10, 10, 0)
LATER = datetime(2026, 12, 10, 12, 0)
OPS = [("OP-1", "Резка", 30, 60)]
PROJECT = "663К.3"
INDEXES = ("КБ1", "КБ2", "КБ3", "КБ4")
LIVE = {"КБ1", "КБ2", "КБ3"}
ALL = set(INDEXES)


def _kitset(*, excluded: bool, link: str = "") -> Kitset:
    kitset = Kitset(
        project=PROJECT, customer="Заказчик", calc_source="", updated_at=NOW, updated_by="Технолог", created_at=NOW,
        assemblies=tuple(
            KitAssembly(index=index, name=f"Жгут {index}", run=Decimal("10"), components=(
                KitComponent(article=f"ART-{index}", type="Разъём", name=f"Корпус {index}", link=link,
                             per_unit=Decimal("1"), lot=KitLot(lot_id=None, warehouse="ЦАР", grn=f"G-{index}")),
            ))
            for index in INDEXES
        ),
    )
    return kitset.excluded("КБ4", reason="Заказчик снял", who="Технолог", now=LATER) if excluded else kitset


def _seed(*, excluded: bool, cards: bool = True) -> Kitset:
    if cards:
        for index in INDEXES:
            issue_card(PROJECT, index, OPS)
    kitset = _kitset(excluded=excluded)
    with app.state.techcards_uow_factory() as uow:
        uow.kitsets.save(kitset)
        uow.commit()
    return kitset


def _facts():
    return kitset_facts(
        app.state.techcards_uow_factory, app.state.production_uow_factory,
        app.state.fulfillment_uow_factory, app.state.shipping_uow_factory,
    )


def _listed(client) -> set[str]:
    return {item["index"] for item in client.get("/api/production/launchable").json()["items"] if item["project"] == PROJECT}


# ── the funnel: launch lists ─────────────────────────────────────────────────

def test_launchable_and_closed_keys_skip_the_excluded_kb(production_api):  # noqa: F811
    client, _operator = production_api
    _seed(excluded=True)

    assert _listed(client) == LIVE
    closed = closed_kb_keys(
        app.state.techcards_uow_factory, app.state.production_uow_factory,
        app.state.fulfillment_uow_factory, app.state.shipping_uow_factory,
    )
    assert {key for key in closed if key.startswith("663")} == {project_kitset.kit_stage_key(PROJECT, "КБ4")}


def test_launchable_without_the_exclusion_still_lists_every_kb(production_api):  # noqa: F811
    client, _operator = production_api
    _seed(excluded=False)

    assert _listed(client) == ALL


def test_restored_kb_is_launchable_again(production_api):  # noqa: F811
    client, _operator = production_api
    kitset = _seed(excluded=True)
    with app.state.techcards_uow_factory() as uow:
        uow.kitsets.save(kitset.restored("КБ4", who="Технолог", now=LATER))
        uow.commit()

    assert _listed(client) == ALL


# ── stages, progress, project КБ set ─────────────────────────────────────────

def test_project_kits_drops_the_excluded_kb_even_with_a_techcard_left():
    cards = [SimpleNamespace(project=PROJECT, item_index="КБ4")]

    assert project_kits(PROJECT, ["КБ1", "КБ2"], cards, {"КБ4"}) == ["КБ1", "КБ2"]
    assert project_kits(PROJECT, ["КБ1", "КБ2"], cards) == ["КБ1", "КБ2", "КБ4"]  # nothing excluded: unchanged
    assert excluded_indexes(None) == frozenset()
    assert excluded_indexes(_kitset(excluded=True)) == {"КБ4"}
    assert excluded_indexes(_kitset(excluded=False)) == frozenset()


def test_stages_do_not_see_the_excluded_kb(production_api):  # noqa: F811
    _client, _operator = production_api
    kitset = _seed(excluded=True)
    stage, _blocker = kitset_stages([kitset], _facts())[PROJECT]
    assert {kit.item_index for kit in stage.kits} == LIVE

    kitset = _kitset(excluded=False)
    stage, _blocker = kitset_stages([kitset], _facts())[PROJECT]
    assert {kit.item_index for kit in stage.kits} == ALL


def test_stage_state_of_the_manual_change_skips_the_excluded_kb(production_api):  # noqa: F811
    _client, _operator = production_api
    _seed(excluded=True)
    state = project_kitset.load_project_stage_state(
        PROJECT, production=app.state.production_uow_factory, techcards=app.state.techcards_uow_factory,
        fulfillment=app.state.fulfillment_uow_factory, shipping=app.state.shipping_uow_factory,
    )
    assert {kit.item_index for kit in state.kits} == LIVE

    with app.state.techcards_uow_factory() as uow:
        uow.kitsets.delete(PROJECT)
        uow.commit()
    _seed(excluded=False, cards=False)
    state = project_kitset.load_project_stage_state(
        PROJECT, production=app.state.production_uow_factory, techcards=app.state.techcards_uow_factory,
        fulfillment=app.state.fulfillment_uow_factory, shipping=app.state.shipping_uow_factory,
    )
    assert {kit.item_index for kit in state.kits} == ALL


def test_excluded_kb_keys_of_kitsets():
    key = project_kitset.kit_stage_key(PROJECT, "КБ4")

    assert excluded_kb_keys([_kitset(excluded=True)]) == {key}
    assert excluded_kb_keys([_kitset(excluded=False)]) == frozenset()


def test_deleting_the_kitset_deletes_its_exclusion_rows(production_api):  # noqa: F811
    _client, _operator = production_api
    _seed(excluded=True, cards=False)
    with app.state.techcards_uow_factory() as uow:
        assert uow.kitsets.get(PROJECT).exclusion("КБ4") is not None
        uow.kitsets.delete(PROJECT)
        uow.commit()
        rows = uow.session.execute(
            __import__("sqlalchemy").text("select count(*) from techcard_kit_exclusions")).scalar_one()
    assert rows == 0


# ── supply / «Заказано» / send window ────────────────────────────────────────

def test_queue_shipping_does_not_order_the_excluded_kb(production_api):  # noqa: F811
    _client, _operator = production_api
    actor = Actor(name="Технолог", department="Технологи")
    for excluded, wanted in ((True, LIVE), (False, ALL)):
        project = PROJECT if excluded else "663К.4"
        kitset = _kitset(excluded=excluded)
        kitset = Kitset(**{**kitset.__dict__, "project": project})
        project_kitset.queue_kitset_shipping(kitset, actor, NOW, app.state.shipping_uow_factory)
        with app.state.shipping_uow_factory() as uow:
            assert {good.item_index for good in uow.goods.by_project(project)} == wanted


def test_issue_state_does_not_offer_the_excluded_kb(production_api):  # noqa: F811
    _client, _operator = production_api

    rows = project_kitset.kitset_issue_state(_kitset(excluded=True), app.state.fulfillment_uow_factory)
    assert {row["index"] for row in rows} == LIVE
    rows = project_kitset.kitset_issue_state(_kitset(excluded=False), app.state.fulfillment_uow_factory)
    assert {row["index"] for row in rows} == ALL


# ── intake ───────────────────────────────────────────────────────────────────

def _intake(kitset: Kitset) -> set[str]:
    facts = IntakeFacts(projects=(PlanProjectSnapshot(imported_at=NOW, project=PROJECT, customer="Заказчик",
                                                      deadline=date(2026, 12, 30)),), kitsets=(kitset,))
    return {row.item_index for row in intake_rows(facts)}


def test_intake_does_not_expect_the_excluded_kb():
    assert _intake(_kitset(excluded=True)) == LIVE
    assert _intake(_kitset(excluded=False)) == ALL


def test_packing_order_skips_the_excluded_kb_with_a_card_left(production_api):  # noqa: F811
    _client, _operator = production_api
    _seed(excluded=True)
    with app.state.shipping_uow_factory() as uow:
        assert set(read_packing_order(uow, PROJECT)) == LIVE

    with app.state.techcards_uow_factory() as uow:
        uow.kitsets.delete(PROJECT)
        uow.commit()
    _seed(excluded=False, cards=False)
    with app.state.shipping_uow_factory() as uow:
        assert set(read_packing_order(uow, PROJECT)) == ALL


# ── project card «now», ТК generation, reserve, links ───────────────────────

def test_project_now_counts_only_the_kbs_in_the_order():
    assert project_now.made_and_shipped(_kitset(excluded=True), ())[0] == Decimal("30")
    assert project_now.made_and_shipped(_kitset(excluded=False), ())[0] == Decimal("40")
    rights = project_now.NowRights(work=True, quality=True, shipping=True, kitting=True)

    assert {row.index for row in project_now.kb_rows(_kitset(excluded=True), rights=rights)} == LIVE
    assert {row.index for row in project_now.kb_rows(_kitset(excluded=False), rights=rights)} == ALL


def test_bulk_techcards_generation_skips_the_excluded_kb():
    def targets(kitset):
        report = Report()
        return {assembly.index for _kit, assembly, _card in generation_scope([kitset], {}, [], report)}

    assert targets(_kitset(excluded=True)) == LIVE
    assert targets(_kitset(excluded=False)) == ALL


def test_reserve_wants_no_row_of_the_excluded_kb():
    assert {key[0] for key in kitset_reserve.row_wants(_kitset(excluded=True))} == LIVE
    assert {key[0] for key in kitset_reserve.row_wants(_kitset(excluded=False))} == ALL


def test_links_come_only_from_the_kbs_in_the_order():
    link = "https://example.test/part"
    line = SimpleNamespace(id=uuid4(), article="ART-КБ4", name="Корпус КБ4")
    request = SimpleNamespace(purpose=f"{PROJECT} · КБ4", lines=(line,))

    def uow_of(kitset):
        class Uow:
            kitsets = SimpleNamespace(for_projects=lambda _projects: {PROJECT: kitset})

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False
        return Uow

    kitset = _kitset(excluded=True, link=link)
    assert fulfillment_links.links_for_requests([request], uow_of(kitset)) == {}
    kitset = _kitset(excluded=False, link=link)
    assert fulfillment_links.links_for_requests([request], uow_of(kitset)) == {line.id: [link]}


# ── plan rows, deadlines, workload (HTTP) ────────────────────────────────────

def _register():
    with app.state.production_uow_factory() as uow:
        uow.plan_projects.replace((PlanProjectSnapshot(
            PROJECT, customer="Заказчик", deadline=date(2026, 12, 30), imported_at=NOW),))
        uow.commit()


def _plan_kbs(client) -> set[str]:
    [row] = [item for item in client.get("/api/production/plan").json()["rows"] if item["project"] == PROJECT]
    return {kit["item_index"] for kit in row["kits"]}


def test_plan_rows_list_only_the_kbs_in_the_order(production_api):  # noqa: F811
    client, _operator = production_api
    _seed(excluded=True)
    _register()

    assert _plan_kbs(client) == LIVE


def test_plan_rows_without_the_exclusion_list_every_kb(production_api):  # noqa: F811
    client, _operator = production_api
    _seed(excluded=False)
    _register()

    assert _plan_kbs(client) == ALL


def _workload_kbs(client) -> set[str]:
    [row] = [item for item in client.get("/api/production/workload").json()["projects"] if item["project"] == PROJECT]
    return {kb["index"] for kb in row["kbs"]}


def test_workload_and_deadlines_skip_the_excluded_kb(production_api):  # noqa: F811
    client, _operator = production_api
    _seed(excluded=True)
    _register()

    assert _workload_kbs(client) == LIVE
    assert client.get("/api/production/deadlines").status_code == 200


def test_workload_without_the_exclusion_lists_every_kb(production_api):  # noqa: F811
    client, _operator = production_api
    _seed(excluded=False)
    _register()

    assert _workload_kbs(client) == ALL


def test_a_project_with_only_the_card_of_an_excluded_kb_is_not_a_plan_row():
    snapshots = [PlanProjectSnapshot(imported_at=NOW, project=PROJECT, customer="Заказчик"),
                 PlanProjectSnapshot(imported_at=NOW, project="700К.1", customer="Другой")]
    only_excluded = Kitset(**{**_kitset(excluded=True).__dict__, "assemblies": _kitset(excluded=True).assemblies[3:]})
    cards = [SimpleNamespace(project=PROJECT, item_index="КБ4"), SimpleNamespace(project="700К.1", item_index="КБ1")]

    assert set(plan_projects(snapshots, [only_excluded], cards, {})) == {"700К.1"}
    assert set(plan_projects(snapshots, [_kitset(excluded=True)], cards, {})) == {PROJECT, "700К.1"}  # КБ1-3 live
    assert set(plan_projects(snapshots, [_kitset(excluded=False)], cards, {})) == {PROJECT, "700К.1"}
    assert set(plan_projects(snapshots, [], cards, {})) == {PROJECT, "700К.1"}  # no kitset: the card still counts


def test_packing_positions_keep_goods_of_an_excluded_kb_with_accepted_quantity(production_api):  # noqa: F811
    from sqlalchemy import update

    from app.modules.shipping.infrastructure import FinishedGoodRow
    from app.workflows.shipping_packing import known_pack_items, pack_item_details

    _client, _operator = production_api
    actor = Actor(name="Технолог", department="Технологи")
    project_kitset.queue_kitset_shipping(_kitset(excluded=False), actor, NOW, app.state.shipping_uow_factory)
    with app.state.shipping_uow_factory() as uow:
        uow.session.execute(update(FinishedGoodRow).where(FinishedGoodRow.item_index == "КБ4").values(accepted=Decimal("2")))
        uow.commit()
    with app.state.techcards_uow_factory() as uow:
        uow.kitsets.save(_kitset(excluded=True))
        uow.commit()

    with app.state.shipping_uow_factory() as uow:
        assert known_pack_items(uow, PROJECT) == ALL  # КБ4 stays: it has an accepted quantity to ship
        assert pack_item_details(uow, PROJECT)["КБ4"]["unit"]
        # the same project typed with Latin look-alike letters (К -> K) is the same key
        assert known_pack_items(uow, "663K.3") == ALL
    with app.state.shipping_uow_factory() as uow:
        uow.session.execute(update(FinishedGoodRow).where(FinishedGoodRow.item_index == "КБ4").values(accepted=Decimal("0")))
        uow.session.execute(FinishedGoodRow.__table__.delete().where(FinishedGoodRow.item_index == "КБ4"))
        uow.commit()
    with app.state.shipping_uow_factory() as uow:
        assert known_pack_items(uow, PROJECT) == LIVE  # without goods the excluded КБ is not a packing position
