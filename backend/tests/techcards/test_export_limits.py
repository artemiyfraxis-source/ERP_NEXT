"""The size checks of a TECHMAP-GRAPHER export, before anything in the archive is unpacked: both readers (the generator's
«из чертежа» and the import into a position), the refusals over HTTP, and the exports that must keep opening."""

import base64
import json
import tracemalloc
from io import BytesIO
from zipfile import ZIP_BZIP2, ZIP_DEFLATED, ZIP_STORED, ZipFile

import pytest

from app.modules.techcards.grapher_import import GrapherImportError, read_export
from app.shared import archive_limits
from app.shared.archive_limits import MAX_ENTRIES
from app.modules.techcards.harness.exchange import SNAPSHOT_PATH, design_from_export, snapshot_bytes
from app.modules.techcards.harness.schema import HarnessError

from . import grapher_fixture as fx
from .test_harness_api import BASE, _rows, harness_api  # noqa: F401  (fixture)
from .test_operation_card_api import operation_library_api  # noqa: F401  (fixture)

MB = 1024 * 1024
SNAPSHOT = json.dumps(fx.snapshot(), ensure_ascii=False).encode()


def _archive(*entries: tuple[str, bytes], method: int = ZIP_DEFLATED) -> bytes:
    stream = BytesIO()
    with ZipFile(stream, "w", method) as archive:
        for name, content in entries:
            archive.writestr(name, content)
    return stream.getvalue()


def _zeros(name: str, megabytes: int) -> bytes:
    """An archive whose entry `name` unpacks into that many megabytes (a kilobyte packed for each)."""
    stream = BytesIO()
    with ZipFile(stream, "w", ZIP_DEFLATED) as archive, archive.open(name, "w", force_zip64=True) as entry:
        for _ in range(megabytes):
            entry.write(bytes(MB))
    return stream.getvalue()


def _refusal(content: bytes, name: str = "КБ1.techmap-project.zip") -> str:
    """What both readers say; the memory they took is a small part of what the archive unpacks into."""
    said = []
    for read, refused in ((lambda: read_export(content, name), GrapherImportError),
                          (lambda: design_from_export(content, name, index="КБ1", product="708К.4КБ1"), HarnessError)):
        tracemalloc.start()
        try:
            with pytest.raises(refused) as error:
                read()
            assert tracemalloc.get_traced_memory()[1] < 12 * MB
        finally:
            tracemalloc.stop()
        said.append(str(error.value))
    assert said[0] == said[1]
    return said[0]


def test_one_huge_snapshot_is_refused_by_its_declared_size():
    assert _refusal(_zeros(SNAPSHOT_PATH, 100)) == (
        "project/snapshot.json в архиве — 100 МБ после распаковки, больше 30 МБ")


def test_a_huge_file_next_to_the_snapshot_is_refused():
    assert _refusal(_zeros("attachments/plan.dxf", 301)) == "Архив распаковывается в 301 МБ — больше 300 МБ"


def test_many_small_files_are_refused_before_the_archive_is_listed(monkeypatch):
    content = _archive((SNAPSHOT_PATH, SNAPSHOT), *((f"attachments/{number}.txt", b"") for number in range(MAX_ENTRIES)))
    monkeypatch.setattr(archive_limits, "ZipFile", lambda *_args: pytest.fail("the archive must not be listed"))
    assert _refusal(content) == "В архиве 5001 файлов — больше 5000"


def test_an_archive_in_the_archive_is_never_opened():
    inner = _zeros(SNAPSHOT_PATH, 100)
    assert _refusal(_archive((SNAPSHOT_PATH, inner))) == "Не удалось разобрать экспорт TECHMAP-GRAPHER"
    beside = _archive(("attachments/other.zip", inner), (SNAPSHOT_PATH, SNAPSHOT))
    assert read_export(beside, "КБ1.zip")["harnesses"][0]["designation"] == "КБ1"
    with pytest.raises(GrapherImportError, match="В архиве нет project/snapshot.json"):
        read_export(_archive(("other.zip", inner)), "КБ1.zip")


def test_a_header_that_declares_less_than_the_file_holds_does_not_unpack_more():
    content = bytearray(_archive((SNAPSHOT_PATH, bytes(100 * MB))))
    for signature, offset in ((b"PK\x03\x04", 22), (b"PK\x01\x02", 24)):  # the unpacked size in both headers
        at = content.index(signature) + offset
        content[at:at + 4] = (1000).to_bytes(4, "little")
    assert _refusal(bytes(content)) == "Не удалось разобрать экспорт TECHMAP-GRAPHER"


def test_damaged_and_unusual_archives_are_refused_in_russian():
    whole = _archive((SNAPSHOT_PATH, SNAPSHOT))
    broken = bytearray(whole)
    broken[60:200] = bytes(140)
    locked = bytearray(whole)
    for signature, offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):  # the «encrypted» flag
        locked[locked.index(signature) + offset] |= 1
    deep = _archive((SNAPSHOT_PATH, b"[" * 200_000))
    long = _archive((SNAPSHOT_PATH, b'{"harnesses": [' + b"9" * 5_000 + b"]}"))  # longer than Python reads into an int
    for content in (long, bytes(broken), bytes(locked), deep, _archive((SNAPSHOT_PATH, SNAPSHOT), method=ZIP_BZIP2)):
        assert _refusal(content) == "Не удалось разобрать экспорт TECHMAP-GRAPHER"


def test_the_upload_limit_names_the_size_of_the_file():
    assert _refusal(bytes(30 * MB + 1), "snapshot.json") == "Файл 30,1 МБ — больше 30 МБ"
    assert _refusal(b"") == "Файл пустой"


def test_exports_within_the_limits_give_the_same_bytes():
    for method in (ZIP_DEFLATED, ZIP_STORED):
        assert snapshot_bytes(_archive((SNAPSHOT_PATH, SNAPSHOT), method=method), "КБ1.techmap-project.zip") == SNAPSHOT
    assert snapshot_bytes(SNAPSHOT, "snapshot.JSON") == SNAPSHOT
    largest = SNAPSHOT + b" " * (30 * MB - len(SNAPSHOT))
    assert snapshot_bytes(_archive((SNAPSHOT_PATH, largest)), "КБ1.zip") == largest


TOO_LARGE = "project/snapshot.json в архиве — 100 МБ после распаковки, больше 30 МБ"


def test_the_import_into_a_position_answers_422_and_saves_nothing(harness_api):  # noqa: F811
    client, factory, _clock = harness_api
    response = client.post(f"{BASE}/КБ1/import", json={
        "file_name": "p.techmap-project.zip", "content_b64": base64.b64encode(_zeros(SNAPSHOT_PATH, 100)).decode()})
    assert (response.status_code, response.json()["detail"]) == (422, TOO_LARGE)
    assert _rows(factory) == []


def test_the_generator_import_answers_422(operation_library_api):  # noqa: F811
    response = operation_library_api.post("/api/techcards/grapher/import", json={
        "filename": "p.techmap-project.zip", "components": [],
        "content_base64": base64.b64encode(_zeros(SNAPSHOT_PATH, 100)).decode()})
    assert (response.status_code, response.json()["detail"]) == (422, TOO_LARGE)
