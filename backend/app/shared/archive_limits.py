"""An uploaded ZIP archive (a .zip, .docx, .xlsx) is measured by its own headers before anything in it is unpacked."""

from __future__ import annotations

import zlib
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile, ZipInfo

MB = 1024 * 1024
MAX_ENTRIES = 5_000
_ENTRY_HEADER = b"PK\x01\x02"  # one per file in the archive's directory


class ArchiveTooLarge(ValueError):
    """Over a limit; the text names the archive's size and the limit in Russian."""


def megabytes(size: int) -> str:
    """«30» / «30,1»: rounded up, so a file over the limit never reads as the limit itself."""
    tenths = -(-size * 10 // MB)
    return f"{tenths // 10},{tenths % 10}" if tenths % 10 else str(tenths // 10)


def read_entry(archive: ZipFile, entry: ZipInfo, limit: int) -> bytes:
    """One file of the archive, unpacked in bounded portions: the size its header declares is checked against the limit
    and never exceeded, whatever is packed. ArchiveTooLarge — over the limit; BadZipFile — damaged, longer than it
    says, or packed in a way that is not read in portions."""
    if entry.file_size > limit:
        raise ArchiveTooLarge(f"{entry.filename} в архиве — {megabytes(entry.file_size)} МБ после распаковки, "
                              f"больше {megabytes(limit)} МБ")
    if entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED):
        raise BadZipFile("compression")
    try:
        with archive.open(entry) as stream:
            payload = stream.read(entry.file_size + 1)
            stream.read(1)  # the end: the sum (CRC) is checked there
        return payload
    except (RuntimeError, ValueError, OSError, EOFError, zlib.error) as error:
        raise BadZipFile(str(error)) from error


def open_archive(content: bytes, unpacked_limit: int, entries_limit: int = MAX_ENTRIES) -> ZipFile:
    """The archive, when all its files together stay within the limits. ArchiveTooLarge — they do not; BadZipFile — not
    an archive. An archive inside the archive is one file; it is never opened."""
    entries = content.count(_ENTRY_HEADER)  # before ZipFile lists them; an uncompressed inner archive counts too
    if entries > entries_limit:
        raise ArchiveTooLarge(f"В архиве {entries} файлов — больше {entries_limit}")
    try:
        archive = ZipFile(BytesIO(content))
    except Exception as error:  # noqa: BLE001 — a made-up version or a name in no encoding raise types of their own
        raise BadZipFile(str(error)) from error
    unpacked = sum(entry.file_size for entry in archive.infolist())
    if unpacked > unpacked_limit:
        archive.close()
        raise ArchiveTooLarge(f"Архив распаковывается в {megabytes(unpacked)} МБ — больше {megabytes(unpacked_limit)} МБ")
    return archive
