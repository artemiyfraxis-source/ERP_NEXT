"""«Открыть КД» — вся КД одной КБ одним PDF (владелец 28.12.2026: «сделать так, чтобы КД в один файл сливалось, когда
прикладываешь»).

- `GET /api/techcards/kitsets/{project}/kd/{index}` — PDF в новую вкладку: файлы КБ подряд в том порядке, в каком их
  приложили; PDF — страницами как есть, картинка — листом А4 (многостраничный TIFF — листом на страницу). Собирается при
  каждом открытии: исходные файлы лежат как лежали, «Отвязать» один файл работает по-прежнему. Единственный PDF отдаётся
  своими байтами.
- `GET …/kd/{index}/files` — `{files: [{id, name, pages, reason}]}` в порядке общего файла: `reason` — почему не вошёл
  (для окна «Файлы КД»).

Что страницей не становится (DWG, STEP, архив, повреждённый или запароленный PDF, файл только на Диске, чертёж жгута из
редактора — его рисует браузер), не пропадает молча: последним листом идёт «Не вошли в общий файл» с именем и причиной.
Отвязанный чертёж жгута — не КД КБ, его здесь нет. Google Диск не читается. Права — как у открытия одного файла КД."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from app.modules.techcards.kitsets import KitDocument, document_kind, index_key
from app.shared.fraxis_document import FONTS
from app.shared.http_auth import Principal, projects_view_principal
from app.shared.pdf_pages import more_pages_than
from app.shared.stored_files import file_response

router = APIRouter(prefix="/api/techcards/kitsets", tags=["Проекты"])
Reader = Annotated[Principal, Depends(projects_view_principal)]

BYTES_MAX = 100 * 1024 * 1024  # исходных файлов в одном общем (один файл КД — до 20 МБ)
PAGES_MAX = 500
PICTURE_PIXELS_MAX = 80_000_000  # лист А1 при 300 dpi — 70 Мпикс; размер читается до распаковки
PIXELS_MAX = 300_000_000  # всех картинок общего файла
PICTURES = ("PNG", "JPEG", "TIFF", "BMP", "GIF", "WEBP")
MARGIN_MM = 5.0
_TURN = {3: 180, 6: 90, 8: 270}  # EXIF: как снимок лежит в файле → поворот листа

ONLY_IN_EDITOR = "открывается в ERP"
ONLY_ON_DRIVE = "файл только на Google Диске"
LOCKED = "PDF защищён паролем"
BROKEN = "файл повреждён и не читается"
TOO_BIG = "слишком большой для общего файла"


class NotAPage(ValueError):
    """Файл не становится страницами общего PDF; текст — причина по-русски."""


@dataclass(frozen=True)
class Source:
    document: KitDocument
    content: bytes | None = None
    reason: str = ""

    @property
    def name(self) -> str:
        return re.sub(r"^\S+\s+—\s+", "", self.document.file_name)  # «708К.4КБ1 — СБ.pdf» → «СБ.pdf»


@dataclass(frozen=True)
class Placed:
    """Файл КБ в общем PDF: `pages` листов или причина, почему его там нет."""

    source: Source
    pages: int = 0
    reason: str = ""


def _natural(value: str) -> list:
    return [(0, int(part), "") if part.isdigit() else (1, 0, part.casefold()) for part in re.split(r"(\d+)", value)]


def sources(request: Request, project: str, index: str) -> tuple[str, str, list[Source]]:
    """(номер проекта, КБ, файлы по порядку с содержимым). Чертёж жгута первым, дальше — как прикладывали; приложенные
    разом («Подтянуть из папки») — по имени."""
    factory = getattr(request.app.state, "techcards_uow_factory", None)
    if not callable(factory):
        raise HTTPException(status_code=503, detail="База ERP не настроена")
    key = index_key(index)
    with factory() as uow:
        kitset = uow.kitsets.get(project)
        if kitset is None:
            raise HTTPException(status_code=404, detail={"message": f"Проекта «{project}» в ERP нет", "gone": True})
        documents = [item for item in uow.kitsets.documents(kitset.project)
                     if index_key(item.item_index) == key and document_kind(item) != "harness_unlinked"]
        documents.sort(key=lambda item: (document_kind(item) != "harness", item.uploaded_at, _natural(item.file_name), str(item.id)))
        found: list[Source] = []
        left = BYTES_MAX
        for document in documents:
            if document_kind(document) == "harness":
                found.append(Source(document, reason=ONLY_IN_EDITOR))
            elif not document.stored:
                found.append(Source(document, reason=ONLY_ON_DRIVE))
            elif (document.size or 0) > left:
                found.append(Source(document, reason=TOO_BIG))
            else:
                held = uow.kitsets.document_content(kitset.project, document.id)
                content = held[1] if held else b""
                left -= len(content)
                found.append(Source(document, content, "" if content else BROKEN))
    if not found:
        raise HTTPException(status_code=404, detail=f"У {key} проекта {kitset.project} файлов КД нет")
    return kitset.project, key, found


def _pdf_reader(content: bytes, pages_left: int):
    """PdfReader файла, чьи страницы точно собираются: пробная запись отдельно от общего файла — сбой на середине не
    оставляет в нём половину чертежа."""
    from pypdf import PdfReader, PdfWriter

    try:
        reader = PdfReader(BytesIO(content))
        if reader.is_encrypted:
            try:
                opened = reader.decrypt("")  # закрыт только от правки — открывается пустым паролем
            except Exception:  # noqa: BLE001 — шифр, которого pypdf не знает, для цеха тот же пароль
                opened = 0
            if not opened:
                raise NotAPage(LOCKED)
        if more_pages_than(reader, pages_left):
            raise NotAPage(f"в общем файле больше {PAGES_MAX} страниц не помещается")
        if not len(reader.pages):
            raise NotAPage("в PDF нет страниц")
        trial = PdfWriter()
        trial.append(reader, import_outline=False)
        trial.write(BytesIO())
    except NotAPage:
        raise
    except Exception as error:  # noqa: BLE001 — pypdf raises many types on damaged files
        raise NotAPage(BROKEN) from error
    return reader


def _picture_pages(content: bytes, pages_left: int, pixels_left: int) -> tuple[bytes, int]:
    """(PDF, пикселей) картинки: лист А4 по её длинной стороне, поля 5 мм; снимок JPEG кладётся своими байтами."""
    from fpdf import FPDF
    from PIL import Image, ImageSequence
    from pypdf import PdfReader, PdfWriter

    pdf = FPDF(unit="mm", format="A4")
    pdf.set_auto_page_break(False)
    turns: list[int] = []
    used = 0
    try:
        with Image.open(BytesIO(content), formats=PICTURES) as picture:
            single = picture.format != "TIFF"  # у GIF и WEBP кадры — анимация, а не листы
            for frame in ImageSequence.Iterator(picture):
                width, height = frame.size
                used += width * height
                if width * height > PICTURE_PIXELS_MAX or used > pixels_left:
                    raise NotAPage(TOO_BIG)
                if len(turns) >= pages_left:
                    raise NotAPage(f"в общем файле больше {PAGES_MAX} страниц не помещается")
                frame.load()
                pdf.add_page(orientation="L" if width > height else "P")
                scale = min((pdf.w - 2 * MARGIN_MM) / width, (pdf.h - 2 * MARGIN_MM) / height)
                w, h = width * scale, height * scale
                pdf.image(BytesIO(content) if picture.format == "JPEG" else frame.copy(),
                          x=(pdf.w - w) / 2, y=(pdf.h - h) / 2, w=w, h=h)
                turns.append(_TURN.get(frame.getexif().get(274, 1), 0))
                if single:
                    break
    except NotAPage:
        raise
    except Image.DecompressionBombError as error:
        raise NotAPage(TOO_BIG) from error
    except Exception as error:  # noqa: BLE001 — Pillow raises many types on damaged files
        raise NotAPage(BROKEN) from error
    made = bytes(pdf.output())
    if any(turns):
        writer = PdfWriter(clone_from=PdfReader(BytesIO(made)))
        for page, turn in zip(writer.pages, turns, strict=True):
            page.rotate(turn)
        out = BytesIO()
        writer.write(out)
        made = out.getvalue()
    return made, used


def _is_picture(content: bytes) -> bool:
    return content.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a", b"II*\0", b"MM\0*", b"BM")) or (
        content[:4] == b"RIFF" and content[8:12] == b"WEBP")


def _format_reason(name: str) -> str:
    extension = Path(name).suffix.lstrip(".").upper()
    return f"формат {extension} не переводится в страницы" if extension and len(extension) <= 10 else "формат не переводится в страницы"


def _keep_layers(writer, readers: Iterable) -> None:
    """Слои чертежа (AutoCAD): выключенный в исходном PDF слой остаётся выключенным и в общем."""
    from pypdf.generic import ArrayObject, DictionaryObject, NameObject

    groups, off = ArrayObject(), ArrayObject()
    for reader in readers:
        layers = reader.root_object.get("/OCProperties")
        if layers is None:
            continue
        layers = layers.get_object().clone(writer)
        mine = layers.get("/OCGs", ArrayObject()).get_object()
        config = layers.get("/D", DictionaryObject()).get_object()
        groups.extend(mine)
        if config.get("/BaseState") == "/OFF":
            shown = list(config.get("/ON", ArrayObject()).get_object())
            off.extend(item for item in mine if item not in shown)
        else:
            off.extend(config.get("/OFF", ArrayObject()).get_object())
    if groups:
        writer.root_object[NameObject("/OCProperties")] = DictionaryObject({
            NameObject("/OCGs"): groups,
            NameObject("/D"): DictionaryObject({NameObject("/OFF"): off, NameObject("/Order"): ArrayObject(groups)}),
        })


def _missing_page(title: str, missing: list[Placed]) -> bytes:
    from fpdf import FPDF

    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_margins(20, 20, 20)
    pdf.set_auto_page_break(True, margin=20)
    pdf.add_font("DejaVu", "", str(FONTS / "DejaVuSans.ttf"))
    pdf.add_font("DejaVu", "B", str(FONTS / "DejaVuSans-Bold.ttf"))
    pdf.add_page()

    def line(text: str, size: float, *, bold: bool = False, link: str = "") -> None:
        pdf.set_font("DejaVu", "B" if bold else "", size)
        pdf.multi_cell(0, size * 0.5, text, align="L", new_x="LMARGIN", new_y="NEXT", link=link)

    line(title, 11)
    pdf.ln(2)
    line("Не вошли в общий файл:", 16, bold=True)
    pdf.ln(3)
    for number, item in enumerate(missing, start=1):
        if item.reason == ONLY_IN_EDITOR:
            line(f"{number}. Чертёж жгута — {ONLY_IN_EDITOR}", 11, bold=True)
        else:
            line(f"{number}. {item.source.name}", 11, bold=True)
            line(item.reason, 10)
        if item.reason == ONLY_ON_DRIVE and item.source.document.url.startswith("https://"):
            pdf.set_text_color(0, 90, 160)
            line(item.source.document.url, 9, link=item.source.document.url)
            pdf.set_text_color(0, 0, 0)
        pdf.ln(3)
    pdf.ln(2)
    line("Каждый из них открывается отдельно: карточка проекта → «Где сейчас» → файлы КД этой КБ.", 10)
    return bytes(pdf.output())


def one_file(title: str, items: list[Source]) -> tuple[bytes, list[Placed]]:
    """Общий PDF и что в нём с каждым файлом. Ни один файл не роняет сборку и не пропадает молча."""
    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter()
    placed: list[Placed] = []
    readers = []
    pixels_left = PIXELS_MAX
    for item in items:
        reason, content = item.reason, item.content or b""
        if not reason:
            try:
                pages_left = PAGES_MAX - len(writer.pages)
                if b"%PDF-" in content[:1024]:
                    reader = _pdf_reader(content, pages_left)
                elif _is_picture(content):
                    made, used = _picture_pages(content, pages_left, pixels_left)
                    pixels_left -= used
                    reader = PdfReader(BytesIO(made))
                else:
                    raise NotAPage(_format_reason(item.name))
                before = len(writer.pages)
                writer.append(reader, outline_item=item.name, import_outline=False)
                readers.append(reader)
                placed.append(Placed(item, pages=len(writer.pages) - before))
                continue
            except NotAPage as refused:
                reason = str(refused)
        placed.append(Placed(item, reason=reason))
    if len(items) == 1 and placed[0].pages and b"%PDF-" in (items[0].content or b"")[:1024]:
        return items[0].content or b"", placed
    missing = [item for item in placed if item.reason]
    if missing:
        writer.append(PdfReader(BytesIO(_missing_page(title, missing))), outline_item="Не вошли в общий файл", import_outline=False)
    _keep_layers(writer, readers)
    writer.add_metadata({"/Title": title, "/Creator": "Fraxis ERP Next"})
    out = BytesIO()
    writer.write(out)
    return out.getvalue(), placed


@router.get("/{project}/kd/{index}")
def open_kd(project: str, index: str, request: Request, _principal: Reader) -> Response:
    number, kb, items = sources(request, project, index)
    title = f"КД {number} {kb}"
    content, _placed = one_file(title, items)
    response = file_response(content, f"{title}.pdf")
    response.headers["Cache-Control"] = "private, no-store"  # приложили или отвязали файл — открывается уже новый
    return response


@router.get("/{project}/kd/{index}/files")
def kd_files(project: str, index: str, request: Request, _principal: Reader) -> dict:
    number, kb, items = sources(request, project, index)
    _content, placed = one_file(f"КД {number} {kb}", items)
    return {"files": [{"id": str(item.source.document.id), "name": item.source.name, "pages": item.pages,
                       "reason": item.reason} for item in placed]}
