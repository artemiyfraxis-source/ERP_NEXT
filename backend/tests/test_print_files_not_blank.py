"""Every function that makes a file for the printer or the archive with pypdf, on sheets that are not blank and one of
them turned (`sheets_pdf`): blank pages skip the code that changes a page's content, so a new pypdf that refuses it
passes every blank-page test and fails on the first real drawing."""

import io

import pytest
from PIL import Image, ImageDraw
from pypdf import PdfReader

from app.modules.techcards.drawing_merge import merge_pdfs
from app.modules.warehouse import document_print, plain_scans
from app.modules.warehouse.receipts_application import as_pdf
from app.shared.doc_reader.pages import page_jpeg
from app.shared.pdf_layout import pdf_layout
from app.workflows import otk_passport_print, project_drawings_print
from tests.pdf_samples import SHEETS, sheet_facts, sheets_pdf

A3_LANDSCAPE, A4, A4_LANDSCAPE = (1191, 842), (595, 842), (842, 595)
AS_IT_CAME = [(SHEETS[0], 0, A3_LANDSCAPE, 1), (SHEETS[1], 0, A4, 1), (SHEETS[2], 90, A4, 1)]


@pytest.fixture(scope="module")
def drawing() -> bytes:
    content = sheets_pdf()
    assert sheet_facts(content) == AS_IT_CAME
    return content


def _parts(content: bytes, paper: str) -> list[project_drawings_print.Part]:
    sheet = project_drawings_print.Drawing(id=None, index="КБ1", name="СБ.pdf", content=content)
    return project_drawings_print.parts([sheet], paper=paper, copies=1)


def test_drawings_fitted_to_a4_keep_their_text_and_pictures_and_stand_upright(drawing):
    [part] = _parts(drawing, "a4")
    # The turned sheet's turn went into its content: it is a landscape A4 now, as the shop sees it on the screen.
    assert sheet_facts(part.pdf) == [(SHEETS[0], 0, A4_LANDSCAPE, 1), (SHEETS[1], 0, A4, 1), (SHEETS[2], 0, A4_LANDSCAPE, 1)]
    assert part.pages == 3
    large, whole, _turned = pdf_layout(part.pdf).pages
    assert [word.s for word in large + whole] == SHEETS[:2]
    _w, _h, scale, left, _bottom = project_drawings_print.a4_placement(420 / 25.4 * 72, 297 / 25.4 * 72)
    assert scale < 0.7 and large[0].x == pytest.approx(left + 30 / 25.4 * 72 * scale, abs=0.5)
    assert whole[0].x == pytest.approx(30 / 25.4 * 72, abs=0.5), "a sheet that is A4 already goes as it is"


def test_drawings_on_their_own_paper_go_as_they_came(drawing):
    [part] = _parts(drawing, "original")
    assert sheet_facts(part.pdf) == AS_IT_CAME
    assert project_drawings_print._parse(drawing) == (3, "А3 · А4 ×2", "")


def test_merged_drawings_and_joined_scans_keep_every_sheet(drawing):
    merged = merge_pdfs([("СБ.pdf", drawing), ("Э4.pdf", drawing)])
    assert merged.pages == [("СБ.pdf", 3), ("Э4.pdf", 3)] and sheet_facts(merged.content) == AS_IT_CAME * 2
    assert sheet_facts(plain_scans._joined(drawing, drawing)) == AS_IT_CAME * 2
    assert plain_scans._pdf_pages(drawing) == 3


def test_a_pack_of_passports_starts_each_on_a_new_sheet_of_paper(drawing):
    [pack] = otk_passport_print.merge_passports([drawing, drawing])
    pages = PdfReader(io.BytesIO(pack)).pages
    assert len(pages) == 8 and not pages[3].get("/Contents") and not pages[7].get("/Contents")
    assert [page.rotation for page in pages[4:7]] == [0, 0, 90]
    assert [" ".join(page.extract_text().split()) for page in pages if page.get("/Contents")] == SHEETS * 2


def test_two_sided_copies_get_a_blank_page_after_the_last_sheet(drawing):
    assert document_print.pdf_pages(drawing) == 3
    padded, count = document_print.with_blank_for_copies(drawing, 3, 2, True)
    pages = PdfReader(io.BytesIO(padded)).pages
    assert count == len(pages) == 4 and not pages[3].get("/Contents")
    assert [" ".join(page.extract_text().split()) for page in pages[:3]] == SHEETS and pages[2].rotation == 90


def test_a_picture_becomes_a_page_with_that_picture(tmp_path):
    picture = Image.new("RGB", (400, 200), "white")
    ImageDraw.Draw(picture).rectangle((20, 20, 120, 60), fill="black")  # a mark in the upper left corner
    for fmt, kind in (("PNG", "image/png"), ("JPEG", "image/jpeg")):
        buffer = io.BytesIO()
        picture.save(buffer, fmt)
        for pdf in (as_pdf("скан", kind, buffer.getvalue())[2], document_print.picture_on_a4(buffer.getvalue())):
            [page] = PdfReader(io.BytesIO(pdf)).pages
            [image] = page.images
            assert image.image.size == (400, 200) and image.image.convert("L").getpixel((70, 40)) < 40
        path = tmp_path / f"page.{fmt.lower()}"
        path.write_bytes(buffer.getvalue())
        with Image.open(io.BytesIO(page_jpeg(path, 90))) as seen:  # what the model gets: turned counter-clockwise
            assert seen.size == (200, 400) and seen.mode == "L"
            assert seen.getpixel((40, 330)) < 40 and seen.getpixel((160, 70)) > 215


def test_the_sheets_of_a_file_share_their_font_in_the_print_file():
    from pathlib import Path

    from fpdf import FPDF

    import app

    def sheets(count: int) -> bytes:
        pdf = FPDF(format="A3")
        pdf.add_font("DejaVu", "", str(Path(app.__file__).parent / "assets" / "fonts" / "DejaVuSans.ttf"))
        pdf.set_font("DejaVu", size=10)
        for _ in range(count):
            pdf.add_page()
            pdf.text(20, 20, "".join(map(chr, range(0x410, 0x450))) + "0123456789")
        return bytes(pdf.output())

    one, many = (_parts(sheets(count), "a4")[0].pdf for count in (1, 40))
    assert one.count(b"/FontFile2") == many.count(b"/FontFile2") == 1
    assert len(many) < len(one) + 40 * 1500, f"40 sheets take {len(many)} bytes, one — {len(one)}"
