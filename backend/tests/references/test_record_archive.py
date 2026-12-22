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
    body: dict = {"reason": reason}
    if back:  # as the window does: the return sends the cells it showed as brought up to date
        body["brought"] = client.get(f"{URL}/{record['id']}/return-plan").json().get("brought", [])
    return client.post(f"{URL}/{record['id']}/{'unarchive' if back else 'archive'}", json=body)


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


def test_an_archived_connector_leaves_the_compatible_connectors_of_its_cable(references_api):  # noqa: F811
    client = references_api
    cable = _create(client, "cab_coax", {"Марка": "RG-ARC-1"})
    connector = _create(client, "coax", {"coaxArticle": "ARC-CONN-1", "coaxWire": "RG-ARC-1"})

    def compatible() -> list[str]:
        rows = client.get("/api/references/cables").json()["rows"]
        return next(row.get("connector_ids", []) for row in rows if row["id"] == cable["id"])

    assert connector["id"] in compatible()  # the test means something: the connector is compatible before
    assert _archive(client, connector).status_code == 200
    assert connector["id"] not in compatible()


def test_a_cable_leaves_its_list_and_the_counts(references_api):  # noqa: F811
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
        assert client.get(f"{URL}/{record['id']}/reissue").status_code == 403
        assert client.get(f"{URL}/{record['id']}/return-plan").status_code == 403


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
    found = client.get(f"{URL}/{record['id']}/usage").json()
    assert (found["places"], found["total"], found["complete"]) == ([], 0, False)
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
    # found where it stood: a reader that takes the first of two spellings takes the one it took before the archive
    assert [row.id for row in resolvable_records(rows, shelved)] == [row.id for row in rows]
    twin = replace(stored, id=uuid4(), fields={**stored.fields, "Производитель": "Новый"})  # a legacy duplicate, active
    assert [row.fields["Производитель"] for row in resolvable_records([stored, twin], shelved)] == ["Новый"]
    spelled = replace(twin, fields={**twin.fields, "terArticle": "ARC RES 1"})  # another spelling: both stay, as before
    assert len(resolvable_records([stored, spelled], shelved)) == 2
    assert other["id"] in _ids(client, "ter")


# --- review r1 of #1558: the twin and the siblings, the writers that skip the window, the reload, the limit ---

def _store(sessions, record) -> None:
    """A row written straight into the base — a legacy duplicate the uniqueness check would refuse today."""
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        uow.tech_operations.save(record)
        uow.commit()


def _sessions(client):
    return client.app.state.references_uow_factory().session_factory


def _stored(sessions, record_id: str):
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        return uow.tech_operations.get(UUID(record_id))


def test_an_import_updates_the_active_twin_of_an_archived_record(references_api):  # noqa: F811
    from dataclasses import replace
    client = references_api
    sessions = _sessions(client)
    active = _create(client, "ter", {"terArticle": "ARC-TWIN-1", "Производитель": "Тест", "terSeries": "XH"})
    stored = _stored(sessions, active["id"])
    twin = replace(stored, id=uuid4(), fields={**stored.fields, "terStep": "9,9"})
    _store(sessions, twin)
    assert _archive(client, {"id": str(twin.id)}).status_code == 200

    report = import_rows("ter", SqlAlchemyReferencesUnitOfWork(sessions), [
        ImportRowIn(fields={"terArticle": "ARC-TWIN-1", "terStep": "1,7"})], ACTOR, NOW, dry_run=False)

    assert report.refused == [] and [item.key for item in report.updated] == ["ARC-TWIN-1"]
    assert _stored(sessions, active["id"]).fields["terStep"] == "1,7"
    assert _stored(sessions, str(twin.id)).fields["terStep"] == "9,9"  # the archived one is not written


def test_an_archived_colour_neither_blocks_nor_follows_an_edit_and_comes_back_up_to_date(references_api):  # noqa: F811
    client = references_api
    sessions = _sessions(client)
    red = _create(client, "prov", {"Марка": "ПВАМ 7,77", "Цвет": "красный", "Масса, г/м": "1"})
    blue = _create(client, "prov", {"Марка": "ПВАМ 7,77", "Цвет": "синий", "Масса, г/м": "1"})
    assert _archive(client, blue).status_code == 200

    edit = client.patch(f"{URL}/{red['id']}", json={"edits": [{"field": "Масса, г/м", "old": "1", "value": "2"}]})

    assert edit.status_code == 200, edit.text
    assert _stored(sessions, blue["id"]).fields["Масса, г/м"] == "1"
    shown = client.get(f"{URL}/{blue['id']}/return-plan").json().get("brought", [])
    assert shown == [{"field": "Масса, г/м", "old": "1", "new": "2"}]
    for unseen in ({}, {"brought": [{**shown[0], "new": "3"}]}):  # nothing is copied that the person was not shown
        refused = client.post(f"{URL}/{blue['id']}/unarchive", json={"reason": "нужен синий", **unseen})
        assert refused.status_code == 409 and "Масса, г/м" in refused.json()["detail"]
    assert _stored(sessions, blue["id"]).fields["Масса, г/м"] == "1"
    assert _archive(client, blue, "нужен синий", back=True).status_code == 200
    assert _stored(sessions, blue["id"]).fields["Масса, г/м"] == "2"
    [back] = [item for item in _events(sessions, "references.record_restored") if item.aggregate_id == UUID(blue["id"])]
    assert "Масса, г/м" in back.details["brought_up_to_date"]


def test_an_archived_connector_row_of_the_article_neither_blocks_nor_follows_and_comes_back(references_api):  # noqa: F811
    client = references_api
    sessions = _sessions(client)
    depth = "Заглубление контакта, мм"
    one = _create(client, "coax", {"coaxArticle": "ARC-ART-1", "coaxWire": "RG-316", depth: "0,5"})
    two = _create(client, "coax", {"coaxArticle": "ARC-ART-1", "coaxWire": "RG-174", depth: "0,5"})
    assert _archive(client, two).status_code == 200

    edit = client.patch(f"{URL}/{one['id']}", json={"edits": [{"field": depth, "old": "0,5", "value": "0,9"}]})

    assert edit.status_code == 200, edit.text
    assert _stored(sessions, two["id"]).fields[depth] == "0,5"
    assert _archive(client, two, "нужна", back=True).status_code == 200
    assert _stored(sessions, two["id"]).fields[depth] == "0,9"


def test_a_load_row_refused_after_its_write_leaves_its_records_byte_identical(references_api, monkeypatch):  # noqa: F811
    from app.modules.references import importers
    from app.modules.references.domain import ReferenceValidationError
    client = references_api
    sessions = _sessions(client)
    red = _create(client, "prov", {"Марка": "ПВАМ 6,66", "Цвет": "красный", "Масса, г/м": "1"})
    blue = _create(client, "prov", {"Марка": "ПВАМ 6,66", "Цвет": "синий", "Масса, г/м": "1"})
    other = _create(client, "prov", {"Марка": "МГТФ 6,66", "Цвет": "белый", "Масса, г/м": "1"})
    before = {key: _stored(sessions, key).fields for key in (red["id"], blue["id"])}
    original = importers._same_wire_mark

    def failing(record, updated, now, uow):
        if "ПВАМ" in str(updated.fields.get("Марка")):
            original(record, updated, now, uow)  # the sibling is written first, then the row is refused
            raise ReferenceValidationError("проверка после записи")
        return original(record, updated, now, uow)
    monkeypatch.setattr(importers, "_same_wire_mark", failing)

    report = import_rows("prov", SqlAlchemyReferencesUnitOfWork(sessions), [
        ImportRowIn(fields={"Марка": "ПВАМ 6,66", "Цвет": "красный", "Масса, г/м": "5"}),
        ImportRowIn(fields={"Марка": "МГТФ 6,66", "Цвет": "белый", "Масса, г/м": "5"}),
    ], ACTOR, NOW, dry_run=False)

    assert [item.reason for item in report.refused] == ["проверка после записи"] and len(report.updated) == 1
    assert {key: _stored(sessions, key).fields for key in (red["id"], blue["id"])} == before
    assert _stored(sessions, other["id"]).fields["Масса, г/м"] == "5"


def test_writers_outside_the_record_window_refuse_an_archived_record(references_api, monkeypatch):  # noqa: F811
    from types import SimpleNamespace
    from app.modules.references import crimps
    from app.modules.references.equipment import CODE_KEY
    client = references_api
    gauge = client.post("/api/references/wire-gauges", json={"awg": "20", "section_mm2": "0,5"}).json()
    wire = _create(client, "prov", {"Марка": "ПВАМ 5,55", "Цвет": "красный"})
    tape = _create(client, "mat", {"Наименование": "Припой ПОС-40 тест", "Группа": "Припой"})
    terminal = _create(client, "ter", {"terArticle": "ARC-CR-1", "Производитель": "Тест", "terSeries": "XH"})
    for record in (wire, tape, terminal):
        assert _archive(client, record).status_code == 200

    hookup = client.put(f"/api/references/cables/{wire['id']}/hookup", json={
        "series": "ПВАМ", "gauge_id": gauge["id"], "insulation": "", "outer_d_mm": "1,7", "voltage_v": "380", "old": None})
    assert hookup.status_code == 422 and "в архиве" in hookup.json()["detail"]
    group = client.put(f"/api/references/coverings/{tape['id']}/group", json={"group": ""})
    assert group.status_code == 422 and "в архиве" in group.json()["detail"]
    monkeypatch.setattr(crimps, "_tool", lambda uow, tool_id: SimpleNamespace(fields={CODE_KEY: "S5"}))
    crimp = client.post(f"{URL}/{uuid4()}/crimps/terminals/{terminal['id']}")
    assert crimp.status_code == 422 and "в архиве" in crimp.json()["detail"]


def test_a_mirror_reload_keeps_an_archived_record_and_brings_no_active_duplicate():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session, sessionmaker
    from sqlalchemy.pool import StaticPool
    from app.modules.references.application import archived_record_reasons
    from app.modules.references.domain import TechOperationTab
    from app.modules.references.load_mirror import load_mirror
    from app.shared.persistence import create_schema
    from tests.workflows.test_etk_refresh import MIRROR
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    load_mirror(MIRROR, SqlAlchemyReferencesUnitOfWork(sessions), dry_run=False, now=NOW)
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        record = next(item for item in uow.tech_operations.list(tab=TechOperationTab.TERMINAL, query="", limit=10_000)
                      if item.mirror_key and str(item.fields.get("terArticle") or "").strip())
    from app.modules.references.application import RecordArchiveCommand, set_record_archived
    set_record_archived(RecordArchiveCommand(record_id=record.id, reason="дубль", actor=ACTOR, now=NOW, archive=True),
                        SqlAlchemyReferencesUnitOfWork(sessions))

    load_mirror(MIRROR, SqlAlchemyReferencesUnitOfWork(sessions), dry_run=False, now=NOW)

    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        assert uow.tech_operations.get(record.id) is not None and record.id in archived_record_reasons(uow)
        same = [item for item in uow.tech_operations.list(tab=TechOperationTab.TERMINAL, query="", limit=10_000)
                if item.mirror_key == record.mirror_key]
        assert [item.id for item in same] == [record.id]  # no active row of the archived one's mirror key
    engine.dispose()


def test_a_short_picker_search_keeps_its_active_matches(references_api):  # noqa: F811
    client = references_api
    first = _create(client, "ter", {"terArticle": "ARC-LIM-1", "Производитель": "Тест", "terSeries": "XH"})
    second = _create(client, "ter", {"terArticle": "ARC-LIM-2", "Производитель": "Тест", "terSeries": "XH"})
    third = _create(client, "ter", {"terArticle": "ARC-LIM-3", "Производитель": "Тест", "terSeries": "XH"})
    assert _archive(client, first).status_code == 200 and _archive(client, second).status_code == 200
    found = _list(client, "ter", q="ARC-LIM", limit=1)["records"]
    assert [row["id"] for row in found] == [third["id"]]


def test_an_entry_kind_this_release_does_not_know_is_skipped_with_a_log_line(references_api, monkeypatch):  # noqa: F811
    from app.modules.references import infrastructure
    from app.modules.references.infrastructure import ReferenceEntryRow
    logged: list[str] = []  # the module's own logger (the app's logging config may route it elsewhere than caplog)
    monkeypatch.setattr(infrastructure._log, "warning", lambda message, *args: logged.append(message % args))
    client = references_api
    with _sessions(client)() as session:
        session.add(ReferenceEntryRow(id=uuid4(), kind="future_kind", key="x", normalized_key="x", value="y", position=0))
        session.commit()
    assert client.get("/api/references/maps").status_code == 200
    assert _list(client, "ter")["records"] is not None
    assert any("future_kind" in line for line in logged)
    assert client.put("/api/references/maps", json={"suppliers": [], "countries": [], "gost_awg": []}).status_code == 200
    with _sessions(client)() as session:  # a maps save does not erase what it cannot read
        assert session.scalar(select(ReferenceEntryRow.kind).where(ReferenceEntryRow.kind == "future_kind")) == "future_kind"


def test_the_excel_download_and_load_leave_an_archived_record_out(references_api):  # noqa: F811
    import base64
    from app.modules.references.xlsx_file import read_xlsx
    client = references_api
    kept = _create(client, "ter", {"terArticle": "ARC-XL-1", "Производитель": "Тест", "terSeries": "XH"})
    shelved = _create(client, "ter", {"terArticle": "ARC-XL-2", "Производитель": "Тест", "terSeries": "XH"})
    assert _archive(client, shelved).status_code == 200
    exported = client.post("/api/references/import/ter/file/export", json={"titles": {}, "kind": ""})
    assert exported.status_code == 200, exported.text
    rows = read_xlsx(base64.b64decode(exported.json()["content_base64"]))[0].rows
    ids = {str(row[0]) for row in rows[1:]}
    assert kept["id"] in ids and shelved["id"] not in ids


def _mirror_base():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session, sessionmaker
    from sqlalchemy.pool import StaticPool
    from app.modules.references.load_mirror import load_mirror
    from app.shared.persistence import create_schema
    from tests.workflows.test_etk_refresh import MIRROR
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    load_mirror(MIRROR, SqlAlchemyReferencesUnitOfWork(sessions), dry_run=False, now=NOW)
    return engine, sessions, lambda: load_mirror(MIRROR, SqlAlchemyReferencesUnitOfWork(sessions), dry_run=False, now=NOW)


def _rows_of(sessions, tab, keep) -> dict:
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        return {item.id: item for item in uow.tech_operations.list(tab=tab, query="", limit=100_000) if keep(item)}


@pytest.mark.parametrize("base", ["prov", "coax"])
def test_a_reload_keeps_every_row_of_an_archived_rows_mirror_key_or_article(base):
    from collections import Counter
    from app.modules.references.application import RecordArchiveCommand, archived_record_reasons, set_record_archived
    from app.modules.references.domain import TechOperationTab
    engine, sessions, reload = _mirror_base()
    if base == "prov":  # several colours of one hook-up wire come from one mirror row (one mirror key)
        tab = TechOperationTab.WIRE
        everything = _rows_of(sessions, tab, lambda item: bool(item.mirror_key))
        key = next(key for key, count in Counter(item.mirror_key for item in everything.values()).items() if count >= 2)
        group = {record_id: item for record_id, item in everything.items() if item.mirror_key == key}
    else:  # several connector × cable rows of one БД.КОАКС article
        tab = TechOperationTab.COAX
        everything = _rows_of(sessions, tab, lambda item: True)
        article = next(name for name, count in Counter(str(item.fields.get("coaxArticle") or "").casefold()
                                                       for item in everything.values()).items() if name and count >= 2)
        group = {record_id: item for record_id, item in everything.items()
                 if str(item.fields.get("coaxArticle") or "").casefold() == article}
    shelved = next(iter(group))
    set_record_archived(RecordArchiveCommand(record_id=shelved, reason="дубль", actor=ACTOR, now=NOW, archive=True),
                        SqlAlchemyReferencesUnitOfWork(sessions))

    reload()

    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        assert set(archived_record_reasons(uow)) == {shelved}
    archived_key = group[shelved].mirror_key
    if base == "prov":  # the colours of the key are the ERP's now: the same rows, byte-identical, none deleted or added
        after = _rows_of(sessions, tab, lambda item: item.mirror_key == archived_key)
        assert {record_id: item.fields for record_id, item in after.items()} == {record_id: item.fields for record_id, item in group.items()}
    else:  # the article's other rows reload as every unedited row of the base does (a new id) — none is lost
        after = _rows_of(sessions, tab, lambda item: str(item.fields.get("coaxArticle") or "").casefold() == article)
        assert after[shelved].fields == group[shelved].fields  # the archived row itself: kept, same id
        assert sorted(sorted(item.fields.items()) for item in after.values()) == sorted(sorted(item.fields.items()) for item in group.values())
        assert [item.id for item in after.values() if item.mirror_key == archived_key] == [shelved]  # no active duplicate
    engine.dispose()


def test_an_edit_holds_the_rows_of_its_mark_at_once(references_api, monkeypatch):  # noqa: F811
    from app.modules.references.infrastructure import SqlAlchemyTechOperationRepository
    client = references_api
    rows = [_create(client, "prov", {"Марка": "ПВАМ 4,44", "Цвет": colour, "Масса, г/м": "1"})
            for colour in ("красный", "синий", "белый")]
    held: list[set[str]] = []
    monkeypatch.setattr(SqlAlchemyTechOperationRepository, "locks", True)
    monkeypatch.setattr(SqlAlchemyTechOperationRepository, "hold", lambda self, ids: held.append({str(item) for item in ids}))
    for row in rows[::-1]:
        held.clear()
        edit = client.patch(f"{URL}/{row['id']}", json={"edits": [{"field": "Масса, г/м", "old": row["fields"]["Масса, г/м"], "value": "2"}]})
        assert edit.status_code == 200, edit.text
        assert held == [{item["id"] for item in rows}]  # every colour, whichever is edited, in one statement
        for item in rows:
            item["fields"]["Масса, г/м"] = "2"


def test_the_check_of_the_issued_etk_is_its_own_request_and_says_when_it_cannot(references_api):  # noqa: F811
    client = references_api  # no ETK base wired here
    record = _create(client, "ter", {"terArticle": "ARC-RI-1", "Производитель": "Тест", "terSeries": "XH"})
    assert set(client.get(f"{URL}/{record['id']}/usage").json()) == {"places", "total", "complete"}
    alone = client.get(f"{URL}/{record['id']}/reissue").json()
    assert (alone["cards"], alone["failed"], alone["touches"]) == ([], False, False)  # no twin: nothing a card reads changes
    from dataclasses import replace
    _store(_sessions(client), replace(_stored(_sessions(client), record["id"]), id=uuid4()))
    assert client.get(f"{URL}/{record['id']}/reissue").json()["failed"] is True


def test_an_operation_edit_takes_no_lock(references_api, monkeypatch):  # noqa: F811
    from app.modules.references.infrastructure import SqlAlchemyTechOperationRepository
    client = references_api
    operation = _create(client, "op", {"opName": "Резка", "opNumber": "CUT_LOCK"})
    held: list[object] = []
    monkeypatch.setattr(SqlAlchemyTechOperationRepository, "hold", lambda self, record_id: held.append(record_id))
    edit = client.patch(f"{URL}/{operation['id']}", json={"edits": [{"field": "opName", "old": "Резка", "value": "Резка 2"}]})
    assert edit.status_code == 200 and held == []  # operations are never archived here (`operation_card_save` edits the same way)


def test_reference_rows_whose_article_cells_differ_go_to_the_archive_and_back():
    """The return over the rows of the reference data: whatever cells of an article differ there, the plan applies."""
    from app.modules.references.application import RecordArchiveCommand, bring_up_to_date_plan, set_record_archived
    from app.modules.references.domain import TechOperationTab
    engine, sessions, _reload = _mirror_base()
    rows = _rows_of(sessions, TechOperationTab.COAX, lambda item: True)
    moved = 0
    for record_id in rows:
        with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
            plan = bring_up_to_date_plan(uow.tech_operations.get(record_id), uow, {record_id})
        if not plan:
            continue
        for archive in (True, False):
            set_record_archived(RecordArchiveCommand(
                record_id=record_id, reason="проверка", actor=ACTOR, now=NOW, archive=archive,
                brought=None if archive else tuple((edit.field, edit.old, edit.value) for edit in plan)),
                SqlAlchemyReferencesUnitOfWork(sessions))
        moved += 1
    assert moved  # the data has such rows, else the test says nothing
    engine.dispose()


SHEET = {"Артикул": "ARC-SETS-1", "Провод": "RG-316", "L1": "3,5", "Тип/Серия": "SMA", "Заглубление контакта, мм": "0,5"}
FORM = {"coaxArticle": "ARC-SETS-1", "coaxWire": "RG-174", "l1": "4,5", "coaxType": "SMA-male", "coaxVswrMax": "1,2"}


@pytest.mark.parametrize("sheet_archived", [True, False], ids=["с листа", "из генератора"])
def test_rows_of_one_article_with_different_columns_come_back(references_api, sheet_archived):  # noqa: F811
    """One row of an article came from the sheet, the other from the generator's form / a stock lot (its own few fields)."""
    from dataclasses import replace
    client = references_api
    sessions = _sessions(client)
    seed = _stored(sessions, _create(client, "coax", {"coaxArticle": "SEED", "coaxWire": "X"})["id"])
    sheet, form = (replace(seed, id=uuid4(), fields=dict(fields), display_text="x", sort_key="x") for fields in (SHEET, FORM))
    _store(sessions, sheet)
    _store(sessions, form)
    shelved, active = (sheet, form) if sheet_archived else (form, sheet)
    record = {"id": str(shelved.id)}
    assert _archive(client, record).status_code == 200
    shown = client.get(f"{URL}/{shelved.id}/return-plan").json().get("brought", [])
    assert shown

    back = _archive(client, record, "нужна", back=True)

    assert back.status_code == 200, back.text
    after, other = _stored(sessions, str(shelved.id)).fields, _stored(sessions, str(active.id)).fields
    assert {cell["field"]: cell["new"] for cell in shown} == {name: value for name, value in after.items()
                                                             if shelved.fields.get(name, "") != value}  # exactly what was shown
    from app.modules.references.technology import sync_schema_fields
    one, two = sync_schema_fields("coax", after), sync_schema_fields("coax", other)
    assert one["coaxType"] == two["coaxType"]  # one property under its sheet column and its schema key
    # a column the other row has never had stays its own («L1» of the sheet and `l1` of the form are two names no edit of
    # an active row joins either): nothing is asked of a row that cannot take it
    assert ("L1" in after, "l1" in after) == (sheet_archived, not sheet_archived)
    assert (after.get("Провод") or after.get("coaxWire")) == ("RG-316" if sheet_archived else "RG-174")  # its own cable stays
    assert client.patch(f"{URL}/{shelved.id}", json={"edits": [
        {"field": next(iter(shelved.fields)), "old": after[next(iter(shelved.fields))], "value": after[next(iter(shelved.fields))]}]}).status_code == 200


def test_a_return_is_refused_when_the_row_the_window_showed_went_to_the_archive_too(references_api):  # noqa: F811
    client = references_api
    sessions = _sessions(client)
    red = _create(client, "prov", {"Марка": "ПВАМ 2,22", "Цвет": "красный", "Масса, г/м": "1"})
    blue = _create(client, "prov", {"Марка": "ПВАМ 2,22", "Цвет": "синий", "Масса, г/м": "1"})
    assert _archive(client, blue).status_code == 200
    assert client.patch(f"{URL}/{red['id']}", json={"edits": [{"field": "Масса, г/м", "old": "1", "value": "2"}]}).status_code == 200
    shown = client.get(f"{URL}/{blue['id']}/return-plan").json().get("brought", [])
    assert _archive(client, red).status_code == 200

    refused = client.post(f"{URL}/{blue['id']}/unarchive", json={"reason": "нужен", "brought": shown})

    assert refused.status_code == 409 and "со своими значениями" in refused.json()["detail"]
    assert blue["id"] not in _ids(client, "prov") and _stored(sessions, blue["id"]).fields["Масса, г/м"] == "1"
    assert _archive(client, blue, "нужен", back=True).status_code == 200  # opened again: nothing to bring, it returns


def test_the_wires_file_neither_writes_an_archived_colour_nor_adds_it_again(references_api):  # noqa: F811
    from app.modules.references.importers import import_hookups
    client = references_api
    sessions = _sessions(client)
    gauge = client.post("/api/references/wire-gauges", json={"awg": "20", "section_mm2": "0,5"}).json()
    assert gauge["awg"] == "20"
    red = _create(client, "prov", {"Марка": "МГТФ 0,5", "Цвет": "красный", "Сечение, мм2": "0,5"})
    blue = _create(client, "prov", {"Марка": "МГТФ 0,5", "Цвет": "синий", "Сечение, мм2": "0,5"})
    assert _archive(client, blue).status_code == 200
    before = _stored(sessions, blue["id"]).fields
    given = lambda value: {"value": value, "source": "т"}  # noqa: E731
    payload = {"version": 1, "gauges": [], "series": [{
        "key": "МГТФ", "aliases": [], "standard": None, "conductor_material": None, "insulation_material": None,
        "voltage_v": given(250), "temp_min_c": None, "temp_max_c": None, "colors": given(["красный", "синий"]),
        "sizes": [{"mark": "МГТФ 0,5", "awg": "20", "section_mm2": 0.5, "strands": None, "conductor_dia_mm": None,
                   "insulation_thickness_mm": None, "outer_dia_mm": given(1.5)}]}]}

    report = import_hookups(SqlAlchemyReferencesUnitOfWork(sessions), payload, ACTOR, NOW)

    assert report.refused == [] and report.changed
    rows = _list(client, "prov", include_archived="true")["records"]
    assert {row["id"] for row in rows} == {red["id"], blue["id"]}
    assert _stored(sessions, blue["id"]).fields == before
    assert _archive(client, red).status_code == 200
    again = import_hookups(SqlAlchemyReferencesUnitOfWork(sessions), payload, ACTOR, NOW)
    assert [item["reason"] for item in again.refused] == [ARCHIVED_REASON]
    assert len(_list(client, "prov", include_archived="true")["records"]) == 2


def test_a_wire_load_reads_the_base_a_fixed_number_of_times_and_new_colours_follow_too(references_api):  # noqa: F811
    from sqlalchemy import event
    client = references_api
    sessions = _sessions(client)
    for number in range(12):
        _create(client, "prov", {"Марка": f"МГТФ {number},9", "Цвет": "белый", "Масса, г/м": "1"})
    reads: list[str] = []
    engine = sessions.kw["bind"]
    listen = lambda _c, _cur, statement, *_rest: reads.append(statement)  # noqa: E731
    event.listen(engine, "before_cursor_execute", listen)
    try:
        report = import_rows("prov", SqlAlchemyReferencesUnitOfWork(sessions), [
            ImportRowIn(fields={"Марка": "МГТФ 0,9", "Цвет": "синий", "Вид кабеля": "wire", "Масса, г/м": "1"}),
            *(ImportRowIn(fields={"Марка": f"МГТФ {number},9", "Цвет": "белый", "Масса, г/м": "7"}) for number in range(12)),
        ], ACTOR, NOW, dry_run=False, limiter=None)
    finally:
        event.remove(engine, "before_cursor_execute", listen)
    assert (len(report.created), len(report.updated), report.refused) == (1, 12, [])
    whole = [line for line in reads if "wire_records" in line and line.startswith("SELECT") and "wire_records.id = " not in line]
    assert len(whole) < 12  # not once per row
    weights = {row["fields"]["Цвет"]: row["fields"]["Масса, г/м"] for row in _list(client, "prov")["records"]
               if row["fields"]["Марка"] == "МГТФ 0,9"}
    assert weights == {"белый": "7", "синий": "7"}  # the colour the load itself added is a sibling of the next row
