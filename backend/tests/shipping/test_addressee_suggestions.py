"""Подсказка «как у этого заказчика раньше» (владелец 01.12.2026) берётся из справочника заказчиков; читает, ничего не пишет."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select

from app.main import app
from app.modules.shipping.customers_infrastructure import CustomerProjectRow, CustomerRow, CustomerUseRow
from app.shared.clock import moscow_now
from app.shared.http_auth import Principal, authenticated_principal
from tests.factories import Actor
from tests.shipping.test_project_ship import env  # noqa: F401


def good(client, project, customer, index="КБ1"):
    response = client.post("/api/shipping/goods", json={
        "project": project, "item_index": index, "customer": customer, "name": "Жгут", "ordered": "5", "unit": "шт",
    })
    assert response.status_code == 200, response.text


def card(client, project, day, **fields):
    app.dependency_overrides[moscow_now] = lambda: datetime(2026, 11, day, 9, 0)
    response = client.put("/api/shipping/project-addressee", json={"project": project, "version": 0, **fields})
    assert response.status_code == 200, response.text


def suggest(client, project, **params):
    response = client.get(f"/api/shipping/projects/{project}/addressee-suggestions", params=params)
    assert response.status_code == 200, response.text
    return response.json()["suggestions"]


def projects(found):
    return [(item["source"], item["project"]) for item in found]


def test_same_customer_by_name_ignoring_case_and_quotes(env):  # noqa: F811
    client, _ = env
    good(client, "533К.12", 'ООО "МЕГАТРОН"')
    good(client, "540К.1", "ооо «мегатрон»")
    card(client, "533К.12", 3, receiver="Мегатрон", shipping_point="Москва, Тверская 1", carrier="СДЭК", terms="ДОСТАВКА ТК")
    found = suggest(client, "540К.1")
    assert projects(found) == [("directory", "533К.12")]  # единственная карточка совпала со сводкой — не дублируется
    assert found[0]["customer"] == "ООО «МЕГАТРОН»" and found[0]["updated_at"].startswith("2026-11-03")
    assert found[0]["addressee"]["receiver"] == "Мегатрон"
    assert found[0]["addressee"]["shipping_point"] == "Москва, Тверская 1" and found[0]["addressee"]["carrier"] == "СДЭК"
    assert found[0]["addressee"]["terms"] == "ДОСТАВКА ТК"


def test_directory_summary_takes_most_used_address_and_carrier(env):  # noqa: F811
    client, _ = env
    for number, day, point, carrier in ((1, 2, "Тула, Мира 1", "СДЭК"), (2, 5, "Москва, Тверская 1", "ПЭК"),
                                        (3, 9, "Тула, Мира 1", "СДЭК")):
        good(client, f"600К.{number}", "ООО Альбатрос")
        card(client, f"600К.{number}", day, receiver="Альбатрос", shipping_point=point, carrier=carrier, contact=f"П{number}")
    good(client, "600К.9", "ООО Альбатрос")
    top = suggest(client, "600К.9")[0]
    assert top["source"] == "directory"
    assert top["addressee"]["shipping_point"] == "Тула, Мира 1" and top["addressee"]["carrier"] == "СДЭК"
    assert top["addressee"]["contact"] == "П3"  # получатели не повторялись — берётся последний


def test_customer_from_query_when_project_has_no_goods_yet(env):  # noqa: F811
    client, _ = env
    good(client, "533К.12", 'ООО "МЕГАТРОН"')
    card(client, "533К.12", 3, receiver="Мегатрон", phone="+7 900")
    assert suggest(client, "700К.1") == []
    assert projects(suggest(client, "700К.1", customer="ООО МЕГАТРОН")) == [("project", "533К.12")]


def test_latest_first_and_at_most_three_cards_after_the_summary(env):  # noqa: F811
    client, _ = env
    for number, day in ((1, 2), (2, 9), (3, 5), (4, 7), (5, 4)):
        good(client, f"600К.{number}", "ООО Альбатрос")
        card(client, f"600К.{number}", day, receiver=f"П{number}", shipping_point=f"Адрес {number}")
    good(client, "600К.9", "ООО Альбатрос")
    found = suggest(client, "600К.9")
    assert [item["project"] for item in found if item["source"] == "project"] == ["600К.4", "600К.3", "600К.5"]  # 600К.2 совпал со сводкой справочника


def test_no_match_no_leakage_and_empty_cards_skipped(env):  # noqa: F811
    client, _ = env
    good(client, "533К.12", "ООО МЕГАТРОН")
    good(client, "534К.1", "ООО РТС")
    good(client, "535К.1", "АО МЕГАТРОН")  # форма собственности различает заказчиков
    good(client, "536К.1", "ООО МЕГАТРОН")
    card(client, "533К.12", 3, receiver="Мегатрон")
    card(client, "534К.1", 4, receiver="РТС", shipping_point="Тула")
    card(client, "535К.1", 5, receiver="АО")
    card(client, "536К.1", 6, note="только комментарий")  # адресных данных нет
    good(client, "540К.1", "ООО МЕГАТРОН")
    assert [p for s, p in projects(suggest(client, "540К.1")) if s == "project"] == ["533К.12"]
    assert [p for s, p in projects(suggest(client, "534К.1")) if s == "project"] == []
    assert all(item["project"] != "533К.12" for item in suggest(client, "533К.12") if item["source"] == "project")


def test_inn_in_the_name_joins_one_customer_and_other_inn_does_not(env):  # noqa: F811
    client, sessions = env
    good(client, "533К.12", "ООО Мегатрон, ИНН 7701234567")
    good(client, "534К.1", 'ООО "МЕГАТРОН"')  # то же название без ИНН — тот же заказчик
    good(client, "535К.1", "ООО МЕГАТРОН ИНН 5001234567")  # другой ИНН при том же названии — другой заказчик
    with sessions() as session:
        names = {(row.name, row.inn) for row in session.scalars(select(CustomerRow))}
        assert names == {("ООО Мегатрон", "7701234567"), ("ООО МЕГАТРОН", "5001234567")}
        links = {row.project: row.customer_id for row in session.scalars(select(CustomerProjectRow))}
        assert links["533К.12"] == links["534К.1"] != links["535К.1"]


def test_view_rights_required(env):  # noqa: F811
    client, _ = env
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=UUID("10000000-0000-0000-0000-000000000009"), name="Чужой", department="X"),
        email="x@example.test", roles=frozenset(), permissions={},
    )
    assert client.get("/api/shipping/projects/533К.12/addressee-suggestions").status_code in (401, 403)
    assert client.get("/api/shipping/customers").status_code in (401, 403)


def test_directory_counts_each_save_and_listing_is_readable(env):  # noqa: F811
    client, sessions = env
    good(client, "533К.12", "ООО МЕГАТРОН")
    card(client, "533К.12", 3, shipping_point="г Москва ,ул Ленина д5", carrier="сдэк", contact="Иван", phone="8 903 111-22-33")
    response = client.put("/api/shipping/project-addressee", json={"project": "533К.12", "version": 1, "phone": "+7 903 111-22-33"})
    assert response.status_code == 200
    with sessions() as session:
        uses = {(row.kind, row.value): row.uses for row in session.scalars(select(CustomerUseRow))}
        assert uses[("address", "г. Москва, ул. Ленина д. 5")] == 2
        assert session.scalar(select(func.count()).select_from(CustomerRow)) == 1
    listing = client.get("/api/shipping/customers").json()["customers"]
    assert listing[0]["name"] == "ООО МЕГАТРОН" and listing[0]["addresses"][0]["uses"] == 2
    assert listing[0]["projects"] == ["533К.12"] and listing[0]["last_project"] == "533К.12"
