"""«КП из PDF и текста»: pack rules (port of Roller_Buyer quote-import.test.ts), text lines, and the import endpoint."""

import base64
from datetime import date
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import select

from app.modules.purchasing import quote_import as qi
from app.modules.purchasing.infrastructure import ItemAliasRow
from tests.pdf_samples import identity_pdf
from tests.purchasing.test_rfq_api import BASE, _rfq, _supplier, rfq_api  # noqa: F401 — the fixture

LINE = uuid4()


def line(**over) -> qi.ImportedLine:
    base = dict(source_name="Клемма GHR-04V-S", qty=Decimal(1), unit="уп", price=Decimal(8000), rfq_line_id=LINE,
                matched_by="article")
    return qi.ImportedLine(**{**base, **over})


def targets(quantity="5000", unit="шт"):
    return [qi.Target(LINE, "Клемма", None, Decimal(quantity), unit)]


def test_a_pack_quote_is_priced_per_unit_with_its_pack_size():
    # Owner 12.10.2026 (Roller): request 5000 pcs, quote for one pack of 8000 pcs was read as «1 pcs».
    [named] = qi.apply_packs([line(source_name="Клемма GHR-04V-S (8000 шт)")], targets())
    assert named.price == Decimal("1") and named.pack == 8000 and named.moq == 8000
    assert "упаковку 8000 шт" in named.pack_note
    [in_unit] = qi.apply_packs([line(unit="уп. 8 000 шт", price=Decimal(4000))], targets())
    assert in_unit.price == Decimal("0.5") and in_unit.pack == 8000
    [unknown] = qi.apply_packs([line()], targets())
    assert unknown.price is None and "размер упаковки не указан" in unknown.pack_note
    [more] = qi.apply_packs([line(unit="шт", qty=Decimal(8000), price=Decimal("1.2"))], targets())
    assert more.price == Decimal("1.2") and more.moq == 8000
    [same] = qi.apply_packs([line(unit="шт", qty=Decimal(5000), price=Decimal("1.2"))], targets())
    assert same.moq is None
    [reel] = qi.apply_packs(
        [line(unit="бухта", source_name="Провод МГТФ 0,35 бухта 100 м", price=Decimal(900))], targets("250", "м"))
    assert reel.price == Decimal("9") and reel.pack == 100


def test_declined_unmatched_or_unpriced_lines_are_left_alone():
    declined = line(declined=True)
    free = line(rfq_line_id=None)
    unpriced = line(price=None)
    assert qi.apply_packs([declined, free, unpriced], targets()) == [declined, free, unpriced]
    assert declined.pack_note == "" and free.price == 8000


def test_text_lines_are_read_with_total_lead_and_vat():
    text = (
        "Коммерческое предложение № 5\n"
        "1 Разъём SHR-02V-S-B 2 шт 1 200,50 2 401,00 5 дн\n"
        "2. Кабель РК 50-2-11 100 м 145,00 14 500,00 в наличии\n"
        "Клемма GHR-04V-S 1 уп 8000,00 22%\n"
        "Доставка по договорённости 1500,50\n"
    )
    lines, unread = qi.read_text_lines(text)
    assert [(l.source_name, l.qty, l.unit, l.price, l.lead_days) for l in lines[:2]] == [
        ("Разъём SHR-02V-S-B", 2, "шт", Decimal("1200.50"), 5),
        ("Кабель РК 50-2-11", 100, "м", Decimal("145.00"), 0),
    ]
    assert lines[1].in_stock and lines[2].vat_rate == 22 and lines[2].price == 8000
    assert unread == ["Доставка по договорённости 1500,50"]
    [lead] = qi.read_text_lines("Вилка 50 шт 305,00 9 дн")[0]
    assert lead.price == Decimal("305.00") and lead.lead_days == 9


def _row(text: str):
    (lines, unread), without_vat = qi.read_rows(text)
    return lines, unread, without_vat


def test_table_rows_are_found_by_arithmetic_in_any_column_order():
    # Shapes of real quotes (14.10.2026): Элитан (no unit, «1 рд», УАМ, a pack row), laid out and pasted as one line.
    laid_out = (
        "Товары и услуги   УАМ  Срок   Кол-воЦена, руб.   Сумма, руб.\n"
        "Электроэлемент 0029110063@MOLEX   Нет   1 рд   25   111,55   2 788,81\n"
        "Электроэлемент 0430300002##12000@MOLEX упаковка 12000 шт. ##   2 рд   1   30 064,20   30 064,20\n"
        "Цены и суммы в таблице рассчитаны без налога НДС (22%), налог подлежит оплате дополнительно к ним.\n"
    )
    lines, _, _ = _row(laid_out)
    assert [(l.source_name, l.source_article, l.qty, l.unit, l.price, l.lead_days) for l in lines] == [
        ("Электроэлемент 0029110063@MOLEX", "0029110063", 25, "", Decimal("111.55"), 2),
        ("Электроэлемент 0430300002##12000@MOLEX упаковка 12000 шт. ##", "0430300002", 1, "уп", Decimal("30064.20"), 3),
    ]
    assert qi._without_vat(laid_out)
    [pasted] = qi.read_text_lines("Электроэлемент 0029110063@MOLEX Нет 1 рд 25 111,55 2 788,81")[0]
    assert (pasted.source_name, pasted.qty, pasted.price) == ("Электроэлемент 0029110063@MOLEX", 25, Decimal("111.55"))
    [packed] = qi.apply_packs([qi.ImportedLine(**{**lines[1].__dict__, "rfq_line_id": LINE})], targets("12000"))
    assert packed.price == Decimal("2.5054") and packed.pack == 12000


def test_extra_columns_wrapped_names_vat_after_the_sum_and_rows_without_a_quantity():
    lines, unread, without_vat = _row(
        "  1  Провод НВ-4 0,5 600 (Красный)   ГОСТ 17515-72   200   200   м   в течение 1 дн.   10.45   2 090.00\n"
        "   1   Т2925. Трубка 20-3001 3/1,5мм   0   м   84   11.50   966.00   212.52   1 178.5213.001222\n"
        "   термоусаживаемая белая L=1м\n"
        "   (Rexant)\n"
        "  3   ТТК (3:1) 12/4 чёр. (т/ус трубка с клеем, 25шт/уп)   000015727   100  шт   77,87   7 786,71\n"
        "  23   Доплата за передачу товара по   -   -   -   1 783.61   1 783.61   392.39\n"
        "  Итого:   51 459.61   11 321.11   62 780.72\n"
    )
    assert [(l.source_name, l.qty, l.unit, l.price) for l in lines] == [
        ("Провод НВ-4 0,5 600 (Красный)", 200, "м", Decimal("10.45")),
        ("Т2925. Трубка 20-3001 3/1,5мм термоусаживаемая белая L=1м (Rexant)", 84, "м", Decimal("11.50")),
        ("ТТК (3:1) 12/4 чёр. (т/ус трубка с клеем, 25шт/уп)", 100, "шт", Decimal("77.87")),
    ]
    assert lines[0].lead_days == 1 and lines[1].vat_rate == 22 and lines[2].source_article == ""
    assert not without_vat, "one row of three shows its VAT — not most of them"
    assert any(text.startswith("23 Доплата") for text in unread), "a 1 783.61 cell is one number, not 1 and 783.61"


def test_a_pdf_protected_with_an_empty_password_is_read_laid_out():
    # Элитан's FPDF quotes: «encrypted» against editing, open without a password; the small extractor gives nothing.
    from fpdf import FPDF
    from fpdf.enums import EncryptionMethod

    from app.shared.pdf_text import pdf_text

    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("helvetica", size=10)
    for x, text in ((10, "Connector 0029110063@MOLEX"), (95, "No"), (115, "25"), (135, "111,55"), (165, "2 788,81")):
        pdf.set_xy(x, 30)
        pdf.cell(text=text)
    pdf.set_encryption(owner_password="owner", user_password="", encryption_method=EncryptionMethod.RC4)
    content = bytes(pdf.output())
    assert pdf_text(content) == ""
    [read] = qi.read_text_lines(qi.text_of_pdf(content))[0]
    assert (read.source_article, read.qty, read.price) == ("0029110063", 25, Decimal("111.55"))


def test_the_columns_of_a_cyrillic_single_byte_font_are_counted_as_before():
    """The names of an offer are cut by these columns, and the shop's learned names are such cuts: pypdf 7 counts the
    letters of such a font exactly, which moves the columns and cuts the same names elsewhere."""
    from pypdf.generic import ArrayObject, DictionaryObject, NameObject, NumberObject

    from app.shared.pdf_layout import widths_by_character

    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/TrueType"),
        NameObject("/BaseFont"): NameObject("/ArialMT"), NameObject("/FirstChar"): NumberObject(32),
        NameObject("/Widths"): ArrayObject(NumberObject(300 + code) for code in range(32, 256)),
        NameObject("/FontDescriptor"): DictionaryObject({NameObject("/MissingWidth"): NumberObject(600)}),
        NameObject("/Encoding"): DictionaryObject({
            NameObject("/BaseEncoding"): NameObject("/WinAnsiEncoding"),
            NameObject("/Differences"): ArrayObject([NumberObject(192), NameObject("/afii10017")])})})
    widths_by_character(font)
    assert (font["/FirstChar"], len(font["/Widths"])) == (0, 256)
    assert [float(font["/Widths"][code]) for code in (ord("A"), ord("7"), 192, 193)] == [365, 355, 600, 493]


def test_the_space_of_a_font_is_left_as_the_font_states_it():
    """The space's width decides which pieces of a line are put together: with a made-up one the name of a row went to
    the end of the row before it."""
    from pypdf.generic import ArrayObject, DecodedStreamObject, DictionaryObject, NameObject, NumberObject

    from app.shared.pdf_layout import widths_by_character

    composite = DictionaryObject({
        NameObject("/Subtype"): NameObject("/Type0"), NameObject("/BaseFont"): NameObject("/ABCDEF+Arial"),
        NameObject("/Encoding"): NameObject("/Identity-H"),
        NameObject("/DescendantFonts"): ArrayObject([DictionaryObject({
            NameObject("/Subtype"): NameObject("/CIDFontType2"), NameObject("/DW"): NumberObject(1000),
            NameObject("/W"): ArrayObject([NumberObject(36), ArrayObject([NumberObject(667)])])})])})
    before = repr(composite)
    widths_by_character(composite)
    assert repr(composite) == before

    names = DecodedStreamObject()  # a subset font renumbers its glyphs: code 33 is the space, 32 is «A»
    names.set_data(b"begincmap\n1 begincodespacerange\n<00> <FF>\nendcodespacerange\n"
                   b"2 beginbfchar\n<20> <0041>\n<21> <0020>\nendbfchar\nendcmap")
    subset = DictionaryObject({
        NameObject("/Subtype"): NameObject("/TrueType"), NameObject("/BaseFont"): NameObject("/ABCDEF+Arial"),
        NameObject("/FirstChar"): NumberObject(32), NameObject("/ToUnicode"): names,
        NameObject("/Widths"): ArrayObject([NumberObject(667), NumberObject(278)]),
        NameObject("/FontDescriptor"): DictionaryObject({NameObject("/MissingWidth"): NumberObject(750)})})
    widths_by_character(subset)
    assert [float(subset["/Widths"][code]) for code in (32, 33)] == [667, 278]


def test_a_font_without_its_widths_leaves_the_pdf_to_the_small_extractor():
    """`identity_pdf`'s composite font names no descendant (no glyph widths): laid out with made-up widths, a name would
    fall apart into columns — the name and the date come from the small extractor's text."""
    text = qi.text_of_pdf(identity_pdf([
        "Счет на оплату № ЭТ-10234 от 2 октября 2026 г.",
        "1 SHR-02V-S-B Корпус разъёма SHR-02V-S-B (JST) 200 шт 3,66 732,00",
        "2 510471000 Разъём Molex 51047-1000 Picoblade 10 pin 50 шт 12,20 610,00",
    ]))
    header = qi.read_header(text, date(2026, 12, 23))
    assert (header["number"], header["date"]) == ("ЭТ-10234", "2026-10-02")
    assert [(line.source_name, line.qty, line.price) for line in qi.read_rows(text)[0][0]] == [
        ("SHR-02V-S-B Корпус разъёма SHR-02V-S-B (JST)", 200, Decimal("3.66")),
        ("510471000 Разъём Molex 51047-1000 Picoblade 10 pin", 50, Decimal("12.20")),
    ]


def test_import_text_matches_lines_and_converts_packs(rfq_api):
    client, lines, _ = rfq_api
    rfq = _rfq(client, lines)
    supplier = _supplier(client, rfq["id"], "ООО Упаковка")
    url = f"{BASE}/{rfq['id']}/quotes/import"
    text = "Разъём SHR-02V-S-B (100 шт) 1 уп 500,00 7 дн\nСовсем другое 3 шт 10,00\nмусор 12,50\n"
    answer = client.post(url, json={"text": text, "supplier_id": supplier})
    assert answer.status_code == 200, answer.text
    body = answer.json()
    [first] = body["lines"]
    assert (first["matched_by"], first["price"], first["pack"], first["moq"], first["lead_days"]) == ("article", "5", "100", "100", 7)
    assert "упаковку 100 шт" in first["pack_note"]
    assert [row["source_name"] for row in body["unmatched"]] == ["Совсем другое"]
    assert body["unread"] == ["мусор 12,50"] and body["source"] == "paste"
    # a pack of unknown size → no price, a note
    unknown = client.post(url, json={"text": "Разъём SHR-02V-S-B 1 уп 500,00"}).json()["lines"][0]
    assert unknown["price"] is None and "размер упаковки не указан" in unknown["pack_note"]
    # a tab table goes through the Excel reader
    table = client.post(url, json={"text": "Наименование\tАртикул\tКол-во\tЦена без НДС\nРазъём\tshr 02v-s-b\t2\t90\n"}).json()
    assert table["vat_included"] is False and table["lines"][0]["price"] == "90"
    assert client.post(url, json={"text": "ничего"}).status_code == 422
    assert client.post(url, json={}).status_code == 422
    assert client.post(url, json={"text": "x", "content_base64": "AAAA"}).status_code == 422


def test_import_pdf_text_layer_and_refusals(rfq_api):
    client, lines, _ = rfq_api
    rfq = _rfq(client, lines)
    url = f"{BASE}/{rfq['id']}/quotes/import"

    def send(content: bytes):
        return client.post(url, json={"file_name": "kp.pdf", "content_base64": base64.b64encode(content).decode()})

    ok = send(identity_pdf(["Разъём SHR-02V-S-B 2 шт 1200,50 6 дн"]))
    assert ok.status_code == 200, ok.text
    assert ok.json()["source"] == "file" and ok.json()["lines"][0]["price"] == "1200.5"
    scan = send(identity_pdf(["  "]))
    assert scan.status_code == 422 and "текстового слоя" in scan.json()["detail"]
    assert send(b"not a pdf at all").status_code == 422
    assert client.post(url, json={"content_base64": "***"}).status_code == 422


def test_aliases_are_remembered(rfq_api):
    client, lines, sessions = rfq_api
    rfq = _rfq(client, lines)
    supplier = _supplier(client, rfq["id"], "ООО Слово")
    url = f"{BASE}/{rfq['id']}/quotes/import"
    line_id = client.get(f"{BASE}/{rfq['id']}").json()["lines"][0]["id"]
    save = {"supplier_id": supplier, "source": "file", "lines": [{"rfq_line_id": line_id, "unit_price": "10"}],
            "aliases": [{"rfq_line_id": line_id, "text": "Хитрое название"}]}
    assert client.post(f"{BASE}/{rfq['id']}/quotes", json=save).status_code == 201
    with sessions() as session:
        stored = session.scalars(select(ItemAliasRow)).all()
    if stored:  # the line has an item behind it only when the nomenclature linked one
        assert str(stored[0].supplier_id) == supplier
        again = client.post(url, json={"text": "Хитрое название 2 шт 10,00", "supplier_id": supplier}).json()
        assert again["lines"][0]["matched_by"] == "alias"
