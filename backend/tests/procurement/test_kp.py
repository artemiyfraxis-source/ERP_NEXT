import io
import zipfile

import pytest

from app.modules.procurement.kp import (
    KpFileError,
    KpItem,
    extract_kp_items,
    kp_header_columns,
    match_kp_items,
    normalize_name,
    read_kp_grid,
)


def test_header_takes_vat_before_price_so_gross_price_is_not_the_price():
    columns = kp_header_columns(["№", " Наименование  товара ", "Кол-во", "Цена с НДС", "Цена", "НДС"])

    assert (columns.name, columns.qty, columns.vat, columns.price) == (1, 2, 3, 4)


@pytest.mark.parametrize("header", ["Кол-во", "КолВо", "Количество, шт"])
def test_quantity_header_spellings(header):
    assert kp_header_columns(["Наименование", header]).qty == 1


def test_items_start_after_header_found_in_first_eight_rows_and_skip_blank_names():
    grid = [["Коммерческое предложение"], [], ["Наименование", "Кол-во", "Цена", "НДС"],
            [" Разъём ", " 2 ", "10", "22"], ["", "5", "1", "22"], ["Кабель"]]

    assert extract_kp_items(grid) == [KpItem("Разъём", "2", "10", "22"), KpItem("Кабель", "", "", "")]


def test_header_below_row_eight_is_not_found():
    grid = [[""]] * 8 + [["Наименование", "Цена"]]

    with pytest.raises(KpFileError, match="Не нашёл шапку"):
        extract_kp_items(grid)


def test_name_normalization_matches_kp_form():
    assert normalize_name("  Разъём   SMA-F/50 Ом ") == "разъем sma f 50 ом"
    assert normalize_name(None) == ""


def test_matching_exact_then_substring_and_first_line_wins():
    items = [KpItem("Разъем SMA"), KpItem("Кабель РК-50 5м"), KpItem("Болт"), KpItem("SMA")]
    candidates = [("a", ["Разъём SMA", None]), ("b", ["кабель рк 50", "Разъем SMA"])]

    matched, not_found = match_kp_items(items, candidates)

    assert [(key, item.name) for key, item in matched] == [("a", "Разъем SMA"), ("b", "Кабель РК-50 5м"), ("a", "SMA")]
    assert not_found == ["Болт"]


def xlsx(sheet_rows: str, shared: list[str]) -> bytes:
    buffer = io.BytesIO()
    main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "xl/workbook.xml",
            f'<workbook xmlns="{main}" xmlns:r="{rel}"><sheets><sheet name="КП" sheetId="1" r:id="rId7"/></sheets></workbook>',
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId7" Target="worksheets/offer.xml"/></Relationships>',
        )
        items = "".join(f"<si><t>{text}</t></si>" for text in shared)
        archive.writestr("xl/sharedStrings.xml", f'<sst xmlns="{main}">{items}</sst>')
        archive.writestr("xl/worksheets/offer.xml", f'<worksheet xmlns="{main}"><sheetData>{sheet_rows}</sheetData></worksheet>')
    return buffer.getvalue()


def test_xlsx_first_sheet_with_shared_inline_numbers_and_gaps():
    rows = (
        '<row r="2"><c r="B2" t="s"><v>0</v></c><c r="C2" t="s"><v>1</v></c><c r="E2" t="s"><v>2</v></c></row>'
        '<row r="3"><c r="B3" t="inlineStr"><is><t>Разъём</t></is></c><c r="C3"><v>2</v></c>'
        '<c r="E3"><v>12.300000000000001</v></c></row>'
    )

    grid = read_kp_grid("offer.XLSX", xlsx(rows, ["Наименование", "Кол-во", "Цена"]))

    assert grid == [[], ["", "Наименование", "Кол-во", "", "Цена"], ["", "Разъём", "2", "", "12.3"]]
    assert extract_kp_items(grid) == [KpItem("Разъём", "2", "12.3", "")]


def test_csv_in_utf8_with_bom_and_comma_delimiter():
    content = "﻿Наименование,Кол-во,Цена\nРазъём,2,10\n".encode("utf-8")

    assert read_kp_grid("kp.csv", content)[1] == ["Разъём", "2", "10"]


@pytest.mark.parametrize(
    "name,content,message",
    [
        ("kp.xls", b"\xd0\xcf\x11\xe0", "Поддерживаются файлы КП .xlsx и .csv"),
        ("kp.xlsx", b"not a zip", "не читается как .xlsx"),
        ("kp.csv", b"x" * (5 * 1024 * 1024 + 1), "больше 5 МБ"),
    ],
    # A megabyte of "x" as a param id overflows the Windows env var limit (PYTEST_CURRENT_TEST, 32767).
    ids=["xls", "broken-xlsx", "too-large"],
)
def test_unreadable_files_are_refused(name, content, message):
    with pytest.raises(KpFileError, match=message):
        read_kp_grid(name, content)


def lying(content: bytes, name: str, payload: bytes, declared: int) -> bytes:
    """The archive with one more file whose headers say `declared` bytes, whatever is packed in it."""
    buffer = io.BytesIO(content)
    with zipfile.ZipFile(buffer, "a", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name, payload)
    data = bytearray(buffer.getvalue())
    size = len(payload).to_bytes(4, "little")
    for mark, at in ((b"PK\x03\x04", 22), (b"PK\x01\x02", 24)):
        start = data.rfind(mark)
        assert data[start + at:start + at + 4] == size
        data[start + at:start + at + 4] = declared.to_bytes(4, "little")
    return bytes(data)


def bare_archive(name: str = "") -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        if name:
            archive.writestr(name, "x")
    return buffer.getvalue()


def test_a_part_longer_than_it_says_is_not_unpacked_past_its_word():
    from tracemalloc import get_traced_memory, start, stop

    from app.modules.procurement.document_items import read_supplier_document

    for name, part in (("КП.xlsx", "xl/worksheets/sheet1.xml"), ("КП.docx", "word/document.xml")):
        content = lying(bare_archive("[Content_Types].xml"), part, bytes(64 * 1024 * 1024), 1000)
        start()
        found = read_supplier_document(name, content)
        _, peak = get_traced_memory()
        stop()
        assert found.items == () and found.hint and not found.too_large
        assert peak < 8 * 1024 * 1024, "64 МБ of zeros were declared as 1000 bytes"
    with pytest.raises(KpFileError, match="не читается как .xlsx"):
        read_kp_grid("kp.xlsx", lying(bare_archive(), "xl/worksheets/sheet1.xml", bytes(1024 * 1024), 1000))


def test_a_damaged_part_is_an_unreadable_file_not_an_error():
    good = xlsx('<row r="1"><c r="A1"><v>1</v></c></row>', [])
    at = good.index(b"<sheetData>")
    with pytest.raises(KpFileError, match="не читается как .xlsx"):  # the sum of the part (CRC) does not agree
        read_kp_grid("kp.xlsx", good[:at] + b"<sheetDatA>" + good[at + 11:])


def test_a_table_is_as_long_as_what_is_written_in_it():
    row = '<row r="{0}"><c r="A{0}" t="inlineStr"><is><t>{1}</t></is></c></row>'
    first, second = row.format(1, "Наименование"), row.format(3, "Разъём")
    # Excel keeps a formatted row at the very bottom of the sheet: nothing is written there.
    bottom = '<row r="1048576"><c r="A1048576" s="4"/></row><row r="2000000000"/>'
    grid = read_kp_grid("kp.xlsx", xlsx(first + second + bottom, []))
    assert [line for line in grid if line] == [["Наименование"], ["Разъём"]] and grid[:3] == [["Наименование"], [], ["Разъём"]]
    # One line far below the table is a line of it, however far.
    far = read_kp_grid("kp.xlsx", xlsx(first + second + row.format(2_000_000_000, "Клемма"), []))
    assert [item.name for item in extract_kp_items(far)] == ["Разъём", "Клемма"] and len(far) <= 50_001
    for rows, message in (
        ("".join(row.format(n, "x") for n in range(1, 50_002)), "больше 50000 строк"),
        (first + '<row r="2"><c r="ZZZZ2"><v>1</v></c></row>', "больше 1000 столбцов"),
        (first + "".join(f'<row r="{n}"><c r="ALL{n}"><v>1</v></c></row>' for n in range(2, 1005)), "больше 1000000 ячеек"),
    ):
        with pytest.raises(KpFileError, match=message):
            read_kp_grid("kp.xlsx", xlsx(rows, []))
    assert read_kp_grid("kp.xlsx", xlsx('<row r="один"><c r="1"><v>5</v></c></row>', [])) == [["5"]]


def test_a_csv_is_held_to_the_same_limits():
    breaks = b"\xd0\x9d\xd0\xb0\xd0\xb8\xd0\xbc\xd0\xb5\xd0\xbd\xd0\xbe\xd0\xb2\xd0\xb0\xd0\xbd\xd0\xb8\xd0\xb5;1\n" + b"\n" * 1_000_000
    assert len(read_kp_grid("kp.csv", breaks)) == 50_000
    for content, message in ((b"a;b\n" * 50_001, "больше 50000 строк"), (b"a;" * 1_000 + b"b", "больше 1000 столбцов"),
                             ((b"a;" * 999 + b"b\n") * 1_001, "больше 1000000 ячеек")):
        with pytest.raises(KpFileError, match=message):
            read_kp_grid("kp.csv", content)


def test_a_word_table_is_held_to_the_same_limits():
    from app.modules.procurement.document_items import read_supplier_document

    space = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        rows = "<w:tr><w:tc><w:p><w:t>x</w:t></w:p></w:tc></w:tr>" * 50_001
        archive.writestr("word/document.xml", f'<w:document xmlns:w="{space}"><w:body><w:tbl>{rows}</w:tbl></w:body></w:document>')
    found = read_supplier_document("КП.docx", buffer.getvalue())
    assert found.too_large and found.hint.startswith("В таблице больше 50000 строк")
    assert read_supplier_document("КП.csv", b"a;b\n" * 50_001).too_large


@pytest.mark.parametrize("damage", [
    lambda data: data.replace(b"PK\x01\x02\x14\x03\x14\x00", b"PK\x01\x02\x14\x03\xff\x00"),  # needs a version of ZIP nobody has
    lambda data: data.replace(b"xl/workbook.xml", b"xl/\xff\xfe\xfdkbook.xml"[:15]).replace(b"PK\x01\x02\x14\x03\x14\x00\x00\x00", b"PK\x01\x02\x14\x03\x14\x00\x00\x08"),
], ids=["version", "name"])
def test_an_archive_python_does_not_open_is_an_unreadable_file(damage):
    from app.modules.procurement.document_items import read_supplier_document

    good = xlsx('<row r="1"><c r="A1"><v>1</v></c></row>', [])
    system = good[good.index(b"PK\x01\x02") + 5:good.index(b"PK\x01\x02") + 6]  # Windows or Unix wrote it
    data = damage(good.replace(b"PK\x01\x02\x14" + system, b"PK\x01\x02\x14\x03"))
    assert data != good
    with pytest.raises(Exception) as raised:
        zipfile.ZipFile(io.BytesIO(data))
    assert not isinstance(raised.value, zipfile.BadZipFile), "the case is the one BadZipFile does not cover"
    with pytest.raises(KpFileError, match="не читается как .xlsx"):
        read_kp_grid("kp.xlsx", data)
    found = read_supplier_document("КП.xlsx", data)
    assert found.hint and found.items == () and not found.too_large
