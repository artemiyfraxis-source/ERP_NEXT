"""«Открыть КД» (владелец 28.12.2026): вся КД одной КБ одним PDF — порядок приложения, картинка листом, «Не вошли в общий
файл», повреждённый и запароленный PDF без 500, единственный PDF своими байтами, права как у одного файла."""

import base64
import io
import struct
import threading
import time
import zlib
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from urllib.parse import quote
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image, TiffImagePlugin
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject, NameObject, NullObject, TextStringObject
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

# Лист шириной 140, закрыт паролем владельца только от правки, без пароля на открытие; собраны MuPDF — pypdf в сборке ERP не
# умеет AES (нет `cryptography`), ни писать, ни читать.
AES = {bits: base64.b64decode(text) for bits, text in {256: (
    "JVBERi0xLjcKJcK1wrYKJSBXcml0dGVuIGJ5IE11UERGIDEuMjguMgoKMSAwIG9iago8PC9UeXBlL0NhdGFsb2cvUGFnZXMgMiAwIFIvSW5m"
    "bzw8L1Byb2R1Y2VyPDQxQjRGN0VCMzhFMDRCQ0VBM0I5QUU0M0JDN0Y2OTU1NjVBRUNFQUIwMTE2QzlEQzhEM0FDOTVFODQzNkMxQjU+Pj4+"
    "PgplbmRvYmoKCjIgMCBvYmoKPDwvVHlwZS9QYWdlcy9Db3VudCAxL0tpZHNbNCAwIFJdPj4KZW5kb2JqCgozIDAgb2JqCjw8Pj4KZW5kb2Jq"
    "Cgo0IDAgb2JqCjw8L1R5cGUvUGFnZS9NZWRpYUJveFswIDAgMTQwIDg0Ml0vUm90YXRlIDAvUmVzb3VyY2VzIDMgMCBSL1BhcmVudCAyIDAg"
    "Uj4+CmVuZG9iagoKeHJlZgowIDUKMDAwMDAwMDAwMCA2NTUzNSBmIAowMDAwMDAwMDQyIDAwMDAwIG4gCjAwMDAwMDAxNzIgMDAwMDAgbiAK"
    "MDAwMDAwMDIyNCAwMDAwMCBuIAowMDAwMDAwMjQ1IDAwMDAwIG4gCgp0cmFpbGVyCjw8L1NpemUgNS9Sb290IDEgMCBSL0lEWzxDMkJBNTM2"
    "QkMyQTc2NTJENTJDMkFEMTcxNjM4QzJBMj48RjBCMzQ5Q0IwNjk0MzIxQ0I3ODA2QkRCMjdENDIzMEQ+XS9FbmNyeXB0PDwvRmlsdGVyL1N0"
    "YW5kYXJkL1IgNi9WIDUvTGVuZ3RoIDI1Ni9QIC00L0VuY3J5cHRNZXRhZGF0YSB0cnVlL1N0bUYvU3RkQ0YvU3RyRi9TdGRDRi9DRjw8L1N0"
    "ZENGPDwvQXV0aEV2ZW50L0RvY09wZW4vQ0ZNL0FFU1YzL0xlbmd0aCAzMj4+Pj4vTzw3MUM2NzMwM0NGQzdDMzAwNUJGMDI2QzA5QkI3NDA1"
    "ODEyMUFEODBDMjg2Nzg0OTRFMUY4MTI1OURDMjFEMDhFN0EzOTA4NjYwOUNFNkNFNEUyRjc2OTdDODQ2MTE4RDU+L1U8QzAwNkFFMTEyMEUy"
    "NkU2M0Y2QTBEMThDRTRFNDVEMEMyRjNCRTFBRTRDMkVBODIwMTFFNUFFNTE3M0EzOTk1RDE2NDFBQzAwN0Y2ODkwNTY3NzFFNTMwMEI3OEJB"
    "NTRDPi9PRTw2MEFFNDA3RjU4QTUwMkM1QTUxOTI3RkQ0MTFCQUI0RDI4NEY0OUJBN0MwREI1QjZFRDUyQTkzQTg3ODAxNDFCPi9VRTxERjJB"
    "NEY3MDA2N0E0OEE3NkM4QkY5QTRERjVCNENCQzgzMjcxNkRDODAyOEI4NEE1OURCMjZENTM1QjBDRjUzPi9QZXJtczwxOEEwNzUyRTIwQTRB"
    "MzY3NzZDQzVGQ0MwNjQxMjc4Qz4+Pj4+CnN0YXJ0eHJlZgozMzYKJSVFT0YK"
), 128: (
    "JVBERi0xLjcKJcK1wrYKJSBXcml0dGVuIGJ5IE11UERGIDEuMjguMgoKMSAwIG9iago8PC9UeXBlL0NhdGFsb2cvUGFnZXMgMiAwIFIvSW5m"
    "bzw8L1Byb2R1Y2VyPDcyN0JGRkJCM0RFMzlBRkU3Qjg1Qjk3MDEwQThGQzVGQ0Q5QzcwQURBMDUzMzY5RDUyNEQ5NkY3MDE2NzY1ODc+Pj4+"
    "PgplbmRvYmoKCjIgMCBvYmoKPDwvVHlwZS9QYWdlcy9Db3VudCAxL0tpZHNbNCAwIFJdPj4KZW5kb2JqCgozIDAgb2JqCjw8Pj4KZW5kb2Jq"
    "Cgo0IDAgb2JqCjw8L1R5cGUvUGFnZS9NZWRpYUJveFswIDAgMTQwIDg0Ml0vUm90YXRlIDAvUmVzb3VyY2VzIDMgMCBSL1BhcmVudCAyIDAg"
    "Uj4+CmVuZG9iagoKeHJlZgowIDUKMDAwMDAwMDAwMCA2NTUzNSBmIAowMDAwMDAwMDQyIDAwMDAwIG4gCjAwMDAwMDAxNzIgMDAwMDAgbiAK"
    "MDAwMDAwMDIyNCAwMDAwMCBuIAowMDAwMDAwMjQ1IDAwMDAwIG4gCgp0cmFpbGVyCjw8L1NpemUgNS9Sb290IDEgMCBSL0lEWzxDMjk3MjVD"
    "MjgxQzI4QzRGMkRDM0IxQzI5RkMzOTJDMj48MTc0RUZEMDY5RjUxRjhCNjcwN0U2Q0IwNDE0RUU2NUU+XS9FbmNyeXB0PDwvRmlsdGVyL1N0"
    "YW5kYXJkL1IgNC9WIDQvTGVuZ3RoIDEyOC9QIC00L0VuY3J5cHRNZXRhZGF0YSB0cnVlL1N0bUYvU3RkQ0YvU3RyRi9TdGRDRi9DRjw8L1N0"
    "ZENGPDwvQXV0aEV2ZW50L0RvY09wZW4vQ0ZNL0FFU1YyL0xlbmd0aCAxNj4+Pj4vTzw1NjZGQTg3M0VFMzNDNzk3Q0QzQjkwNEZEQURGODE0"
    "QUZBMzRERjlBMzhGNkVENDFCOTg0RTJDNkRBMkFBNkY1Pi9VPDgxNkFDNDNCODYyNUVEMTM4RkVDRkFDQURCQ0QwQTc1MjhCRjRFNUU0RTc1"
    "OEE0MTY0MDA0RTU2RkZGQTAxMDg+Pj4+PgpzdGFydHhyZWYKMzM2CiUlRU9GCg=="
)}.items()}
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
    assert [item["reason"] for item in client.get(f"{URL}/files").json()["files"]] == ["", "", ""]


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


@pytest.mark.parametrize("content", [_pdf(100, 120), AES[256], AES[128], _pdf(100, password="secret"), b"%PDF-1.4 broken"],
                         ids=["plain", "aes256", "aes128", "locked", "broken"])
def test_a_single_pdf_is_given_with_its_own_bytes_unread(client, monkeypatch, content):
    monkeypatch.setattr(flow, "one_file", lambda *_: pytest.fail("единственный PDF не разбирается"))
    _attach("СБ.pdf", content)
    answer = client.get(URL)
    assert answer.status_code == 200 and answer.content == content
    assert answer.headers["content-type"] == "application/pdf"
    assert [item["reason"] for item in client.get(f"{URL}/files").json()["files"]] == [""]


@pytest.mark.parametrize("bits", [256, 128])
def test_an_aes_pdf_is_named_locked_not_broken_and_opens_beside_a_drawing_alone(client, bits):
    _attach("правка закрыта.pdf", AES[bits], minute=1)
    _attach("Чертёж жгута", b"{}", content_type=HARNESS_CONTENT_TYPE)
    assert client.get(URL).content == AES[bits], "кроме чертежа есть только он — браузер его открывает"
    _attach("б.pdf", _pdf(100), minute=2)
    pdf = _open(client)
    assert _widths(pdf) == [100, 595]
    text = " ".join(pdf.pages[-1].extract_text().split())
    assert "2. правка закрыта.pdf PDF защищён паролем" in text and "повреждён" not in text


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


@pytest.mark.parametrize("name, content", [
    ("чертёж.dwg", b"AC1027"),
    ("пустой.png", b"\x89PNG\r\n\x1a\n"),
], ids=["dwg", "empty-png"])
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
    assert _reasons(client)["b.pdf"] == flow.TOO_BIG


def _reasons(client) -> dict[str, str]:
    """Имя файла → причина в списке окна."""
    with app.state.techcards_uow_factory() as uow:
        names = {str(item.id): item.file_name.split(" — ")[1] for item in uow.kitsets.documents(PROJECT)}
    return {names[item["id"]]: item["reason"] for item in client.get(f"{URL}/files").json()["files"]}


def test_the_window_list_reads_no_file_and_says_only_what_is_certain(client, monkeypatch):
    for minute, (name, content) in enumerate([("a.pdf", _pdf(100)), ("битый.pdf", b"%PDF-1.7 nothing"), ("модель.step", b"ISO"),
                                              ("скан.tif", _picture("TIFF"))]):
        _attach(name, content, minute=minute, content_type="application/octet-stream")
    _attach("старый.pdf", b"x", minute=8, stored=False)
    monkeypatch.setattr(flow, "one_file", lambda *_: pytest.fail("список окна не собирает файл"))
    from app.modules.techcards.kitset_infrastructure import SqlAlchemyKitsetRepository
    monkeypatch.setattr(SqlAlchemyKitsetRepository, "document_content", lambda *_: pytest.fail("и не читает файлы целиком"))
    assert _reasons(client) == {"a.pdf": "", "битый.pdf": "", "модель.step": "формат STEP не переводится в страницы",
                                "скан.tif": "", "старый.pdf": "файл только на Google Диске"}


def test_pictures_share_one_budget_and_a_refused_one_is_not_unpacked(client, monkeypatch):
    monkeypatch.setattr(flow, "PIXELS_MAX", 250_000)
    unpacked = []
    load = TiffImagePlugin.TiffImageFile.load
    monkeypatch.setattr(TiffImagePlugin.TiffImageFile, "load", lambda self: (unpacked.append(self.size), load(self))[1])
    _attach("a.png", _picture(), minute=1)  # 80 000 пикселей
    for minute in (2, 3):
        _attach(f"скан {minute}.tif", _picture("TIFF", (200, 400), frames=3), minute=minute)  # 240 000 — не помещаются
    _attach("b.png", _picture(), minute=4)
    _attach("c.png", _picture(), minute=5)
    _attach("d.png", _picture(), minute=6)  # 320 000 — уже лишняя
    pdf = _open(client)
    assert _widths(pdf) == [842, 842, 842, 595]
    text = pdf.pages[-1].extract_text()
    assert all(name in text for name in ("скан 2.tif", "скан 3.tif", "d.png")) and text.count(flow.TOO_BIG) == 3
    assert unpacked == [], "не помещается — видно по размерам листов, распаковывать незачем"


def test_what_a_damaged_picture_spent_is_not_given_back(client):
    pixels = flow.Pixels(100_000)
    with pytest.raises(flow.NotAPage):
        flow._picture_pages(_picture("JPEG", (300, 300))[:1500], 10, pixels)
    assert pixels.left == 10_000


def test_a_decompression_bomb_is_refused_by_its_header(client):
    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    for minute, side in enumerate((9_500, 30_000)):  # больше предела картинки; больше того, что Pillow вообще откроет
        _attach(f"бомба {side}.png", b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", side, side, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(b"\0" * 100)) + chunk(b"IEND", b""), minute=minute)
    _attach("a.pdf", _pdf(100), minute=5)
    pdf = _open(client)
    assert _widths(pdf) == [100, 595]
    assert pdf.pages[-1].extract_text().count(flow.TOO_BIG) == 2


def test_a_superscript_digit_in_a_name_is_just_a_letter(client):
    _attach("10²3.pdf", _pdf(100))
    _attach("9.pdf", _pdf(90))
    assert _widths(_open(client)) == [90, 100]


def test_two_builds_at_once_the_third_waits_and_is_told_to_repeat(client, monkeypatch):
    running, peak, lock = 0, 0, threading.Lock()

    def build() -> None:
        nonlocal running, peak
        with flow.build_slot():
            with lock:
                running += 1
                peak = max(peak, running)
            time.sleep(0.05)
            with lock:
                running -= 1

    threads = [threading.Thread(target=build) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert (running, peak) == (0, 2)

    _attach("a.pdf", _pdf(100), minute=1)
    monkeypatch.setattr(flow, "WAIT_SECONDS", 0.05)
    with flow.build_slot(), flow.build_slot():
        assert client.get(URL).status_code == 200, "единственный PDF не собирается и места не ждёт"
        _attach("b.pdf", _pdf(200), minute=2)
        busy = client.get(URL)
        assert busy.status_code == 503 and busy.text == flow.BUSY and busy.headers["content-type"].startswith("text/plain")
    monkeypatch.setattr(flow, "one_file", lambda *_: (_ for _ in ()).throw(RuntimeError("сбой")))
    for _ in range(3):  # сбой сборки место освобождает
        with pytest.raises(RuntimeError):
            client.get(URL)
    monkeypatch.undo()
    assert _widths(_open(client)) == [100, 200]


def test_a_file_detached_while_the_kd_is_built_is_simply_not_there(client):
    items = [flow.Source(KitDocument(uuid4(), PROJECT, "КБ1", name, "", 1, NOW, "Тест"), is_pdf=True) for name in ("a", "b")]
    content, placed = flow.one_file("КД", items, lambda document: _pdf(100) if document.file_name == "a" else None)
    assert _widths(PdfReader(io.BytesIO(content))) == [100] and len(placed) == 1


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


@pytest.mark.parametrize("broken", [
    lambda group: IndirectObject(999, 0, None), lambda group: NullObject(), lambda group: ArrayObject(),
    lambda group: {"/OCGs": NameObject("/x"), "/D": DictionaryObject()}, lambda group: {"/OCGs": ArrayObject([group]), "/D": NameObject("/x")},
    lambda group: {"/OCGs": ArrayObject([group])}, lambda group: {"/OCGs": ArrayObject([group]), "/D": DictionaryObject({NameObject("/OFF"): NameObject("/x")})},
    lambda group: {"/OCGs": ArrayObject([IndirectObject(998, 0, None), NullObject(), group]), "/D": DictionaryObject({
        NameObject("/OFF"): ArrayObject([IndirectObject(997, 0, None)])})},
], ids=["dangling", "null", "array", "ocgs-name", "d-name", "no-d", "off-name", "dangling-groups"])
def test_broken_layers_do_not_stop_the_drawing(client, broken):
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=842)
    group = writer._add_object(DictionaryObject({NameObject("/Type"): NameObject("/OCG"), NameObject("/Name"): TextStringObject("Рамка")}))
    made = broken(group)
    if isinstance(made, dict) and not isinstance(made, DictionaryObject):
        made = DictionaryObject({NameObject(key): value for key, value in made.items()})
    out = io.BytesIO()
    writer.root_object[NameObject("/OCProperties")] = made
    for item in [made, *(made.get("/OCGs", []) if isinstance(made, DictionaryObject) else []),
                 *(made["/D"].get("/OFF", []) if isinstance(made, DictionaryObject) and isinstance(made.get("/D"), DictionaryObject) else [])]:
        if isinstance(item, IndirectObject) and item.pdf is None:
            item.pdf = writer
    writer.write(out)
    _attach("слои.pdf", out.getvalue())
    _attach("b.pdf", _pdf(200), minute=1)
    assert _widths(_open(client)) == [100, 200]
    assert client.get(f"{URL}/files").status_code == 200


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
