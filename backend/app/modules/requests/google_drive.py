"""Read-only Google Drive reader for project folders and stored drawings.

It signs in as the «erp-reader» service account (``ERP_GOOGLE_SERVICE_ACCOUNT_JSON``, JWT on pure Python +
``httpx``, see `google_sheets`) with the ``drive.readonly`` scope and makes GET requests only: file metadata,
folder listings and ``alt=media``. Nothing is ever created, changed or trashed on Drive. Tests run it over
``httpx.MockTransport``.
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass
from typing import Callable
import re
from urllib.parse import parse_qs, quote, urlparse

import httpx

from .application import CalcSheetError
from .google_sheets import ENV_VAR, ServiceAccount, load_service_account

SCOPE = "https://www.googleapis.com/auth/drive.readonly"
FILES_API = "https://www.googleapis.com/drive/v3/files"
TIMEOUT_SECONDS = 120.0


class DriveError(RuntimeError):
    """``kind``: ``config`` (no key / key refused), ``missing`` (no file or no access to it), ``upstream``."""

    def __init__(self, message: str, kind: str = "upstream"):
        super().__init__(message)
        self.kind = kind


_PATH_ID = re.compile(r"/d/([A-Za-z0-9_-]{10,})")
_FOLDER_PATH_ID = re.compile(r"/folders/([A-Za-z0-9_-]{10,})")  # also /drive/u/0/folders/<id>
_BARE_ID = re.compile(r"^[A-Za-z0-9_-]{10,}$")


def drive_file_id(url: str) -> str:
    """Id файла из ссылки Google Таблиц/Диска: ``/d/<id>/…`` или ``?id=<id>`` (``open?id=``, ``uc?id=``); иначе пусто."""
    text = str(url or "").strip()
    found = _PATH_ID.search(urlparse(text).path)
    if found:
        return found.group(1)
    ids = parse_qs(urlparse(text).query).get("id") or []
    return ids[0] if ids and _BARE_ID.match(ids[0]) else ""


def drive_folder_id(url: str) -> str:
    """Id папки из ``drive.google.com/drive/folders/<id>`` или ``?id=<id>``; иначе пусто."""
    text = str(url or "").strip()
    found = _FOLDER_PATH_ID.search(urlparse(text).path)
    if found:
        return found.group(1)
    ids = parse_qs(urlparse(text).query).get("id") or []
    return ids[0] if ids and _BARE_ID.match(ids[0]) else ""


@dataclass(frozen=True)
class DriveDownload:
    name: str
    mime_type: str
    content: bytes


@dataclass(frozen=True)
class DriveEntry:
    id: str
    name: str
    mime_type: str
    modified_time: str
    size: int | None = None


class GoogleDriveReader:
    """Drive API v3, GET only: `files.get` for the name and type, `files.get?alt=media` for the bytes."""

    def __init__(
        self,
        account: ServiceAccount,
        client: httpx.Client | None = None,
        clock: Callable[[], float] = time.time,
    ):
        self.account = account
        self._client = client or httpx.Client(timeout=TIMEOUT_SECONDS)
        self._clock = clock
        self._token = ""
        self._token_expires = 0.0
        self._lock = threading.Lock()

    def _access_token(self) -> str:
        with self._lock:
            now = self._clock()
            if self._token and now < self._token_expires - 60:
                return self._token
            try:
                response = self._client.post(self.account.token_uri, data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                    "assertion": self.account.assertion(int(now), SCOPE),
                })
            except httpx.HTTPError as error:
                raise DriveError("Google не ответил на вход сервисного аккаунта — повторите позже.") from error
            if response.status_code != 200:
                raise DriveError(
                    f"Google отклонил вход {self.account.client_email} (HTTP {response.status_code}) — "
                    f"проверьте {ENV_VAR}.",
                    "config",
                )
            body = response.json()
            self._token = str(body.get("access_token") or "")
            self._token_expires = now + float(body.get("expires_in") or 3600)
            return self._token

    def _get(self, file_id: str, params: list[tuple[str, str]]) -> httpx.Response:
        try:
            response = self._client.get(
                f"{FILES_API}/{quote(file_id, safe='')}",
                params=[*params, ("supportsAllDrives", "true")],
                headers={"Authorization": f"Bearer {self._access_token()}"},
            )
        except httpx.HTTPError as error:
            raise DriveError("Google Диск не ответил — повторите позже.") from error
        if response.status_code in (403, 404):
            raise DriveError(
                f"Файл {file_id} не найден на Диске или {self.account.client_email} не может его прочитать "
                f"(HTTP {response.status_code}).",
                "missing",
            )
        if response.status_code >= 300:
            raise DriveError(f"Google Диск ответил ошибкой HTTP {response.status_code} на файл {file_id}.")
        return response

    def download(self, file_id: str) -> DriveDownload:
        meta = self._get(file_id, [("fields", "id,name,mimeType,size")]).json()
        if str(meta.get("mimeType") or "").startswith("application/vnd.google-apps."):
            # A native Google Doc/Sheet has no bytes to download (`alt=media` answers 403); КД uploads never are.
            raise DriveError(f"Файл {file_id} — документ Google ({meta.get('mimeType')}), не файл.", "missing")
        content = self._get(file_id, [("alt", "media")]).content
        return DriveDownload(
            name=str(meta.get("name") or ""),
            mime_type=str(meta.get("mimeType") or "") or "application/octet-stream",
            content=content,
        )

    def list_folder(self, folder_id: str) -> list[DriveEntry]:
        """All direct children of a Drive folder, including items in shared drives."""
        if not re.fullmatch(r"[A-Za-z0-9_-]+", str(folder_id or "")):  # goes into the `q` query — no quotes
            raise DriveError(f"Не похоже на id папки Google Диска: {folder_id!r}", "missing")
        page_token = ""
        entries: list[DriveEntry] = []
        while True:
            params = [
                ("q", f"'{folder_id}' in parents and trashed=false"),
                ("fields", "nextPageToken,files(id,name,mimeType,modifiedTime,size)"),
                ("supportsAllDrives", "true"),
                ("includeItemsFromAllDrives", "true"),
            ]
            if page_token:
                params.append(("pageToken", page_token))
            try:
                response = self._client.get(
                    FILES_API,
                    params=params,
                    headers={"Authorization": f"Bearer {self._access_token()}"},
                )
            except httpx.HTTPError as error:
                raise DriveError("Google Диск не ответил — повторите позже.") from error
            if response.status_code in (403, 404):
                raise DriveError(
                    f"Папка {folder_id} не найдена на Диске или {self.account.client_email} не может её прочитать "
                    f"(HTTP {response.status_code}).",
                    "missing",
                )
            if response.status_code >= 300:
                raise DriveError(f"Google Диск ответил ошибкой HTTP {response.status_code} на папку {folder_id}.")
            body = response.json()
            entries.extend(DriveEntry(
                id=str(item.get("id") or ""),
                name=str(item.get("name") or ""),
                mime_type=str(item.get("mimeType") or ""),
                modified_time=str(item.get("modifiedTime") or ""),
                size=int(item["size"]) if str(item.get("size") or "").isdigit() else None,
            ) for item in body.get("files") or [])
            page_token = str(body.get("nextPageToken") or "")
            if not page_token:
                return entries

    def parent_folder(self, file_id: str) -> tuple[str, str] | None:
        """Прямая папка файла: ``(id, имя)``; ``None`` — у файла нет папки, видимой сервисному аккаунту."""
        meta = self._get(file_id, [("fields", "parents,name")]).json()
        parents = meta.get("parents") or []
        if not parents:
            return None
        folder_id = str(parents[0])
        try:
            name = str(self._get(folder_id, [("fields", "name")]).json().get("name") or "")
        except DriveError as error:
            if error.kind != "missing":  # папка видна как родитель, но имя не читается — id достаточно для ссылки
                raise
            name = ""
        return folder_id, name


def drive_reader_from_env() -> GoogleDriveReader:
    """The «erp-reader» key from ``ERP_GOOGLE_SERVICE_ACCOUNT_JSON`` (the JSON itself or a path to it)."""
    try:
        account = load_service_account(os.getenv(ENV_VAR, ""))
    except CalcSheetError as error:
        raise DriveError(str(error), "config") from error
    return GoogleDriveReader(account)
