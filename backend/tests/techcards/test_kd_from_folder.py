"""Pull project drawing PDFs from the project folder on Google Drive."""

from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace

from app.main import app
from app.modules.requests.google_drive import DriveEntry, DriveError
from app.workflows import kd_from_folder as workflow
from tests.techcards.test_kitset_api import _load, kitset_api  # noqa: F401


URL = "/api/techcards/kitsets/708К.4/documents/from-folder"
FIRST = "БЦТС.002.02.00000.201.00"
SECOND = "ABC.123.45.12345.678.90"


class FakeDrive:
    def __init__(self, *, fail=()):
        self.fail = set(fail)
        self.listed: list[str] = []
        self.downloaded: list[str] = []
        self.entries = {
            "root-folder-id": [
                DriveEntry("old", "КД Старое", "application/vnd.google-apps.folder", ""),
                DriveEntry("obsolete", "Неактуально", "application/vnd.google-apps.folder", ""),
                DriveEntry("new", "КД 2", "application/vnd.google-apps.folder", ""),
                DriveEntry("old-copy", f"{FIRST} - Жгут.pdf", "application/pdf", "2026-10-01T00:00:00Z"),
                DriveEntry("unmatched", "ZZZZ.111.11.11111.111.11.pdf", "application/pdf", "2026-10-01T00:00:00Z"),
            ],
            "new": [
                DriveEntry("first", f"{FIRST} - Жгут.pdf", "application/pdf", "2026-10-02T00:00:00Z"),
                DriveEntry("second", f"{SECOND} СБ.pdf", "application/pdf", "2026-10-02T00:00:00Z"),
                DriveEntry("not-pdf", "прочее.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ""),
            ],
            "old": [DriveEntry("must-not", f"{FIRST} старый.pdf", "application/pdf", "2028-01-01T00:00:00Z")],
            "obsolete": [DriveEntry("must-not-either", f"{SECOND} старый.pdf", "application/pdf", "2028-01-01T00:00:00Z")],
        }

    def parent_folder(self, _file_id):
        return "root-folder-id", "708К.4"

    def list_folder(self, folder_id):
        self.listed.append(folder_id)
        return self.entries[folder_id]

    def download(self, file_id):
        self.downloaded.append(file_id)
        if file_id in self.fail:
            raise DriveError("не прочитался")
        return SimpleNamespace(mime_type="application/pdf", content=b"%PDF-1.4 " + file_id.encode())


def _named_assemblies():
    with app.state.techcards_uow_factory() as uow:
        card = uow.kitsets.get("708К.4")
        assemblies = tuple(replace(item, name=f"Кабельная сборка {designation}") for item, designation in zip(card.assemblies, (FIRST, SECOND)))
        uow.kitsets.save(replace(card, assemblies=assemblies, version=card.version + 1))
        uow.commit()


def test_pull_matches_designations_skips_obsolete_folders_and_is_idempotent(kitset_api):  # noqa: F811
    client, _lot = kitset_api
    _load(client)
    _named_assemblies()
    drive = FakeDrive()
    app.state.drive_reader = drive
    try:
        first = client.post(URL)
        assert first.status_code == 200, first.text
        result = first.json()["res"]
        assert result["attached"] == [["КБ1", f"{FIRST} - Жгут.pdf"], ["КБ2", f"{SECOND} СБ.pdf"]]
        assert result["files_unmatched"] == ["ZZZZ.111.11.11111.111.11.pdf"]
        assert result["folder_found_now"] is True
        assert drive.downloaded == ["first", "second"]
        assert "old" not in drive.listed and "obsolete" not in drive.listed

        again = client.post(URL).json()["res"]
        assert again["attached"] == [] and again["already_present"] == 2
        assert drive.downloaded == ["first", "second"]
    finally:
        del app.state.drive_reader


def test_pull_keeps_going_after_one_download_fails_and_maps_folder_errors_to_422(kitset_api):  # noqa: F811
    client, _lot = kitset_api
    _load(client)
    _named_assemblies()
    app.state.drive_reader = FakeDrive(fail={"first"})
    try:
        response = client.post(URL)
        assert response.status_code == 200, response.text
        assert response.json()["res"]["failed"] == [f"{FIRST} - Жгут.pdf"]
        assert response.json()["res"]["attached"] == [["КБ2", f"{SECOND} СБ.pdf"]]
    finally:
        del app.state.drive_reader

    app.state.drive_reader = FakeDrive()
    try:
        client.put("/api/techcards/kitsets/708К.4/folder", json={"url": "https://example.test/not-drive"})
        response = client.post(URL)
        assert response.status_code == 422 and "Google Диска" in response.json()["detail"]
    finally:
        del app.state.drive_reader


def test_pull_skips_a_file_whose_bytes_are_already_attached_under_another_name(kitset_api):  # noqa: F811
    client, _lot = kitset_api
    _load(client)
    _named_assemblies()
    import base64
    added = client.post("/api/techcards/kitsets/708К.4/documents", json={
        "index": "КБ1", "file_name": "загружен вручную.pdf", "content_type": "application/pdf",
        "content_b64": base64.b64encode(b"%PDF-1.4 first").decode(),
    })
    assert added.status_code == 201, added.text
    app.state.drive_reader = FakeDrive()
    try:
        result = client.post(URL).json()["res"]
        assert result["attached"] == [["КБ2", f"{SECOND} СБ.pdf"]]
        assert result["already_present"] == 1
    finally:
        del app.state.drive_reader


def test_pull_reports_a_folder_the_service_account_cannot_read(kitset_api):  # noqa: F811
    client, _lot = kitset_api
    _load(client)

    class NoAccess(FakeDrive):
        def list_folder(self, folder_id):
            raise DriveError("403", "missing")

    app.state.drive_reader = NoAccess()
    try:
        response = client.post(URL)
        assert response.status_code == 422
        assert response.json()["detail"] == "Нет доступа к папке проекта на Диске у сервисного аккаунта ERP"
    finally:
        del app.state.drive_reader


def test_subfolder_filter_works_on_words_not_substrings():
    assert workflow._skip_subfolder("КД Старое") and workflow._skip_subfolder("Неактуально")
    assert workflow._skip_subfolder("Архив 2025") and workflow._skip_subfolder("old drawings")
    assert not workflow._skip_subfolder("Folder 1") and not workflow._skip_subfolder("Holder")
    assert not workflow._skip_subfolder("КД 2")


def test_folder_link_with_account_segment_is_understood():
    from app.modules.requests.google_drive import drive_folder_id
    assert drive_folder_id("https://drive.google.com/drive/u/0/folders/1Y0QWlTPIQp8fHUeyJ1F") == "1Y0QWlTPIQp8fHUeyJ1F"


def test_same_name_with_other_size_is_reported_not_replaced_and_bad_subfolder_is_skipped(kitset_api):  # noqa: F811
    client, _lot = kitset_api
    _load(client)
    _named_assemblies()
    app.state.drive_reader = FakeDrive()
    try:
        assert client.post(URL).status_code == 200
    finally:
        del app.state.drive_reader

    class Resaved(FakeDrive):
        def __init__(self):
            super().__init__()
            self.entries["new"][0] = replace(self.entries["new"][0], size=999_999)
            self.entries["root-folder-id"].append(DriveEntry("locked", "Чужая", "application/vnd.google-apps.folder", ""))

        def list_folder(self, folder_id):
            if folder_id == "locked":
                raise DriveError("403", "missing")
            return super().list_folder(folder_id)

    drive = Resaved()
    app.state.drive_reader = drive
    try:
        result = client.post(URL).json()["res"]
        assert result["changed"] == [f"КБ1: {FIRST} - Жгут.pdf"]
        assert result["attached"] == [] and result["already_present"] == 1
        assert result["failed"] == ["папка «Чужая»"]
        assert drive.downloaded == []
    finally:
        del app.state.drive_reader
