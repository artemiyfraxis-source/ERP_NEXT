"""«База данных»: ошибочную запись можно удалить, только если её нигде не используют (владелец 21.12.2026).
Терминалы, наконечники, разъёмы, расходники и кабели: свободная запись уходит с записью в журнал, используемая — отказ
словами с указанием, где она используется."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.references.infrastructure import HookupWireRow
from app.modules.techcards.infrastructure import ProjectTechcardRow
from app.modules.warehouse.domain import StockLot
from app.shared.persistence import AuditEventRow
from app.workflows.reference_usage import reference_usages
from tests.references.test_api import references_api  # noqa: F401  (fixture)
from tests.references.test_stock_links import stock_refs  # noqa: F401  (fixture)

URL = "/api/references/tech-operations"
NOW = datetime(2026, 12, 21, 10, 0)


def _create(client, tab: str, fields: dict) -> dict:
    response = client.post(URL, json={"tab": tab, "fields": fields})
    assert response.status_code == 201, response.text
    return response.json()


def _tab(client, tab: str) -> list[dict]:
    return client.get(URL, params={"tab": tab}).json()["records"]


def _deleted_events(sessions) -> list[AuditEventRow]:
    with sessions() as session:
        return list(session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == "references.record_deleted")))


def _lot(sessions, article: str, name: str = "Деталь") -> None:
    lot = StockLot.create(
        warehouse="ЦАР", grn="FRX.26.0000077", package="1", name=name, article=article, item_type="Комплектующие",
        purpose="FRX.001", unit="шт", quantity=Decimal("10"), storage_location="1F4",
        source_receiving_ids=("20000000-0000-0000-0000-000000000001",))
    from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseUnitOfWork
    with SqlAlchemyWarehouseUnitOfWork(sessions) as uow:
        uow.warehouse.add(lot)
        uow.commit()


@pytest.mark.parametrize(("tab", "fields"), [
    ("ter", {"terArticle": "AUD-TEST-001", "Производитель": "Тест", "terSeries": "XH"}),
    ("lug", {"terArticle": "AUD-LUG-001", "Производитель": "Тест", "terSeries": "НШВИ"}),
    ("coax", {"coaxArticle": "AUD-COAX-001", "coaxWire": "RG-316"}),
    ("mat", {"Наименование": "Тестовая лента", "Группа": "Лента", "Артикул": "AUD-MAT-001"}),
    ("prov", {"Марка": "ПВАМ 9,99", "Цвет": "красный"}),
    ("cab_multi", {"Марка": "ШВВП 9×9"}),
])
def test_an_unused_record_is_deleted_and_journaled_with_its_old_fields(stock_refs, tab, fields):  # noqa: F811
    client, _lot_, _record, sessions = stock_refs
    record = _create(client, tab, fields)

    deleted = client.delete(f"{URL}/{record['id']}")

    assert deleted.status_code == 200, deleted.text
    assert record["id"] not in {row["id"] for row in _tab(client, record["tab"])}
    [event] = [item for item in _deleted_events(sessions) if item.details["record_id"] == record["id"]]
    assert event.details["tab"] == record["tab"] and event.details["fields"] == record["fields"]


def test_a_record_a_warehouse_lot_carries_is_refused_in_words_and_stays(stock_refs):  # noqa: F811
    client, _lot_, _record, sessions = stock_refs
    record = _create(client, "ter", {"terArticle": "AUD-TEST-002", "Производитель": "Тест", "terSeries": "XH"})
    _lot(sessions, "aud-test-002")  # another spelling of the same article

    refused = client.delete(f"{URL}/{record['id']}")

    assert refused.status_code == 422
    assert "нельзя" in refused.json()["detail"] and "склад: партии" in refused.json()["detail"]
    assert record["id"] in {row["id"] for row in _tab(client, "ter")}
    assert not [item for item in _deleted_events(sessions) if item.details["record_id"] == record["id"]]


def test_a_material_is_read_by_name_too_and_a_linked_one_is_refused(stock_refs):  # noqa: F811
    client, lot, record, sessions = stock_refs  # the seeded «Контакт SXH» material
    free = _create(client, "mat", {"Наименование": "Лента-призрак", "Группа": "Лента"})
    _lot(sessions, "X-1", name="лента-призрак")
    assert client.delete(f"{URL}/{free['id']}").status_code == 422

    assert client.post("/api/references/stock-links", json={"lot_id": str(lot.id), "record_id": record["id"]}).status_code == 200
    refused = client.delete(f"{URL}/{record['id']}")
    assert refused.status_code == 422 and "журнал" in refused.json()["detail"]


def test_an_etk_naming_the_article_holds_the_record(stock_refs):  # noqa: F811
    client, _lot_, _record, sessions = stock_refs
    record = _create(client, "ter", {"terArticle": "5034290000", "Производитель": "Molex", "terSeries": "Micro-Fit"})
    with sessions() as session:
        session.add(ProjectTechcardRow(
            id=uuid4(), version=1, project="100К.1", item_index="КБ1", product_name="Жгут", source_calculation="",
            status="Черновик", revision=1, document={"operations": [{"inputs": [{"article": "5034290000", "qty": 4}]}]},
            manual_operation_keys=[], created_at=NOW, updated_at=NOW))
        session.commit()

    refused = client.delete(f"{URL}/{record['id']}")

    assert refused.status_code == 422 and "ЭТК проектов, черновик: 100К.1 поз. КБ1" in refused.json()["detail"]


def test_other_places_are_found_by_the_reader_not_by_the_screen(stock_refs):  # noqa: F811
    client, _lot_, _record, sessions = stock_refs
    cable = _create(client, "cab_multi", {"Марка": "ШВВП 2×0,75"})
    _create(client, "coax", {"coaxArticle": "AUD-COAX-009", "coaxWire": "ШВВП 2×0,75"})  # a connector «под кабель»
    with sessions() as session:
        found = reference_usages(session, UUID(cable["id"]), "cab_multi", ids=["ШВВП 2×0,75"])
    assert found == ["другие таблицы базы данных, «Коаксиальные разъёмы»: " + next(
        row["display_text"] for row in _tab(client, "coax"))]
    assert client.delete(f"{URL}/{cable['id']}").status_code == 422


def test_the_structure_of_the_last_colour_goes_with_it_and_a_shared_mark_keeps_it(references_api):  # noqa: F811
    client = references_api
    gauge = client.post("/api/references/wire-gauges", json={"awg": "20", "section_mm2": "0,5"}).json()
    hookup = {"series": "ПВАМ", "gauge_id": gauge["id"], "outer_d_mm": "1,7", "voltage_v": "380"}
    red = client.post(URL, json={"tab": "prov", "fields": {"Марка": "ПВАМ 0,50", "Цвет": "красный"}, "hookup": hookup}).json()
    blue = client.post(URL, json={"tab": "prov", "fields": {"Марка": "ПВАМ 0,50", "Цвет": "синий"}}).json()

    assert client.delete(f"{URL}/{red['id']}").status_code == 200  # blue keeps the mark's structure
    assert client.get("/api/references/cables").json()["gauges"][0]["wires"] == 1
    assert client.delete(f"{URL}/{blue['id']}").status_code == 200
    assert client.get("/api/references/cables").json()["gauges"][0]["wires"] == 0


def test_only_the_bases_of_the_owner_decision_delete(references_api):  # noqa: F811
    client = references_api
    operation = _create(client, "op", {"opName": "Резка", "opNum": "CUT_X"})
    assert client.delete(f"{URL}/{operation['id']}").status_code == 422
    assert client.delete(f"{URL}/{uuid4()}").status_code == 404
