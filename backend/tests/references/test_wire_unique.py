"""«Монтажные провода»: вторую строку одной марки и цвета не пускает сама база (миграция 0284, координатор 27.12.2026).

The code refuses a second row of one mark × colour in words, under the lock of the mark (#1765, #1768). Here that check is taken out
of the way: whoever writes past it — a new wire, an edit, a move, a load, an Excel file, a script — meets the UNIQUE of `wire_records`
and is answered 409 with the same words, nothing written. A mirror reload and the file of the база проводов compare by the same key, so
one row of theirs never breaks a whole load. Two writers at once — tests/references/test_record_archive_postgres.py."""

from copy import deepcopy
import json

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.main import app
from app.modules.references import application, importers
from app.modules.references.cable_structure import HookupWire
from app.modules.references.cables import cable_mark
from app.modules.references.domain import ReferenceValidationError, TechOperationRecord, TechOperationTab, wire_row_keys
from app.modules.references.importers import import_hookups
from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork, WireRecordRow, WireTwinError
from app.modules.references.load_mirror import ACTOR, MirrorLoadError, default_source, load_mirror
from tests.references.legacy_rows import plant
from tests.references.test_api import references_api  # noqa: F401  (fixture)
from tests.references.test_cable_structure import _seed_gauges
from tests.references.test_cables import _mirror
from tests.references.test_hookup_wires import HEADER
from tests.references.test_load_mirror import NOW, sessions, uow  # noqa: F401  (fixtures)
from tests.references.test_roundtrip import _column, _download, _edited, _upload

URL = "/api/references/tech-operations"
TAKEN = "Провод «АУД 0.5» цвета «Синий» уже есть — у каждого цвета марки одна строка. Ничего не записано — обновите список и повторите"


@pytest.fixture
def past_the_check(monkeypatch):
    """The refusal in words is switched off: what is left is the database."""
    for module in (application, importers):
        monkeypatch.setattr(module, "_check_wire_row", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(application, "_check_moved_wire", lambda *_args: None)


def _create(client, tab, fields):
    response = client.post(URL, json={"tab": tab, "fields": fields})
    assert response.status_code == 201, response.text
    return response.json()


def _edit(client, record, *cells):
    return client.patch(f"{URL}/{record['id']}", json={"edits": [
        {"field": field, "old": record["fields"].get(field, ""), "value": value} for field, value in cells]})


def _stored(factory):
    with factory() as session:
        return {row.id: (dict(row.fields), row.mark_twin_key, row.color_key) for row in session.scalars(select(WireRecordRow))}


def _sessions():
    return app.state.references_uow_factory().session_factory


def _checked(factory) -> int:
    """Every stored key is the key of its row; → the rows."""
    with factory() as session:
        rows = list(session.scalars(select(WireRecordRow)))
        assert [(row.mark_twin_key, row.color_key) for row in rows] == [wire_row_keys(row.fields, cable_mark(row)) for row in rows]
        return len(rows)


# --- whoever slips past the check ---

def _load(client, _blue, _white):
    return client.post("/api/references/import/prov", params={"dry_run": 0}, json={"rows": [
        {"fields": {"Марка": mark, "Цвет": color, "Вид кабеля": "wire"}} for mark, color in (("АУД 0,75", "белый"), ("АУД 0.5", "Синий"))]})


def _file(client, _blue, white):
    def respell(rows):
        [row] = [row for row in rows if row[_column(rows, "Цвет")] == "белый"]
        row[_column(rows, "Марка")], row[_column(rows, "Цвет")] = "АУД 0.5", "Синий"
    return _upload(client, _edited(_download(client, kind="wire"), respell), dry_run=0)


def _move(client, _blue, _white):
    cable = plant(_sessions(), TechOperationRecord.create(tab=TechOperationTab.CAB_MULTI, display_text="АУД 0.5", search_text="", source_sheet="",
                                                          sort_key="АУД 0.5", fields={"Марка": "АУД 0.5"}, edited_in_erp=True))
    return client.patch(f"{URL}/{cable.id}", json={"edits": [], "tab": "prov"})


@pytest.mark.parametrize(("write", "words"), [
    (lambda client, _blue, _white: client.post(URL, json={"tab": "prov", "fields": {"Марка": "АУД 0.5", "Цвет": "Синий"}}), TAKEN),
    (lambda client, _blue, white: _edit(client, white, ("Марка", "АУД 0.5"), ("Цвет", "Синий")), TAKEN),
    (_load, TAKEN), (_file, TAKEN), (_move, TAKEN.replace("цвета «Синий»", "без цвета")),
], ids=["новый", "правка", "загрузка", "Excel", "перенос"])
def test_the_base_refuses_whoever_passes_the_check_with_the_same_words(references_api, past_the_check, write, words):  # noqa: F811
    blue = _create(references_api, "prov", {"Марка": "АУД 0,5", "Цвет": "синий"})
    white = _create(references_api, "prov", {"Марка": "АУД 0,5", "Цвет": "белый"})
    _create(references_api, "prov", {"Марка": "АУД 0,5"})
    before = _stored(_sessions())
    answer = write(references_api, blue, white)
    assert answer.status_code == 409, answer.text
    assert answer.json()["detail"] == words
    assert _stored(_sessions()) == before


def test_the_check_still_speaks_first(references_api):  # noqa: F811
    _create(references_api, "prov", {"Марка": "АУД 0,5", "Цвет": "синий"})
    refused = references_api.post(URL, json={"tab": "prov", "fields": {"Марка": "АУД 0.5", "Цвет": "Синий"}})
    assert refused.status_code == 422 and refused.json()["detail"] == "Провод «АУД 0,5» цвета «Синий» уже есть — у каждого цвета марки одна строка"
    assert refused.json()["existing"]["article"] == "АУД 0,5"


def _wire(mark, color="", **fields):
    return TechOperationRecord.create(tab=TechOperationTab.WIRE, display_text=mark, search_text="", source_sheet="", sort_key=mark,
                                      fields={"Марка": mark, "Цвет": color, **fields}, edited_in_erp=True)


def test_a_script_that_writes_rows_itself_is_refused_too(sessions):  # noqa: F811
    first, second = plant(sessions, _wire("АУД 0,5", "синий")), plant(sessions, _wire("АУД 0,5", "белый"), archived="дубль")
    for twin in (_wire("ауд 0.5", "СИНИЙ"), _wire("АУД-0,5", "Белый")):  # an archived row has its colour too
        with pytest.raises(IntegrityError):
            plant(sessions, twin)
    with sessions() as session, pytest.raises(IntegrityError):
        row = session.get(WireRecordRow, second.id)
        row.fields = {**row.fields, "Цвет": "синий"}
        session.commit()
    with sessions() as session:  # any other cell — the keys stay
        row = session.get(WireRecordRow, first.id)
        row.fields = {**row.fields, "Поставщик": "Паритет"}
        session.commit()
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow, pytest.raises(WireTwinError, match="«АУД 0.5» цвета «синий» уже есть"):  # noqa: F811
        uow.tech_operations.save(_wire("АУД 0.5", "синий"))
    assert _checked(sessions) == 2


def test_a_wire_without_a_mark_is_refused_in_words(sessions):  # noqa: F811
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow, pytest.raises(ReferenceValidationError, match="^Марка: заполните"):  # noqa: F811
        uow.tech_operations.save(_wire(" - ", "синий"))
    assert _checked(sessions) == 0


def test_two_colours_change_places_in_one_transaction_row_by_row(sessions):  # noqa: F811
    from dataclasses import replace
    blue, white = plant(sessions, _wire("АУД 0,5", "синий")), plant(sessions, _wire("АУД 0,5", "белый"))
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:  # noqa: F811
        for record, color in ((blue, "серый"), (white, "синий")):  # each takes a colour already left
            uow.tech_operations.save(replace(record, fields={**record.fields, "Цвет": color}))
        uow.tech_operations.save(_wire("АУД 0,5", "белый"))
        uow.commit()
    assert {(fields["Цвет"], color) for fields, _mark, color in _stored(sessions).values()} == {("серый", "серый"), ("синий", "синий"), ("белый", "белый")}


def test_a_very_long_mark_has_a_key_of_its_own(references_api):  # noqa: F811
    long = "АУД " + "9" * 500
    _create(references_api, "prov", {"Марка": long, "Цвет": "б" * 500})
    _create(references_api, "prov", {"Марка": long + "1", "Цвет": "б" * 500})
    assert references_api.post(URL, json={"tab": "prov", "fields": {"Марка": long.lower(), "Цвет": "Б" * 500}}).status_code == 422
    assert _checked(_sessions()) == 2


def test_a_preview_keeps_its_rows_outside_the_unique_and_writes_nothing(references_api):  # noqa: F811
    _create(references_api, "prov", {"Марка": "АУД 0,5", "Цвет": "синий"})
    before = _stored(_sessions())
    rows = [{"fields": {"Марка": "АУД 0,5", "Цвет": color, "Вид кабеля": "wire", "Стандарт": "ТУ 7"}} for color in ("белый", "Синий", "красный")]
    preview = references_api.post("/api/references/import/prov", params={"dry_run": 1}, json={"rows": rows}).json()
    assert len(preview["created"]) == 2 and preview["refused"] == [] and _stored(_sessions()) == before
    with SqlAlchemyReferencesUnitOfWork(_sessions()) as uow:  # noqa: F811
        uow.tech_operations.locking = False
        uow.tech_operations.save(record := _wire("АУД 0,75", "белый"))
        assert uow.session.scalar(select(WireRecordRow.color_key).where(WireRecordRow.id == record.id)) == f"белый#{record.id}"
    loaded = references_api.post("/api/references/import/prov", params={"dry_run": 0}, json={"rows": rows}).json()
    assert loaded["created"] == preview["created"] and _checked(_sessions()) == 3


# --- the mirror ---

def test_the_bundled_mirror_loads_twice_and_has_no_pair(uow):  # noqa: F811
    for _time in range(2):
        load_mirror(default_source(), uow, dry_run=False, now=NOW)
        assert _checked(uow.session_factory) == 213


def _sheet(*rows):
    return "\n".join("\t".join(row) for row in [HEADER, *([mark, "монтажный", *[""] * (len(HEADER) - 2)] for mark in rows)]) + "\n"


@pytest.mark.parametrize("archived", [None, "дубль"])
def test_a_mirror_line_whose_wire_the_erp_has_is_passed_over_and_the_rest_loads(tmp_path, uow, archived):  # noqa: F811
    own = plant(uow.session_factory, _wire("НВ-4 0.20", Поставщик="Паритет"), archived=archived)
    result = load_mirror(_mirror(tmp_path / "a", prov=_sheet("НВ-4 0,20", "НВ-4 0,35")), uow, dry_run=False, now=NOW)
    rows = _stored(uow.session_factory)
    assert sorted(fields["Марка"] for fields, *_keys in rows.values()) == ["НВ-4 0,35", "НВ-4 0.20"] and rows[own.id][0]["Поставщик"] == "Паритет"
    assert result.skipped_edited["prov"] == 1
    load_mirror(_mirror(tmp_path / "b", prov=_sheet("НВ-4 0,20", "НВ-4 0,35")), uow, dry_run=False, now=NOW)
    assert _checked(uow.session_factory) == 2


@pytest.mark.parametrize(("lines", "said"), [
    (("НВ-4 0,20", "НВ-4 0,35", "НВ-4 0.20"), "две строки одной марки и цвета — строка 2: «НВ-4 0,20» и строка 4: «НВ-4 0.20» без цвета"),
    (("НВ-4 0,20", "-", "НВ-4 0,35", " – - ", "--"), "нет марки — строка 3: «-»; строка 6: «--»"),  # a dash of a text («–») is a sign, not a hyphen
    (("НВ-4 0,20", "", ""), "две строки одной марки и цвета — строка 3: марка пустая, «монтажный» и строка 4: марка пустая, «монтажный» без цвета"),
])
def test_a_bad_line_of_the_mirror_stops_the_reload_named_by_its_row_and_nothing_is_lost(tmp_path, uow, lines, said):  # noqa: F811
    load_mirror(_mirror(tmp_path / "a", prov=_sheet("НВ-4 0,20", "НВ-4 0,35")), uow, dry_run=False, now=NOW)
    before = _stored(uow.session_factory)
    with pytest.raises(MirrorLoadError) as stopped:
        load_mirror(_mirror(tmp_path / "b", prov=_sheet(*lines)), uow, dry_run=False, now=NOW)
    assert str(stopped.value) == f"В таблице проводов {said}. Исправьте таблицу — ничего не загружено"
    assert _stored(uow.session_factory) == before


def test_one_line_with_an_empty_mark_loads_as_before(tmp_path, uow):  # noqa: F811
    """Its first filled cell is its name, as every reader of the base takes it (`cable_mark`)."""
    load_mirror(_mirror(tmp_path, prov=_sheet("НВ-4 0,20", "")), uow, dry_run=False, now=NOW)
    assert sorted(mark for _fields, mark, _color in _stored(uow.session_factory).values()) == ["монтажный", "нв40.20"]


# --- the file of the база проводов ---

def _wires_file(*sizes, colors=None):
    sourced = lambda value: None if value is None else {"value": value, "source": "т"}  # noqa: E731
    return deepcopy({"version": 1, "gauges": [], "series": [{
        "key": "МГТФ", "aliases": [], "standard": None, "conductor_material": None, "insulation_material": None, "voltage_v": sourced(250),
        "temp_min_c": None, "temp_max_c": None, "colors": sourced(colors),
        "sizes": [{"mark": mark, "awg": awg, "section_mm2": section, "strands": None, "conductor_dia_mm": None, "insulation_thickness_mm": None,
                   "outer_dia_mm": None} for mark, awg, section in sizes]}]})


def _colours(factory):
    return sorted((fields["Марка"], fields.get("Цвет", "")) for fields, *_keys in _stored(factory).values())


@pytest.mark.parametrize("dry_run", [True, False])
def test_a_colour_another_spelling_of_the_mark_has_is_not_added_twice(uow, dry_run):  # noqa: F811
    """`_color_rows` keyed the rows by the mark as written: «МГТФ 0,5» белый and «МГТФ 0.5» синий each got the colour of the other."""
    _seed_gauges(uow)
    for mark, color in (("МГТФ 0,5", "белый"), ("МГТФ 0.5", "синий")):
        plant(uow.session_factory, _wire(mark, color, **{"Сечение, мм2": "0,5", "Тип": "монтажный"}))
    report = import_hookups(uow, _wires_file(("МГТФ 0,5", "20", 0.5), colors=["белый", "синий", "красный"]), ACTOR, NOW, dry_run=dry_run)
    assert report.refused == []
    assert _colours(uow.session_factory) == sorted([("МГТФ 0,5", "белый"), ("МГТФ 0.5", "синий"), *([] if dry_run else [("МГТФ 0,5", "красный")])])
    assert _checked(uow.session_factory) == (2 if dry_run else 3)


def test_a_size_the_base_has_under_another_spelling_is_refused_and_the_rest_loads(uow):  # noqa: F811
    """The file looks a wire up by series and size: the row says another section, so «МГТФ 0,5» was a new row beside «МГТФ 0.5»."""
    gauges = _seed_gauges(uow)
    plant(uow.session_factory, _wire("МГТФ 0.5"))
    with uow:
        other = next(gauge for gauge in uow.cable_structure.gauges() if gauge.awg == "22")
        uow.cable_structure.save_hookup(HookupWire.create(mark="МГТФ 0.5", series="МГТФ", gauge_id=other.id), NOW)
        uow.commit()
    report = import_hookups(uow, _wires_file(("МГТФ 0,5", "20", 0.5), ("МГТФ 0,05", "30", 0.05)), ACTOR, NOW)
    assert report.created == ["МГТФ 0,05"] and report.refused == [{"key": "МГТФ 0,5", "reason": "в «Монтажных проводах» есть «МГТФ 0.5» — та же марка в другом написании, вторую не создаю"}], gauges
    assert _colours(uow.session_factory) == [("МГТФ 0,05", ""), ("МГТФ 0.5", "")] and _checked(uow.session_factory) == 2


def test_an_old_answer_of_a_wire_has_no_new_cells(references_api):  # noqa: F811
    """The keys are the base's own: neither the list nor the file shows them."""
    record = _create(references_api, "prov", {"Марка": "АУД 0,5", "Цвет": "синий"})
    assert "mark_twin_key" not in json.dumps(record) and "mark_twin_key" not in references_api.get(URL, params={"tab": "prov"}).text
