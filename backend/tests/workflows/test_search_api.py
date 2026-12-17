"""Global search : groups, look-alike folding, section rights, options, the speed on a few
hundred rows."""

import time
from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import JSON, Boolean, Date, DateTime, Integer, Numeric, Uuid, create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.procurement.infrastructure import ProcurementLineRow
from app.modules.purchasing.infrastructure import (
    InternalProjectRow, ItemAliasRow, ItemRow, RfqRow, SqlAlchemyPurchasingUnitOfWork, SupplierRow,
)
from app.modules.warehouse.infrastructure import StockLotRow
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import create_schema
from tests.factories import Actor

NOW = datetime(2026, 10, 6, 10, 0)
URL = "/api/search"
ALL = {"procurement": "view", "projects": "view", "warehouse": "view", "production": "view"}


def fill(model, **fields):
    """A row with every NOT NULL column without a default filled by its type."""
    values = {}
    for column in model.__table__.columns:
        if column.nullable or column.default is not None or column.server_default is not None:
            continue
        kind = column.type
        values[column.name] = (
            uuid4() if isinstance(kind, Uuid) else 1 if isinstance(kind, Integer) else False if isinstance(kind, Boolean)
            else Decimal(0) if isinstance(kind, Numeric) else [] if isinstance(kind, JSON)
            else NOW if isinstance(kind, DateTime) else date(2026, 10, 1) if isinstance(kind, Date) else uuid4().hex if column.unique else "x"
        )
    values.update(fields)
    return model(**values)


def line(legacy, name, **fields):
    return fill(ProcurementLineRow, legacy_id=legacy, calculated_name=name, status="В работе", created_at=NOW,
                version=1, **fields)


def lot(grn, name, package="", article="A-1", place="1F4", unit="шт", inbound=Decimal(10), **fields):
    return fill(StockLotRow, grn=grn, package=package, name=name, article=article, storage_location=place,
                inbound=inbound, written_off=Decimal(0), reserved=Decimal(0), warehouse="ЦАР", version=1,
                unit=unit, series="", purpose="Склад", item_type="Комплектующие", source_receiving_ids=[], **fields)


def _as(permissions):
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(name="Петров", department="Закупки"), email="p@example.test", roles=frozenset({"buyer"}),
        permissions=permissions,
    )


class Registry:
    def open_projects(self):
        return ["591К.3", "ВП-001", "412.1"]


@pytest.fixture()
def env():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    app.state.purchasing_uow_factory = lambda: SqlAlchemyPurchasingUnitOfWork(sessions)
    app.state.project_registry = Registry()
    _as(ALL)

    def seed(*rows):
        with sessions() as session:
            session.add_all(rows)
            session.commit()

    yield TestClient(app), seed
    app.dependency_overrides.pop(authenticated_principal, None)
    for name in ("purchasing_uow_factory", "project_registry"):
        delattr(app.state, name)
    engine.dispose()


def groups(response):
    assert response.status_code == 200, response.text
    return {item["group"] for item in response.json()["results"]}


def titles(response, group):
    return [item["title"] for item in response.json()["results"] if item["group"] == group]


def seed_all(seed):
    item = fill(ItemRow, name="Резистор 10 кОм", part_number="RC0603-10K", category="other", unit="шт", version=1,
                created_at=NOW)
    seed(
        line("SM-0042", "Резистор 10 кОм 0603", order_number="З-17", supplier="ООО Ромашка", project_reference="591К.3"),
        item,
        fill(ItemAliasRow, item_id=item.id, supplier_id=None, alias_key="x", alias_text="Рез. 10к SMD", created_at=NOW),
        fill(SupplierRow, name="Ромашка Электро", name_key="ромашка электро", inn="7701234567", is_key=True,
             version=1, created_at=NOW),
        fill(InternalProjectRow, number="ВП-001", name="Стенд испытаний резисторов", purpose="RND", version=1,
             created_at=NOW),
        fill(RfqRow, number="КП-2026-001", title="Резисторы на квартал", version=1, created_at=NOW),
        lot("FRX.26.0000003", "Резистор 10 кОм", package="П2", article="RC0603-10K"),
        lot("PPM.26.0000001", "Разъём Molex"),
    )


def test_every_group_answers_and_tells_where_to_go(env):
    client, seed = env
    seed_all(seed)
    body = client.get(URL, params={"q": "резистор"}).json()
    assert {item["group"] for item in body["results"]} == {
        "Строки закупки", "Проекты", "Номенклатура", "Склад", "Запросы КП",
    }
    by_group = {item["group"]: item for item in body["results"]}
    assert by_group["Строки закупки"]["section"] == "procurement"
    assert by_group["Строки закупки"]["params"] == {"tab": "sheet", "q": "SM-0042"}
    assert by_group["Проекты"]["params"] == {"tab": "internal"}
    assert by_group["Склад"]["section"] == "stock" and by_group["Склад"]["params"] == {"q": "FRX.26.0000003-П2"}
    assert by_group["Запросы КП"]["params"] == {"tab": "rfq"}
    # The purchasing reference books left «Снабжение» (Витя's edit 4): «Справочники → Закупка».
    assert by_group["Номенклатура"]["section"] == "purchasingrefs" and by_group["Номенклатура"]["params"]["tab"] == "items"
    suppliers = client.get(URL, params={"q": "ромашка"})
    supplier = next(item for item in suppliers.json()["results"] if item["group"] == "Поставщики")
    assert (supplier["section"], supplier["params"]["tab"]) == ("purchasingrefs", "directory")
    assert {"Поставщики", "Строки закупки"} <= groups(suppliers)
    assert titles(suppliers, "Поставщики") == ["Ромашка Электро"]
    commercial = client.get(URL, params={"q": "591"}).json()["results"]
    assert {"group": "Проекты", "title": "591К.3", "subtitle": "в плане, карточки проекта нет",
            "section": "prodplan", "params": {"q": "591К.3"}, "rank": 1} in commercial


def test_words_in_any_order_alias_and_inn(env):
    client, seed = env
    seed_all(seed)
    assert titles(client.get(URL, params={"q": "0603 10 резистор"}), "Строки закупки") == ["SM-0042 · Резистор 10 кОм 0603"]
    assert titles(client.get(URL, params={"q": "рез. 10к"}), "Номенклатура") == ["Резистор 10 кОм"]
    assert titles(client.get(URL, params={"q": "7701234567"}), "Поставщики") == ["Ромашка Электро"]
    assert client.get(URL, params={"q": "резистор виолончель"}).json()["results"] == []
    assert client.get(URL, params={"q": "   "}).json()["results"] == []


def test_lookalikes_case_and_yo_are_folded(env):
    client, seed = env
    seed(line("SM-0007", "Кабель КВВГ 4х1,5 Ёлка", supplier="ООО Ромашка"),
         lot("PPM.26.0000001", "Разъём"))
    # Latin look-alikes of Cyrillic letters, other case, е for ё
    assert titles(client.get(URL, params={"q": "KBBГ"}), "Строки закупки") != []
    assert titles(client.get(URL, params={"q": "кабель елка"}), "Строки закупки") != []
    assert titles(client.get(URL, params={"q": "КАБЕЛЬ"}), "Строки закупки") != []
    # The GRN typed in Cyrillic look-alikes finds the Latin lot
    assert titles(client.get(URL, params={"q": "РРМ.26.0000001"}), "Склад") == ["PPM.26.0000001"]
    assert titles(client.get(URL, params={"q": "ppm.26.0000001"}), "Склад") == ["PPM.26.0000001"]


def test_a_grn_puts_the_lot_first_and_the_exact_lot_leads(env):
    client, seed = env
    seed(line("SM-0001", "Заглушка PPM.26.0000001 для теста"),
         lot("PPM.26.0000001", "Разъём", package="П1"), lot("PPM.26.0000001", "Разъём", package="П2"),
         lot("PPM.26.00000010", "Другой"))
    results = client.get(URL, params={"q": "PPM.26.0000001-П2"}).json()["results"]
    assert results[0]["group"] == "Склад" and results[0]["title"] == "PPM.26.0000001-П2"
    plain = client.get(URL, params={"q": "PPM.26.0000001"}).json()["results"]
    assert plain[0]["group"] == "Склад"
    assert [item["title"] for item in plain if item["group"] == "Склад"][-1] == "PPM.26.00000010"


def test_at_most_eight_per_group(env):
    client, seed = env
    seed(*[line(f"SM-{n:04d}", f"Винт М3 {n}") for n in range(30)], *[lot(f"FRX.26.{n:07d}", "Винт М3") for n in range(1, 21)])
    body = client.get(URL, params={"q": "винт"}).json()["results"]
    assert sum(item["group"] == "Строки закупки" for item in body) == 8
    assert sum(item["group"] == "Склад" for item in body) == 8


def test_a_group_needs_the_users_section(env):
    client, seed = env
    seed_all(seed)
    _as({"procurement": "view"})
    assert groups(client.get(URL, params={"q": "резистор"})) == {
        "Строки закупки", "Номенклатура", "Запросы КП",
    }
    _as({"warehouse": "view"})
    assert groups(client.get(URL, params={"q": "резистор"})) == {"Склад"}
    _as({"projects": "view"})
    assert groups(client.get(URL, params={"q": "резистор"})) == {"Проекты"}
    _as({"newrequest": "edit"})
    assert client.get(URL, params={"q": "резистор"}).json()["results"] == []
    _as({"warehouse": "edit"})
    assert groups(client.get(URL, params={"q": "резистор"})) == {"Склад"}
    app.dependency_overrides.pop(authenticated_principal)
    assert client.get(URL, params={"q": "резистор"}).status_code == 401


def test_a_stranger_is_refused(env):
    client, _ = env
    app.dependency_overrides.pop(authenticated_principal)
    assert client.get(URL, params={"q": "x"}).status_code == 401


def test_a_few_hundred_rows_answer_fast(env):
    client, seed = env
    seed(*[line(f"SM-{n:05d}", f"Позиция {n} Резистор тип {n % 17}", supplier=f"Поставщик {n % 40}",
                order_number=f"З-{n}") for n in range(1500)],
         *[lot(f"FRX.26.{n:07d}", f"Деталь {n} Разъём", article=f"ART-{n}") for n in range(1, 1501)])
    client.get(URL, params={"q": "разъём"})  # warm-up
    for query in ("разъём 77", "FRX.26.0001200", "резистор тип 5", "нет такого"):
        timings = []
        for _attempt in range(3):  # best of three: a busy parallel run (pytest -n 4) stalls single requests
            started = time.perf_counter()
            response = client.get(URL, params={"q": query})
            timings.append((time.perf_counter() - started) * 1000)
            assert response.status_code == 200
        assert min(timings) < 1500, (query, timings)  # catches an order-of-magnitude regression, not CI jitter
    assert titles(client.get(URL, params={"q": "FRX.26.0001200"}), "Склад") == ["FRX.26.0001200"]


def test_mixed_case_cyrillic_is_found_on_sqlite_too():
    """«ЧипДип» in the data, «чипдип» typed: the SQLite LIKE prefilter must not drop it (ASCII-only case folding)."""
    from sqlalchemy import create_engine, text

    from app.shared import sqlite_casefold  # noqa: F401

    engine = create_engine("sqlite+pysqlite:///:memory:")
    with engine.connect() as connection:
        hit = connection.execute(text("select erp_casefold('ООО «ЧипДип»') like '%чипдип%'")).scalar()
    assert hit == 1


def test_a_project_named_as_typed_leads_its_lines(env):
    """SHELL-06: «591К.3» opens the project, not the first purchase line that mentions it."""
    client, seed = env
    seed_all(seed)
    results = client.get(URL, params={"q": "591К.3"}).json()["results"]
    assert (results[0]["group"], results[0]["title"], results[0]["rank"]) == ("Проекты", "591К.3", 0)
    assert [item["rank"] for item in results] == sorted(item["rank"] for item in results)
    assert any(item["group"] == "Строки закупки" and item["rank"] == 2 for item in results)


def test_projects_of_the_projects_screen_are_found_without_a_plan_row(env):
    """SHELL-08: 713К.4 is on «Проекты» (a kitset) and not in the plan — found, with its customer, once."""
    from app.modules.techcards.kitset_infrastructure import KitsetRow
    client, seed = env
    seed(fill(KitsetRow, project="713К.4", project_key="713к.4", customer="ООО Демо", assemblies=[], version=1),
         fill(KitsetRow, project="591К.3", project_key="591к.3", customer="АО Заказчик", assemblies=[], version=1))
    hits = [item for item in client.get(URL, params={"q": "713К.4"}).json()["results"] if item["group"] == "Проекты"]
    assert [(item["title"], item["subtitle"], item["params"]) for item in hits] == [
        ("713К.4", "Проект · ООО Демо", {"project": "713К.4"})]
    by_customer = titles(client.get(URL, params={"q": "демо"}), "Проекты")
    assert by_customer == ["713К.4"]
    assert titles(client.get(URL, params={"q": "591К.3"}), "Проекты") == ["591К.3"]  # kitset and plan: one row


@pytest.mark.parametrize(("typed", "reading"), [("crkfl", "склад"), ("ghjtrns", "проекты"), ("Молекс", "molex")])
def test_the_other_layout_and_latin_letters_are_tried_when_nothing_is_found(env, typed, reading):
    """SHELL-07: «crkfl» is «склад» typed on the Latin layout, «Молекс» is Molex."""
    client, seed = env
    seed(lot("PPM.26.0000001", "Разъём Molex", article="склад проекты"))
    body = client.get(URL, params={"q": typed}).json()
    assert reading in body["variants"]
    assert body["shown_for"] == reading
    assert titles(client.get(URL, params={"q": typed}), "Склад") == ["PPM.26.0000001"]


def test_a_query_found_as_typed_is_not_retried():
    from app.workflows.search_api import query_variants
    assert query_variants("склад") == ["crkfl", "sklad"]
    assert query_variants("ЗЗЬю26ю0000001")[0] == "ppm.26.0000001"
    assert query_variants("614K.1 резистор") == []  # mixed scripts: no twin
    assert query_variants("12") == []


def test_quantities_read_like_the_screens(env):
    """SHELL-09: «400.000000 м» → «400 м»."""
    client, seed = env
    seed(lot("PPM.26.0000002", "Провод ПВАМ", unit="М.", inbound=Decimal("400.000000")),
         lot("PPM.26.0000003", "Провод МГТФ", unit="м", inbound=Decimal("1234.5")))
    subtitles = {item["title"]: item["subtitle"] for item in client.get(URL, params={"q": "провод"}).json()["results"]}
    assert subtitles["PPM.26.0000002"].endswith("400 м")
    assert subtitles["PPM.26.0000003"].endswith("1 234,5 м")


def test_a_plan_only_project_opens_the_plan_not_a_missing_card(env):
    """SH-07: «614К.1» is open in the plan but has no kitset — «Проекты» would say «в ERP нет»."""
    client, seed = env
    seed_all(seed)
    hits = [item for item in client.get(URL, params={"q": "591К.3"}).json()["results"] if item["group"] == "Проекты"]
    assert [(item["section"], item["params"], item["subtitle"]) for item in hits] == [
        ("prodplan", {"q": "591К.3"}, "в плане, карточки проекта нет")]
    from app.modules.techcards.kitset_infrastructure import KitsetRow
    seed(fill(KitsetRow, project="591К.3", project_key="591к.3", customer="АО", assemblies=[], version=1))
    hits = [item for item in client.get(URL, params={"q": "591К.3"}).json()["results"] if item["group"] == "Проекты"]
    assert [(item["section"], item["params"]) for item in hits] == [("projects", {"project": "591К.3"})]


@pytest.mark.parametrize("typed", ["%", "--", "'\"<", " . "])
def test_a_query_without_letters_or_digits_finds_nothing(env, typed):
    """SH-19: punctuation alone is not a search."""
    client, seed = env
    seed_all(seed)
    body = client.get(URL, params={"q": typed}).json()
    assert body["results"] == [] and body["shown_for"] is None


def test_a_plan_only_project_is_not_offered_to_one_who_cannot_open_the_plan(env):
    client, seed = env
    seed_all(seed)
    _as({"procurement": "view", "projects": "view", "warehouse": "view"})
    assert titles(client.get(URL, params={"q": "591К.3"}), "Проекты") == []
