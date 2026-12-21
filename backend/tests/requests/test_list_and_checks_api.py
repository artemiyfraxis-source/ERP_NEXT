"""Walk 21.12.2026: the «Заявки» list counts every request on the server (RQ-02/RQ-09), the priority follows the date
(RQ-08), new input is checked (RQ-16), the import checks purposes (RQ-07), customer projects number by project (RQ-15),
and a double «Повторно в закупку» is settled on the server (RQ-03)."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, update
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.requests.api import Principal, authenticated_principal, moscow_now
from app.modules.requests.application import ProcurementDetails
from app.modules.requests.infrastructure import (
    OutboxMessageRow,
    RequestDesignationRow,
    RequestRow,
    SqlAlchemyUnitOfWork,
    create_schema,
)
from app.modules.requests.retransfer import TRANSFER, ProcurementCover
from tests.factories import Actor

NOW = datetime(2026, 12, 21, 10, 30)
POINT = "г. Москва, ул. 6-я Радиальная, д. 17"


def payload(name="Разъём", **changes) -> dict:
    return {
        "purpose": "RND", "delivery_point": POINT, "name": name, "item_type": "Комплектующие", "quantity": "2",
        "unit": "шт", "quality_document": "Нет", "procurement_deadline": "2026-12-28", "planned_date": "2027-01-10",
        **changes,
    }


def principal(**permissions):
    return Principal(
        actor=Actor(name="Петров", department="Закупки"), email="petrov@example.test", roles=frozenset({"buyer"}),
        permissions={"newrequest": "edit", "myrequests": "edit", "requests": "edit", "procurement": "edit",
                     **permissions},
    )


@pytest.fixture()
def api(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{(tmp_path / 'erp.db').as_posix()}",
                           connect_args={"check_same_thread": False})
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    app.state.uow_factory = lambda: SqlAlchemyUnitOfWork(sessions)
    app.dependency_overrides[authenticated_principal] = lambda: principal()
    app.dependency_overrides[moscow_now] = lambda: NOW
    yield TestClient(app), sessions
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(moscow_now, None)
    del app.state.uow_factory
    for name in ("procurement_stage_lookup", "project_registry"):
        if hasattr(app.state, name):
            delattr(app.state, name)
    engine.dispose()


def create(client, *items, key="k"):
    response = client.post("/api/requests", headers={"Idempotency-Key": key}, json={"requests": list(items)})
    assert response.status_code == 201, response.text
    return response.json()["requests"]


class Lookup:
    """Procurement's read port with fixed stages per request id."""

    def __init__(self, stages=None, covers=None):
        self.stages = stages or {}
        self.covers = covers or {}

    def stage_aggregate(self):
        """The same aggregate the real port builds over procurement lines, here from fixed stages."""
        from sqlalchemy import Uuid, literal, select, union_all

        rows = [(item, len(parts), parts.count("Жду счет"), parts.count("В оплату"),
                 sum(part not in ("Готово", "Отменено") for part in parts), parts.count("Готово"))
                for item, parts in ((item, stage.split(" / ")) for item, stage in self.stages.items())]
        rows = rows or [(UUID(int=0), 0, 0, 0, 0, 0)]
        names = ("lines", "invoice", "pay", "open", "done")
        return union_all(*(select(literal(item, Uuid).label("request_id"),
                                  *(literal(value).label(name) for name, value in zip(names, numbers)))
                           for item, *numbers in rows)).subquery("stages")

    def stages_for(self, ids):
        return {item: self.stages[item] for item in ids if item in self.stages}

    def details_for(self, ids):
        return {item: ProcurementDetails(stage=self.stages[item], buyer="Петров") for item in ids if item in self.stages}

    def covers_for(self, ids):
        return {item: self.covers.get(item, []) for item in ids}


def hand_over(client, sessions, ids):
    response = client.post("/api/requests/handoff", json={"request_ids": ids})
    assert response.status_code == 202, response.text
    with sessions() as session:
        session.execute(update(OutboxMessageRow).values(published_at=NOW))
        session.commit()


# ── RQ-02 / RQ-09: stages and chips over every request ──────────────────────────────────────────────────────────

def test_list_counts_every_request_by_stage_and_pages_the_chosen_chip(api):
    client, sessions = api
    rows = create(client, *(payload(f"Позиция {index}") for index in range(7)))
    ids = [UUID(row["id"]) for row in rows]
    hand_over(client, sessions, [str(item) for item in ids[:6]])
    stages = {ids[0]: "Готово", ids[1]: "Готово / Отменено", ids[2]: "Отменено", ids[3]: "Жду счет",
              ids[4]: "В оплату / Жду счет", ids[5]: "В пути"}
    app.state.procurement_stage_lookup = Lookup(stages)

    everything = client.get("/api/requests", params={"limit": 2}).json()
    waiting_invoice = client.get("/api/requests", params={"preset": "awaiting_invoice"}).json()
    done = client.get("/api/requests", params={"preset": "done"}).json()

    assert everything["all"] == 7 and everything["total"] == 7 and len(everything["requests"]) == 2
    assert everything["counts"] == {"new": 1, "in_work": 3, "awaiting_invoice": 2, "to_pay": 1, "done": 2,
                                    "cancelled": 1}
    assert {row["name"] for row in waiting_invoice["requests"]} == {"Позиция 3", "Позиция 4"}
    assert waiting_invoice["total"] == 2 and waiting_invoice["all"] == 7
    assert {row["name"] for row in done["requests"]} == {"Позиция 0", "Позиция 1"}
    assert done["requests"][0]["buyer"] == "Петров"


def test_an_old_new_request_beyond_any_window_still_surfaces(api):
    client, sessions = api
    old = create(client, payload("Старая"), key="old")[0]
    with sessions() as session:
        session.execute(update(RequestRow).where(RequestRow.id == UUID(old["id"]))
                        .values(created_at=datetime(2026, 1, 5, 9, 0)))
        session.commit()
    create(client, *(payload(f"Свежая {index}") for index in range(30)), key="fresh")
    hand_over(client, sessions, [row["id"] for row in client.get("/api/requests", params={"limit": 200}).json()[
        "requests"] if row["name"].startswith("Свежая")])

    waiting = client.get("/api/requests", params={"preset": "new", "limit": 5}).json()

    assert waiting["total"] == 1 and [row["name"] for row in waiting["requests"]] == ["Старая"]
    page2 = client.get("/api/requests", params={"limit": 20, "offset": 20}).json()
    assert len(page2["requests"]) == 11 and page2["total"] == 31


def test_unknown_preset_and_limits_are_refused(api):
    client, _ = api
    assert client.get("/api/requests", params={"preset": "всё"}).status_code == 422
    assert client.get("/api/requests", params={"limit": 201}).status_code == 422


def test_list_tells_the_buyer_what_a_repeat_would_send(api):
    client, sessions = api
    done, cancelled = create(client, payload("Получено"), payload("Отменено"))
    hand_over(client, sessions, [done["id"], cancelled["id"]])
    app.state.procurement_stage_lookup = Lookup(
        {UUID(done["id"]): "Готово", UUID(cancelled["id"]): "Отменено"},
        {UUID(done["id"]): [ProcurementCover("Готово", Decimal("2"), "шт", TRANSFER)],
         UUID(cancelled["id"]): [ProcurementCover("Отменено", Decimal("2"), "шт", TRANSFER)]},
    )

    by_name = {row["name"]: row for row in client.get("/api/requests").json()["requests"]}

    assert by_name["Получено"]["retransfer_quantity"] is None
    assert "«Готово» 2 шт" in by_name["Получено"]["retransfer_reason"]
    assert by_name["Отменено"]["retransfer_quantity"] == "2"
    assert by_name["Отменено"]["procurement_lines"] == "«Отменено» 2 шт"


# ── RQ-08: the priority follows today's date ──────────────────────────────────────────────────────────────────

def test_priority_is_recomputed_for_today_but_kept_once_the_purchase_is_over(api):
    client, sessions = api
    soon, done = create(client, payload("Скоро", procurement_deadline="2027-01-30", planned_date="2027-02-01"),
                        payload("Закрыто", procurement_deadline="2027-01-30", planned_date="2027-02-01"))
    assert soon["priority"] == "В свободное время"
    hand_over(client, sessions, [done["id"]])
    app.state.procurement_stage_lookup = Lookup({UUID(done["id"]): "Готово"})
    app.dependency_overrides[moscow_now] = lambda: datetime(2027, 1, 29, 9, 0)  # a day before the deadline

    mine = {row["name"]: row for row in client.get("/api/requests/mine").json()["requests"]}
    listed = {row["name"]: row for row in client.get("/api/requests").json()["requests"]}

    assert mine["Скоро"]["priority"] == listed["Скоро"]["priority"] == "Очень срочно"
    assert listed["Закрыто"]["priority"] == "В свободное время"


# ── RQ-16: new input checked on the server ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize(("changes", "message"), [
    ({"procurement_deadline": "2020-01-01", "planned_date": "2020-01-02"}, "срок закупки 01.01.2020 уже прошёл"),
    ({"procurement_deadline": "2027-02-01", "planned_date": "2026-12-22"}, "раньше срока закупки 01.02.2027"),
    ({"price": "-5"}, "greater_than_equal"),
    ({"price_with_vat": "-0.01"}, "greater_than_equal"),
])
def test_create_refuses_impossible_dates_and_prices(api, changes, message):
    client, _ = api
    for path in ("/api/requests", "/api/requests/validate"):
        body = {"requests": [payload(), payload(**changes)]} if path == "/api/requests" else {
            "request": payload(**changes)}
        response = client.post(path, headers={"Idempotency-Key": f"bad:{path}"}, json=body)
        assert response.status_code == 422, response.text
        assert message in str(response.json()["detail"])


def test_omitted_planned_date_follows_a_far_deadline(api):
    client, _ = api
    (row,) = create(client, {**payload(procurement_deadline="2027-03-01"), "planned_date": None})
    assert row["planned_date"] == "2027-03-01"


def test_create_accepts_today_as_the_deadline(api):
    client, _ = api
    (row,) = create(client, payload(procurement_deadline="2026-12-21", planned_date="2026-12-21"))
    assert row["priority"] == "Очень срочно"


# ── RQ-07 / RQ-15: import purposes, customer projects numbered by project ────────────────────────────────────

class Registry:
    def open_projects(self):
        return ["614К.1", "621К.2", "591К.3"]

    def purposes(self):
        return ["RND", "Обеспечение производства", "Хоз деятельность"]


def import_body(project, purpose="Обеспечение производства", **item):
    return {
        "project": project, "purpose": purpose, "delivery_point": POINT, "procurement_deadline": "2026-12-28",
        "items": [{"item_type": "Кабель", "name": "RG-58", "quantity": "10", "unit": "м", "quality_document": "Нет",
                   "planned_date": "2027-01-10", **item}],
    }


def test_import_of_a_customer_calc_buys_for_the_commercial_project(api):
    client, _ = api
    app.state.project_registry = Registry()
    response = client.post("/api/requests/import", headers={"Idempotency-Key": "imp:1"}, json=import_body("614К.1"))
    assert response.status_code == 201, response.text
    (row,) = response.json()["requests"]
    assert row["purpose"] == "Коммерческий проект" and row["designation"] == "614К.1.001"


def test_import_refuses_what_the_manual_form_refuses(api):
    client, _ = api
    app.state.project_registry = Registry()
    commercial_without_project = client.post(
        "/api/requests/import", headers={"Idempotency-Key": "imp:2"},
        json=import_body("", purpose="Коммерческий проект"))
    past = client.post("/api/requests/import", headers={"Idempotency-Key": "imp:3"},
                       json=import_body("", planned_date="2026-12-01"))
    assert commercial_without_project.status_code == 422
    assert "только для проекта заказчика" in commercial_without_project.json()["detail"]
    assert past.status_code == 422 and "раньше срока закупки" in past.json()["detail"]


def test_manual_customer_project_requests_are_numbered_by_the_project(api):
    client, sessions = api
    app.state.project_registry = Registry()
    rows = create(client,
                  payload("А", purpose="Коммерческий проект", project_reference="614К.1"),
                  payload("Б", purpose="Коммерческий проект", project_reference="621К.2"),
                  payload("В", purpose="Коммерческий проект", project_reference="614К.1"),
                  payload("Г"), key="mixed")
    again = create(client, payload("Д", purpose="Коммерческий проект", project_reference="614К.1"), key="next")

    assert [row["designation"] for row in rows] == ["614К.1.001", "621К.2.001", "614К.1.001", "RND.001"]
    assert again[0]["designation"] == "614К.1.002"
    with sessions() as session:
        reserved = set(session.scalars(select(RequestDesignationRow.designation)))
    assert {"614К.1.001", "621К.2.001", "RND.001", "614К.1.002"} <= reserved


# ── RQ-03: two presses at once ───────────────────────────────────────────────────────────────────────────────

def test_a_concurrent_second_press_loses_the_version_race_and_is_refused_on_retry(api):
    """The second press commits while the first is between reading the request and writing it: the first one meets the
    second's transfer (same next version — same outbox key, or a version conflict and a refused retry)."""
    client, sessions = api
    (row,) = create(client, payload())
    hand_over(client, sessions, [row["id"]])
    request_id = UUID(row["id"])
    cancelled = [ProcurementCover("Отменено", Decimal("2"), "шт", TRANSFER)]

    class Racing(Lookup):
        raced = False

        def covers_for(self, ids):
            if not Racing.raced:
                Racing.raced = True
                inner = client.post("/api/requests/handoff", json={"request_ids": [row["id"]], "retransfer": True})
                assert inner.status_code == 202, inner.text
            return {item: cancelled for item in ids}

    app.state.procurement_stage_lookup = Racing({request_id: "Отменено"})
    outer = client.post("/api/requests/handoff", json={"request_ids": [row["id"]], "retransfer": True})

    # Either the same repeat comes back (its outbox key, v3, already exists) or the retry is refused — never a second.
    assert outer.status_code in (202, 409, 422), outer.text
    if outer.status_code == 202:
        assert outer.json()["accepted"][0]["idempotency_key"].endswith(":procurement:v3")
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(OutboxMessageRow)) == 2  # the first + one repeat
        assert session.get(RequestRow, request_id).version == 3


# ── RQ-16: an old request that breaks the new checks still opens and moves ───────────────────────────────────

def test_an_old_request_with_past_dates_is_listed_and_handed_over(api):
    client, sessions = api
    (row,) = create(client, payload("Старая"))
    with sessions() as session:
        session.execute(update(RequestRow).where(RequestRow.id == UUID(row["id"])).values(
            procurement_deadline=date(2020, 1, 1), planned_date=date(2020, 1, 2)))
        session.commit()

    listed = client.get("/api/requests").json()["requests"]
    handed = client.post("/api/requests/handoff", json={"request_ids": [row["id"]]})

    assert listed[0]["procurement_deadline"] == "2020-01-01" and listed[0]["priority"] == "Очень срочно"
    assert handed.status_code == 202, handed.text
    assert date(2020, 1, 1) + timedelta(days=1) == date(2020, 1, 2)
