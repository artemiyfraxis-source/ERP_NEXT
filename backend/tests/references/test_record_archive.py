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
from app.modules.references.coax_vswr import connector_bands, connector_cells, connector_loss_spec
from app.modules.references.importers import ARCHIVED_REASON, import_rows
from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork
from app.modules.references.load_mirror import ACTOR
from app.modules.warehouse.domain import StockLot
from app.shared.bulk_import import ImportRowIn
from app.shared.persistence import AuditEventRow
from app.workflows import reference_usage
from tests.references.legacy_rows import plant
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
    ("heat_shrink", {"Наименование": "ТУТ 4/2 тест", "Группа": "ТУТ", "Артикул": "ARC-TUT-001"}),
    ("cov", {"Наименование": "Гофра 8 тест", "Группа": "Гофра", "Артикул": "ARC-COV-001"}),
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


def test_only_heat_shrink_and_coverings_have_a_delete(references_api):  # noqa: F811
    client = references_api
    tube = _create(client, "heat_shrink", {"Наименование": "ТУТ 4/2 черная"})
    assert client.delete(f"{URL}/{tube['id']}").status_code == 200  # nothing names it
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


@pytest.mark.parametrize(("tab", "fields", "name"), [
    ("ter", {"terArticle": "ARC-1", "terSeries": "XH"}, "terArticle"), ("coax", {"coaxArticle": "ARC-1", "coaxWire": "RG-316"}, "coaxArticle"),
    ("cab_multi", {"Марка": "ARC-1"}, "Марка"), ("mat", {"Наименование": "ARC-1", "Группа": "Припой"}, "Наименование")])
def test_only_a_terminal_is_renamed_to_the_article_of_an_archived_record(references_api, tab, fields, name):  # noqa: F811
    """A live terminal may take it (0276, coordinator 24.12.2026): its lookup puts the live row first. In the other bases the archived record comes back instead, as before."""
    client = references_api
    assert _archive(client, _create(client, tab, fields)).status_code == 200
    live = _create(client, tab, {**fields, name: "ARC-2"})
    edit = client.patch(f"{URL}/{live['id']}", json={"edits": [{"field": name, "old": "ARC-2", "value": "ARC-1"}]})
    assert edit.status_code == (200 if tab == "ter" else 422), edit.text
    assert tab == "ter" or "но запись в архиве" in edit.json()["detail"]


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
    twin = plant(sessions, replace(stored, id=uuid4(), fields={**stored.fields, "terStep": "9,9"}), archived="дубль")

    report = import_rows("ter", SqlAlchemyReferencesUnitOfWork(sessions), [
        ImportRowIn(fields={"terArticle": "ARC-TWIN-1", "terStep": "1,7"})], ACTOR, NOW, dry_run=False)

    assert report.refused == [] and [item.key for item in report.updated] == ["ARC-TWIN-1"]
    assert _stored(sessions, active["id"]).fields["terStep"] == "1,7"
    assert _stored(sessions, str(twin.id)).fields["terStep"] == "9,9"  # the archived one is not written


def _differs(sessions, record: dict, **cells) -> None:
    """The archived row says something else than its mark / article — a row that differed before it went to the archive."""
    from dataclasses import replace
    stored = _stored(sessions, record["id"])
    _store(sessions, replace(stored, fields={**stored.fields, **cells}))


def test_an_archived_colour_follows_an_edit_and_one_that_differed_comes_back_up_to_date(references_api):  # noqa: F811
    client = references_api
    sessions = _sessions(client)
    red = _create(client, "prov", {"Марка": "ПВАМ 7,77", "Цвет": "красный", "Масса, г/м": "1"})
    blue = _create(client, "prov", {"Марка": "ПВАМ 7,77", "Цвет": "синий", "Масса, г/м": "1"})
    assert _archive(client, blue).status_code == 200

    edit = client.patch(f"{URL}/{red['id']}", json={"edits": [{"field": "Масса, г/м", "old": "1", "value": "2"}]})

    assert edit.status_code == 200, edit.text
    assert _stored(sessions, blue["id"]).fields["Масса, г/м"] == "2"  # a card that names the archived colour reads it
    assert client.get(f"{URL}/{blue['id']}/return-plan").json()["brought"] == []
    _differs(sessions, blue, **{"Масса, г/м": "1"})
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


def test_an_archived_connector_row_of_the_article_follows_an_edit_and_never_answers_with_the_old_value(references_api):  # noqa: F811
    from app.workflows.techcard_build import enrich_coax_depth, load_coax_refs
    client = references_api
    sessions = _sessions(client)
    depth = "Заглубление контакта, мм"
    one = _create(client, "coax", {"coaxArticle": "ARC-ART-1", "coaxWire": "RG-316", depth: "0,5", "КСВ": "1,5"})
    two = _create(client, "coax", {"coaxArticle": "ARC-ART-1", "coaxWire": "RG-174", depth: "0,5", "КСВ": "1,5"})
    assert _archive(client, two).status_code == 200

    edit = client.patch(f"{URL}/{one['id']}", json={"edits": [
        {"field": depth, "old": "0,5", "value": "0,9"}, {"field": "КСВ", "old": "1,5", "value": "1,2"}]})

    assert edit.status_code == 200, edit.text
    assert _stored(sessions, two["id"]).fields[depth] == "0,9"
    rows = load_coax_refs(lambda: SqlAlchemyReferencesUnitOfWork(sessions))[0]  # as the ETK build and the ОТК norm read it
    end = enrich_coax_depth({"coax": {"sideA": {"article": "ARC-ART-1"}}}, rows)["coax"]["sideA"]
    assert end["contactDepth"] == "0,9"  # every row of the article agrees, else the depth would be lost
    assert connector_cells(rows, "ARC-ART-1")[1] == 1.2  # the worst КСВ of the rows: the corrected one
    assert _archive(client, two, "нужна", back=True).status_code == 200
    assert _stored(sessions, two["id"]).fields[depth] == "0,9"


def _excel(sessions, tab, changes: dict[str, dict[str, str]]):
    """«Скачать для правки» → cells changed by column title → «Загрузить»."""
    from app.modules.references.roundtrip import export_file, import_file
    from tests.references.test_roundtrip import _edited
    factory = lambda: SqlAlchemyReferencesUnitOfWork(sessions)  # noqa: E731

    def edit(rows):
        for row in rows[1:]:
            for title, value in next((cells for record_id, cells in changes.items() if record_id in row), {}).items():
                row[rows[0].index(title)] = value
    return import_file(tab, factory, _edited(export_file(tab, factory, {}, NOW).content, edit), ACTOR, NOW, dry_run=False)


@pytest.mark.parametrize("way", ["api", "excel"])
def test_a_load_carries_the_connectors_cells_to_the_archived_row_once_no_active_one_holds_its_value(references_api, way):  # noqa: F811
    client = references_api
    sessions = _sessions(client)
    depth, hexagon = "Заглубление контакта, мм", "HEX обжима, мм"
    rows = {wire: _create(client, "coax", {"coaxArticle": "ARC-LOAD-1", "coaxWire": wire, depth: "0,5"})
            for wire in ("RG-316", "RG-174", "RG-58")}
    for wire, row in rows.items():  # the ferrule's size is the cable's: the rows of one article differ in it
        _differs(sessions, row, **{hexagon: {"RG-316": "3,25", "RG-174": "3,3", "RG-58": "5,41"}[wire]})
    shelved = rows.pop("RG-58")
    assert _archive(client, shelved).status_code == 200

    def load(cells):  # wire → its cells
        if way == "excel":
            report = _excel(sessions, "coax", {rows[wire]["id"]: values for wire, values in cells.items()})
            assert not report.errors and not report.conflicts, report
            return
        report = import_rows("coax", SqlAlchemyReferencesUnitOfWork(sessions), [
            ImportRowIn(fields={"coaxArticle": "ARC-LOAD-1", "coaxWire": wire, **values}) for wire, values in cells.items()],
            ACTOR, NOW, dry_run=False, limiter=None)
        assert report.refused == [] and len(report.updated) == len(cells)

    load({"RG-316": {depth: "0,9", hexagon: "3,2"}})
    stored = lambda row: _stored(sessions, row["id"]).fields  # noqa: E731
    assert [stored(row)[depth] for row in rows.values()] == ["0,9", "0,5"]  # a load writes the rows it names, as before
    assert (stored(shelved)[depth], stored(shelved)[hexagon]) == ("0,5", "5,41")  # an active row still says 0,5: nothing to follow
    load({"RG-174": {depth: "0,9"}})
    assert (stored(shelved)[depth], stored(shelved)[hexagon]) == ("0,9", "5,41")


def _run_link(sessions, record_id):
    """«Привязать к записи» of a stock lot, answered as its route answers."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.modules.references.api import _run_edit
    from app.modules.references.application import LinkStockCommand, link_stock_article
    from app.modules.references.domain import StockArticle
    app = FastAPI()

    @app.post("/link")
    def link():
        command = LinkStockCommand(article=StockArticle(lot_id=uuid4(), warehouse="ЦАР", grn="FRX.26.0000099", package="1",
                                                        article="GONE-1", name="К"), actor=ACTOR, now=NOW, record_id=record_id)
        return _run_edit(lambda: link_stock_article(command, SqlAlchemyReferencesUnitOfWork(sessions)))
    return TestClient(app).post("/link")


def _article(client, sessions, article, **vswr):
    """The rows of one connector by cable (`rg213` → «RG-213»), each with its КСВ."""
    rows = {}
    for cable, value in vswr.items():
        wire = cable.upper().replace("RG", "RG-")
        rows[cable] = _create(client, "coax", {"coaxArticle": article, "coaxWire": wire})
        _differs(sessions, rows[cable], **{"КСВ": value})
    return rows


def _norm(sessions, article):
    """КСВ as the ETK build and the ОТК norm take it."""
    from app.workflows.techcard_build import load_coax_refs
    return connector_cells(load_coax_refs(lambda: SqlAlchemyReferencesUnitOfWork(sessions))[0], article)[1]


@pytest.mark.parametrize("way", ["api", "excel"])
def test_a_corrected_vswr_is_the_norm_though_other_rows_are_blank_or_say_another_value(references_api, way):  # noqa: F811
    """Review r5: RG-213 and RG-8 ≤1,32, another cable blank; RG-8 archived, RG-213 loaded ≤1,25 — the norm is 1,25."""
    client = references_api
    sessions = _sessions(client)
    rows = _article(client, sessions, "ARC-VSWR-1", rg213="≤1,32", rg8="≤1,32", rg58="", rg174="≤1,32")
    assert _archive(client, rows["rg8"]).status_code == 200

    def load(**values):
        if way == "excel":
            return _excel(sessions, "coax", {rows[cable]["id"]: {"КСВ": value} for cable, value in values.items()}).archived_rows
        return import_rows("coax", SqlAlchemyReferencesUnitOfWork(sessions), [
            ImportRowIn(fields={"coaxArticle": "ARC-VSWR-1", "coaxWire": rows[cable]["fields"]["coaxWire"], "КСВ": value})
            for cable, value in values.items()], ACTOR, NOW, dry_run=False, limiter=None).archived_rows

    assert load(rg213="≤1,25") == []
    assert _norm(sessions, "ARC-VSWR-1") == 1.32  # an active row (RG-174) still says it
    [named] = load(rg174="≤1,28")  # the last active row that said ≤1,32: the archived one says what the active ones do
    assert named == "ARC-VSWR-1 · RG-8"
    assert _norm(sessions, "ARC-VSWR-1") == 1.28
    assert _stored(sessions, rows["rg58"]["id"]).fields["КСВ"] == ""  # a load still writes no other active row


@pytest.mark.parametrize("way", ["форма", "склад", "api", "excel"])
def test_a_new_row_of_the_article_reaches_the_archived_one(stock_refs, way):  # noqa: F811
    client, lot, _record, sessions = stock_refs
    rows = _article(client, sessions, "ARC-VSWR-2", rg8="≤1,32", rg58="")
    assert _archive(client, rows["rg8"]).status_code == 200
    fields = {"coaxArticle": "ARC-VSWR-2", "coaxWire": "RG-213", "КСВ": "≤1,25"}
    if way == "форма":
        _create(client, "coax", fields)
    elif way == "склад":
        from app.modules.references.application import LinkStockCommand, link_stock_article
        from app.modules.references.domain import StockArticle, TechOperationTab
        link_stock_article(LinkStockCommand(
            article=StockArticle(lot_id=lot.id, warehouse=lot.warehouse, grn=lot.grn, package=lot.package, article=lot.article, name=lot.name),
            actor=ACTOR, now=NOW, tab=TechOperationTab.COAX, fields=fields),
            SqlAlchemyReferencesUnitOfWork(sessions))
    elif way == "api":
        report = import_rows("coax", SqlAlchemyReferencesUnitOfWork(sessions), [ImportRowIn(fields=fields)], ACTOR, NOW, dry_run=False)
        assert len(report.created) == len(report.archived_rows) == 1
    else:
        from app.modules.references.roundtrip import export_file, import_file
        from tests.references.test_roundtrip import _edited
        factory = lambda: SqlAlchemyReferencesUnitOfWork(sessions)  # noqa: E731
        _differs(sessions, rows["rg58"], **{"Артикул": "ARC-VSWR-2", "Провод": "RG-58"})  # the columns of the sheet
        given = {"Артикул": "ARC-VSWR-2", "Провод": "RG-213", "КСВ": "≤1,25"}
        report = import_file("coax", factory, _edited(export_file("coax", factory, {}, NOW).content, lambda data: data.append(
            [given.get(title, "") for title in data[0]])), ACTOR, NOW, dry_run=False)
        assert len(report.created) == len(report.archived_rows) == 1, report
    assert _norm(sessions, "ARC-VSWR-2") == 1.25


def test_the_die_of_one_cable_never_reaches_the_archived_row_of_another(references_api):  # noqa: F811
    from app.workflows.techcard_build import enrich_coax_hex, load_coax_refs
    client = references_api
    sessions = _sessions(client)
    hexagon = "HEX обжима, мм"
    one, two, shelved = (_create(client, "coax", {"coaxArticle": "ARC-HEX-1", "coaxWire": wire}) for wire in ("RG-58", "RG-223", "RG-174"))
    for row in (one, two, shelved):
        _differs(sessions, row, **{hexagon: "" if row is shelved else "5,3"})
    assert _archive(client, shelved).status_code == 200

    report = import_rows("coax", SqlAlchemyReferencesUnitOfWork(sessions), [
        ImportRowIn(fields={"coaxArticle": "ARC-HEX-1", "coaxWire": wire, hexagon: "5,41"}) for wire in ("RG-58", "RG-223")],
        ACTOR, NOW, dry_run=False)  # the active rows agree
    assert len(report.updated) == 2 and report.archived_rows == []

    card = {"mode": "coax", "coax": {"cableArt": "RG-174", "sideA": {"article": "ARC-HEX-1", "wire": "RG-174"}}}
    rows = load_coax_refs(lambda: SqlAlchemyReferencesUnitOfWork(sessions))[0]
    assert "crimpHex" not in enrich_coax_hex(card, rows)["coax"]["sideA"]
    plan = client.get(f"{URL}/{shelved['id']}/return-plan").json()["brought"]
    assert not [cell for cell in plan if cell["field"].casefold().startswith("hex")]
    assert _archive(client, shelved, "нужна", back=True).status_code == 200
    assert _stored(sessions, shelved["id"]).fields[hexagon] == ""
    # the cell edited in the form still writes the article's rows, as on main
    assert client.patch(f"{URL}/{one['id']}", json={"edits": [{"field": hexagon, "old": "5,41", "value": "5,4"}]}).status_code == 200
    assert _stored(sessions, two["id"]).fields[hexagon] == "5,4"


def test_the_cells_of_an_archived_colour_do_not_become_the_marks_structure(references_api):  # noqa: F811
    client = references_api
    sessions = _sessions(client)
    gauge = client.post("/api/references/wire-gauges", json={"awg": "20", "section_mm2": "0,5"}).json()
    from app.modules.references.cable_structure import TEMP_MAX_FIELD, TEMP_MIN_FIELD
    low, high = TEMP_MIN_FIELD, TEMP_MAX_FIELD
    red, blue = (_create(client, "prov", {"Марка": "ПВАМ 8,88", "Цвет": colour}) for colour in ("красный", "синий"))
    saved = client.put(f"/api/references/cables/{red['id']}/hookup", json={
        "series": "ПВАМ", "gauge_id": gauge["id"], "insulation": "", "outer_d_mm": "1,7", "voltage_v": "", "temp_min_c": "-60",
        "temp_max_c": "200", "old": None})
    assert saved.status_code == 200, saved.text
    _differs(sessions, blue, **{high: "105"})
    assert _archive(client, blue).status_code == 200
    now = _stored(sessions, red["id"]).fields[low]
    assert client.patch(f"{URL}/{red['id']}", json={"edits": [{"field": low, "old": now, "value": "-50"}]}).status_code == 200
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        [wire] = uow.cable_structure.hookups()
    assert (wire.temp_min_c, wire.temp_max_c) == (-50, 200)
    assert _stored(sessions, blue["id"]).fields[low] == "-50"


def test_the_load_report_names_the_archived_rows_and_leaves_out_an_undone_one(references_api, monkeypatch):  # noqa: F811
    from app.modules.references import importers
    from app.modules.references.domain import ReferenceValidationError
    client = references_api
    sessions = _sessions(client)
    _create(client, "prov", {"Марка": "ПВАМ 6,61", "Цвет": "красный", "Масса, г/м": "1"})
    blue = _create(client, "prov", {"Марка": "ПВАМ 6,61", "Цвет": "синий", "Масса, г/м": "1"})
    send = lambda value: client.post("/api/references/import/prov?dry_run=false", json={"rows": [  # noqa: E731
        {"fields": {"Марка": "ПВАМ 6,61", "Цвет": "красный", "Масса, г/м": value}}]}).json()
    assert "archived_rows" not in send("2")  # nothing archived: the answer is as it was
    assert _archive(client, blue).status_code == 200
    assert send("3")["archived_rows"] == ["ПВАМ 6,61 · синий"]
    [*_, event] = _events(sessions, importers.IMPORT_EVENT)
    assert event.details["archived_rows"] == ["ПВАМ 6,61 · синий"]
    original = importers._same_wire_mark

    def failing(*args):
        original(*args)
        raise ReferenceValidationError("проверка после записи")
    monkeypatch.setattr(importers, "_same_wire_mark", failing)
    undone = send("4")
    assert undone["refused"] and "archived_rows" not in undone


@pytest.mark.parametrize(("column", "old", "new", "read", "expected"), [
    ("КСВ", "≤1,32", "≤1,25", lambda rows, article: connector_cells(rows, article)[1], 1.25),
    ("Частота до, ГГц", "3", "6", lambda rows, article: connector_cells(rows, article)[2], 6.0),
    ("КСВН по полосам", '[{"to_ghz": 6, "vswr": 1.4}]', '[{"to_ghz": 6, "vswr": 1.2}]', connector_bands, ((6.0, 1.2),)),
    ("Вносимые потери", '{"sqrt_k": 0.09, "to_ghz": 6}', '{"sqrt_k": 0.05, "to_ghz": 6}', connector_loss_spec, {"sqrt_k": 0.05, "to_ghz": 6.0}),
], ids=["КСВ", "частота", "полосы", "потери"])
def test_every_number_of_the_norm_is_the_loaded_one_beside_a_blank_row(references_api, column, old, new, read, expected):  # noqa: F811
    from app.workflows.techcard_build import load_coax_refs
    client = references_api
    sessions = _sessions(client)
    shelved, loaded, blank = (_create(client, "coax", {"coaxArticle": "ARC-NORM-1", "coaxWire": wire}) for wire in ("RG-8", "RG-213", "RG-58"))
    for row, value in ((shelved, old), (loaded, old), (blank, "")):
        _differs(sessions, row, **{column: value})
    assert _archive(client, shelved).status_code == 200

    report = import_rows("coax", SqlAlchemyReferencesUnitOfWork(sessions), [
        ImportRowIn(fields={"coaxArticle": "ARC-NORM-1", "coaxWire": "RG-213", column: new})], ACTOR, NOW, dry_run=False)

    assert report.refused == [] and report.archived_rows == ["ARC-NORM-1 · RG-8"]
    assert read(load_coax_refs(lambda: SqlAlchemyReferencesUnitOfWork(sessions))[0], "ARC-NORM-1") == expected


def test_the_journal_names_the_archived_rows_a_file_wrote(references_api):  # noqa: F811
    from app.modules.references.importers import import_hookups
    from app.modules.references.load_cables import hookup_summary
    client = references_api
    sessions = _sessions(client)
    client.post("/api/references/wire-gauges", json={"awg": "20", "section_mm2": "0,5"})
    red, blue = (_create(client, "prov", {"Марка": "МГТФ 0,5", "Цвет": colour, "Сечение, мм2": "0,5", "Масса, г/м": "1"})
                 for colour in ("красный", "синий"))
    assert _archive(client, blue).status_code == 200
    given = lambda value: {"value": value, "source": "т"}  # noqa: E731
    payload = {"version": 1, "gauges": [], "series": [{
        "key": "МГТФ", "aliases": [], "standard": None, "conductor_material": None, "insulation_material": None,
        "voltage_v": given(250), "temp_min_c": None, "temp_max_c": None, "colors": None,
        "sizes": [{"mark": "МГТФ 0,5", "awg": "20", "section_mm2": 0.5, "strands": None, "conductor_dia_mm": None,
                   "insulation_thickness_mm": None, "outer_dia_mm": given(1.5)}]}]}
    report = import_hookups(SqlAlchemyReferencesUnitOfWork(sessions), payload, ACTOR, NOW)
    [event] = _events(sessions, "references.hookup_wires_imported")
    assert report.as_dict()["archived_rows"] == event.details["archived_rows"] == ["МГТФ 0,5 · синий"]
    assert "обновлены записи в архиве:\n     — МГТФ 0,5 · синий" in hookup_summary(report, "запись")
    again = import_hookups(SqlAlchemyReferencesUnitOfWork(sessions), payload, ACTOR, NOW)
    assert "archived_rows" not in again.as_dict() and "в архиве" not in hookup_summary(again, "запись")

    done = _excel(sessions, "prov", {red["id"]: {"Масса, г/м": "2"}})  # a cell of the mark, then a cell of the structure
    assert done.archived_rows == ["МГТФ 0,5 · синий"]
    assert _events(sessions, "references.tech_record_edited")[-1].details["archived_rows"] == ["МГТФ 0,5 · синий"]


def test_the_file_keeps_a_structure_cell_somebody_changed_after_its_download(references_api, monkeypatch):  # noqa: F811
    """The row's version is checked before the load waits for the rows; the cell is compared once more when it is written —
    with the file's «было», not with what is read then."""
    from app.modules.references.roundtrip import _TechTable
    client = references_api
    sessions = _sessions(client)
    gauge = client.post("/api/references/wire-gauges", json={"awg": "20", "section_mm2": "0,5"}).json()
    red = _create(client, "prov", {"Марка": "ПВАМ 5,51", "Цвет": "красный"})
    structure = {"series": "ПВАМ", "gauge_id": gauge["id"], "insulation": "", "outer_d_mm": "1,7", "voltage_v": "", "temp_min_c": "",
                 "temp_max_c": ""}
    save = lambda material, old: client.put(f"/api/references/cables/{red['id']}/hookup", json={  # noqa: E731
        **structure, "conductor_material": material, "old": old})
    assert save("медь", None).status_code == 200
    begin = _TechTable.begin

    def while_it_waited(self, *args):
        assert save("медь лужёная", structure).status_code == 200  # a person's save of the same cell
        return begin(self, *args)
    monkeypatch.setattr(_TechTable, "begin", while_it_waited)

    report = _excel(sessions, "prov", {red["id"]: {"Материал жилы (серия)": "серебро"}})

    assert not report.updated and "Материал жилы (серия): запись уже поменяли" in report.errors[0]["reason"]
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        [wire] = uow.cable_structure.hookups()
    assert wire.conductor_material == "медь лужёная"


def _structured(client, *colours):
    gauge = client.post("/api/references/wire-gauges", json={"awg": "20", "section_mm2": "0,5"}).json()
    rows = [_create(client, "prov", {"Марка": "ПВАМ 5,52", "Цвет": colour, "Масса, г/м": "1"}) for colour in colours]
    saved = client.put(f"/api/references/cables/{rows[0]['id']}/hookup", json={
        "series": "ПВАМ", "gauge_id": gauge["id"], "insulation": "", "outer_d_mm": "1,7", "voltage_v": "", "temp_min_c": "", "temp_max_c": "",
        "conductor_material": "медь", "insulation_thickness_mm": "0,2", "old": None})
    assert saved.status_code == 200, saved.text
    return rows


@pytest.mark.parametrize(("title", "typed", "kept"), [
    ("Толщина изоляции, мм", "0,30", 0.3), ("Материал жилы (серия)", "медь  лужёная", "медь лужёная")])
def test_the_file_writes_a_structure_cell_of_every_colour_in_any_spelling(references_api, title, typed, kept):  # noqa: F811
    """The first colour's row stores the mark's cell the way it is written; the second one says the same, not «поменяли»."""
    client = references_api
    sessions = _sessions(client)
    red, blue = _structured(client, "красный", "синий")
    report = _excel(sessions, "prov", {row["id"]: {title: typed, "Масса, г/м": "1.50", "Поставщик": note}
                                       for row, note in ((red, "первый"), (blue, "второй"))})
    assert not report.errors and len(report.updated) == 2, report.errors
    assert [_stored(sessions, row["id"]).fields["Поставщик"] for row in (red, blue)] == ["первый", "второй"]
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        [wire] = uow.cable_structure.hookups()
    stored = wire.conductor_material if isinstance(kept, str) else float(wire.insulation_thickness_mm)
    assert stored == kept


def test_a_structure_cell_of_a_row_without_the_mark_cell_is_written(references_api):  # noqa: F811
    client = references_api
    sessions = _sessions(client)
    [red] = _structured(client, "красный")
    _differs(sessions, red, **{"Марка": ""})  # the mark is only the record's name
    report = _excel(sessions, "prov", {red["id"]: {"Материал жилы (серия)": "серебро"}})
    assert not report.errors and len(report.updated) == 1, report.errors


def test_a_load_without_an_archived_row_writes_only_the_rows_it_names(references_api, monkeypatch):  # noqa: F811
    from app.modules.references import application
    client = references_api
    sessions = _sessions(client)
    depth = "Заглубление контакта, мм"
    one, two = (_create(client, "coax", {"coaxArticle": "ARC-LOAD-2", "coaxWire": wire, depth: "0,5"}) for wire in ("RG-316", "RG-174"))
    before = _stored(sessions, two["id"])
    monkeypatch.setattr(application, "article_siblings", lambda *_args: pytest.fail("nothing is archived: nothing more is read"))
    import_rows("coax", SqlAlchemyReferencesUnitOfWork(sessions), [
        ImportRowIn(fields={"coaxArticle": "ARC-LOAD-2", "coaxWire": "RG-316", depth: "0,9"})], ACTOR, NOW, dry_run=False)
    assert _stored(sessions, one["id"]).fields[depth] == "0,9" and _stored(sessions, two["id"]) == before


@pytest.mark.parametrize("active_first", [True, False])
def test_a_load_takes_the_spelling_an_active_record_has(references_api, active_first):  # noqa: F811
    """«43030-0001» in the archive, «430300001» active: the file's «43030-0001» is the active record, not «в архиве»."""
    from dataclasses import replace
    client = references_api
    sessions = _sessions(client)
    seed = _stored(sessions, _create(client, "ter", {"terArticle": "SEED-1", "terSeries": "XH"})["id"])
    active, shelved = (replace(seed, id=uuid4(), display_text=article, sort_key=order, fields={**seed.fields, "terArticle": article})
                       for article, order in (("970300001", "a" if active_first else "z"), ("97030-0001", "m")))
    _store(sessions, active)
    plant(sessions, shelved, archived="дубль")

    report = import_rows("ter", SqlAlchemyReferencesUnitOfWork(sessions), [
        ImportRowIn(fields={"terArticle": "97030-0001", "terStep": "1,7"})], ACTOR, NOW, dry_run=False)

    assert report.refused == [] and len(report.updated) == 1
    assert _stored(sessions, str(active.id)).fields["terStep"] == "1,7"
    assert _stored(sessions, str(shelved.id)).fields.get("terStep", "") == ""


def test_the_generators_form_takes_the_active_of_two_spellings(references_api):  # noqa: F811
    """«Molex 97030-0001» of the form where an older base has that article in the archive and «970300001» active: the norm of the active one (review of #1673).
    Neither the archived one comes back beside it nor the active one follows it into the archive."""
    from dataclasses import replace
    client = references_api
    sessions = _sessions(client)
    assert client.put(f"{URL}/snapshot", json={"schema_version": 14, "records": [
        {"tab": "ter", "display_text": "970300001", "source_sheet": "БД.ТЕР", "fields": {"terArticle": "970300001", "terCrimpHeight": "1,10", "awgFrom": "24", "awgTo": "20"}}]}).status_code == 200
    ask = lambda article: client.post("/api/references/technology/resolve-terminal", json={"article": article, "wires": ["UL1007 22 AWG"]}).json()["crimp_height"]  # noqa: E731
    [active] = _list(client, "ter")["records"]
    stored = _stored(sessions, active["id"])
    shelved = plant(sessions, replace(stored, id=uuid4(), sort_key="0", fields={**stored.fields, "terArticle": "97030-0001", "terCrimpHeight": "0,90"}), archived="дубль 970300001")
    assert (ask("Molex 97030-0001"), ask("97030 0001"), ask("970300001")) == ("1,10", "1,10", "1,10")
    assert ask("97030-0001") == "0,90"  # its own article, letter for letter: what already names an archived record still finds it
    refused = _archive(client, {"id": str(shelved.id)}, back=True)
    assert refused.status_code == 422 and refused.json()["detail"].startswith("Вернуть нельзя: «97030-0001» — та же деталь, что у действующей строки «970300001», "), refused.text
    # nor does the active one go to the archive after it: «Molex 97030-0001» would silently take «0,90»
    refused = _archive(client, active)
    assert refused.status_code == 422 and refused.json()["detail"].startswith("В архив нельзя: у строки в архиве «97030-0001» тот же артикул «970300001» — "), refused.text
    assert ask("Molex 97030-0001") == "1,10"
    # the window asks before it asks for a reason: the same words, both ways; a record nothing stands against has no such key
    plan = lambda record_id: client.get(f"{URL}/{record_id}/return-plan").json()  # noqa: E731
    assert plan(active["id"]) == {"brought": [], "refused": refused.json()["detail"], "existing": {
        "id": str(shelved.id), "tab": "ter", "article": "97030-0001", "archived": True}}
    assert plan(shelved.id)["refused"] == _archive(client, {"id": str(shelved.id)}, back=True).json()["detail"]
    alone = _create(client, "ter", {"terArticle": "ALONE-1", "terSeries": "XH"})
    assert plan(alone["id"]) == {"brought": []} == (_archive(client, alone), plan(alone["id"]))[1]


def test_a_snapshot_names_the_terminals_it_left_as_they_were_and_did_not_add(references_api):  # noqa: F811
    """`PUT …/snapshot` and `PUT …/supplymap-snapshot`: main said the number of records only. With nothing to name the answer and the journal are as before."""
    from dataclasses import replace
    client = references_api
    sessions = _sessions(client)
    row = {"terArticle": "970300001", "terCrimpHeight": "1,10"}
    snapshot = lambda: client.put(f"{URL}/snapshot", json={"schema_version": 14, "records": [  # noqa: E731
        {"tab": "ter", "display_text": "970300001", "source_sheet": "БД.ТЕР", "sort_key": "970300001", "fields": row}]}).json()
    supplymap = lambda: client.put(f"{URL}/supplymap-snapshot", json={"meta": {"schemaVersion": 14, "updatedAt": "2026-12-24T12:00:00.000Z"}, "records": [  # noqa: E731
        {"tabKey": "ter", "displayText": "970300001", "normalizedSearch": "", "sourceSheet": "БД.ТЕР", "sortKey": "970300001", **row}]}).json()
    journal = lambda: [event.details for event in _events(sessions, "references.tech_snapshot_replaced")]  # noqa: E731
    assert (snapshot(), supplymap()) == ({"records": 1}, {"records": 1, "schema_version": 14})
    assert journal() == [{"schema_version": 14, "records": 1}] * 2
    [active] = _list(client, "ter")["records"]
    stored = _stored(sessions, active["id"])
    plant(sessions, replace(stored, id=uuid4(), mirror_key="", sort_key="0", fields={**stored.fields, "terArticle": "97030-0001"}), archived="дубль 970300001")
    assert (snapshot(), supplymap()) == ({"records": 1, "unrefreshed": ["970300001"]}, {"records": 1, "schema_version": 14, "unrefreshed": ["970300001"]})
    assert [details for details in journal() if "terminals_unrefreshed" in details] == [{"schema_version": 14, "records": 1, "terminals_unrefreshed": ["970300001"]}] * 2
    row.update({"terArticle": "NEW-1", "terArticleBag": "97030-0001"})  # a new article whose BAG one the archived row has: the base has it nowhere
    named = {"unrefreshed": ["970300001"], "not_added": ["NEW-1"]}
    assert (snapshot(), supplymap()) == ({"records": 1, **named}, {"records": 1, "schema_version": 14, **named})
    assert [details for details in journal() if "terminals_not_added" in details] == [
        {"schema_version": 14, "records": 1, "terminals_unrefreshed": ["970300001"], "terminals_not_added": ["NEW-1"]}] * 2
    assert _stored(sessions, active["id"]) == stored


@pytest.mark.parametrize("writer", ["правка", "архив", "строение", "раздел", "обжим", "загрузка", "перенос", "привязка склада"])
def test_a_row_deleted_while_its_writer_waited_is_never_written_back(references_api, monkeypatch, writer):  # noqa: F811
    """A mirror reload deletes the row while the writer waits for its registry row (`hold`): 409, the row stays deleted."""
    from app.modules.references.application import GONE_REASON
    from app.modules.references.infrastructure import ReferenceRecordRow, SqlAlchemyTechOperationRepository, _registry_owner
    from app.shared.bulk_import import STALE_REASON
    client = references_api
    sessions = _sessions(client)
    gauge = client.post("/api/references/wire-gauges", json={"awg": "20", "section_mm2": "0,5"}).json()
    tool = _create(client, "ob", {"Тип": "Обжимной инструмент", "Наменование": "Пресс", "Код в базе терминалов": "A777"}) if writer == "обжим" else None
    record = {
        "строение": lambda: _create(client, "prov", {"Марка": "ПВАМ 9,99", "Цвет": "красный"}),
        "раздел": lambda: _create(client, "mat", {"Наименование": "Припой ПОС-61 тест", "Группа": "Припой"}),
    }.get(writer, lambda: _create(client, "ter", {"terArticle": "GONE-1", "terSeries": "XH"}))()
    record_id = UUID(record["id"])

    def reloaded(self, ids):
        if record_id in set(ids):
            held = self.get(record_id)
            if held is not None:
                self.session.delete(self.session.get(_registry_owner(held.tab.value), record_id))
                self.session.flush()
                if (row := self.session.get(ReferenceRecordRow, record_id)) is not None:
                    self.session.delete(row)
                self.session.flush()
    monkeypatch.setattr(SqlAlchemyTechOperationRepository, "locks", True)
    monkeypatch.setattr(SqlAlchemyTechOperationRepository, "hold", reloaded)
    if writer == "загрузка":
        report = import_rows("ter", SqlAlchemyReferencesUnitOfWork(sessions), [
            ImportRowIn(fields={"terArticle": "GONE-1", "terStep": "1,7"})], ACTOR, NOW, dry_run=False)
        assert [item.reason for item in report.refused] == [STALE_REASON]
        return
    answer = {
        "правка": lambda: client.patch(f"{URL}/{record_id}", json={"edits": [{"field": "terSeries", "old": "XH", "value": "PH"}]}),
        "архив": lambda: client.post(f"{URL}/{record_id}/archive", json={"reason": "дубль"}),
        "перенос": lambda: client.put(f"{URL}/{record_id}/tab", json={"tab": "lug"}),
        "привязка склада": lambda: _run_link(sessions, record_id),
        "строение": lambda: client.put(f"/api/references/cables/{record_id}/hookup", json={
            "series": "ПВАМ", "gauge_id": gauge["id"], "insulation": "", "outer_d_mm": "1,7", "voltage_v": "", "temp_min_c": "",
            "temp_max_c": "", "old": None}),
        "раздел": lambda: client.put(f"/api/references/coverings/{record_id}/group", json={"group": ""}),
        "обжим": lambda: client.post(f"{URL}/{tool['id']}/crimps/terminals/{record_id}"),
    }[writer]()
    assert answer.status_code == 409 and answer.json()["detail"] == GONE_REASON, answer.text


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
    plant(_sessions(client), replace(_stored(_sessions(client), record["id"]), id=uuid4()), archived="дубль")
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
    _differs(sessions, blue, **{"Масса, г/м": "1"})
    shown = client.get(f"{URL}/{blue['id']}/return-plan").json().get("brought", [])
    assert shown and _archive(client, red).status_code == 200

    refused = client.post(f"{URL}/{blue['id']}/unarchive", json={"reason": "нужен", "brought": shown})

    assert refused.status_code == 409 and "со своими значениями" in refused.json()["detail"]
    assert blue["id"] not in _ids(client, "prov") and _stored(sessions, blue["id"]).fields["Масса, г/м"] == "1"
    assert _archive(client, blue, "нужен", back=True).status_code == 200  # opened again: nothing to bring, it returns


def test_the_wires_file_adds_no_archived_colour_again_and_its_cells_reach_it_with_the_mark(references_api):  # noqa: F811
    from app.modules.references.domain import WIRE_ROW_OWN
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
    after = {row["id"]: _stored(sessions, row["id"]).fields for row in (red, blue)}
    written = {name for name, value in after[red["id"]].items() if value != red["fields"].get(name, "") and name not in WIRE_ROW_OWN}
    assert written and after[blue["id"]] == {**before, **{name: after[red["id"]][name] for name in written}}  # its colour stays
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
