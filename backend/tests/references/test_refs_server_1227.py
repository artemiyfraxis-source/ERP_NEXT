"""«База данных», walk 26.12.2026 (lane F03): the server loses no colleague's row, stores no half of an edit, does not cut
a cable from its diameters and refuses duplicates and nonsense numbers. Each rule is also asked by the shape the screens
send today: an old request keeps working, an old field of an answer keeps its type."""

import json
from datetime import datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.main import app
from app.modules.references.application import CreateRecordCommand, FieldEdit, _edit_in, create_record
from app.modules.references.domain import (
    CableMarkInUseError, ReferenceValidationError,
    ReferenceEntry, ReferenceKind, TechOperationRecord, TechOperationTab, article_twin_key, cable_key, cable_twin_key, checked_values, measure_problem,
    measure_text,
)
from app.modules.references.infrastructure import (
    CoaxCableRow, MapsChangedError, ReferenceEntryRow, SqlAlchemyReferencesUnitOfWork,
)
from app.modules.references.load_mirror import ACTOR, default_source, read_mirror
from app.modules.techcards.assembly_drafts_infrastructure import AssemblyDraftRow
from app.modules.techcards.generator_drafts_infrastructure import GeneratorDraftRow
from app.modules.techcards.infrastructure import ProjectTechcardRow
from app.modules.techcards.kitset_infrastructure import KitsetRow
from app.shared.persistence import AuditEventRow
from app.workflows.instrument_catalog import SqlAlchemyInstrumentReferencesUnitOfWork
from app.workflows.supplier_directory import ReferencesSupplierDirectory
from app.workflows.techcard_build import enrich_coax_diameters
from app.workflows.terminal_groups import grouped
from tests.references.legacy_rows import plant
from tests.references.test_api import references_api  # noqa: F401  (fixture)

URL = "/api/references/tech-operations"
MAPS = "/api/references/maps"
NOW = datetime(2026, 12, 27, 10, 0)
A, B, C = ({"key": f"{name}.ru", "value": name.upper()} for name in "abc")


def _create(client, tab, fields, **parts):
    response = client.post(URL, json={"tab": tab, "fields": fields, **parts})
    assert response.status_code == 201, response.text
    return response.json()


def _edit(client, record, field, value, **parts):
    return client.patch(f"{URL}/{record['id']}", json={
        "edits": [{"field": field, "old": record["fields"].get(field, ""), "value": value}], **parts})


def _plant(tab, fields):
    """A row as an older base holds it."""
    plant(_sessions(), TechOperationRecord.create(tab=TechOperationTab(tab), display_text=fields["Марка"] or "без марки", search_text="",
                                                  source_sheet="", sort_key="1", fields=fields, edited_in_erp=True))


def _records(client, tab):
    return client.get(URL, params={"tab": tab}).json()["records"]


def _sessions():
    return app.state.references_uow_factory().session_factory


def _maps(client):
    answer = client.get(MAPS).json()
    return {"suppliers": answer["suppliers"], "countries": answer["countries"]}


def _save(client, suppliers, loaded=None, countries=None):
    body = {"suppliers": suppliers, "countries": countries or [], "gost_awg": []}
    return client.put(MAPS, json=body if loaded is None else {**body, "loaded": loaded})


# --- MISS-references-1: «Соответствия», two people ---

def test_the_second_save_is_refused_with_the_rows_changed_since_and_writes_nothing(references_api):  # noqa: F811
    assert _save(references_api, [A, B]).status_code == 200
    loaded = _maps(references_api)  # both tabs opened
    colleague = _save(references_api, [{**A, "value": "АА"}, C], loaded, loaded["countries"])
    assert colleague.status_code == 200, colleague.text

    mine = _save(references_api, [A, B, {"key": "d.ru", "value": "D"}], loaded, loaded["countries"])

    assert mine.status_code == 409
    answer = mine.json()
    assert isinstance(answer["detail"], str)  # today's screen shows it as it is
    assert all(words in answer["detail"] for words in ("«a.ru»: было «A», стало «АА»", "добавлено «c.ru» → «C»", "удалено «b.ru»", "обновите страницу (F5)"))
    assert answer["code"] == "maps_changed" and answer["changed"] == [
        {"map": "supplier", "key": "a.ru", "was": "A", "now": "АА"}, {"map": "supplier", "key": "c.ru", "was": None, "now": "C"},
        {"map": "supplier", "key": "b.ru", "was": "B", "now": None}]
    assert _maps(references_api)["suppliers"] == [{**A, "value": "АА"}, C]

    fresh = _maps(references_api)
    assert _save(references_api, [*fresh["suppliers"], B], fresh, fresh["countries"]).json()["suppliers"] == [{**A, "value": "АА"}, C, B]


def test_who_says_what_was_loaded_may_delete_and_rename_a_row(references_api):  # noqa: F811
    _save(references_api, [A, B])
    loaded = _maps(references_api)
    saved = _save(references_api, [{"key": "a2.ru", "value": "A"}], loaded, loaded["countries"])
    assert saved.status_code == 200 and saved.json()["suppliers"] == [{"key": "a2.ru", "value": "A"}]


def test_a_page_that_does_not_say_never_deletes_a_row(references_api):  # noqa: F811
    """The request of a page open since before the release: it may not know the row, so the row stays."""
    _save(references_api, [A])
    saved = _save(references_api, [{**A, "value": "АА"}, C])
    assert saved.status_code == 200
    _save(references_api, [B])
    assert _maps(references_api)["suppliers"] == [B, {**A, "value": "АА"}, C]


def test_a_supplier_a_purchase_learned_is_not_erased_by_an_open_page(references_api):  # noqa: F811
    _save(references_api, [A])
    loaded = _maps(references_api)
    assert ReferencesSupplierDirectory(app.state.references_uow_factory).learn("https://www.c.ru/x", "C", ACTOR, NOW)
    refused = _save(references_api, [A, B], loaded, loaded["countries"])
    assert refused.status_code == 409 and "«c.ru» → «C»" in refused.json()["detail"]
    assert _save(references_api, [A, B]).status_code == 200  # the old request
    assert _maps(references_api)["suppliers"] == [A, B, C]


def test_an_unchanged_save_writes_nothing(references_api):  # noqa: F811
    _save(references_api, [A, B], countries=[{"key": "Fraxis", "value": "Россия"}])
    loaded = _maps(references_api)
    _save(references_api, loaded["suppliers"], loaded, loaded["countries"])  # the country seed is stored with the first save

    def stored():
        with _sessions()() as session:
            rows = [(row.id, row.kind, row.key, row.normalized_key, row.value, row.position)
                    for row in session.scalars(select(ReferenceEntryRow).order_by(ReferenceEntryRow.id))]
            return rows, session.scalars(select(AuditEventRow.id).order_by(AuditEventRow.id)).all()

    before = stored()
    for given in (loaded, None):
        assert _save(references_api, loaded["suppliers"], given, loaded["countries"]).status_code == 200
    assert stored() == before


def _entry(kind, key, value="1", position=0):
    return ReferenceEntry.create(kind, key, value, position)


def _keys():
    with SqlAlchemyReferencesUnitOfWork(_sessions()) as uow:
        return {(entry.kind.value, entry.key, entry.value) for entry in uow.references.list()}


@pytest.mark.parametrize("first", ["maps", "view", "gauge", "learn"])
@pytest.mark.parametrize("second", ["maps", "view", "gauge", "learn"])
def test_two_writers_who_read_the_same_state_keep_each_others_rows(references_api, first, second):  # noqa: F811
    """`references.replace` writes the difference only: whoever wrote between the read and the write of another stays."""
    if first == second:
        pytest.skip("the same row twice is the unique index's")
    kinds = {"maps": (ReferenceKind.SUPPLIER, "a.ru", "A"), "view": (ReferenceKind.COLUMN_VIEW, "mat|Цвет", "1"),
             "gauge": (ReferenceKind.GOST_AWG, "0,35", "22"), "learn": (ReferenceKind.SUPPLIER, "c.ru", "C")}
    with SqlAlchemyReferencesUnitOfWork(_sessions()) as uow:
        uow.references.replace((_entry(ReferenceKind.SUPPLIER, "old.ru", "O"),))
        uow.commit()
    with SqlAlchemyReferencesUnitOfWork(_sessions()) as slow:
        read = tuple(slow.references.list())
        slow.session.commit()  # SQLite: the read is over; on PostgreSQL it is READ COMMITTED (test_refs_maps_postgres.py)
        with SqlAlchemyReferencesUnitOfWork(_sessions()) as quick:
            quick.references.replace((*quick.references.list(), _entry(*kinds[first])))
            quick.commit()
        slow.references.replace((*read, _entry(*kinds[second])))
        slow.commit()
    assert _keys() == {("supplier", "old.ru", "O"), *((kind.value, key, value) for kind, key, value in (kinds[first], kinds[second]))}


@pytest.mark.parametrize("theirs", ["other value", "removed"])
def test_a_row_changed_since_it_was_read_is_not_overwritten(references_api, theirs):  # noqa: F811
    with SqlAlchemyReferencesUnitOfWork(_sessions()) as uow:
        uow.references.replace((_entry(ReferenceKind.SUPPLIER, "a.ru", "A"), _entry(ReferenceKind.SUPPLIER, "b.ru", "B")))
        uow.commit()
    with SqlAlchemyReferencesUnitOfWork(_sessions()) as slow:
        read = {entry.key: entry for entry in slow.references.list()}
        slow.session.commit()
        with SqlAlchemyReferencesUnitOfWork(_sessions()) as quick:
            held = {entry.key: entry for entry in quick.references.list()}
            quick.references.replace((held["b.ru"],) if theirs == "removed" else (
                _with(held["a.ru"], "АА"), held["b.ru"]))
            quick.commit()
        with pytest.raises(MapsChangedError) as refused:
            slow.references.replace((_with(read["a.ru"], "мой"), read["b.ru"]))
    assert "«a.ru»" in str(refused.value) and _keys() == (
        {("supplier", "b.ru", "B")} | (set() if theirs == "removed" else {("supplier", "a.ru", "АА")}))


def _with(entry, value):
    from dataclasses import replace
    return replace(entry, value=value)


# --- REF-W16: a half-filled row ---

def test_a_half_filled_row_is_refused_by_name_and_an_empty_one_is_no_row(references_api):  # noqa: F811
    refused = _save(references_api, [A, {"key": "nokey.ru", "value": " "}], countries=[{"key": "", "value": "Россия"}])
    assert refused.status_code == 422
    assert "«Домен → поставщик»: у строки «nokey.ru» не заполнено: поставщик" in refused.json()["detail"]
    assert "«Изготовитель → страна»: у строки «Россия» не заполнено: изготовитель" in refused.json()["detail"]
    assert A not in _maps(references_api)["suppliers"]
    assert _save(references_api, [A, {"key": "", "value": "  "}]).json()["suppliers"] == [A]


# --- MISS-references-3: a coax cable given another mark ---

def _coax(client, mark, **dia):
    return _create(client, "cab_coax", {"Марка": mark}, **({"diameters": {"value": dia}} if dia else {}))


def _dia(client):
    return {row["fields"]["Кабель"]: row["fields"]["D1"] for row in _records(client, "kab_coax")}


def test_the_diameters_go_along_with_the_mark_in_one_transaction(references_api):  # noqa: F811
    cable = _coax(references_api, "RG-900", D1="0,5", D2="1,6", D3="2,5")
    renamed = _edit(references_api, cable, "Марка", "RG-901")
    assert renamed.status_code == 200, renamed.text
    change = renamed.json()["mark_change"]
    assert (change["old"], change["new"], change["dia"]["D1"], change["connectors"]) == ("RG-900", "RG-901", "0,5", [])
    assert _dia(references_api) == {"RG-901": "0,5"}
    [row] = [row for row in references_api.get("/api/references/cables").json()["rows"] if row["kind"] == "coax"]
    assert (row["cable"], row["dia"]["D3"]) == ("RG-901", "2,5")  # one row, no second one with the diameters alone

    refused = references_api.patch(f"{URL}/{cable['id']}", json={
        "edits": [{"field": "Марка", "old": "RG-901", "value": "RG-902"}],
        "diameters": {"dia_id": change["dia"]["id"], "old": {"D1": "0,5", "D2": "1,6", "D3": "2,5"}, "value": {"D1": "-1"}}})
    assert refused.status_code == 422 and _dia(references_api) == {"RG-901": "0,5"}
    assert [row["fields"]["Марка"] for row in _records(references_api, "cab_coax")] == ["RG-901"]


def test_a_respelling_of_the_mark_moves_nothing(references_api):  # noqa: F811
    cable = _coax(references_api, "RG900", D1="0,5")
    _create(references_api, "coax", {"Артикул": "SMA-1", "Провод": "RG900"})
    renamed = _edit(references_api, cable, "Марка", "RG-900")
    assert renamed.status_code == 200 and "mark_change" not in renamed.json() and _dia(references_api) == {"RG900": "0,5"}


def test_a_mark_connectors_name_is_not_changed_and_the_answer_lists_them(references_api):  # noqa: F811
    cable = _coax(references_api, "RG-900", D1="0,5")
    first = _create(references_api, "coax", {"Артикул": "SMA-1", "Провод": "RG 900"})
    second = _create(references_api, "coax", {"Артикул": "SMA-2", "Провод": "RG-900"})
    references_api.post(f"{URL}/{second['id']}/archive", json={"reason": "ошибка"})  # the ETK build reads it all the same
    refused = _edit(references_api, cable, "Марка", "RG-901")
    assert refused.status_code == 422 and refused.json()["detail"].startswith("Марка: «RG-900» не меняется на «RG-901»")
    assert "Сначала поправьте марку у разъёмов" in refused.json()["detail"] and refused.json()["places"] == []
    assert {(item["id"], item["article"]) for item in refused.json()["connectors"]} == {(first["id"], "SMA-1"), (second["id"], "SMA-2")}
    assert _dia(references_api) == {"RG-900": "0,5"}
    assert [row["fields"]["Марка"] for row in _records(references_api, "cab_coax")] == ["RG-900"]


def test_without_diameters_the_mark_changes_and_the_answer_lists_the_connectors(references_api):  # noqa: F811
    cable = _coax(references_api, "RG-900")
    _create(references_api, "coax", {"Артикул": "SMA-1", "Провод": "RG-900"})
    renamed = _edit(references_api, cable, "Марка", "RG-901")
    assert renamed.status_code == 200 and renamed.json()["mark_change"]["dia"] is None
    assert [item["article"] for item in renamed.json()["mark_change"]["connectors"]] == ["SMA-1"]


def test_the_makers_card_is_not_left_behind(references_api):  # noqa: F811
    cable = _coax(references_api, "RG-900")
    with _sessions()() as session:
        session.add(CoaxCableRow(id=uuid4(), name="RG-900", name_key="rg900", imported_at=NOW))
        session.commit()
    refused = _edit(references_api, cable, "Марка", "RG-901")
    assert refused.status_code == 422 and "карточка кабеля «RG-900»" in refused.json()["detail"]


def _card(session, **parts):
    session.add(ProjectTechcardRow(**{**dict(
        id=uuid4(), version=1, project="713К.4", item_index="КБ1", product_name="Жгут", source_calculation="", status="Выдана",
        revision=1, document={}, manual_operation_keys=[], created_at=NOW, updated_at=NOW), **parts}))


COAX = {"coax": {"cableArt": "RG 900", "cableName": "Кабель RG-900"}}
CARDS = {
    "ЭТК 713К.4 поз. КБ1, выдана": lambda session: _card(session, inputs=COAX),
    "ЭТК 713К.4 поз. КБ1, черновик": lambda session: _card(session, status="Черновик", overrides={"rows": [{"name": "Кабель rg900, 2 м"}]}),
    "набор КБ 713К.4": lambda session: session.add(KitsetRow(
        project="713К.4", project_key="713к.4", version=1, customer="", calc_source="", created_at=NOW, updated_at=NOW, updated_by="А",
        assemblies=[{"index": "КБ1", "bom": [{"name": "Кабель RG-900 (чёрный)"}]}])),
    "черновик генератора ЭТК 713К.4": lambda session: session.add(GeneratorDraftRow(
        id=uuid4(), user_id=uuid4(), project="713К.4", item_index="КБ1", payload={"config": COAX}, version=1, created_at=NOW, updated_at=NOW)),
    "черновик сборки ЭТК 713К.4": lambda session: session.add(AssemblyDraftRow(
        id=uuid4(), project="713К.4", item_index="КБ1", source="manual", author="А", status="draft", draft_config=COAX,
        created_at=NOW, updated_at=NOW)),
}


@pytest.mark.parametrize("place", list(CARDS))
def test_a_mark_the_cards_name_is_not_changed_and_the_answer_says_where(references_api, place):  # noqa: F811
    """`techcard_build.enrich_coax_diameters` finds D1–D3 by the text of the card: the row stays under it."""
    cable = _coax(references_api, "RG-900", D1="0,5")
    with _sessions()() as session:
        CARDS[place](session)
        session.commit()
    refused = _edit(references_api, cable, "Марка", "RG-901")
    assert refused.status_code == 422 and refused.json()["places"] == [place] and refused.json()["connectors"] == []
    assert place in refused.json()["detail"] and "Заведите новую запись под новой маркой" in refused.json()["detail"]
    assert _dia(references_api) == {"RG-900": "0,5"}
    assert [row["fields"]["Марка"] for row in _records(references_api, "cab_coax")] == ["RG-900"]
    rows = references_api.get("/api/references/coax-dia").json()["records"]
    assert enrich_coax_diameters({"coax": {**COAX["coax"], "sideA": {}}}, [row["fields"] for row in rows])["coax"]["sideA"] == {"d1": "0,5"}
    assert _edit(references_api, cable, "Марка", "RG900").status_code == 200  # a respelling is found as before


def test_the_excel_file_does_not_rename_past_the_cards(references_api):  # noqa: F811
    cable = _coax(references_api, "RG-900", D1="0,5")
    with _sessions()() as session:
        _card(session, inputs=COAX)
        session.commit()
    with SqlAlchemyInstrumentReferencesUnitOfWork(_sessions()) as uow, pytest.raises(CableMarkInUseError):
        _edit_in(UUID(cable["id"]), (FieldEdit("Марка", "RG-900", "RG-901"),), NOW, uow)  # what a row of the file is written by


def test_cards_of_other_cables_do_not_hold_the_mark(references_api):  # noqa: F811
    cable = _coax(references_api, "RG-900", D1="0,5")
    with _sessions()() as session:
        _card(session, inputs={"coax": {"cableArt": "RG-900D"}}, document={"note": "кабель RG-9000, XRG-900"})
        session.commit()
    assert _edit(references_api, cable, "Марка", "RG-901").status_code == 200


def test_nobody_renames_where_the_cards_cannot_be_asked(references_api):  # noqa: F811
    cable = _coax(references_api, "RG-900", D1="0,5")
    with SqlAlchemyReferencesUnitOfWork(_sessions()) as uow, pytest.raises(ReferenceValidationError, match="не проверить"):
        _edit_in(UUID(cable["id"]), (FieldEdit("Марка", "RG-900", "RG-901"),), NOW, uow)


@pytest.mark.parametrize(("there", "code"), [("0.5", 200), ("0,7", 422)])
def test_the_new_mark_has_diameters_of_its_own(references_api, there, code):  # noqa: F811
    cable = _coax(references_api, "RG-900", D1="0,5")
    references_api.put("/api/references/cables/diameters", json={"cable": "RG-901", "value": {"D1": there}})
    answer = _edit(references_api, cable, "Марка", "RG-901")
    assert answer.status_code == code, answer.text
    assert set(_dia(references_api)) == {"RG-900", "RG-901"}
    if code == 422:
        assert "D1 0.7" in answer.json()["detail"] and "D1 0.5" in answer.json()["detail"]


# --- REF-W07: duplicates by «×», comma / point and a hyphen ---

@pytest.mark.parametrize(("tab", "there", "again", "name"), [
    ("cab_multi", {"Марка": "ШВВП 2x0,5"}, {"Марка": "ШВВП 2×0,5"}, "ШВВП 2x0,5"),
    ("cab_multi", {"Марка": "ШВВП 2x0,5"}, {"Марка": "шввп-2х0.5"}, "ШВВП 2x0,5"),
    ("prov", {"Марка": "АУД 0,5", "Цвет": "синий"}, {"Марка": "АУД 0.5", "Цвет": "синий"}, "АУД 0,5"),
    ("coax", {"Артикул": "SMA-female RG-316", "Провод": "RG-316"}, {"Артикул": "SMA female RG 316", "Провод": "RG316"}, "SMA-female RG-316"),
    ("cab_lan", {"Марка": "UTP 4x2x0,5"}, {"Марка": "UTP 4×2×0,5"}, "UTP 4x2x0,5"),
])
def test_another_spelling_of_the_size_is_the_same_record(references_api, tab, there, again, name):  # noqa: F811
    first = _create(references_api, tab, there)
    refused = references_api.post(URL, json={"tab": tab, "fields": again})
    assert refused.status_code == 422 and f"«{name}»" in refused.json()["detail"] and "уже есть" in refused.json()["detail"]
    assert refused.json()["existing"] == {"id": first["id"], "tab": tab, "article": name, "archived": False}
    assert len(_records(references_api, tab)) == 1


def test_a_pair_that_differs_stays_two_records(references_api):  # noqa: F811
    _create(references_api, "prov", {"Марка": "АУД 0,5", "Цвет": "синий"})
    _create(references_api, "prov", {"Марка": "АУД 0.5", "Цвет": "красный"})
    _create(references_api, "cab_multi", {"Марка": "ШВВП 2x0,5"})
    _create(references_api, "cab_multi", {"Марка": "ШВВП 2x0,75"})
    _create(references_api, "coax", {"Артикул": "1-11", "Провод": "RG-316"})
    _create(references_api, "coax", {"Артикул": "11-1", "Провод": "RG-316"})
    assert article_twin_key("50-3-11") != article_twin_key("50-31-1") and cable_twin_key("RG-58 C/U") == "rg58c/u"


def test_the_key_the_generator_looks_up_by_is_as_it_was():
    assert (cable_key("ШВВП 2×0,5"), cable_key("ШВВП 2x0.5"), cable_key("RG-316")) == ("шввп2×0,5", "шввп2x0.5", "rg316")


def test_two_rows_stored_before_the_rule_stay_editable(references_api):  # noqa: F811
    for mark in ("ШВВП 2x0,5", "ШВВП 2×0,5"):
        _plant("cab_multi", {"Марка": mark, "Число жил": "2"})
    row = next(row for row in _records(references_api, "cab_multi") if "×" in row["fields"]["Марка"])
    assert _edit(references_api, row, "Число жил", "3").status_code == 200
    assert _edit(references_api, row, "Марка", "ШВВП 2×0.5").status_code == 200  # only respelled
    equal = references_api.patch(f"{URL}/{row['id']}", json={"edits": [{"field": "Марка", "old": "ШВВП 2×0.5", "value": "ШВВП 2x0,5"}]})
    assert equal.status_code == 422  # letter for letter — refused as before


# --- REF-W09: a cable has a mark ---

@pytest.mark.parametrize("tab", ["cab_coax", "prov", "cab_multi", "cab_lan"])
def test_a_new_cable_needs_its_mark_and_a_stored_one_without_it_stays_editable(references_api, tab):  # noqa: F811
    refused = references_api.post(URL, json={"tab": tab, "fields": {"AWG": "22", "Марка": " "}})
    assert refused.status_code == 422 and refused.json()["detail"].startswith("Марка:")
    _plant(tab, {"Марка": "", "Поставщик": "А"})
    [row] = _records(references_api, tab)
    assert _edit(references_api, row, "Поставщик", "Б").status_code == 200
    marked = _create(references_api, tab, {"Марка": "ПВ-1"})
    assert _edit(references_api, marked, "Марка", "").status_code == 422


# --- REF-W18: crimp heights and ranges ---

HEIGHT = "Высота обжима проводника , мм"
CONTACT = {"Product Name": "XH", "Series": "XH", "Артикул контакта (REEL)": "SXH-001T"}


@pytest.mark.parametrize("text, stored", [
    ("22 AWG: 1.10+/-0.05", "22 AWG: 1.10±0.05"), ("1,10 +/- 0,05", "1,10 ± 0,05"), ("1,10+-0,05", "1,10±0,05"),
    ("1,1 ± 0,05", "1,1 ± 0,05"), ("RG-58 + -", "RG-58 + -"),
])
def test_a_typed_tolerance_is_one_sign(text, stored):
    assert measure_text(text) == stored


@pytest.mark.parametrize("text, words", [
    ("22 AWG: abc", "22 AWG: нужно число"), ("22 AWG", "нужно число"), ("AWG 22:", "AWG 22: нужно число"),
    ("24 AWG: 1,1\n22 AWG: abc", "22 AWG: нужно число"), ("22 AWG: 0", "22 AWG: нужно число больше нуля"),
    ("0,35 мм2: abc", "0,35 мм2: нужно число"),
])
def test_the_size_is_not_the_number(text, words):
    assert words in (measure_problem(text) or "")


@pytest.mark.parametrize("text", [
    "24 AWG: —", "24 AWG: - / 22 AWG: 1,1", "7 (18AWG) / 4 (20AWG)", "18 AWG (0,75 мм²): 1,00 ± 0,05", "28–22 AWG: 0,60 - 0,75",
    "1,1/22AWG", "0,70–0,75 мм2", "single-wire-seal 964971-1, insulation-Ø 1,2 - 1,6 мм",
])
def test_what_makers_write_still_reads(text):
    assert measure_problem(text, limit=100) is None


def test_the_window_refuses_junk_and_stores_the_tolerance(references_api):  # noqa: F811
    for value, words in (("999999999", "слишком большое число"), ("22 AWG: abc", "22 AWG: нужно число")):
        refused = references_api.post(URL, json={"tab": "ter", "fields": {**CONTACT, HEIGHT: value}})
        assert refused.status_code == 422 and refused.json()["detail"].startswith("Высота обжима проводника, мм:")
        assert words in refused.json()["detail"]
    record = _create(references_api, "ter", {**CONTACT, HEIGHT: "22 AWG: 1.10+/-0.05"})
    assert record["fields"][HEIGHT] == record["fields"]["terCrimpHeight"] == "22 AWG: 1.10±0.05"


def test_from_above_to_is_refused_only_when_the_edit_touches_it(references_api):  # noqa: F811
    refused = references_api.post(URL, json={"tab": "ter", "fields": {**CONTACT, "От мм2": "9", "До мм2": "0,35"}})
    assert refused.status_code == 422 and "От мм²: «от» 9 больше «до» 0,35" in refused.json()["detail"]
    record = _create(references_api, "ter", {**CONTACT, "От мм2": "0,35", "До мм2": "0,35"})
    assert _edit(references_api, record, "До мм2", "0,2").status_code == 422
    before = {"mm2From": "9", "mm2To": "0,35", "terSeries": "XH"}  # a row stored before the rule
    assert checked_values(TechOperationTab.TERMINAL, before, {**before, "terSeries": "PH"})[1] == []


def test_every_measured_cell_of_the_mirror_passes_unchanged():
    tables = read_mirror(default_source()).tables
    for tab in ("ter", "coax"):
        for record in tables[tab]:
            fields, problems = checked_values(TechOperationTab(tab), {}, record.fields)
            assert problems == [], (record.display_text, problems)
            assert {name: value for name, value in fields.items() if value not in ("TRUE", "FALSE")} == {
                name: value for name, value in record.fields.items() if fields[name] not in ("TRUE", "FALSE")}


def test_the_mirror_has_no_pair_only_the_folded_key_joins():
    tables = read_mirror(default_source()).tables

    def new_pairs(pairs):
        strict, folded = {}, {}
        for old, new in pairs:
            strict[old] = folded.setdefault(new, old)
        return {old: first for old, first in strict.items() if old != first}

    assert new_pairs((("".join(row.fields["coaxArticle"].casefold().split()), cable_key(row.fields["coaxWire"])),
                      (article_twin_key(row.fields["coaxArticle"]), cable_twin_key(row.fields["coaxWire"])))
                     for row in tables["coax"] if row.fields["coaxArticle"]) == {}
    assert new_pairs((cable_key(row.fields["Марка"]), cable_twin_key(row.fields["Марка"])) for row in tables["prov"]) == {}


# --- REF-W17: the refusal opens the row that is there ---

def test_the_refusal_names_the_row_as_it_is_written_and_carries_its_id(references_api):  # noqa: F811
    first = _create(references_api, "ter", {"terArticle": "SCZH-003T-P0.5", "terSeries": "ZH"})
    for typed in ("SCZH-003T-P0.5", "sczh-003t-p0.5"):
        refused = references_api.post(URL, json={"tab": "ter", "fields": {"terArticle": typed, "terSeries": "ZH"}})
        assert refused.status_code == 422 and "«SCZH-003T-P0.5»" in refused.json()["detail"] and typed.upper() == "SCZH-003T-P0.5"
        assert refused.json()["existing"] == {"id": first["id"], "tab": "ter", "article": "SCZH-003T-P0.5", "archived": False}
    # another sign of the same part (`technology.part_keys`), and the part in the BAG cell of a lug
    sign = references_api.post(URL, json={"tab": "lug", "fields": {"terArticle": "X-1000", "terArticleBag": "SCZH-003T-P0.5"}})
    assert sign.status_code == 422 and sign.json()["existing"]["id"] == first["id"]


def test_a_return_refused_for_a_live_row_carries_that_row(references_api):  # noqa: F811
    shelved = _create(references_api, "ter", {"terArticle": "ARC-2000", "terSeries": "ZH"})
    references_api.post(f"{URL}/{shelved['id']}/archive", json={"reason": "ошибка"})
    again = references_api.post(URL, json={"tab": "ter", "fields": {"terArticle": "ARC-2000", "terSeries": "ZH"}})
    assert again.json()["existing"] == {"id": shelved["id"], "tab": "ter", "article": "ARC-2000", "archived": True}
    live = _create(references_api, "ter", {"terArticle": "ARC-2001", "terSeries": "ZH"})
    assert _edit(references_api, live, "terArticle", "ARC-2000").status_code == 200

    plan = references_api.get(f"{URL}/{shelved['id']}/return-plan").json()
    refused = references_api.post(f"{URL}/{shelved['id']}/unarchive", json={"reason": "нашлась", "brought": plan["brought"]})
    assert refused.status_code == 422 and refused.json()["detail"] == plan["refused"]
    assert refused.json()["existing"] == plan["existing"] == {"id": live["id"], "tab": "ter", "article": "ARC-2000", "archived": False}


def test_a_refusal_without_a_row_has_the_words_alone(references_api):  # noqa: F811
    refused = references_api.post(URL, json={"tab": "ter", "fields": {**CONTACT, "От AWG": "abc"}})
    assert set(refused.json()) == {"detail"}


# --- REF-W20: one grouping of «Терминалы» for everybody ---

def test_the_list_says_the_group_of_every_row_whoever_asks(references_api):  # noqa: F811
    from tests.references.test_add_rights import _as
    for article, series, maker in (("SXH-001T-P0.6", "XH", "JST"), ("43030-0001", "Micro-Fit 3.0", "Molex"), ("QQ-1", "FDFN1-250", "KST"), ("QQ-2", "250", "")):
        _create(references_api, "ter", {"terArticle": article, "terSeries": series, "terManufacturer": maker})

    def groups():
        rows = sorted(_records(references_api, "ter"), key=lambda row: row["group_order"])
        return [(row["group"], row["group_order"], row["fields"]["terArticle"]) for row in rows]

    admin = groups()
    assert [(name, place) for name, place, _article in admin][-2:] == [("KST FDFN1-250", 2), ("Без серии", 3)]
    assert admin[0][0].startswith("JST") and admin[1][0].startswith("Molex")
    _as({"erpref": "view"})
    assert groups() == admin
    picker = references_api.get(URL, params={"tab": "ter", "family": "true"}).json()["records"]
    assert all("group" not in row for row in picker)  # a picker shows no groups and does not wait for them


def test_the_groups_are_the_screens_own():
    """The same cases as `frontend/src/terminalSeries.test.ts` reads."""
    cases = json.loads((Path(__file__).parents[3] / "frontend" / "src" / "terminalGroupCases.json").read_text(encoding="utf-8"))
    found = grouped([(row["id"], row["card"], False) for row in cases["rows"]], cases["series"])
    order = sorted(set(found.values()), key=lambda item: item[1])
    assert [name for name, _place in order] == cases["order"]
    assert {row_id: name for row_id, (name, _place) in found.items()} == cases["groups"]


def test_an_archived_row_has_a_group_and_no_vote():
    series = [{"title": "JST XH", "maker": "JST", "terminals": [{"article": "SXH-1"}]}]
    card = {"maker": "Аналог", "series": "ZZ", "article": "SXH-1"}
    rows = [("1", card, True), ("2", {**card, "article": "другой"}, False)]
    assert {row_id: name for row_id, (name, _place) in grouped(rows, series).items()} == {"1": "JST XH", "2": "Аналог ZZ"}


def test_a_created_record_keeps_its_old_answer(references_api):  # noqa: F811
    """The answers the screens read today: the fields added stand beside, none changed its type."""
    record = _create(references_api, "ter", {"terArticle": "SXH-001T-P0.6", "terSeries": "XH"})
    assert {"id", "tab", "display_text", "source_sheet", "fields"} <= set(record)
    listed = references_api.get(URL, params={"tab": "ter"}).json()
    assert isinstance(listed["records"][0]["card"], dict) and isinstance(listed["columns"], list)
    maps = references_api.get(MAPS).json()
    assert set(maps) == {"suppliers", "countries", "gost_awg", "can_edit"}
    created = create_record(CreateRecordCommand(tab=TechOperationTab.LUG, fields={"terArticle": "НКИ 1"}, actor=ACTOR, now=NOW),
                            SqlAlchemyReferencesUnitOfWork(_sessions()))
    assert created.tab == TechOperationTab.LUG
