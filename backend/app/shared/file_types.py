"""What a stored file really is, read from its bytes (magic numbers) — never from the MIME the uploader declared.

Pure rules shared by the upload commands (the type a new file is kept under) and `stored_files.file_response` (how it
is served). Only a PDF and raster pictures count as viewable; everything else is `application/octet-stream`.
"""

from __future__ import annotations

import re
import zlib
from lzma import LZMAError
from io import BytesIO
from zipfile import BadZipFile, ZipFile

OCTET_STREAM = "application/octet-stream"
# Viewable in the tab: formats the browser renders without running page scripts in the ERP origin.
INLINE_TYPES = frozenset({"application/pdf", "image/png", "image/jpeg", "image/gif", "image/webp"})


def sniffed_type(content: bytes) -> str | None:
    """The viewable type the bytes really are (magic numbers), or None — not a PDF or a raster picture."""
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    # PDF readers accept a header within the first KB (some 1С exports carry a prefix); served as application/pdf
    # with nosniff, such a file opens only in the PDF viewer whatever else its bytes contain.
    if b"%PDF-" in content[:1024]:
        return "application/pdf"
    return None


def stored_content_type(content: bytes) -> str:
    """The type a new upload is kept under: the sniffed viewable type, else `application/octet-stream`."""
    return sniffed_type(content) or OCTET_STREAM


# Фото и сканы, которые браузер не показывает, но это настоящий снимок документа: HEIC телефона, TIFF сканера.
_HEIF_BRANDS = frozenset({b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1", b"avif"})
_ZIP_ENTRIES = 200  # выгрузка ЭДО — десяток файлов: документ, подписи, печатная форма
_EDO_ROOT = re.compile("<(?:[A-Za-z_][\\w.-]*:)?Файл[\\s>/]")  # корень формализованного документа ФНС


def _is_edo_xml(head: bytes) -> bool:
    """Начало XML документа ФНС — корень «Файл» (так его пишут все операторы ЭДО), в UTF-8, UTF-16 или windows-1251."""
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return bool(_EDO_ROOT.search(head[: len(head) // 2 * 2].decode("utf-16", "ignore")))
    return head.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"<") and any(
        _EDO_ROOT.search(head.decode(encoding, "ignore")) for encoding in ("utf-8", "windows-1251"))


def _is_document_archive(content: bytes) -> bool:
    """ZIP с УПД внутри: документ ФНС, PDF или снимок. Читается только начало каждого файла — распаковывать архив незачем.
    Документ Word или Excel — тоже ZIP, и картинка в нём не делает его УПД."""
    try:
        with ZipFile(BytesIO(content)) as archive:
            entries = archive.infolist()[:_ZIP_ENTRIES]
            if any(entry.filename == "[Content_Types].xml" for entry in entries):
                return False
            for entry in entries:
                if entry.is_dir() or entry.flag_bits & 1:  # папка или зашифрованный файл
                    continue
                with archive.open(entry) as file:
                    head = file.read(4096)
                if sniffed_type(head) is not None or _is_edo_xml(head):
                    return True
    except (BadZipFile, zlib.error, LZMAError, NotImplementedError, OSError, RuntimeError, ValueError, EOFError):
        return False
    return False


def _is_bmp(content: bytes) -> bool:
    """BMP — по всему заголовку: две буквы «BM» бывают и в тексте."""
    return content[:2] == b"BM" and content[6:10] == bytes(4) and int.from_bytes(content[14:18], "little") in (12, 40, 52, 56, 64, 108, 124)


_CMS_SIGNED = b"\x06\x09\x2a\x86\x48\x86\xf7\x0d\x01\x07\x02"  # OID signedData


def is_signature(content: bytes, file_name: str = "") -> bool:
    """Отдельный файл электронной подписи (.p7s, .sig, .sgn): в ЭДО он лежит рядом с документом, и его прикладывают по ошибке."""
    if sniffed_type(content) is not None:
        return False
    named = file_name.strip().casefold().endswith((".p7s", ".sig", ".sgn"))
    return named or (content[:1] == b"\x30" and _CMS_SIGNED in content[:32]) or content.lstrip().startswith((b"-----BEGIN PKCS7", b"-----BEGIN CMS"))


def is_upd_document(content: bytes) -> bool:
    """Файл УПД — по содержимому: PDF, снимок (JPG, PNG, WebP, GIF, HEIC, TIFF, BMP) или файл ЭДО (XML документа ФНС, ZIP с ним, с PDF или снимком).
    Текст под любым именем, страница, SVG, документ Word — не УПД."""
    if sniffed_type(content) is not None:
        return True
    if content.startswith((b"II*\x00", b"MM\x00*")) or (content[4:8] == b"ftyp" and content[8:12] in _HEIF_BRANDS) or _is_bmp(content):
        return True
    if content.startswith(b"PK\x03\x04"):
        return _is_document_archive(content)
    return _is_edo_xml(content[:4096])
