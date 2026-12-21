"""«Реестр изделий» → «По изделиям» (`/api/production/registry/items`, REG-LIST): плоский список изделий заданий и архивных
номеров тем же отбором и правилами, что список КБ и карточка КБ — на SQLite, а в CI (job migrations-pg) на PostgreSQL 16.
Данные — те же, что у `test_production_registry_postgres.py` (отменённое задание, решение ОТК, КСВН, паспорт, склад ГП с
отгрузками, архивные номера КБ без заданий, КБ только штуками склада). Число SQL-запросов на страницу не растёт с
числом строк."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import event
from sqlalchemy.orm import sessionmaker

from app.modules.production.infrastructure import SqlAlchemyProductionReadUnitOfWork
from app.workflows import production_registry_api as registry
from tests.workflows.test_production_registry_postgres import BARE_PROJECT, PROJECT, engine, seed  # noqa: F401


@pytest.fixture
def api(engine, monkeypatch):  # noqa: F811
    seed(engine)
    monkeypatch.setattr(registry, "_plan", lambda *_args: None)
    factory = lambda: SqlAlchemyProductionReadUnitOfWork(sessionmaker(engine, expire_on_commit=False))  # noqa: E731

    class Api:
        statements: list[str] = []

        @staticmethod
        def items(**params):
            return registry.production_registry_items(None, factory, None, **params)

        @staticmethod
        def listing(**params):
            return registry.production_registry(None, factory, **params)

        @staticmethod
        def card(item, project=PROJECT, **params):
            return registry.production_registry_kb(None, factory, None, None, datetime(2026, 12, 8, 9, tzinfo=UTC),
                                                   project=project, item=item, **params)

    event.listen(engine, "before_cursor_execute", lambda *args: Api.statements.append(args[2]))
    return Api


def _numbers(body):
    return [row["factory_number"] for row in body["rows"]]


def test_flat_list_has_every_numbered_item_with_the_kb_view_statuses_and_counts(api):
    body = api.items()
    # КБ1: 4 изделия (отменённое задание скрыто), КБ2: 2, КБ3: 10 архивных; КБ7 — только штуки склада, без номеров.
    assert body["total"] == 16 and len(body["rows"]) == 16
    # Склад КБ3 отгрузил 8 и принял 12: архиву (10 номеров) — 8 «Отгружено» и 2 «Сдано на ГП»; КБ1 — 3 отгружено, 1 брак.
    assert body["counts"]["Отгружено"] == 3 + 8 and body["counts"]["Сдано на ГП"] == 2 + 2 and body["counts"]["Брак"] == 1
    # Изделия заданий — раньше архива; архив — по номеру.
    assert [row["archive"] for row in body["rows"]] == [False] * 6 + [True] * 10
    assert [row["position"] for row in body["rows"][6:]] == list(range(1, 11))
    # Статусы — те же, что в карточке КБ (склад ГП выводит «Отгружено» сначала принятым ОТК).
    card = {row["factory_number"]: row["status"] for row in api.card("КБ1")["rows"]}
    flat = {row["factory_number"]: row["status"] for row in body["rows"] if row["item"] == "КБ1"}
    assert flat == card
    first = next(row for row in body["rows"] if row["factory_number"] == "FRX.831К.1.КБ1.1")
    assert first["qc"]["state_name"] and first["passport"]["version"] == 1 and first["accepted_by"] == "review"
    assert first["passport_state"] == "issued" and first["task_number"] == "ПЗ-0001"
    # Счётчики вкладок — те же штуки изделий, что у списка КБ (без штук склада без номеров).
    listing = api.listing()
    assert body["counts"]["Брак"] == listing["counts"]["Брак"]


def test_status_project_period_and_cancelled_filters(api):
    shipped = api.items(status="Отгружено")
    assert shipped["total"] == 11 and {row["status"] for row in shipped["rows"]} == {"Отгружено"}
    # Вкладки — без отбора статуса: все статусы видны.
    assert shipped["counts"]["Сдано на ГП"] == 4
    assert api.items(project=BARE_PROJECT)["total"] == 0
    assert api.items(project=PROJECT.upper())["total"] == 16
    october = api.items(date_from=date(2026, 10, 1), date_to=date(2026, 10, 31))
    assert {row["item"] for row in october["rows"]} == {"КБ3"} and october["total"] == 10
    assert api.items(date_from=date(2026, 10, 8), date_to=date(2026, 10, 10))["total"] == 8   # отгрузка архива 09.10
    cancelled = api.items(cancelled=True)
    assert cancelled["total"] == 18 and cancelled["counts"]["Задание отменено"] == 2
    assert {row["status"] for row in api.items(cancelled=True, status="Задание отменено")["rows"]} == {"Задание отменено"}


def test_search_exact_number_words_and_fragment_with_like_wildcards_escaped(api):
    exact = api.items(q="frx.831k.1.кб1.1")
    assert exact["exact"] is True and _numbers(exact) == ["FRX.831К.1.КБ1.1"] and exact["total"] == 1
    archived = api.items(q="FRX.831К.1.КБ3.9")
    assert exact["exact"] and [(row["archive"], row["position"]) for row in archived["rows"]] == [(True, 9)]
    assert archived["rows"][0]["status"] == "Сдано на ГП"
    assert api.items(q="FRX.831К.1.КБ3.99")["total"] == 0
    assert sorted(_numbers(api.items(q="кб3.1"))) == ["FRX.831К.1.КБ3.001", "FRX.831К.1.КБ3.010"] or \
        sorted(row["position"] for row in api.items(q="кб3.1")["rows"]) == [1, 10]
    assert _numbers(api.items(q="КБ1.1")) == ["FRX.831К.1.КБ1.1"]
    assert {row["item"] for row in api.items(q="сборка кб2")["rows"]} == {"КБ2"}
    assert {row["item"] for row in api.items(q="шлейф")["rows"]} == {"КБ3"}
    # «%» и «_» — буквы, не шаблоны LIKE: «КБ1_» и «1%» ничего не находят, хотя «КБ1.» и «1» есть в номерах.
    assert api.items(q="КБ1_")["total"] == 0
    assert api.items(q="1%")["total"] == 0
    assert api.items(q="_1")["total"] == 0


def test_paging_and_a_fixed_number_of_statements_per_page(api):
    first = api.items(limit=5)
    second = api.items(limit=5, offset=5)
    assert first["total"] == second["total"] == 16 and len(first["rows"]) == len(second["rows"]) == 5
    assert not set(_numbers(first)) & set(_numbers(second))
    api.statements.clear()
    api.items(limit=6)   # все изделия заданий (3 задания), без архива
    few = len(api.statements)
    api.statements.clear()
    api.items(limit=16)  # те же задания и 10 архивных номеров
    # Строк больше — запросов не больше (+1 — чтение архивных строк страницы): строки — один SQL, счётчики — один SQL,
    # подробности — кусками по IN; растёт только с числом заданий страницы (правило удержания КСВН читает ЭТК задания).
    assert len(api.statements) <= few + 1, api.statements
    rows = [sql for sql in api.statements if "registry_items" in sql]
    assert len(rows) == 2, rows   # страница и счётчики вкладок
