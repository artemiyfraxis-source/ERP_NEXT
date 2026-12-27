"""«Термоусадка» и «Оболочки» (REF-W15): ошибочная запись уходит «В архив», как в остальных базах, а «Удалить» остаётся только
записи, которую никто не называет. Кто архивную не предлагает и кто читает её дальше — по одному тесту на читателя."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from app.modules.references.importers import ARCHIVED_REASON, import_rows
from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork
from app.modules.references.load_mirror import ACTOR
from app.modules.techcards.harness.schema import HARNESS_CONTENT_TYPE
from app.modules.techcards.harness_catalog import reference_book
from app.modules.techcards.harness_catalog_api import harness_catalog, reference_tables
from app.modules.techcards.harness_infrastructure import HarnessRevisionRow
from app.modules.techcards.infrastructure import OperationCardTemplateRow, ProjectTechcardRow, SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.kitset_infrastructure import KitDocumentRow
from app.modules.techcards.kitsets import KitAssembly, KitComponent, Kitset
from app.shared.bulk_import import ImportRowIn
from app.workflows.item_names import ReferenceNames, reference_records
from app.workflows.techcards_rebuild import form_references
from tests.references.test_api import references_api  # noqa: F401  (fixture)
from tests.references.test_record_archive import URL, _archive, _create, _events, _ids, _list, _lot
from tests.references.test_stock_links import stock_refs  # noqa: F401  (fixture)

NOW = datetime(2026, 12, 27, 10, 0)
TUBE = {"Наименование": "ТУТ 4/2 проверка", "Группа": "ТУТ", "Артикул": "REFW15-TUT", "Производитель": "КВТ",
        "Размер до, мм": "4", "Размер после, мм": "2"}
COVER = {"Наименование": "Гофра 8,5 проверка", "Группа": "Гофра", "Артикул": "REFW15-COV", "Производитель": "КВТ", "Размер до, мм": "8,5"}
TABS = pytest.mark.parametrize(("tab", "fields"), [("heat_shrink", TUBE), ("cov", COVER)])


def _uow(sessions):
    return lambda: SqlAlchemyReferencesUnitOfWork(sessions)


def _coverings(client, tab: str) -> set[str]:
    return {row["id"] for row in client.get("/api/references/coverings", params={"tab": tab}).json()["rows"]}


# --- the archive ---

@TABS
def test_an_archived_record_leaves_the_blocks_the_counts_and_the_short_search(references_api, tab, fields):  # noqa: F811
    client = references_api
    record, other = _create(client, tab, fields), _create(client, tab, {**fields, "Наименование": "Другая", "Артикул": "REFW15-2"})
    before = client.get("/api/references/bases").json()["tabs"][tab]

    assert _archive(client, record).status_code == 200

    assert _coverings(client, tab) == {other["id"]} == _ids(client, tab, limit=1)  # the screen; a picker's short list
    assert client.get("/api/references/bases").json()["tabs"][tab] == before - 1
    family = {row["id"]: row.get("archived") for row in _list(client, "mat", family="true", include_archived="true")["records"]}
    assert family == {record["id"]: True, other["id"]: None}  # the generator reads both and knows which is archived

    assert _archive(client, record, "нужна", back=True).status_code == 200
    assert _coverings(client, tab) == {record["id"], other["id"]}
    assert client.get("/api/references/bases").json()["tabs"][tab] == before


@TABS
def test_an_archived_record_is_not_written_until_it_is_returned(references_api, tab, fields):  # noqa: F811
    client = references_api
    record = _create(client, tab, fields)
    assert _archive(client, record).status_code == 200
    edit = client.patch(f"{URL}/{record['id']}", json={"edits": [{"field": "Артикул", "old": fields["Артикул"], "value": "X"}]})
    group = client.put(f"/api/references/coverings/{record['id']}/group", json={"group": "Прочее"})
    delete = client.delete(f"{URL}/{record['id']}")
    for refused in (edit, group, delete):
        assert refused.status_code == 422 and "в архиве" in refused.json()["detail"]
    [row] = _list(client, tab, include_archived="true")["records"]
    assert row["fields"] == record["fields"]


@TABS
def test_one_name_one_record_the_archived_one_comes_back_instead_of_a_second(references_api, tab, fields):  # noqa: F811
    client = references_api
    record = _create(client, tab, fields)
    assert _archive(client, record).status_code == 200
    second = client.post(URL, json={"tab": tab, "fields": fields})
    assert second.status_code == 422 and "запись в архиве" in second.json()["detail"]
    assert second.json()["existing"] == {"id": record["id"], "tab": tab, "article": fields["Наименование"], "archived": True}


@TABS
def test_a_return_beside_a_live_record_of_the_same_article_is_refused_and_names_it(stock_refs, tab, fields):  # noqa: F811
    client, _lot_, _record, sessions = stock_refs
    record = _create(client, tab, {**fields, "Наименование": "Старое имя"})
    assert _archive(client, record).status_code == 200
    live = str(uuid4())
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:  # a row of the same article from before the check of a new record
        uow.tech_operations.save(replace(uow.tech_operations.get(UUID(record["id"])), id=UUID(live), fields=fields, mirror_key=""))
        uow.commit()

    plan = client.get(f"{URL}/{record['id']}/return-plan").json()
    refused = client.post(f"{URL}/{record['id']}/unarchive", json={"reason": "нужна", "brought": []})

    assert refused.status_code == 422
    assert refused.json()["existing"] == plan["existing"] == {"id": live, "tab": tab, "article": fields["Наименование"], "archived": False}
    assert refused.json()["detail"] == plan["refused"] and "REFW15" in plan["refused"]
    assert record["id"] not in _ids(client, tab) and not _events(sessions, "references.record_restored")
    assert _archive(client, {"id": live}).status_code == 200  # «В архив» is never refused …
    assert _archive(client, record, "нужна", back=True).status_code == 200  # … and frees the way back


# --- the delete ---

def test_a_record_nothing_names_is_deleted_and_leaves_the_journal(stock_refs):  # noqa: F811
    client, _lot_, _record, sessions = stock_refs
    record = _create(client, "heat_shrink", TUBE)
    assert client.delete(f"{URL}/{record['id']}").status_code == 200
    assert not _list(client, "heat_shrink", include_archived="true")["records"]
    [event] = _events(sessions, "references.record_deleted")
    assert event.details["fields"]["Артикул"] == TUBE["Артикул"]


def _etk(sessions, fields: dict, *, status: str = "Выдана") -> None:
    document = {"operations": [{"type": "heatTut", "fields": fields}]}
    with sessions() as session:
        session.add(ProjectTechcardRow(
            id=uuid4(), project="FRX.001", item_index="КБ1", product_name="Жгут", source_calculation="", status=status, revision=1,
            document=document, manual_operation_keys=[], created_at=NOW, updated_at=NOW, version=1))
        session.commit()


def _drawing(sessions, name: str) -> None:
    content = json.dumps({"topology": {"coverings": [{"id": "1", "name": "Трубка", "material": {"sourceKey": name}}]}}).encode()
    with sessions() as session:
        session.add(KitDocumentRow(id=uuid4(), project="FRX.001", item_index="КБ2", file_name="жгут.json", content_type=HARNESS_CONTENT_TYPE,
                                   size=len(content), content=content, file_id="", url="", uploaded_at=NOW, uploaded_by="Т"))
        session.commit()


def _template(sessions, name: str) -> None:
    with sessions() as session:
        session.add(OperationCardTemplateRow(
            id="t", code="HEAT_TEST", title="Усадка", name="Усадка", category="", document={}, raw_rows=[["Материалы", name]], images=[],
            source_commit="x", imported_at=NOW))
        session.commit()


@TABS
@pytest.mark.parametrize("place", ["партия", "ЭТК по id", "чертёж жгута", "шаблон операции"])
def test_a_record_somebody_names_is_not_deleted_the_refusal_names_the_place(stock_refs, tab, fields, place):  # noqa: F811
    client, _lot_, _record, sessions = stock_refs
    record = _create(client, tab, fields)
    if place == "партия":
        _lot(sessions, fields["Артикул"])
    elif place == "ЭТК по id":  # the ETK names the tube it chose for «ТУТ 4/2 черная» only by its id
        _etk(sessions, {"shrinkRequirements": [{"material": {"name": "трубка"}, "reference_id": record["id"]}]})
    elif place == "чертёж жгута":
        _drawing(sessions, fields["Наименование"])
    else:
        _template(sessions, fields["Наименование"])

    refused = client.delete(f"{URL}/{record['id']}")

    named = {"партия": "партия FRX.26.0000077", "ЭТК по id": "ЭТК FRX.001 поз. КБ1, выдана", "чертёж жгута": "чертёж жгута FRX.001 поз. КБ2",
             "шаблон операции": "шаблон операции HEAT_TEST"}[place]
    assert refused.status_code == 422 and named in refused.json()["detail"] and "в архив" in refused.json()["detail"]
    assert refused.json()["usage"] == {"places": [named], "total": 1, "complete": True}
    assert client.get(f"{URL}/{record['id']}/usage").json() == refused.json()["usage"]  # the window says the same
    assert record["id"] in _ids(client, tab) and not _events(sessions, "references.record_deleted")
    assert _archive(client, record).status_code == 200


@pytest.mark.parametrize(("name", "named"), [("Трубка ТВ-40 4мм (кембрик) чёрная", "Трубка ТВ-40 4мм (кембрик) черная"),
                                             ("Трубка ТВ-40 5мм (кембрик) черная", "ТРУБКА ТВ–40 5мм (кембрик) чёрная")])
def test_a_kit_that_spells_the_name_with_another_yo_or_dash_holds_the_record(stock_refs, name, named):  # noqa: F811
    client, _lot_, _record, sessions = stock_refs
    record = _create(client, "cov", {"Наименование": name, "Группа": "кембрик"})
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        assembly = KitAssembly("КБ1", "Сборка", Decimal(1), (KitComponent(named, name=named, per_unit=Decimal(1)),), calc_ops=())
        uow.kitsets.save(Kitset(project="FRX.001", customer="", calc_source="", updated_at=NOW, updated_by="т", created_at=NOW, assemblies=(assembly,)))
        uow.commit()
    assert client.get(f"{URL}/{record['id']}/usage").json()["places"] == ["набор КБ FRX.001"]
    refused = client.delete(f"{URL}/{record['id']}")
    assert refused.status_code == 422 and "набор КБ FRX.001" in refused.json()["detail"]
    assert record["id"] in _ids(client, "cov")


@TABS
@pytest.mark.parametrize("cell", ["{name}", "Клипса; {name}"])
def test_a_cell_of_another_base_that_is_the_name_of_a_record_without_an_article_holds_it(references_api, tab, fields, cell):  # noqa: F811
    client = references_api
    record = _create(client, tab, {"Наименование": fields["Наименование"], "Группа": fields["Группа"]})
    connector = _create(client, "coax", {"coaxArticle": "REFW15-SMA", "coaxWire": "RG-316", "Трубка": cell.format(name=fields["Наименование"])})
    refused = client.delete(f"{URL}/{record['id']}")
    assert refused.status_code == 422 and "таблица «Коаксиальные разъёмы»" in refused.json()["detail"]
    assert client.get(f"{URL}/{connector['id']}/usage").json()["total"] == 0  # the other bases are searched as before


@TABS
def test_a_duplicate_of_the_same_name_is_not_a_place_of_use(references_api, tab, fields):  # noqa: F811
    """One name, two makers: neither names the other — the one nobody uses may be deleted."""
    client = references_api
    named = {"Наименование": fields["Наименование"], "Группа": fields["Группа"]}
    record, _twin = (_create(client, tab, {**named, "Производитель": maker}) for maker in ("КВТ", "Rexant"))
    assert client.get(f"{URL}/{record['id']}/usage").json() == {"places": [], "total": 0, "complete": True}
    assert client.delete(f"{URL}/{record['id']}").status_code == 200


@TABS
def test_an_older_version_of_a_drawing_holds_the_covering_it_names(stock_refs, tab, fields):  # noqa: F811
    client, _lot_, _record, sessions = stock_refs
    record, other = _create(client, tab, fields), _create(client, tab, {**fields, "Наименование": "Новая оболочка", "Артикул": "REFW15-NEW"})
    _drawing(sessions, "Новая оболочка")
    old = json.dumps({"topology": {"coverings": [{"id": "1", "material": {"sourceKey": fields["Наименование"]}}]}}).encode()
    with sessions() as session:
        document = session.query(KitDocumentRow).one()
        for revision, content in ((1, old), (2, document.content)):  # the last saved version is the drawing itself
            session.add(HarnessRevisionRow(id=uuid4(), document_id=document.id, revision=revision, first_revision=revision, content=content,
                                           content_sha256=f"{revision:064d}", size=len(content), kind="saved", closed=True, saved_by="Т",
                                           started_at=NOW, saved_at=NOW))
        session.commit()
    refused = client.delete(f"{URL}/{record['id']}")  # «Вернуть версию» would bring back a covering that is not there
    assert refused.status_code == 422 and refused.json()["usage"]["places"] == ["прежняя версия чертежа жгута FRX.001 поз. КБ2"]
    assert client.get(f"{URL}/{other['id']}/usage").json()["places"] == ["чертёж жгута FRX.001 поз. КБ2"]
    assert _archive(client, record).status_code == 200


def test_the_delete_is_refused_when_the_places_could_not_be_read(references_api, monkeypatch):  # noqa: F811
    from app.workflows import reference_usage
    client = references_api
    record = _create(client, "cov", COVER)
    monkeypatch.setattr(reference_usage, "READERS", [("?", "", None, None, [], None)])
    with pytest.raises(Exception):  # noqa: B017, PT011 — a failure is a failure, never «nothing names it»
        client.delete(f"{URL}/{record['id']}")
    assert record["id"] in _ids(client, "cov")


# --- the readers: who offers, who reads by reference ---

@TABS
def test_the_drawing_editor_offers_no_archived_covering_and_keeps_a_drawing_that_names_one(stock_refs, tab, fields):  # noqa: F811
    client, _lot_, _record, sessions = stock_refs
    record = _create(client, tab, fields)

    def offered() -> set[str]:
        return {row["sourceKey"] for snapshot in harness_catalog(_uow(sessions))["snapshots"] for row in snapshot["records"]
                if row["entityType"] == "protective-covering"}

    assert offered() == {fields["Наименование"]}
    assert _archive(client, record).status_code == 200
    assert offered() == set()
    assert fields["Наименование"] in reference_book(reference_tables(_uow(sessions))[1]).coverings  # a drawing saved with it stays valid


@TABS
def test_names_and_the_generator_form_find_an_archived_record_by_its_text(stock_refs, tab, fields):  # noqa: F811
    client, _lot_, _record, sessions = stock_refs
    record = _create(client, tab, fields)
    names = ReferenceNames(reference_records(_uow(sessions)))
    before = [dict(item) for item in names._materials]
    assert _archive(client, record).status_code == 200
    assert [dict(item) for item in ReferenceNames(reference_records(_uow(sessions)))._materials] == before
    form = form_references(SimpleNamespace(techcards=lambda: SqlAlchemyTechcardsUnitOfWork(sessions), references=_uow(sessions)))
    assert [item["Наименование"] for item in form["mat_archived"]] == [fields["Наименование"]]
    assert fields["Наименование"] not in {item["Наименование"] for item in form["mat"]}


@TABS
def test_a_load_meets_the_archived_record_and_adds_no_second_one(stock_refs, tab, fields):  # noqa: F811
    client, _lot_, _record, sessions = stock_refs
    record = _create(client, tab, fields)
    assert _archive(client, record).status_code == 200
    report = import_rows(tab, SqlAlchemyReferencesUnitOfWork(sessions), [ImportRowIn(fields={**fields, "Цвет": "черный"})], ACTOR, NOW, dry_run=False)
    assert [item.reason for item in report.refused] == [ARCHIVED_REASON] and not report.updated
    assert len(_list(client, tab, include_archived="true")["records"]) == 1


def test_the_rename_of_a_cable_finds_its_mark_with_yo_in_a_kit(stock_refs):  # noqa: F811
    """The gate of the coax mark compares by the same key: folding ё on one side alone would let the rename pass."""
    from app.workflows.cable_mark_places import SqlAlchemyCableMarkPlaces
    _client, _lot_, _record, sessions = stock_refs
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        assembly = KitAssembly("КБ1", "Сборка", Decimal(1), (KitComponent("Кабель РК 50 чёрный, 2 м", per_unit=Decimal(1)),), calc_ops=())
        uow.kitsets.save(Kitset(project="FRX.001", customer="", calc_source="", updated_at=NOW, updated_by="т", created_at=NOW, assemblies=(assembly,)))
        uow.commit()
    with sessions() as session:
        for mark in ("РК-50 чёрный", "рк50 черный"):
            assert SqlAlchemyCableMarkPlaces(session).places(mark) == ["набор КБ FRX.001"]
        assert SqlAlchemyCableMarkPlaces(session).places("РК-50 чёрный-2") == []
