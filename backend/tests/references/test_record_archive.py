"""«База данных»: ошибочная запись уходит «В архив», а не удаляется (координатор L15b, 22.12.2026). Архивная запись остаётся
в базе со всеми ячейками, пропадает из списков и выбора, а всё, что её уже называет, находит её как раньше; «Вернуть из
архива» — одно действие; оба пишутся в журнал с обязательной причиной. «Где используется» — только сведения: место, найденное
по другому написанию артикула, показано, а в архив запись уходит всё равно."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.modules.references.application import resolvable_records
from app.modules.references.importers import ARCHIVED_REASON, import_rows
from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork
from app.modules.references.load_mirror import ACTOR
from app.modules.warehouse.domain import StockLot
from app.shared.bulk_import import ImportRowIn
from app.shared.persistence import AuditEventRow
from app.workflows import reference_usage
from tests.references.test_api import references_api  # noqa: F401  (fixture)
from tests.references.test_stock_links import stock_refs  # noqa: F401  (fixture)

URL = "/api/references/tech-operations"
NOW = datetime(2026, 12, 22, 10, 0)
REEL = "Артикул контакта (REEL)"


def _create(client, tab: str, fields: dict) -> dict:
    response = client.post(URL, json={"tab": tab, "fields": fields})
    assert response.status_code == 201, response.text
    return response.json()


def _list(client, tab: str, **params) -> dict:
    response = client.get(URL, params={"tab": tab, **params})
    assert response.status_code == 200, response.text
    return response.json()


def _ids(client, tab: str, **params) -> set[str]:
    return {row["id"] for row in _list(client, tab, **params)["records"]}


def _archive(client, record: dict, reason: str = "ошибочная запись", *, back: bool = False):
    return client.post(f"{URL}/{record['id']}/{'unarchive' if back else 'archive'}", json={"reason": reason})


def _events(sessions, kind: str) -> list[AuditEventRow]:
    with sessions() as session:
        return list(session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == kind)))


def _lot(sessions, article: str, name: str = "Деталь") -> None:
    from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseUnitOfWork
    lot = StockLot.create(
        warehouse="ЦАР", grn="FRX.26.0000077", package=str(uuid4().int % 10**9), name=name, article=article,
        item_type="Комплектующие", purpose="FRX.001", unit="шт", quantity=Decimal("10"), storage_location="1F4",
        source_receiving_ids=("20000000-0000-0000-0000-000000000001",))
    with SqlAlchemyWarehouseUnitOfWork(sessions) as uow:
        uow.warehouse.add(lot)
        uow.commit()


@pytest.mark.parametrize(("tab", "fields"), [
    ("ter", {"terArticle": "ARC-TEST-001", "Производитель": "Тест", "terSeries": "XH"}),
    ("lug", {"terArticle": "ARC-LUG-001", "Производитель": "Тест", "terSeries": "НШВИ"}),
    ("coax", {"coaxArticle": "ARC-COAX-001", "coaxWire": "RG-316"}),
    ("mat", {"Наименование": "Припой ПОС-61 тест", "Группа": "Припой", "Артикул": "ARC-MAT-001"}),
])
def test_an_archived_record_leaves_the_list_keeps_its_cells_and_comes_back(stock_refs, tab, fields):  # noqa: F811
    client, _lot_, _record, sessions = stock_refs
    record = _create(client, tab, fields)

    assert _archive(client, record).status_code == 200

    shown = _list(client, tab)
    assert record["id"] not in {row["id"] for row in shown["records"]} and shown["archived_count"] == 1
    [archived] = [row for row in _list(client, tab, include_archived="true")["records"] if row["id"] == record["id"]]
    assert archived["archived"] is True and archived["archive_reason"] == "ошибочная запись"
    assert archived["archive_by"] and archived["archive_at"]  # who and when, from the journal
    assert archived["fields"] == record["fields"]  # nothing of the record changed

    assert _archive(client, record, "нашлась в КД", back=True).status_code == 200
    assert record["id"] in _ids(client, tab) and _list(client, tab)["archived_count"] == 0
    [went] = [item for item in _events(sessions, "references.record_archived") if item.aggregate_id == UUID(record["id"])]
    [back] = [item for item in _events(sessions, "references.record_restored") if item.aggregate_id == UUID(record["id"])]
    assert (went.details["reason"], back.details["reason"]) == ("ошибочная запись", "нашлась в КД")
    assert went.details["tab"] == tab and went.actor_name


def test_a_cable_leaves_its_list_counts_and_the_compatible_connectors(references_api):  # noqa: F811
    client = references_api
    cable = _create(client, "cab_multi", {"Марка": "ШВВП 9×9"})
    other = _create(client, "cab_multi", {"Марка": "ШВВП 2×0,5"})
    before = client.get("/api/references/bases").json()

    assert _archive(client, cable).status_code == 200

    listed = client.get("/api/references/cables").json()
    assert cable["id"] not in {row["id"] for row in listed["rows"]} and other["id"] in {row["id"] for row in listed["rows"]}
    assert listed["counts"]["multi"] == 1 and listed["archived_counts"]["multi"] == 1
    with_archive = client.get("/api/references/cables", params={"include_archived": "true"}).json()
    assert [row["archived"] for row in with_archive["rows"] if row["id"] == cable["id"]] == [True]
    after = client.get("/api/references/bases").json()
    assert after["tabs"]["cab_multi"] == before["tabs"]["cab_multi"] - 1
    assert after["cables"]["multi"] == before["cables"]["multi"] - 1


def test_the_reason_is_required_and_a_stale_window_gets_409(references_api):  # noqa: F811
    client = references_api
    record = _create(client, "ter", {"terArticle": "ARC-TEST-002", "Производитель": "Тест", "terSeries": "XH"})
    refused = _archive(client, record, "   ")
    assert refused.status_code == 422 and "причину" in refused.json()["detail"]
    assert _archive(client, record).status_code == 200
    assert _archive(client, record).status_code == 409
    assert _archive(client, record, "  ", back=True).status_code == 422
    assert _archive(client, record, "вернуть", back=True).status_code == 200
    assert _archive(client, record, "вернуть", back=True).status_code == 409
    assert client.post(f"{URL}/{uuid4()}/archive", json={"reason": "x"}).status_code == 404


def test_heat_shrink_and_coverings_keep_their_delete_and_have_no_archive(references_api):  # noqa: F811
    client = references_api
    tube = _create(client, "heat_shrink", {"Наименование": "ТУТ 4/2 черная"})
    assert _archive(client, tube).status_code == 422
    assert client.delete(f"{URL}/{tube['id']}").status_code == 200  # as on main
    terminal = _create(client, "ter", {"terArticle": "ARC-TEST-003", "Производитель": "Тест", "terSeries": "XH"})
    assert client.delete(f"{URL}/{terminal['id']}").status_code == 422  # never a hard delete here
    operation = _create(client, "op", {"opName": "Резка", "opNum": "CUT_ARC"})
    assert _archive(client, operation).status_code == 422  # operations have their own archive


def test_only_the_reference_editor_archives(references_api):  # noqa: F811
    from tests.references.test_add_rights import _as
    client = references_api
    record = _create(client, "mat", {"Наименование": "Лента-тест", "Группа": "Лента"})
    for rights in ({"erpref": "view"}, {"erpref": "view", "erprefadd": "edit"}):
        _as(rights)
        assert _archive(client, record).status_code == 403
        assert _archive(client, record, back=True).status_code == 403
        assert client.get(f"{URL}/{record['id']}/usage").status_code == 403


def test_one_article_one_row_an_archived_record_comes_back_instead_of_a_second_one(references_api):  # noqa: F811
    client = references_api
    record = _create(client, "ter", {"terArticle": "ARC-TEST-004", "Производитель": "Тест", "terSeries": "XH"})
    wire = _create(client, "prov", {"Марка": "ПВАМ 9,99", "Цвет": "красный"})
    assert _archive(client, record).status_code == 200 and _archive(client, wire).status_code == 200

    again = client.post(URL, json={"tab": "ter", "fields": {"terArticle": "ARC-TEST-004", "terSeries": "XH"}})
    assert again.status_code == 422 and "в архиве" in again.json()["detail"] and "ошибочная запись" in again.json()["detail"]
    colour = client.post(URL, json={"tab": "prov", "fields": {"Марка": "ПВАМ 9,99", "Цвет": "красный"}})
    assert colour.status_code == 422 and "в архиве" in colour.json()["detail"]
    edit = client.patch(f"{URL}/{record['id']}", json={"edits": [{"field": "terSeries", "old": "XH", "value": "PH"}]})
    assert edit.status_code == 422 and "в архиве" in edit.json()["detail"]


def test_an_import_that_meets_an_archived_article_reports_it_and_adds_no_row(references_api):  # noqa: F811
    client = references_api
    record = _create(client, "ter", {"terArticle": "ARC-TEST-005", "Производитель": "Тест", "terSeries": "XH"})
    assert _archive(client, record).status_code == 200
    sessions = client.app.state.references_uow_factory().session_factory

    report = import_rows("ter", SqlAlchemyReferencesUnitOfWork(sessions), [
        ImportRowIn(fields={"terArticle": "arc test 005", "terStep": "1,7"}),
        ImportRowIn(fields={"terArticle": "ARC-NEW-006", "terSeries": "XH"}),
    ], ACTOR, NOW, dry_run=False)

    assert report.created == ["ARC-NEW-006"]
    assert [(item.key, item.reason) for item in report.refused] == [("arc test 005", ARCHIVED_REASON)]
    with_archive = _list(client, "ter", include_archived="true")["records"]
    assert [row["fields"].get("terStep", "") for row in with_archive if row["id"] == record["id"]] == [""]
    assert sum(1 for row in with_archive if "005" in row["fields"]["terArticle"]) == 1


def test_where_used_names_a_spelling_variant_and_archiving_is_still_allowed(stock_refs):  # noqa: F811
    client, _lot_, _record, sessions = stock_refs
    record = _create(client, "ter", {REEL: "43030-0001", "Производитель": "Molex", "Series": "Micro-Fit"})
    _lot(sessions, "430300001")
    with sessions() as session:
        from app.modules.techcards.infrastructure import ProjectTechcardRow
        session.add(ProjectTechcardRow(
            id=uuid4(), version=1, project="713К.4", item_index="КБ1", product_name="Жгут", source_calculation="",
            status="Выдана", revision=1, document={"operations": [{"inputs": [{"article": "43030‑0001", "qty": 4}]}]},
            manual_operation_keys=[], created_at=NOW, updated_at=NOW))
        session.commit()

    usage = client.get(f"{URL}/{record['id']}/usage").json()

    assert usage["complete"] is True and usage["total"] == 2
    assert set(usage["places"]) == {"партия FRX.26.0000077", "ЭТК 713К.4 поз. КБ1, выдана"}
    assert _archive(client, record, "дубль 43030-0001").status_code == 200


def test_where_used_is_bounded_in_time_and_says_so(stock_refs, monkeypatch):  # noqa: F811
    client, _lot_, _record, sessions = stock_refs
    record = _create(client, "ter", {REEL: "ARC-SLOW-1", "Производитель": "Т", "Series": "AUD"})
    monkeypatch.setattr(reference_usage, "BUDGET_S", -1.0)  # already over the budget at the first row
    _lot(sessions, "ARC-SLOW-1")
    assert client.get(f"{URL}/{record['id']}/usage").json()["complete"] is False

    def broken(*_args, **_kwargs):
        raise RuntimeError("база недоступна")
    monkeypatch.setattr(reference_usage, "_places", broken)
    assert client.get(f"{URL}/{record['id']}/usage").json() == {"places": [], "total": 0, "complete": False}
    assert _archive(client, record).status_code == 200


def test_a_material_name_is_compared_whole_never_cut_into_parts(stock_refs):  # noqa: F811
    client, _lot_, _record, sessions = stock_refs
    record = _create(client, "mat", {"Наименование": "ТУТнг 4/2 черная", "Группа": "Лента"})
    _lot(sessions, "X-1", name="ТТК 6/2 черная")
    assert client.get(f"{URL}/{record['id']}/usage").json()["total"] == 0
    _lot(sessions, "X-2", name="Трубка ТУТнг 4/2 черная, 1 м")
    assert client.get(f"{URL}/{record['id']}/usage").json()["total"] == 1


def test_an_archived_record_still_resolves_and_an_active_one_of_the_same_article_wins(references_api):  # noqa: F811
    from dataclasses import replace
    client = references_api
    sessions = client.app.state.references_uow_factory().session_factory
    archived = _create(client, "ter", {"terArticle": "ARC-RES-1", "Производитель": "Старый", "terSeries": "XH"})
    other = _create(client, "ter", {"terArticle": "ARC-RES-2", "Производитель": "Другой", "terSeries": "XH"})
    assert _archive(client, archived).status_code == 200
    shelved = {UUID(archived["id"]): "x"}
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        rows = uow.tech_operations.list(tab=None, query="", limit=1000)
    stored = next(row for row in rows if row.id == UUID(archived["id"]))
    # found, after every active row: a reader that takes the first match takes an active one
    assert [row.id for row in resolvable_records(rows, shelved)][-1] == stored.id
    twin = replace(stored, id=uuid4(), fields={**stored.fields, "Производитель": "Новый"})  # a legacy duplicate, active
    assert [row.fields["Производитель"] for row in resolvable_records([stored, twin], shelved)] == ["Новый"]
    spelled = replace(twin, fields={**twin.fields, "terArticle": "ARC RES 1"})  # another spelling: both stay, as before
    assert len(resolvable_records([stored, spelled], shelved)) == 2
    assert other["id"] in _ids(client, "ter")
