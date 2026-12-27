"""Файл УПД — по содержимому (обход 26.12.2026, INT-04): текст под любым именем не УПД и отправку не закрывает; настоящий скан,
снимок телефона и файл ЭДО проходят."""

from __future__ import annotations

import base64
import io
import zipfile

import pytest
from sqlalchemy import select, update

from app.main import app
from app.modules.shipping.infrastructure import ShippingFileRow, SqlAlchemyUpdFileRepository
from app.shared.file_types import is_upd_document
from tests.shipping.test_api import shipping_api  # noqa: F401 — fixture
from tests.shipping.test_documents_api import _shipment, _stocked
from tests.shipping.test_project_ship import PROJECT, _body, _card, _ship, _snapshot, _stock, env  # noqa: F401
from tests.shipping.test_upd_files import _upload
from tests.test_stored_files import PNG

EDO = '<?xml version="1.0" encoding="windows-1251"?>\n<Файл ИдФайл="ON_NSCHFDOPPR_1" ВерсФорм="5.03"><Документ/></Файл>'
REFUSAL = "Это не файл УПД"


def zipped(**files: bytes) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name.replace("__", "."), content)
    return buffer.getvalue()


def _broken_lzma() -> bytes:
    """ZIP со сжатием LZMA, у которого испорчены сами данные: распаковщик бросает `LZMAError`."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_LZMA) as archive:
        archive.writestr("upd.pdf", b"%PDF-1.7 " + bytes(range(256)) * 20)
    content = bytearray(buffer.getvalue())
    start = 30 + len("upd.pdf") + 4 + 5  # заголовок файла, имя, свойства LZMA
    content[start:start + 40] = b"\xff" * 40
    return bytes(content)


REAL = {
    "pdf": b"%PDF-1.7\n1 0 obj", "pdf 1C": b"\xef\xbb\xbf prefix\n%PDF-1.4\n", "png": PNG, "jpg": b"\xff\xd8\xff\xe0\x00\x10JFIF",
    "heic": b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic", "tiff": b"II*\x00\x08\x00\x00\x00",
    "xml 1251": EDO.encode("windows-1251"), "xml utf-8": EDO.encode("utf-8-sig"), "xml utf-16": EDO.encode("utf-16"),
    "zip xml": zipped(ON_NSCHFDOPPR_1__xml=EDO.encode("windows-1251"), sign__sgn=b"\x30\x82"), "zip pdf": zipped(upd__pdf=b"%PDF-1.7 print"),
    "zip jpg": zipped(page1__jpg=b"\xff\xd8\xff\xe0\x00\x10JFIF"), "zip png": zipped(page1__png=PNG),
    "bmp": b"BM" + (58).to_bytes(4, "little") + bytes(4) + (54).to_bytes(4, "little") + (40).to_bytes(4, "little") + bytes(40),
}
FAKE = {
    "text": b"hello", "text 1251": "УПД № 77".encode("windows-1251"), "html": b"<!doctype html><html><body>hi</body></html>",
    "svg": b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>", "program": b"MZ\x90\x00",
    "other xml": b"<?xml version='1.0'?><note>hello</note>", "word": zipped(**{"[Content_Types]__xml": b"<Types/>", "word/document__xml": b"<w:document/>", "word/media/image1__png": PNG}),
    "bm text": b"BMW, delivery note number 77 and some more words", "broken lzma": _broken_lzma(),
    "empty zip": zipped(), "broken zip": b"PK\x03\x04 not a zip", "riff": b"RIFF\x00\x00\x00\x00WAVE", "video": b"\x00\x00\x00\x18ftypmp42",
}


@pytest.mark.parametrize("name", REAL)
def test_a_real_document_is_taken(name):
    assert is_upd_document(REAL[name])


@pytest.mark.parametrize("name", FAKE)
def test_anything_else_is_not(name):
    assert not is_upd_document(FAKE[name])


SIGNED = b"\x30\x82\x05\x00\x06\x09\x2a\x86\x48\x86\xf7\x0d\x01\x07\x02\xa0\x82" + bytes(60)


@pytest.mark.parametrize("content,name", [(SIGNED, "upd.pdf"), (SIGNED, "ON_NSCHFDOPPR_1.xml.p7s"), (b"MIIFAAYJKoZIhvcNAQcC", "upd.sig"),
                                          (b"-----BEGIN PKCS7-----\nMIIF", "sign.txt")])
def test_a_signature_alone_is_refused_in_its_own_words(shipping_api, content, name):  # noqa: F811
    client = shipping_api
    refused = _upload(client, _paper(client), content=content, name=name)
    assert refused.status_code == 422 and refused.json()["detail"].startswith("Это файл подписи, а не УПД: приложите сам документ")


@pytest.mark.parametrize("name", ["pdf", "xml 1251", "xml utf-16", "zip xml", "jpg", "tiff"])
def test_a_real_document_with_a_signature_name_is_still_taken(shipping_api, name):  # noqa: F811
    client = shipping_api
    assert _upload(client, _paper(client), content=REAL[name], name="upd.sig").status_code == 200


def test_a_broken_archive_is_a_refusal_not_a_crash(shipping_api):  # noqa: F811
    client = shipping_api
    refused = _upload(client, _paper(client), content=FAKE["broken lzma"], name="upd.zip")
    assert refused.status_code == 422 and refused.json()["detail"].startswith(REFUSAL)


def _paper(client):
    good = _stocked(client, accepted="5")
    return _shipment(client, [{"good_id": good["id"], "quantity": "5"}], upd_type="БУМАГА", upd_number="77", carrier="Курьер (наш)")


@pytest.mark.parametrize("name", ["bad.txt", "upd.pdf"])
def test_a_text_file_is_refused_whatever_its_name_and_the_shipment_stays(shipping_api, name):  # noqa: F811
    client = shipping_api
    shipment = _paper(client)
    refused = _upload(client, shipment, content=b"hello", name=name)
    assert refused.status_code == 422 and refused.json()["detail"].startswith(REFUSAL)
    now = client.get("/api/shipping/shipments").json()["shipments"][0]
    assert (now["version"], now["upd_url"], now["missing_ship"]) == (shipment["version"], "", ["файл УПД"])
    assert client.post(f"/api/shipping/shipments/{shipment['id']}/ship", json={"version": shipment["version"]}).status_code == 422


def test_the_card_and_the_one_step_shipping_refuse_a_text_too(env):  # noqa: F811
    client, sessions = env
    good = _stock(client)
    _card(client, upd_type="БУМАГА", shipping_point="Москва")
    text = base64.b64encode(b"hello").decode()
    before = _snapshot(sessions)
    to_card = client.post("/api/shipping/upd-files", json={"project": PROJECT, "file_name": "УПД.pdf", "content_base64": text})
    at_once = _ship(client, _body([(good, "6")], addressee_version=1, documents={"upd_number": "77"}, ship=True,
                                  upd_file={"file_name": "УПД.pdf", "content_base64": text}))
    for refused in (to_card, at_once):
        assert refused.status_code == 422 and refused.json()["detail"].startswith(REFUSAL)
    assert _snapshot(sessions) == before


def _ship_with_stored(client, content):
    """Отправка, у которой файл лежит ещё с тех пор, когда содержимое не проверяли."""
    shipment = _upload(client, _paper(client)).json()["shipment"]
    with app.state.shipping_uow_factory() as uow:
        uow.session.execute(update(ShippingFileRow).values(content=content))
        uow.commit()
    return client.post(f"/api/shipping/shipments/{shipment['id']}/ship", json={"version": shipment["version"]}).json()


def test_an_old_fake_file_does_not_close_the_shipment_and_the_answer_says_why(shipping_api):  # noqa: F811
    client = shipping_api
    left = _ship_with_stored(client, b"hello")
    assert (left["closed"], left["shipment"]["status"]) == (False, "Отгружена")
    assert left["why"] == "Нельзя закрыть: приложенный файл — не УПД. Замените его на PDF, фото или файл ЭДО"
    # Причина — в самой отправке: в этом ответе, в ответе о ней одной и после правки №, когда вносить больше нечего.
    one = lambda: client.get("/api/shipping/shipments", params={"shipment": left["shipment"]["id"]}).json()["shipments"][0]  # noqa: E731
    assert left["shipment"]["not_closed_why"] == one()["not_closed_why"] == left["why"]
    documents = {"upd_type": "БУМАГА", "upd_url": left["shipment"]["upd_url"], "track_number": ""}
    path = f"/api/shipping/shipments/{left['shipment']['id']}/documents"
    without = client.put(path, json={"version": left["shipment"]["version"], "upd_number": "", **documents}).json()["shipment"]
    assert "not_closed_why" not in without and "not_closed_why" not in one()  # не хватает и № — это видно по полям
    left["shipment"] = client.put(path, json={"version": without["version"], "upd_number": "78", **documents}).json()["shipment"]
    assert (left["shipment"]["status"], left["shipment"]["not_closed_why"]) == ("Отгружена", left["why"])
    url = f"/api/shipping/shipments/{left['shipment']['id']}"
    by_hand = client.post(f"{url}/close", json={"version": left["shipment"]["version"]})
    assert by_hand.status_code == 422 and by_hand.json()["detail"] == left["why"]
    # Настоящий файл — и отправка закрывается сама.
    closed = _upload(client, left["shipment"]).json()["shipment"]
    assert closed["status"] == "Закрыта" and "not_closed_why" not in closed and "not_closed_why" not in one()


def test_the_list_opens_no_file(shipping_api, monkeypatch):  # noqa: F811
    """Доска перечитывает список постоянно, а файл — до 20 МБ: причину незакрытия говорит только ответ об одной отправке."""
    client = shipping_api
    left = _ship_with_stored(client, b"hello")
    opened = []
    read = SqlAlchemyUpdFileRepository.get
    monkeypatch.setattr(SqlAlchemyUpdFileRepository, "get", lambda self, file_id: opened.append(file_id) or read(self, file_id))
    (row,) = client.get("/api/shipping/shipments").json()["shipments"]
    assert opened == [] and "not_closed_why" not in row and row["status"] == "Отгружена"
    (row,) = client.get("/api/shipping/shipments", params={"shipment": left["shipment"]["id"]}).json()["shipments"]
    assert len(opened) == 1 and row["not_closed_why"] == left["why"]


def test_a_lost_file_does_not_close_and_a_link_of_a_moved_shipment_still_does(shipping_api):  # noqa: F811
    client = shipping_api
    good = _stocked(client, accepted="5")
    for number, (link, status) in enumerate((("/api/shipping/files/00000000-0000-0000-0000-000000000009", "Отгружена"),
                                             ("https://files.example/upd.pdf", "Закрыта"))):
        made = _shipment(client, [{"good_id": good["id"], "quantity": "1"}], upd_type="БУМАГА", upd_number=str(number), upd_url=link, carrier="Курьер (наш)")
        shipped = client.post(f"/api/shipping/shipments/{made['id']}/ship", json={"version": made["version"]})
        assert shipped.json()["shipment"]["status"] == status


def test_an_edo_file_is_kept_as_a_download_and_closes(shipping_api):  # noqa: F811
    client = shipping_api
    left = _ship_with_stored(client, REAL["xml 1251"])
    assert left["shipment"]["status"] == "Закрыта"
    with app.state.shipping_uow_factory() as uow:
        assert uow.session.scalar(select(ShippingFileRow.content)) == REAL["xml 1251"]
