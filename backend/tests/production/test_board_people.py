"""«План по людям» и «Цех сейчас» — одни и те же люди (проход 17.12, Н1): отбор один (`Operator.installer`), площадка
монтажника без площадки — ЦАР на обоих экранах."""

from uuid import uuid4

from app.main import app
from app.modules.identity.infrastructure import IdentityUserRow
from tests.production.test_api import production_api  # noqa: F401 — фикстура

NOW_PEOPLE = "/api/production/shop-now/people"


def _add_staff():
    ids = {name: uuid4() for name in ("no_site", "zhuk", "off", "office", "other_zhuk")}
    with app.state.production_uow_factory() as uow:
        uow.session.add_all([
            IdentityUserRow(id=ids["no_site"], login="denis", email="d@example.test", name="Денис", department="Производство",
                            role="staff", site="", active=True, shop_worker=True),
            IdentityUserRow(id=ids["zhuk"], login="zhuk", email="z@example.test", name="Зингер", department="Производство",
                            role="staff", site="ЖУК", active=True, shop_worker=True),
            IdentityUserRow(id=ids["off"], login="off", email="o@example.test", name="Уволен", department="Производство",
                            role="staff", site="ЦАР", active=False, shop_worker=True),
            IdentityUserRow(id=ids["office"], login="office", email="of@example.test", name="Офис", department="Снабжение",
                            role="staff", site="ЦАР", active=True, shop_worker=False),
        ])
        uow.commit()
    return ids


def test_board_and_shop_now_list_the_same_people(production_api):  # noqa: F811
    client, operator_id = production_api
    ids = _add_staff()

    board = client.get("/api/production/operators").json()["operators"]
    shop = client.get(NOW_PEOPLE).json()["people"]

    on_board = {item["id"] for item in board}
    assert on_board == {str(operator_id), str(ids["no_site"]), str(ids["zhuk"])}
    # «Цех сейчас» (участок ЦАР у мастера) — те же люди этого участка, что на доске.
    assert {item["id"] for item in shop} == {item["id"] for item in board if item["site"] == "ЦАР"}


def test_a_person_without_a_site_is_on_the_board_as_tsar(production_api):  # noqa: F811
    client, _ = production_api
    ids = _add_staff()

    board = {item["id"]: item for item in client.get("/api/production/operators").json()["operators"]}

    assert board[str(ids["no_site"])]["site"] == "ЦАР"
    assert board[str(ids["zhuk"])]["site"] == "ЖУК"
    assert str(ids["off"]) not in board and str(ids["office"]) not in board
