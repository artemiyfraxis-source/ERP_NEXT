"""«База данных»: ошибочную запись можно удалить, только если её нигде не используют (владелец 21.12.2026).
Терминалы, наконечники, разъёмы, расходники и кабели: свободная запись уходит с записью в журнал, используемая — отказ
словами с указанием, где она используется."""

import json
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


def _lot(sessions, article: str, name: str = "Деталь", **extra) -> None:
    lot = StockLot.create(
        warehouse="ЦАР", grn="FRX.26.0000077", package=str(uuid4().int % 10**9), name=name, article=article, item_type="Комплектующие",
        purpose="FRX.001", unit="шт", quantity=Decimal("10"), storage_location="1F4",
        source_receiving_ids=("20000000-0000-0000-0000-000000000001",), **extra)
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
    assert "нельзя" in refused.json()["detail"] and "партия" in refused.json()["detail"]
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

    assert refused.status_code == 422 and "ЭТК 100К.1 поз. КБ1, черновик" in refused.json()["detail"]


def test_other_places_are_found_by_the_reader_not_by_the_screen(stock_refs):  # noqa: F811
    client, _lot_, _record, sessions = stock_refs
    cable = _create(client, "cab_multi", {"Марка": "ШВВП 2×0,75"})
    _create(client, "coax", {"coaxArticle": "AUD-COAX-009", "coaxWire": "ШВВП 2×0,75"})  # a connector «под кабель»
    with sessions() as session:
        found = reference_usages(session, UUID(cable["id"]), "cab_multi", ids=["ШВВП 2×0,75"])
    assert found == ["таблица «Коаксиальные разъёмы»: " + next(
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


# --- the reviewer's findings (#1558): every identifying article, one canonical key, more readers, restore, cost ---

REEL, BAG = "Артикул контакта (REEL)", "Артикул контакта (BAG)"


def _refused(client, record) -> str:
    response = client.delete(f"{URL}/{record['id']}")
    assert response.status_code == 422, response.text
    assert record["id"] in {row["id"] for row in _tab(client, record["tab"])}
    return response.json()["detail"]


def test_every_identifying_article_of_a_terminal_counts_not_only_the_reel(stock_refs):  # noqa: F811
    client, _lot_, _record, sessions = stock_refs
    record = _create(client, "ter", {REEL: "AUD-R-1", BAG: "AUD-R-1-B", "Производитель": "Т", "Series": "AUD"})
    _lot(sessions, "AUD-R-1-B")
    assert "партия" in _refused(client, record)
    other = _create(client, "ter", {REEL: "AUD-R-2", "Артикул поставщика": "SUP-77", "Производитель": "Т", "Series": "AUD"})
    _lot(sessions, "Деталь", supplier_article="sup 77")
    assert "партия" in _refused(client, other)


@pytest.mark.parametrize(("article", "lot_article"), [
    ("AUD-H-1", "aud h 1"), ("AUD-H-2", "AUDH2"), ("AUD-H-3", "AUD\u2013H\u20133"),  # hyphen, space, case, en dash
    ("AUD-L-1", "AUD-L-0; AUD-L-1"), ("AUD-L-2", "AUD-L-2/AUD-L-9"),  # a list cell
    ("X1", "x1"),  # a short key is a whole token, not skipped
])
def test_one_canonical_key_for_every_spelling(stock_refs, article, lot_article):  # noqa: F811
    client, _lot_, _record, sessions = stock_refs
    record = _create(client, "ter", {REEL: article, "Производитель": "Т", "Series": "AUD"})
    _lot(sessions, lot_article)
    assert "партия" in _refused(client, record)


def test_latin_and_cyrillic_look_alikes_are_two_different_texts(stock_refs):  # noqa: F811
    client, _lot_, _record, sessions = stock_refs
    record = _create(client, "ter", {REEL: "AUD-A-1", "Производитель": "Т", "Series": "AUD"})
    _lot(sessions, "AUD-\u0410-1")  # Cyrillic «А»
    assert client.delete(f"{URL}/{record['id']}").status_code == 200


def test_a_cyrillic_mark_with_another_case_and_dash_is_the_same_key(stock_refs):  # noqa: F811
    client, _lot_, _record, sessions = stock_refs
    record = _create(client, "cab_multi", {"Марка": "МГТФ 0,12"})
    _lot(sessions, "мгтф-0,12")
    assert "партия" in _refused(client, record)


def test_other_readers_hold_the_record(stock_refs):  # noqa: F811
    from app.modules.techcards.kitset_infrastructure import KitsetRow
    client, _lot_, _record, sessions = stock_refs
    record = _create(client, "ter", {REEL: "AUD-K-1", "Производитель": "Т", "Series": "AUD"})
    with sessions() as session:
        session.add(KitsetRow(project="777К.1", project_key="777к1", version=1, customer="", calc_source="", assemblies=[
            {"index": "1", "components": [{"art": "aud k 1", "type": "", "name": ""}]}], created_at=NOW, updated_at=NOW, updated_by="т"))
        session.commit()
    assert "набор КБ 777К.1" in _refused(client, record)


def test_a_mark_whose_colour_cannot_be_told_by_the_lot_is_refused(references_api, ):  # noqa: F811
    client = references_api
    gauge = client.post("/api/references/wire-gauges", json={"awg": "20", "section_mm2": "0,5"}).json()
    hookup = {"series": "ПВАМ", "gauge_id": gauge["id"], "outer_d_mm": "1,7", "voltage_v": "380"}
    red = client.post(URL, json={"tab": "prov", "fields": {"Марка": "ПВАМ 0,50", "Цвет": "красный"}, "hookup": hookup}).json()
    client.post(URL, json={"tab": "prov", "fields": {"Марка": "ПВАМ 0,50", "Цвет": "синий"}})
    from app.main import app
    sessions = app.state.references_uow_factory().session_factory
    _lot(sessions, "ПВАМ-0,50")  # the lot carries the mark, no colour
    refused = client.delete(f"{URL}/{red['id']}")
    assert refused.status_code == 422 and "цвет по партии определить нельзя" in refused.json()["detail"]


def test_a_person_with_only_the_add_right_cannot_delete(references_api):  # noqa: F811
    from tests.references.test_add_rights import _as
    record = _create(references_api, "mat", {"Наименование": "Лента-тест", "Группа": "Лента"})
    _as({"erpref": "view", "erprefadd": "edit"})
    assert references_api.delete(f"{URL}/{record['id']}").status_code == 403
    assert references_api.post(f"{URL}/restore", json={"event_id": str(uuid4())}).status_code == 403


def test_a_deleted_record_comes_back_exactly_and_only_once(stock_refs):  # noqa: F811
    client, _lot_, _record, sessions = stock_refs
    gauge = client.post("/api/references/wire-gauges", json={"awg": "20", "section_mm2": "0,5"}).json()
    hookup = {"series": "ПВАМ", "gauge_id": gauge["id"], "outer_d_mm": "1,7", "voltage_v": "380"}
    cases = [
        _create(client, "ter", {REEL: "AUD-RS-1", BAG: "AUD-RS-1B", "Производитель": "Т", "Series": "AUD"}),
        _create(client, "mat", {"Наименование": "Лента возврата", "Группа": "Лента", "Артикул": "RS-2"}),
        client.post(URL, json={"tab": "prov", "fields": {"Марка": "ПВАМ 9,50", "Цвет": "красный"}, "hookup": hookup}).json(),
    ]
    for record in cases:
        assert client.delete(f"{URL}/{record['id']}").status_code == 200
        event = next(item for item in _deleted_events(sessions) if item.details["record_id"] == record["id"])
        listed = client.get(f"{URL}/deleted").json()["items"]
        assert [item["display_text"] for item in listed if item["event_id"] == str(event.id)] == [record["display_text"]]
        restored = client.post(f"{URL}/restore", json={"event_id": str(event.id)})
        assert restored.status_code == 200, restored.text
        assert str(event.id) not in {item["event_id"] for item in client.get(f"{URL}/deleted").json()["items"]}
        back = next(row for row in _tab(client, record["tab"]) if row["id"] == record["id"])
        assert back["fields"] == record["fields"] and back["display_text"] == record["display_text"]
        again = client.post(f"{URL}/restore", json={"event_id": str(event.id)})
        assert again.status_code == 422
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(HookupWireRow)) == 1
    assert client.get("/api/references/cables").json()["gauges"][0]["wires"] == 1


def test_a_usage_check_is_a_bounded_number_of_statements(stock_refs):  # noqa: F811
    from sqlalchemy import event
    client, _lot_, _record, sessions = stock_refs
    record = _create(client, "ter", {REEL: "AUD-C-1", "Производитель": "Т", "Series": "AUD"})
    seen: list[str] = []
    engine = sessions.kw["bind"]
    listener = lambda conn, cursor, statement, *rest: seen.append(statement)  # noqa: E731
    event.listen(engine, "before_cursor_execute", listener)
    try:
        with sessions() as session:
            assert reference_usages(session, UUID(record["id"]), "ter", ids=["AUD-C-1"]) == []
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    assert 1 <= len(seen) <= 60, len(seen)
    assert not any("FROM techcard_projects" in item and "WHERE" not in item for item in seen)  # never a full scan


def test_an_old_revision_still_opens_after_its_only_record_is_deleted(stock_refs, monkeypatch):  # noqa: F811
    """A record named only in an OLD revision is deletable by design (the revision is history): the revision list and the
    current card render from the stored documents and do not call the references again."""
    from app.main import app
    from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
    from tests.techcards.test_project_cards import _document
    from app.shared.http_auth import authenticated_principal
    from tests.references.test_stock_links import _principal
    client, _lot_, _record, sessions = stock_refs
    monkeypatch.setitem(app.dependency_overrides, authenticated_principal,
                        lambda: _principal({"erpref": "edit", "warehouse": "edit", "techcards": "edit", "erptctpl": "edit"}))
    monkeypatch.setattr(app.state, "techcards_uow_factory", lambda: SqlAlchemyTechcardsUnitOfWork(sessions), raising=False)
    record = _create(client, "ter", {REEL: "AUD-OLD-1", "Производитель": "Т", "Series": "AUD"})
    card = client.post("/api/techcards/projects", json={"project": "P-100", "item_index": "01", "product_name": "Жгут",
                                                         "source_calculation": "Расчёт 7", "deadline": "2026-10-01"})
    assert card.status_code == 201, card.text
    card = card.json()
    document = _document()
    document["operations"][0]["inputs"] = [{"article": "AUD-OLD-1", "qty": 2}]
    built = client.put(f"/api/techcards/projects/{card['id']}/etk", json={"version": card["version"], "document": document}).json()
    issued = client.post(f"/api/techcards/projects/{card['id']}/issue", json={"version": built["version"]}).json()
    assert "ЭТК P-100 поз. 01, выдана" in _refused(client, record)  # while the issued ETK names it
    # the card moved on (its current documents no longer name the article); revision 1 keeps what was issued
    from app.modules.techcards.infrastructure import ProjectTechcardRow
    with sessions() as session:
        row = session.get(ProjectTechcardRow, UUID(card["id"]))
        row.document = json.loads(json.dumps(row.document).replace("AUD-OLD-1", "AUD-NEW-1"))
        row.inputs = None
        row.overrides = None
        session.commit()
    assert client.delete(f"{URL}/{record['id']}").status_code == 200  # only revision 1 names it now
    revisions = client.get(f"/api/techcards/projects/{card['id']}/revisions")
    assert revisions.status_code == 200 and [item["revision"] for item in revisions.json()["items"]] == [1]
    assert "AUD-OLD-1" in json.dumps(revisions.json()["items"][0], ensure_ascii=False)
    assert client.get("/api/techcards/projects").status_code == 200


def _issued_etk(sessions, document, *, project="713К.4", item="КБ1", status="Выдана") -> None:
    from app.modules.techcards.infrastructure import ProjectTechcardRow
    with sessions() as session:
        session.add(ProjectTechcardRow(
            id=uuid4(), version=1, project=project, item_index=item, product_name="Жгут", source_calculation="", status=status,
            revision=1, document=document, manual_operation_keys=[], created_at=NOW, updated_at=NOW))
        session.commit()


@pytest.mark.parametrize(("article", "spelled"), [
    ("430300001", "43030-0001"),          # separators the record does not have
    ("RG316", "RG-316/U"),                # a list cell of the document
    ("AUD-V-1", "aud v 1"),
    ("МГТФ 0,12", "МгТФ-0,12"),           # mixed Cyrillic case, a Cyrillic key reads the whole table
])
def test_an_issued_etk_names_the_record_only_in_another_spelling(stock_refs, article, spelled):  # noqa: F811
    client, _lot_, _record, sessions = stock_refs
    record = _create(client, "cab_multi", {"Марка": article}) if " " in article else _create(
        client, "ter", {REEL: article, "Производитель": "Т", "Series": "AUD"})
    _issued_etk(sessions, {"operations": [{"inputs": [{"article": spelled, "qty": 4}]}]})
    detail = _refused(client, record)
    assert "ЭТК 713К.4 поз. КБ1, выдана" in detail


def test_one_of_several_articles_and_a_list_are_each_checked(stock_refs):  # noqa: F811
    client, _lot_, _record, sessions = stock_refs
    record = _create(client, "ter", {REEL: "AUD-S-1", BAG: "AUD-S-2", "Производитель": "Т", "Series": "AUD"})
    _issued_etk(sessions, {"operations": [{"inputs": [{"article": "AUD-X-9; aud s 2"}]}]})
    assert "ЭТК 713К.4 поз. КБ1" in _refused(client, record)


def test_the_refusal_names_three_places_and_counts_the_rest(stock_refs):  # noqa: F811
    client, _lot_, _record, sessions = stock_refs
    record = _create(client, "ter", {REEL: "AUD-P-1", "Производитель": "Т", "Series": "AUD"})
    for index in range(5):
        _lot(sessions, "AUD-P-1", name=f"Деталь {index}")
    detail = _refused(client, record)
    assert detail.count("партия FRX.26.0000077") == 3 and "и ещё 2" in detail


def test_deleting_an_unused_record_leaves_the_etk_refresh_quiet(stock_refs, monkeypatch):  # noqa: F811
    from app.modules.techcards.infrastructure import ProjectTechcardRow, TechcardRevisionRow
    from app.workflows.etk_refresh import refresh_tick, run_refresh
    client, _lot_, _record, sessions = stock_refs
    monkeypatch.setenv("ETK_AUTO_REVISION", "1")
    record = _create(client, "ter", {REEL: "AUD-F-1", "Производитель": "Т", "Series": "AUD"})
    _issued_etk(sessions, {"operations": [{"inputs": [{"article": "OTHER-1"}]}]})
    assert client.delete(f"{URL}/{record['id']}").status_code == 200
    assert refresh_tick(sessions) == 0
    report = run_refresh(sessions, everything=True)
    assert report.count("revised", "refreshed") == 0
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(TechcardRevisionRow)) == 0
        assert [row.review_note for row in session.scalars(select(ProjectTechcardRow))] == [None]


def test_the_check_stays_fast_on_a_big_stock_and_many_etk_documents(stock_refs):  # noqa: F811
    import time
    from app.modules.warehouse.infrastructure import StockLotRow, _row
    client, _lot_, _record, sessions = stock_refs
    sample = StockLot.create(
        warehouse="ЦАР", grn="FRX.26.0000001", package="1", name="Деталь", article="X-0", item_type="Комплектующие",
        purpose="FRX.001", unit="шт", quantity=Decimal("1"), storage_location="1F4",
        source_receiving_ids=("20000000-0000-0000-0000-000000000001",))
    with sessions() as session:
        for index in range(20000):
            row = _row(sample)
            row.id, row.package, row.article, row.name = uuid4(), str(index), f"ART-{index:05d}-{index % 7}", f"Деталь {index}"
            session.add(row)
        session.commit()
    padding = [{"article": f"P-{n}", "text": "Резка провода " * 6} for n in range(300)]
    for index in range(200):
        _issued_etk(sessions, {"operations": [{"inputs": padding}]}, project=f"P{index}К.1")
    for article in ("AUD-T-1", "МГТФ 0,12"):
        timings = []
        for _attempt in range(3):  # the best of three: a loaded CI machine must not fail a rule about the query
            with sessions() as session:
                started = time.perf_counter()
                assert reference_usages(session, uuid4(), "ter", ids=[article]) == []
                timings.append(time.perf_counter() - started)
        assert min(timings) < 2.0, (article, timings)
