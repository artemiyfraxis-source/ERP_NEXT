"""«Скачать для правки» / «Загрузить исправленную» (owner 14.10.2026: «во всех базах данных должна быть возможность
скачать таблицу и вставить исправленную»): the downloaded file loads back with no change; an edited cell is previewed
(field, before → after) without a write and applied with the edit form's audit; a row without an ID is created; an
unknown ID, a record changed after the download (conflict) and a row the validators refuse are reported and skipped
while the other rows apply; a viewer downloads but does not load."""

import base64
import io
import zipfile
from datetime import datetime
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import app
from app.modules.references.roundtrip import CONFLICT_REASON, NOT_FOUND_REASON
from app.modules.references.xlsx_file import Sheet, read_xlsx, write_xlsx
from app.shared import bulk_import
from app.shared.bulk_import import ImportRateLimiter
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import AuditEventRow
from tests.factories import Actor
from tests.references.test_api import references_api  # noqa: F401  (fixture)

PROV = [
    {"Марка": "МГТФ 0,2", "Тип провода": "монтажный", "Сечение, мм2": "0,2", "Цвет": "белый"},
    {"Марка": "МГШВ 0,5", "Тип провода": "монтажный", "Сечение, мм2": "0,5", "Цвет": "красный"},
]


@pytest.fixture(autouse=True)
def fresh_limiter(monkeypatch):
    monkeypatch.setattr(bulk_import, "RATE_LIMITER", ImportRateLimiter())


def _seed(client: TestClient) -> list[dict]:
    response = client.put("/api/references/tech-operations/snapshot", json={
        "schema_version": 14,
        "records": [{"tab": "prov", "display_text": row["Марка"], "source_sheet": "БД.ПРОВ", "fields": row}
                    for row in PROV],
    })
    assert response.status_code == 200, response.text
    return client.get("/api/references/tech-operations", params={"tab": "prov", "family": "true"}).json()["records"]


def _download(client: TestClient, table: str = "prov", titles: dict | None = None, kind: str = "") -> bytes:
    response = client.post(f"/api/references/import/{table}/file/export", json={"titles": titles or {}, "kind": kind})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["content_type"].startswith("application/vnd.openxmlformats") and body["file_name"].endswith(".xlsx")
    return base64.b64decode(body["content_base64"])


def _rows(content: bytes) -> list[list[str]]:
    main = read_xlsx(content)[0]
    return [["" if cell is None else str(cell) for cell in row] for row in main.rows]


def _edited(content: bytes, edit) -> bytes:
    """The file as a user saves it again: the same sheets, the main one changed by `edit(rows)`."""
    main, service = read_xlsx(content)
    rows = [["" if cell is None else cell for cell in row] for row in main.rows]
    edit(rows)
    rows = [[cell if isinstance(cell, str) else _number(cell) for cell in row] for row in rows]
    return write_xlsx([Sheet(main.name, rows, hidden_columns={1}),
                       Sheet(service.name, [[str(cell or "") for cell in row] for row in service.rows], hidden=True)])


def _number(value) -> str:
    return str(value)


def _upload(client: TestClient, content: bytes, *, dry_run: int, table: str = "prov"):
    return client.post(f"/api/references/import/{table}/file", params={"dry_run": dry_run},
                       json={"file_name": "правка.xlsx", "content_base64": base64.b64encode(content).decode()})


def _column(rows: list[list[str]], title: str) -> int:
    return rows[0].index(title)


def _audit(event_type: str) -> list[AuditEventRow]:
    sessions = app.state.references_uow_factory().session_factory
    with sessions() as session:
        return session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == event_type)).all()


def _prov(client: TestClient) -> dict[str, dict]:
    records = client.get("/api/references/tech-operations", params={"tab": "prov", "family": "true"}).json()["records"]
    return {record["id"]: record["fields"] for record in records}


@pytest.mark.parametrize("canonical", [False, True], ids=["legacy-name", "both-aliases"])
def test_equipment_export_has_one_name_and_edit_updates_legacy_aliases(references_api, canonical):
    fields = {"Тип": "Оборудование", "Наменование": "Станок", "Инв. номер": "ОБ.901"}
    if canonical:
        fields["Наименование"] = "Станок"
    created = references_api.post("/api/references/tech-operations", json={"tab": "ob", "fields": fields})
    assert created.status_code == 201, created.text
    content = _download(references_api, "ob")
    rows = _rows(content)
    assert "Наменование" not in rows[0]
    assert rows[1][_column(rows, "Наименование")] == "Станок"
    unchanged = _upload(references_api, content, dry_run=0, table="ob").json()
    assert unchanged["unchanged"] == 1 and not unchanged["errors"], unchanged
    changed = _edited(content, lambda data: data[1].__setitem__(_column(data, "Наименование"), "Станок новый"))
    result = _upload(references_api, changed, dry_run=0, table="ob").json()
    assert len(result["updated"]) == 1 and not result["errors"], result
    saved = references_api.get("/api/references/tech-operations?tab=ob").json()["records"][0]
    assert saved["id"] == created.json()["id"]
    assert saved["fields"]["Наименование"] == saved["fields"]["Наменование"] == "Станок новый"


def test_the_downloaded_file_carries_id_version_every_field_and_the_screen_titles(references_api):
    records = _seed(references_api)
    rows = _rows(_download(references_api, titles={"Цвет": "Цвет изоляции"}))

    assert rows[0][:2] == ["ID записи", "Версия"]
    assert "Марка" in rows[0] and "Цвет изоляции" in rows[0]
    assert "Стандарт" in rows[0]  # every column of the base («prov» — монтажные провода), not just the visible ones
    assert sorted(row[0] for row in rows[1:]) == sorted(record["id"] for record in records)
    assert all(len(row[1]) == 12 for row in rows[1:])
    service = read_xlsx(_download(references_api))[1]
    assert service.name == "Поля" and service.hidden


def test_an_unchanged_file_loads_back_with_no_change(references_api):
    _seed(references_api)
    before = _prov(references_api)
    content = _download(references_api)

    preview = _upload(references_api, content, dry_run=1).json()
    applied = _upload(references_api, content, dry_run=0).json()

    assert preview["unchanged"] == 2 and not preview["updated"] and not preview["created"]
    assert not (preview["errors"] or preview["conflicts"] or preview["not_found"])
    assert applied["applied"] is False and applied["unchanged"] == 2
    assert _prov(references_api) == before
    assert _audit("references.tech_record_edited") == []


def test_a_changed_cell_is_previewed_without_a_write_then_applied_and_audited(references_api):
    records = _seed(references_api)
    target = next(record for record in records if record["fields"]["Марка"] == "МГТФ 0,2")
    content = _download(references_api)

    def edit(rows):
        colors = rows[0].index("Цвет")
        row = next(row for row in rows if row[0] == target["id"])
        row[colors] = "синий"

    edited = _edited(content, edit)
    preview = _upload(references_api, edited, dry_run=1)
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["dry_run"] is True and body["applied"] is False
    assert body["updated"] == [{"row": body["updated"][0]["row"], "id": target["id"], "title": "МГТФ 0,2",
                                "changes": [{"field": "Цвет", "title": "Цвет", "old": "белый", "new": "синий"}]}]
    assert body["unchanged"] == 1
    assert _prov(references_api)[target["id"]]["Цвет"] == "белый"  # the dry run wrote nothing
    assert _audit("references.tech_record_edited") == []

    applied = _upload(references_api, edited, dry_run=0).json()

    assert applied["applied"] is True and len(applied["updated"]) == 1
    assert _prov(references_api)[target["id"]]["Цвет"] == "синий"
    [event] = _audit("references.tech_record_edited")
    assert event.details["record_id"] == target["id"] and event.details["fields"] == ["Цвет"]
    assert event.details["via"] == "file"


def test_a_row_without_id_is_created_and_a_missing_row_is_left_alone(references_api):
    records = _seed(references_api)
    content = _download(references_api)

    def edit(rows):
        width = len(rows[0])
        new = [""] * width
        new[rows[0].index("Марка")] = "ПВАМ 0,75"
        new[rows[0].index("Цвет")] = "чёрный"
        rows.append(new)
        del rows[1]  # a row taken out of the file: «не трогать», never a delete

    applied = _upload(references_api, _edited(content, edit), dry_run=0).json()
    after = _prov(references_api)

    assert [item["title"] for item in applied["created"]] == ["ПВАМ 0,75"]
    assert len(after) == 3 and all(record["id"] in after for record in records)
    created = next(fields for fields in after.values() if fields.get("Марка") == "ПВАМ 0,75")
    assert created["Цвет"] == "чёрный"
    [event] = _audit("references.tech_record_created")
    assert event.details["via"] == "file"


def test_unknown_id_conflict_and_a_refused_row_are_reported_while_the_rest_applies(references_api):
    records = _seed(references_api)
    first = next(record for record in records if record["fields"]["Марка"] == "МГТФ 0,2")
    second = next(record for record in records if record["fields"]["Марка"] == "МГШВ 0,5")
    content = _download(references_api)
    # someone edits the first record after the download
    assert references_api.patch(f"/api/references/tech-operations/{first['id']}", json={
        "edits": [{"field": "Тип провода", "old": "монтажный", "value": "силовой"}]}).status_code == 200

    def edit(rows):
        colors = rows[0].index("Цвет")
        kind = rows[0].index("Тип провода")
        for row in rows[1:]:
            if row[0] == first["id"]:
                row[colors] = "зелёный"  # a conflict: skipped, the newer edit stays
            if row[0] == second["id"]:
                row[colors] = "жёлтый"  # applies
        bad = list(rows[1])
        bad[0] = str(UUID(int=7))
        rows.append(bad)  # an ID the base never had
        formula = [""] * len(rows[0])
        formula[rows[0].index("Марка")] = "=A1"  # the validators refuse it, only this row
        formula[kind] = "монтажный"
        rows.append(formula)

    body = _upload(references_api, _edited(content, edit), dry_run=0).json()
    after = _prov(references_api)

    assert [item["id"] for item in body["conflicts"]] == [first["id"]]
    assert body["conflicts"][0]["reason"] == CONFLICT_REASON
    assert [item["id"] for item in body["not_found"]] == [str(UUID(int=7))]
    assert body["not_found"][0]["reason"] == NOT_FOUND_REASON
    assert len(body["errors"]) == 1 and "Формулы" in body["errors"][0]["reason"]
    assert [item["id"] for item in body["updated"]] == [second["id"]]
    assert after[first["id"]]["Цвет"] == "белый" and after[first["id"]]["Тип провода"] == "силовой"
    assert after[second["id"]]["Цвет"] == "жёлтый"
    assert len(after) == 2


def test_a_row_refused_after_its_write_leaves_nothing_behind(references_api, monkeypatch):
    """The savepoint: a validator that fails after the row was saved undoes that row only."""
    from app.modules.references import roundtrip

    records = _seed(references_api)
    content = _download(references_api)
    original = roundtrip._TechTable.update

    def failing(self, uow, item, changes, actor, now):
        original(self, uow, item, changes, actor, now)
        if item.values.get("Марка") == "МГТФ 0,2":
            raise roundtrip.ReferenceValidationError("проверка после записи")

    monkeypatch.setattr(roundtrip._TechTable, "update", failing)

    def edit(rows):
        colors = rows[0].index("Цвет")
        for row in rows[1:]:
            row[colors] = "оранжевый"

    body = _upload(references_api, _edited(content, edit), dry_run=0).json()
    after = _prov(references_api)

    assert len(body["errors"]) == 1 and len(body["updated"]) == 1
    by_mark = {fields["Марка"]: fields for fields in after.values()}
    assert by_mark["МГТФ 0,2"]["Цвет"] == "белый" and by_mark["МГШВ 0,5"]["Цвет"] == "оранжевый"
    assert len(_audit("references.tech_record_edited")) == 1
    assert {record["id"] for record in records} == set(after)


def test_a_number_excel_stored_as_a_number_keeps_the_comma_of_the_base(references_api):
    records = _seed(references_api)
    target = next(record for record in records if record["fields"]["Марка"] == "МГТФ 0,2")
    content = _download(references_api)
    main, service = read_xlsx(content)
    rows = [["" if cell is None else str(cell) for cell in row] for row in main.rows]
    section = rows[0].index("Сечение, мм2")
    number_row = next(index for index, row in enumerate(rows) if row[0] == target["id"])
    # Excel: the cell retyped as a number → <c><v>0.35</v></c>
    edited = _with_number(write_xlsx([Sheet(main.name, rows, hidden_columns={1}),
                                      Sheet(service.name, [[str(c or "") for c in r] for r in service.rows],
                                            hidden=True)]), number_row, section, "0.35")

    body = _upload(references_api, edited, dry_run=1).json()

    assert body["updated"][0]["changes"] == [{"field": "Сечение, мм2", "title": "Сечение, мм2", "old": "0,2",
                                              "new": "0,35"}]


def _with_number(content: bytes, row_index: int, column: int, value: str) -> bytes:
    from app.modules.references.xlsx_file import column_letter
    ref = f"{column_letter(column)}{row_index + 1}"
    source = zipfile.ZipFile(io.BytesIO(content))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as target:
        for item in source.infolist():
            data = source.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                text = data.decode()
                start = text.index(f'<c r="{ref}"')
                end = text.index("</c>", start) + len("</c>")
                text = text[:start] + f'<c r="{ref}"><v>{value}</v></c>' + text[end:]
                data = text.encode()
            target.writestr(item, data)
    return out.getvalue()


def test_a_file_resaved_with_shared_strings_reads_back():
    shared = ('<?xml version="1.0"?><sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
              '<si><t>ID записи</t></si><si><r><t>Мар</t></r><r><t>ка</t></r></si></sst>')
    sheet = ('<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
             '<sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="C1" t="s"><v>1</v></c></row>'
             '<row r="3"><c r="C3"><v>12</v></c><c r="D3" t="b"><v>1</v></c></row></sheetData></worksheet>')
    workbook = ('<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
                '<sheet name="Лист" sheetId="1" r:id="rId1"/></sheets></workbook>')
    rels = ('<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="worksheet" Target="/xl/worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="sharedStrings" Target="sharedStrings.xml"/></Relationships>')
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("xl/workbook.xml", workbook)
        archive.writestr("xl/_rels/workbook.xml.rels", rels)
        archive.writestr("xl/sharedStrings.xml", shared)
        archive.writestr("xl/worksheets/sheet1.xml", sheet)

    [sheet_read] = read_xlsx(buffer.getvalue())

    assert sheet_read.rows == [["ID записи", None, "Марка"], [], [None, None, 12.0, True]]


def test_not_an_xlsx_or_a_file_of_another_table_is_refused_whole(references_api):
    _seed(references_api)
    garbage = _upload(references_api, b"not a zip", dry_run=1)
    other = _upload(references_api, _download(references_api, "wire-gauges"), dry_run=1)

    assert garbage.status_code == 422 and "xlsx" in garbage.json()["detail"]
    assert other.status_code == 422 and "другой таблицы" in other.json()["detail"]


def test_size_rows_and_maps_go_through_their_own_saves(references_api):
    assert references_api.post("/api/references/wire-gauges", json={"awg": "20", "section_mm2": "0,5"}).status_code == 201
    content = _download(references_api, "wire-gauges")
    rows = _rows(content)
    assert rows[0] == ["ID записи", "Версия", "AWG", "Сечение, мм²", "Ø жилы, мм"]

    def edit(rows):
        rows[1][rows[0].index("Ø жилы, мм")] = "0,81"
        rows.append(["", "", "22", "0,35", ""])

    body = _upload(references_api, _edited(content, edit), dry_run=0, table="wire-gauges").json()
    gauges = references_api.get("/api/references/cables").json()["gauges"]

    assert len(body["updated"]) == 1 and len(body["created"]) == 1 and not body["errors"]
    assert sorted((gauge["awg"], gauge["conductor_d_mm"]) for gauge in gauges) == [("20", 0.81), ("22", None)]
    assert all(event.details.get("via") == "file" for event in _audit("references.wire_gauge_saved")[1:])

    countries = _download(references_api, "countries")

    def edit_map(rows):
        rows.append(["", "", "Акме Коннект", "Россия"])

    applied = _upload(references_api, _edited(countries, edit_map), dry_run=0, table="countries").json()
    shown = references_api.get("/api/references/maps").json()["countries"]

    assert [item["title"] for item in applied["created"]] == ["Акме Коннект"]
    assert {"key": "Акме Коннект", "value": "Россия"} in shown


def test_terminal_columns_under_the_screen_titles_read_back_even_when_moved(references_api):
    assert references_api.put("/api/references/tech-operations/snapshot", json={"schema_version": 14, "records": [{
        "tab": "ter", "display_text": "JST | ZH", "source_sheet": "БД.ТЕР",
        "fields": {"terManufacturer": "JST", "terArticle": "ZHR-5", "terStep": "1,5"}}]}).status_code == 200
    content = _download(references_api, "ter", titles={"terArticle": "Артикул контакта", "terStep": "Шаг",
                                                       "terManufacturer": "Производитель"})
    main, service = read_xlsx(content)
    rows = [["" if cell is None else str(cell) for cell in row] for row in main.rows]
    assert rows[0][2:] == ["Производитель", "Артикул контакта", "Шаг"]
    rows = [[row[0], row[1], row[4], row[3], row[2]] for row in rows]  # the user moved the columns
    rows[1][2] = "1,6"
    edited = write_xlsx([Sheet(main.name, rows), Sheet(service.name, [[str(c or "") for c in r] for r in service.rows],
                                                       hidden=True)])

    body = _upload(references_api, edited, dry_run=0, table="ter").json()
    [record] = references_api.get("/api/references/tech-operations", params={"tab": "ter"}).json()["records"]

    assert body["updated"][0]["changes"] == [{"field": "terStep", "title": "Шаг", "old": "1,5", "new": "1,6"}]
    assert record["fields"]["terStep"] == "1,6"


@pytest.mark.parametrize("table, maker, series, articles", [
    ("lug", "КВТ", "НВИ 1.5", ("НВИ 1.5-3", "НВИ 1.5-4")),
    ("ter", "JST", "GH", ("SSHL-002T-P0.2", "SSHL-003T-P0.2")),
])
def test_the_preview_names_a_lug_or_a_contact_by_its_article(references_api, table, maker, series, articles):  # noqa: F811
    """REF-W26: the sizes of one series share «maker | series | series»; the preview names the row that changed."""
    response = references_api.put("/api/references/tech-operations/snapshot", json={
        "schema_version": 14,
        "records": [{"tab": table, "display_text": f"{maker} | {series} | {series}", "source_sheet": "БД.ТЕР",
                     "fields": {"Производитель": maker, "Series": series, "Артикул контакта (REEL)": article,
                                "Материал контакта": "медь"}}
                    for article in articles],
    })
    assert response.status_code == 200, response.text

    changed = []

    def change(rows):
        changed[:] = [rows[1][_column(rows, "Артикул контакта (REEL)")]]
        rows[1][_column(rows, "Материал контакта")] = "латунь"

    for dry_run in (1, 0):
        report = _upload(references_api, _edited(_download(references_api, table), change), dry_run=dry_run, table=table).json()
        assert changed[0] in articles and [row["title"] for row in report["updated"]] == changed, report


def test_a_file_with_the_sheets_old_unit_header_still_reads_back(references_api):  # noqa: F811
    """REF-W21 is words on the screen: a file whose header says «мм2» loads as before, the field keeps its key."""
    _seed(references_api)
    content = _download(references_api, titles={"Сечение, мм2": "Сечение, мм2"})
    report = _upload(references_api, content, dry_run=1).json()
    assert report["ignored_columns"] == [] and report["updated"] == []
    assert {"field": "Сечение, мм2", "title": "Сечение, мм2"} in report["columns"]


def test_a_viewer_downloads_but_does_not_load_and_maps_stay_the_buyers(references_api):
    _seed(references_api)
    content = _download(references_api)
    viewer = Actor(id=UUID("10000000-0000-0000-0000-000000000002"), name="Мастер", department="Цех")
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=viewer, email="master@example.test", roles=frozenset({"foreman"}), permissions={"erpref": "view"})
    assert references_api.post("/api/references/import/prov/file/export", json={}).status_code == 200
    assert _upload(references_api, content, dry_run=1).status_code == 403

    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=viewer, email="master@example.test", roles=frozenset({"tech_lead"}), permissions={"erpref": "edit"})
    countries = _download(references_api, "countries")
    assert _upload(references_api, countries, dry_run=1, table="countries").status_code == 403
    assert _upload(references_api, content, dry_run=1).status_code == 200


# ── Coax cable D1–D3 and the structure of hook-up wires (owner 14.10) ───────────────────────────────────────────────


def _seed_cables(client: TestClient) -> dict[str, dict]:
    """A coax cable with a D row, a coax cable without one and a hook-up wire with a size row; marks → records."""
    assert client.put("/api/references/tech-operations/snapshot", json={"schema_version": 14, "records": [
        {"tab": "prov", "display_text": mark, "source_sheet": "БД.ПРОВ", "fields": fields} for mark, fields in [
            ("RG316", {"Марка": "RG316", "Тип провода": "коаксиальный", "Число жил": "1", "Наружный диаметр, мм": "2,5"}),
            ("RG174", {"Марка": "RG174", "Тип провода": "коаксиальный", "Число жил": "1", "Наружный диаметр, мм": "2,8"}),
            ("UL1061 28AWG", {"Марка": "UL1061 28AWG", "Тип провода": "монтажный", "Сечение, мм2": "0,08", "AWG": "28",
                              "Число жил": "1", "Изоляция": "ПВХ", "Наружный диаметр, мм": "0,89"}),
        ]
    ] + [{"tab": "kab_coax", "display_text": "RG316", "source_sheet": "СПР.КАБ",
          "fields": {"Кабель": "RG316", "D1": "0,5", "D2": "1,48", "D3": "1,95"}}]}).status_code == 200
    gauge = client.post("/api/references/wire-gauges", json={"awg": "28", "section_mm2": "0,08"}).json()
    records = {record["fields"]["Марка"]: record for record in
               client.get("/api/references/tech-operations", params={"tab": "prov", "family": "true"}).json()["records"]}
    response = client.put(f"/api/references/cables/{records['UL1061 28AWG']['id']}/hookup", json={
        "series": "UL1061", "gauge_id": gauge["id"], "insulation": "ПВХ", "outer_d_mm": "0,89", "voltage_v": "",
        "temp_min_c": "", "temp_max_c": "", "conductor_material": "медь луженая", "insulation_thickness_mm": "0,2"})
    assert response.status_code == 200, response.text
    return records


def _cable(client: TestClient, mark: str) -> dict:
    return next(item for item in client.get("/api/references/cables").json()["rows"] if item["cable"] == mark)


def _hookup(client: TestClient, mark: str) -> dict:
    return _cable(client, mark)["hookup"]


def _dia(client: TestClient, mark: str) -> dict:
    return _cable(client, mark)["dia"]


def test_the_coax_cable_list_carries_d1_d3_and_only_that_list(references_api):
    _seed_cables(references_api)
    coax = _rows(_download(references_api, kind="coax"))
    wires = _rows(_download(references_api, kind="wire"))
    everything = _rows(_download(references_api))

    assert coax[0][-3:] == ["D1 жила, мм", "D2 диэлектрик, мм", "D3 оплётка, мм"]
    by_mark = {row[coax[0].index("Марка")]: row for row in coax[1:]}
    assert by_mark["RG316"][-3:] == ["0,5", "1,48", "1,95"] and by_mark["RG174"][-3:] == ["", "", ""]
    assert "D1 жила, мм" not in wires[0] and "D1 жила, мм" not in everything[0]
    assert wires[0][-3:] == ["Серия", "Материал жилы (серия)", "Толщина изоляции, мм"]
    [wire] = wires[1:]
    assert wire[-3:] == ["UL1061", "медь луженая", "0,2"]


def test_an_untouched_cable_file_is_a_no_op(references_api):
    _seed_cables(references_api)
    for kind in ("coax", "wire"):
        content = _download(references_api, kind=kind)
        for dry_run in (1, 0):
            body = _upload(references_api, content, dry_run=dry_run).json()
            assert not (body["updated"] or body["created"] or body["errors"] or body["conflicts"]), body
            assert body["unchanged"] >= 1
    assert _audit("references.tech_record_edited") == []
    assert _dia(references_api, "RG316")["D2"] == "1,48"


def test_an_edited_d_value_is_applied_through_the_cable_save_and_audited(references_api):
    records = _seed_cables(references_api)
    content = _download(references_api, kind="coax")

    def edit(rows):
        next(row for row in rows if row[0] == records["RG316"]["id"])[_column(rows, "D2 диэлектрик, мм")] = "1,5"
        next(row for row in rows if row[0] == records["RG174"]["id"])[_column(rows, "D1 жила, мм")] = "0,48"

    edited = _edited(content, edit)
    preview = _upload(references_api, edited, dry_run=1).json()
    assert sorted(change["field"] for item in preview["updated"] for change in item["changes"]) == ["D1", "D2"]
    assert _dia(references_api, "RG316")["D2"] == "1,48"  # the dry run wrote nothing

    body = _upload(references_api, edited, dry_run=0).json()

    assert body["applied"] is True and not body["errors"]
    assert {k: v for k, v in _dia(references_api, "RG316").items() if k in ("D1", "D2", "D3")} == {"D1": "0,5", "D2": "1,5", "D3": "1,95"}
    assert _dia(references_api, "RG174")["D1"] == "0,48"  # a cable without a D row gets one
    events = [event for event in _audit("references.tech_record_edited") + _audit("references.tech_record_created")
              if event.details["tab"] == "kab_coax"]
    assert len(events) == 2 and all(event.details["via"] == "file" for event in events)
    again = _upload(references_api, _download(references_api, kind="coax"), dry_run=0).json()
    assert not again["updated"] and not again["errors"]


def test_a_bad_d_value_is_refused_for_its_row_only(references_api):
    records = _seed_cables(references_api)
    content = _download(references_api, kind="coax")

    def edit(rows):
        next(row for row in rows if row[0] == records["RG316"]["id"])[_column(rows, "D1 жила, мм")] = "много"
        next(row for row in rows if row[0] == records["RG174"]["id"])[_column(rows, "D3 оплётка, мм")] = "2,9"

    body = _upload(references_api, _edited(content, edit), dry_run=0).json()

    assert [item["id"] for item in body["errors"]] == [records["RG316"]["id"]] and "число" in body["errors"][0]["reason"]
    assert [item["id"] for item in body["updated"]] == [records["RG174"]["id"]]
    assert _dia(references_api, "RG316")["D1"] == "0,5" and _dia(references_api, "RG174")["D3"] == "2,9"


def test_edited_wire_structure_is_applied_through_the_wire_save(references_api):
    records = _seed_cables(references_api)
    content = _download(references_api, kind="wire")

    def edit(rows):
        row = rows[1]
        row[_column(rows, "Серия")] = "UL1007"
        row[_column(rows, "Материал жилы (серия)")] = "медь"
        row[_column(rows, "Толщина изоляции, мм")] = "0,25"

    body = _upload(references_api, _edited(content, edit), dry_run=0).json()

    assert body["applied"] is True and not body["errors"]
    assert sorted(change["field"] for change in body["updated"][0]["changes"]) == [
        "hookup_insulation_mm", "hookup_material", "hookup_series"]
    wire = _hookup(references_api, "UL1061 28AWG")
    assert (wire["series"], wire["conductor_material"], wire["insulation_thickness_mm"]) == ("UL1007", "медь", 0.25)
    assert wire["insulation"] == "ПВХ" and wire["outer_d_mm"] == 0.89  # the rest of the structure stays
    event = _audit("references.hookup_wire_saved")[-1]
    assert event.details["via"] == "file" and event.details["record_id"] == records["UL1061 28AWG"]["id"]


def test_a_bad_structure_value_is_refused_and_nothing_is_left(references_api):
    _seed_cables(references_api)
    content = _download(references_api, kind="wire")

    def edit(rows):
        rows[1][_column(rows, "Серия")] = "UL1007"
        rows[1][_column(rows, "Толщина изоляции, мм")] = "минус"

    body = _upload(references_api, _edited(content, edit), dry_run=0).json()

    assert len(body["errors"]) == 1 and not body["updated"]
    wire = _hookup(references_api, "UL1061 28AWG")
    assert wire["series"] == "UL1061" and wire["insulation_thickness_mm"] == 0.2
