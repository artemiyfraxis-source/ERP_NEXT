"""Attach project drawings from the project's Google Drive folder (read-only on Drive)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
import re
from typing import Protocol

from app.modules.requests.google_drive import DriveEntry, DriveError, drive_folder_id
from app.modules.techcards.kitsets import KitDocument, KitsetNotFound, KitsetValidationError, item_id
from app.shared.identity import Actor
from app.workflows.folders_from_calc import NO_CALC, FolderError, find_folder, save_folder
from app.workflows import project_kitset as flow


FOLDER_MIME_TYPE = "application/vnd.google-apps.folder"
PDF_MIME_TYPE = "application/pdf"
# Two forms of a decimal designation in a name: the six-part one («БЦТС.002.02.00000.201.00») and the classic ЕСКД one —
# developer code, six digits of the classifier, three of the serial, optionally the execution («НСАМ.685621.028»,
# «НСАМ.685621.028-01»; owner 14.12.2026, 389К.3: the pull attached nothing and said nothing). The execution is part
# of the designation: a «-01» drawing is not the drawing of the base assembly.
DECIMAL_DESIGNATION_RE = re.compile(
    r"(?<![А-ЯЁA-Z0-9])(?P<designation>[А-ЯЁA-Z]{2,6}\.(?:\d{3}\.\d{2}\.\d{5}\.\d{3}\.\d{2}|\d{6}\.\d{3}(?:-\d{2,3})?))(?!\d)",
    re.IGNORECASE,
)
# A word starting with one of these (not a substring: «Folder», «Holder» stay in).
SKIPPED_SUBFOLDER = re.compile(r"(?<![а-яёa-z])(стар|неакт|архив|old(?![a-z]))")


class DriveFolderReader(Protocol):
    def parent_folder(self, file_id: str) -> tuple[str, str] | None: ...

    def list_folder(self, folder_id: str) -> list[DriveEntry]: ...

    def download(self, file_id: str): ...


@dataclass(frozen=True)
class KdPullResult:
    attached: list[tuple[str, str]]
    already_present: int
    assemblies_without_files: list[str]
    # Assemblies whose name carries no decimal designation: nothing can be matched to them, and the person must see it.
    assemblies_without_designation: list[str]
    files_unmatched: list[str]
    failed: list[str]
    changed: list[str]
    folder_url: str
    folder_found_now: bool


def _is_pdf(entry: DriveEntry) -> bool:
    return entry.name.casefold().endswith(".pdf") or entry.mime_type.casefold() == PDF_MIME_TYPE


def _skip_subfolder(name: str) -> bool:
    return SKIPPED_SUBFOLDER.search(name.casefold()) is not None


def _files_in_folder(reader: DriveFolderReader, folder_id: str, failed: list[str]) -> list[DriveEntry]:
    """PDFs from the root and two child levels, omitting obsolete branches. An unreadable subfolder is reported in
    `failed` and skipped; an unreadable root raises."""
    found: dict[str, DriveEntry] = {}

    def walk(current_id: str, depth: int, name: str = "") -> None:
        try:
            entries = reader.list_folder(current_id)
        except DriveError:
            if depth == 0:
                raise
            failed.append(f"папка «{name}»")
            return
        for entry in entries:
            if entry.mime_type == FOLDER_MIME_TYPE:
                if depth < 2 and not _skip_subfolder(entry.name):
                    walk(entry.id, depth + 1, entry.name)
                continue
            if not _is_pdf(entry):
                continue
            previous = found.get(entry.name)
            if previous is None or entry.modified_time > previous.modified_time:
                found[entry.name] = entry

    walk(folder_id, 0)
    return sorted(found.values(), key=lambda entry: (entry.name.casefold(), entry.id))


def _designation(name: str) -> str:
    matched = DECIMAL_DESIGNATION_RE.search(name)
    return matched.group("designation").casefold() if matched else ""


def _same_file_attached(techcards_uow: Callable, project: str, documents: list[KitDocument], content: bytes) -> bool:
    """The same bytes already sit at this assembly under another name (e.g. uploaded by hand with «＋ файл»)."""
    candidates = [document for document in documents if document.size == len(content)]
    if not candidates:
        return False
    with techcards_uow() as uow:
        for document in candidates:
            found = uow.kitsets.document_content(project, document.id)
            if found is not None and found[1] == content:
                return True
    return False


def pull_kd(
    project: str,
    reader: DriveFolderReader,
    techcards_uow: Callable,
    production_uow: Callable,
    actor: Actor,
    now: datetime,
) -> KdPullResult:
    """Find project drawings on Drive and attach only files not already stored in the kitset."""
    with techcards_uow() as uow:
        kitset = uow.kitsets.get(project)
        if kitset is None:
            raise KitsetNotFound(f"Карточка набора «{project}» не найдена")
        documents = uow.kitsets.documents(kitset.project)

    folder_url = kitset.folder_url
    folder_found_now = False
    folder_id = drive_folder_id(folder_url)
    if not folder_id:
        if folder_url:
            raise FolderError("В ссылке на папку проекта нет папки Google Диска")
        if not kitset.calc_source:
            raise FolderError(NO_CALC)
        found = find_folder(reader, kitset.calc_source)
        save_folder(techcards_uow, production_uow, kitset.project, found.url, actor, now, found_by_calc=True)
        folder_url = found.url
        folder_id = drive_folder_id(folder_url)
        folder_found_now = True

    failed: list[str] = []
    changed: list[str] = []
    files = _files_in_folder(reader, folder_id, failed)
    assembly_designations = {
        assembly.index: _designation(assembly.name)
        for assembly in kitset.assemblies
        if _designation(assembly.name)
    }
    matched: dict[str, list[DriveEntry]] = {index: [] for index in assembly_designations}
    files_unmatched: list[str] = []
    for entry in files:
        designation = _designation(entry.name)
        if not designation:
            continue
        indexes = [index for index, value in assembly_designations.items() if value == designation]
        if not indexes:
            files_unmatched.append(entry.name)
            continue
        for index in indexes:
            matched[index].append(entry)

    existing = {document.file_name for document in documents}
    by_index: dict[str, list[KitDocument]] = {}
    for document in documents:
        by_index.setdefault(document.item_index, []).append(document)
    attached: list[tuple[str, str]] = []
    stored_size = {document.file_name: document.size for document in documents}
    already_present = 0
    for index, entries in matched.items():
        for entry in entries:
            stored_name = f"{item_id(kitset.project, index)} — {entry.name.strip() or 'КД'}"
            if stored_name in existing:
                # Same name, other size: the drawing was re-saved on Drive. Report it, never replace silently.
                if entry.size is not None and stored_name in stored_size and stored_size[stored_name] != entry.size:
                    changed.append(f"{index}: {entry.name}")
                else:
                    already_present += 1
                continue
            try:
                download = reader.download(entry.id)
            except DriveError:
                failed.append(entry.name)
                continue
            if _same_file_attached(techcards_uow, kitset.project, by_index.get(index, []), download.content):
                already_present += 1
                continue
            try:
                flow.attach_document(
                    kitset.project, index, entry.name, download.mime_type or entry.mime_type, download.content,
                    actor, now, techcards_uow,
                    audit_extra={"source": "Google Диск", "drive_file_id": entry.id},
                )
            except KitsetValidationError:  # e.g. a file over the КД size limit — skip it, keep the rest
                failed.append(entry.name)
                continue
            existing.add(stored_name)
            attached.append((index, entry.name))

    return KdPullResult(
        attached=attached,
        already_present=already_present,
        assemblies_without_files=[index for index in assembly_designations if not matched[index]],
        assemblies_without_designation=[
            assembly.index for assembly in kitset.assemblies if assembly.index not in assembly_designations
        ],
        files_unmatched=files_unmatched,
        failed=failed,
        changed=changed,
        folder_url=folder_url,
        folder_found_now=folder_found_now,
    )
