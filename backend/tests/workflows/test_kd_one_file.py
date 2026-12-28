"""«Открыть КД» (владелец 28.12.2026): вся КД одной КБ одним PDF — порядок приложения, картинка листом, «Не вошли в общий
файл», повреждённый и запароленный PDF без 500, единственный PDF своими байтами, права как у одного файла."""

import io
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from urllib.parse import quote
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, NameObject, TextStringObject
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.techcards.harness.schema import HARNESS_CONTENT_TYPE, HARNESS_UNLINKED_CONTENT_TYPE
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.kitsets import KitAssembly, KitDocument, KitExclusion, Kitset
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import create_schema
from app.workflows import kd_one_file as flow
from tests.factories import Actor

NOW = datetime(2026, 12, 28, 10, 0)
PROJECT = "708К.4"
URL = f"/api/techcards/kitsets/{PROJECT}/kd/КБ1"


def _pdf(*widths: int, password: str | None = None) -> bytes:
    """Листы разной ширины — по ней видно, какая страница откуда."""
    writer = PdfWriter()
    for width in widths:
        writer.add_blank_page(width=width, height=842)
    if password is not None:
        writer.encrypt(password, owner_password="owner", algorithm="RC4-128")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _picture(kind: str = "PNG", size=(400, 200), frames: int = 1, **options) -> bytes:
    pages = [Image.new("RGB", size, (20 * number, 90, 160)) for number in range(frames)]
    out = io.BytesIO()
    pages[0].save(out, kind, **({"save_all": True, "append_images": pages[1:]} if frames > 1 else {}), **options)
    return out.getvalue()


def _as(permissions: dict[str, str]) -> None:
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=UUID("40000000-0000-0000-0000-000000000009"), name="Технолог", department="Технологи"), email="t@example.test",
        roles=frozenset({"operator"}), permissions=permissions)


@pytest.fixture()
def client():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    app.state.techcards_uow_factory = lambda: SqlAlchemyTechcardsUnitOfWork(sessions)
    _as({"projects": "view"})
    with app.state.techcards_uow_factory() as uow:
        uow.kitsets.save(Kitset(project=PROJECT, customer="Заказчик", calc_source="", updated_at=NOW, updated_by="Тест",
                                created_at=NOW, assemblies=tuple(KitAssembly(index=index, name=f"Жгут {index}", run=Decimal(1))
                                                                 for index in ("КБ1", "КБ2"))))
        uow.commit()
    yield TestClient(app)
    app.dependency_overrides.pop(authenticated_principal, None)
    del app.state.techcards_uow_factory
    engine.dispose()


def _attach(name: str, content: bytes, *, minute: int = 0, index: str = "КБ1", content_type: str = "application/pdf",
            stored: bool = True, url: str = "") -> str:
    document = KitDocument(id=uuid4(), project=PROJECT, item_index=index, file_name=f"{PROJECT}{index} — {name}",
                           content_type=content_type, size=len(content), uploaded_at=NOW + timedelta(minutes=minute),
                           uploaded_by="Тест", url=url)
    with app.state.techcards_uow_factory() as uow:
        uow.kitsets.add_document(document, content)
        if not stored:
            from app.modules.techcards.kitset_infrastructure import KitDocumentRow
            uow.session.flush()
            row = uow.session.get(KitDocumentRow, document.id)
            row.content = row.size = None
        uow.commit()
    return str(document.id)


def _open(client, url: str = URL) -> PdfReader:
    answer = client.get(url)
    assert answer.status_code == 200, answer.text
    assert answer.headers["content-type"] == "application/pdf"
    return PdfReader(io.BytesIO(answer.content))


def _widths(pdf: PdfReader) -> list[int]:
    return [round(float(page.mediabox.width)) for page in pdf.pages]


def test_files_come_in_the_order_they_were_attached_and_a_picture_is_a_sheet(client):
    _attach("Я последний по имени.pdf", _pdf(100, 110), minute=1)
    _attach("фото.png", _picture(), minute=2, content_type="image/png")
    _attach("А первый по имени.pdf", _pdf(300), minute=3)
    _attach("чужая.pdf", _pdf(999), index="КБ2")
    answer = client.get(URL)
    assert answer.headers["content-disposition"] == f"inline; filename*=UTF-8''{quote('КД 708К.4 КБ1.pdf')}"
    pdf = PdfReader(io.BytesIO(answer.content))
    assert _widths(pdf) == [100, 110, 842, 300], "альбомная картинка — альбомный А4"
    assert [item.title for item in pdf.outline] == ["Я последний по имени.pdf", "фото.png", "А первый по имени.pdf"]
    assert pdf.metadata.title == "КД 708К.4 КБ1"
    listed = client.get(f"{URL}/files").json()["files"]
    assert [(item["name"], item["pages"], item["reason"]) for item in listed] == [
        ("Я последний по имени.pdf", 2, ""), ("фото.png", 1, ""), ("А первый по имени.pdf", 1, "")]


def test_files_attached_at_one_moment_go_by_name_with_numbers_as_numbers(client):
    for name, width in (("лист 10.pdf", 110), ("лист 2.pdf", 102), ("а.pdf", 101)):
        _attach(name, _pdf(width))
    assert _widths(_open(client)) == [101, 102, 110]


def test_the_originals_stay_and_a_detached_file_leaves_the_common_one(client):
    first, second = _attach("a.pdf", _pdf(100)), _attach("b.pdf", _pdf(200), minute=1)
    assert _widths(_open(client)) == [100, 200]
    assert client.get(f"/api/techcards/kitsets/{PROJECT}/documents/{first}").content == _pdf(100)
    with app.state.techcards_uow_factory() as uow:
        uow.kitsets.delete_document(PROJECT, UUID(second))
        uow.commit()
    answer = client.get(URL)
    assert _widths(PdfReader(io.BytesIO(answer.content))) == [100]
    assert answer.headers["cache-control"] == "private, no-store"


def test_a_single_pdf_is_given_with_its_own_bytes(client):
    content = _pdf(100, 120)
    _attach("СБ.pdf", content)
    assert client.get(URL).content == content


def test_what_is_not_a_page_is_named_on_the_last_sheet(client):
    _attach("СБ.pdf", _pdf(100), minute=1)
    _attach("модель.step", b"ISO-10303-21;", minute=2, content_type="application/octet-stream")
    _attach("битый.pdf", b"%PDF-1.7\nnothing here", minute=3)
    _attach("секрет.pdf", _pdf(500, password="qwerty"), minute=4)
    _attach("правка закрыта.pdf", _pdf(130, password=""), minute=5)
    _attach("обрезан.jpg", _picture("JPEG", (900, 900))[:2000], minute=6, content_type="image/jpeg")
    _attach("старый.pdf", b"x", minute=0, stored=False, url="https://drive.google.com/file/d/f1/view")
    _attach("Чертёж жгута", b"{}", minute=9, content_type=HARNESS_CONTENT_TYPE)
    _attach("Чертёж жгута", b"{}", minute=9, content_type=HARNESS_UNLINKED_CONTENT_TYPE)
    pdf = _open(client)
    assert _widths(pdf) == [100, 130, 595]
    text = " ".join(pdf.pages[-1].extract_text().split())
    assert "Не вошли в общий файл:" in text
    assert "1. Чертёж жгута — открывается в ERP" in text, "чертёж первым, отвязанный не КД"
    assert text.count("Чертёж жгута") == 1
    for line in ("2. старый.pdf файл только на Google Диске https://drive.google.com/file/d/f1/view",
                 "3. модель.step формат STEP не переводится в страницы", "4. битый.pdf файл повреждён и не читается",
                 "5. секрет.pdf PDF защищён паролем", "6. обрезан.jpg файл повреждён и не читается"):
        assert line in text
    listed = {item["name"]: item["reason"] for item in client.get(f"{URL}/files").json()["files"]}
    assert listed["модель.step"] == "формат STEP не переводится в страницы" and listed["СБ.pdf"] == ""


@pytest.mark.parametrize("name, content", [
    ("битый.pdf", b"%PDF-1.4 broken"), ("пароль.pdf", _pdf(100, password="secret")), ("чертёж.dwg", b"AC1027"),
    ("пустой.png", b"\x89PNG\r\n\x1a\n"),
], ids=["broken", "locked", "dwg", "empty-png"])
def test_an_only_file_that_does_not_open_is_an_explanation_not_an_error(client, name, content):
    _attach(name, content)
    pdf = _open(client)
    assert len(pdf.pages) == 1 and f"1. {name}" in pdf.pages[0].extract_text()


def test_every_kind_of_picture_becomes_sheets(client):
    exif = Image.Exif()
    exif[274] = 6
    for minute, (name, content) in enumerate([
        ("скан.tif", _picture("TIFF", (200, 400), frames=3)), ("ч.bmp", _picture("BMP")), ("к.gif", _picture("GIF", frames=2)),
        ("в.webp", _picture("WEBP")), ("снимок.jpg", _picture("JPEG", exif=exif)),
    ]):
        _attach(name, content, minute=minute, content_type="application/octet-stream")
    pdf = _open(client)
    assert _widths(pdf) == [595, 595, 595, 842, 842, 842, 842], "TIFF — все листы, GIF — первый кадр"
    assert [page.rotation for page in pdf.pages] == [0] * 6 + [90], "снимок телефона стоит, как его снимали"


def test_the_limits_leave_a_file_out_instead_of_refusing_the_kd(client, monkeypatch):
    monkeypatch.setattr(flow, "PAGES_MAX", 3)
    monkeypatch.setattr(flow, "PICTURE_PIXELS_MAX", 500)
    _attach("a.pdf", _pdf(100, 100), minute=1)
    _attach("b.pdf", _pdf(200, 200), minute=2)
    _attach("c.pdf", _pdf(300), minute=3)
    _attach("d.png", _picture(), minute=4)
    assert _widths(_open(client)) == [100, 100, 300, 595]
    monkeypatch.setattr(flow, "BYTES_MAX", len(_pdf(100, 100)) + 5)
    reasons = {item["name"]: item["reason"] for item in client.get(f"{URL}/files").json()["files"]}
    assert reasons["a.pdf"] == "" and reasons["b.pdf"] == flow.TOO_BIG


def test_a_layer_hidden_in_the_drawing_stays_hidden(client):
    writer = PdfWriter()
    page = writer.add_blank_page(width=100, height=842)
    shown, hidden = (writer._add_object(DictionaryObject({
        NameObject("/Type"): NameObject("/OCG"), NameObject("/Name"): TextStringObject(name)})) for name in ("Рамка", "Черновик"))
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Properties"): DictionaryObject({
        NameObject("/a"): shown, NameObject("/b"): hidden})})
    writer.root_object[NameObject("/OCProperties")] = DictionaryObject({
        NameObject("/OCGs"): ArrayObject([shown, hidden]),
        NameObject("/D"): DictionaryObject({NameObject("/OFF"): ArrayObject([hidden])})})
    out = io.BytesIO()
    writer.write(out)
    _attach("слои.pdf", out.getvalue())
    _attach("b.pdf", _pdf(200), minute=1)
    pdf = _open(client)
    layers = pdf.root_object["/OCProperties"]
    assert len(layers["/OCGs"]) == 2
    off = layers["/D"]["/OFF"]
    assert [item.get_object()["/Name"] for item in off] == ["Черновик"]
    assert pdf.pages[0]["/Resources"]["/Properties"].raw_get("/b") == off[0], "лист ссылается на тот же слой"


def test_an_excluded_kb_still_opens_its_kd(client):
    _attach("a.pdf", _pdf(100))
    with app.state.techcards_uow_factory() as uow:
        kitset = uow.kitsets.get(PROJECT)
        uow.kitsets.save(replace(kitset, exclusions=(KitExclusion(uuid4(), "КБ1", "не нужна", "Тест", NOW),)))
        uow.commit()
    assert _widths(_open(client)) == [100]


def test_nothing_to_open_and_no_right_to_open(client):
    assert client.get(URL).status_code == 404
    assert client.get("/api/techcards/kitsets/нет такого/kd/КБ1").status_code == 404
    _attach("a.pdf", _pdf(100))
    _as({"warehouse": "edit"})
    single = client.get(f"/api/techcards/kitsets/{PROJECT}/documents/{uuid4()}").status_code
    assert single == 403
    assert client.get(URL).status_code == single and client.get(f"{URL}/files").status_code == single
