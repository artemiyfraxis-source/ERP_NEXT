"""«Печать чертежей…» из карточки проекта (владелец 09.12.2026: «надо внедрять кнопку что бы можно было печать сразу из
проекта»): PDF, вложенные в КБ проекта, уходят на МФУ цеха через очередь печати документов склада
(`warehouse/document_print.py`) — сервер сам читает файлы, браузер их не пересылает.

- `GET /api/techcards/kitsets/{project}/print-drawings` → `{project, assemblies: [{index, name, files: [{id, name,
  pages, sizes, printable, reason}]}], printers: [{machine_id, pc, printer}], default: {machine_id, printer} | null,
  limits: {sheets, jobs}}`. Листы и форматы файла разбираются один раз на содержимое (кэш по SHA-256 в памяти).
  Принтеры — очереди документов ПК, что на связи сейчас (без сетевых очередей и псевдонимов одного аппарата, как в
  карточке МФУ). По умолчанию — принтер последней печати этого человека, иначе МФУ склада (ПК, где стоит принтер
  этикеток склада), иначе первый.
- `POST …/print-drawings` `{document_ids, machine_id, printer, paper: a4|original, copies, color, idempotency_key}` →
  `{jobs, files, sheets}`. Порядок — КБ1 → КБn (натурально), внутри КБ — по имени файла; выбранное браузером
  порядок не задаёт. За один раз — до TOTAL_SHEETS листов (листы × копии) и до TOTAL_JOBS заданий, иначе 422 до
  разбора файлов (очередь режет задания по 100 листов, чтобы агент не был занят минутами, — без общего потолка деление
  это обходило бы). Части — по пределам очереди (≤ 100 стр., стр. × копий ≤ 100, ≤ 20 МБ); лист, который один больше
  20 МБ, отказывает всю печать. Все части ставятся ОДНОЙ транзакцией (`document_print.enqueue_all`): всё или ничего.
  «А4» — каждый лист уменьшается на А4 той же ориентации внутри полей 5 мм (рамка ГОСТ не уходит в непечатное поле
  принтера) здесь, на сервере: агент печатает SumatraPDF с настройками по умолчанию, а без неё — движком Windows, и
  подгонку под лоток не гарантирует ни один путь. Ключ повтора `key` даёт части `key#1…`: повторный клик (и два
  одновременных) отвечает теми же заданиями, не печатает дважды и не пишет журнал второй раз. Новая печать пишется в
  журнал проекта: кто, сколько, на каком ПК и принтере.
- `GET|DELETE …/print-drawings/jobs/{id}` — состояние / отмена задания, которое этот человек поставил этим окном
  (по названию «Чертежи <проект> · …»); чужое — 404.

Права (решение координатора 09.12.2026): карточка проекта («Проекты» просмотр) и «Печать документов» (`print`) на
правку — раздел кнопок печати документов на экранах (тот же, что у печати маркировки). «Сканирование документов» не
нужно: состояние и отмена заданий идут через маршруты проекта, не через карточку МФУ."""

from __future__ import annotations

import hashlib
import logging
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass, replace
from datetime import datetime
from io import BytesIO
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.modules.techcards.kitsets import document_kind
from app.modules.warehouse import document_print
from app.modules.warehouse.devices import PrinterRow
from app.modules.warehouse.document_print import DocumentPrintJobRow
from app.modules.warehouse.domain import WarehouseValidationError
from app.modules.warehouse.label_jobs import LabelAgentRow
from app.modules.warehouse.mfp_names import is_network_port, physical_groups
from app.modules.warehouse.scan_agents import LIVE_FOR, ScanAgentRow
from app.shared.clock import shop_now
from app.shared.http_auth import Principal, projects_view_principal, require_section

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/techcards/kitsets", tags=["Проекты"])
Now = Annotated[datetime, Depends(shop_now)]
# Named gate of the access contract (tests/identity/test_level_gates.py DEPENDENCIES): «Печать документов» на правку.
drawings_print_principal = require_section("print", "edit", detail="Печать документов вам не открыта.")


def print_person(principal: Annotated[Principal, Depends(projects_view_principal)],
                 _printing: Annotated[Principal, Depends(drawings_print_principal)]) -> Principal:
    return principal


Person = Annotated[Principal, Depends(print_person)]
TOTAL_SHEETS = 600  # листов (× копии) за один запрос — решение координатора 09.12.2026
TOTAL_JOBS = 10
TOO_MANY = "Слишком много за один раз: {sheets} листов. Печатайте частями до 600 листов (например, по КБ)"
POINT_MM = 25.4 / 72
MARGIN_PT = document_print.PICTURE_MARGIN_MM / POINT_MM
# ГОСТ 2.301 форматы, мм (короткая × длинная сторона).
FORMATS = (("А5", 148, 210), ("А4", 210, 297), ("А3", 297, 420), ("А2", 420, 594), ("А1", 594, 841), ("А0", 841, 1189))
A4_PT = (595.276, 841.89)
CACHE_MAX = 2000


def _natural(value: str) -> list:
    return [int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", value or "")]


def _factory(request: Request, name: str, *, required: bool = True):
    factory = getattr(request.app.state, name, None)
    if callable(factory):
        return factory
    if required:
        raise HTTPException(status_code=503, detail="База ERP не настроена")
    return None


def size_name(width_pt: float, height_pt: float) -> str:
    """«А3», «А4» — формат листа по ГОСТ с допуском 3 %; иначе «210×99 мм»."""
    short, long = sorted((width_pt * POINT_MM, height_pt * POINT_MM))
    for name, a, b in FORMATS:
        if abs(short - a) <= a * 0.03 and abs(long - b) <= b * 0.03:
            return name
    return f"{round(short)}×{round(long)} мм"


@dataclass(frozen=True)
class Drawing:
    id: UUID
    index: str
    name: str
    content: bytes | None = None
    pages: int = 0
    sizes: str = ""
    reason: str = ""

    @property
    def printable(self) -> bool:
        return not self.reason


def _reader(content: bytes):
    """PdfReader of a drawing; a PDF locked only against editing (empty user password — vendor files) is opened.
    ValueError — protected by a password."""
    from pypdf import PdfReader

    reader = PdfReader(BytesIO(content))
    if reader.is_encrypted:
        try:
            opened = reader.decrypt("")
        except Exception:  # noqa: BLE001 — an unsupported cipher is the same as a password for the shop
            opened = 0
        if not opened:
            raise ValueError("PDF защищён паролем")
    return reader


_parsed: OrderedDict[str, tuple[int, str, str]] = OrderedDict()
_parsed_lock = threading.Lock()


def _facts(content: bytes) -> tuple[int, str, str]:
    """(листов, форматы, причина «не печатается») одного содержимого — разбирается один раз (кэш по SHA-256)."""
    digest = hashlib.sha256(content).hexdigest()
    with _parsed_lock:
        if digest in _parsed:
            _parsed.move_to_end(digest)
            return _parsed[digest]
    facts = _parse(content)
    with _parsed_lock:
        _parsed[digest] = facts
        while len(_parsed) > CACHE_MAX:
            _parsed.popitem(last=False)
    return facts


def _parse(content: bytes) -> tuple[int, str, str]:
    if not content.lstrip()[:5].startswith(b"%PDF-"):
        return 0, "", "Не PDF — печатаются только PDF"
    try:
        reader = _reader(content)
        counts: dict[str, int] = {}
        for page in reader.pages:
            box = page.mediabox
            name = size_name(float(box.width), float(box.height))
            counts[name] = counts.get(name, 0) + 1
        pages = len(reader.pages)
    except ValueError as error:
        if str(error) == "PDF защищён паролем":
            return 0, "", str(error)
        return 0, "", "Файл не читается как PDF"
    except Exception:  # noqa: BLE001 — a broken attachment is shown as such, not a 500 of the whole window
        return 0, "", "Файл не читается как PDF"
    if not pages:
        return 0, "", "В PDF нет листов"
    sizes = " · ".join(name if count == 1 or len(counts) == 1 else f"{name} ×{count}" for name, count in counts.items())
    return pages, sizes, ""


def project_drawings(request: Request, project: str, only: set[UUID] | None = None,
                     ) -> tuple[str, list[tuple[str, str, list[Drawing]]]]:
    """(номер проекта, [(КБ, наименование, [файлы КБ по имени])] по КБ натурально). `only` — читать содержимое только
    этих файлов (печать), остальные остаются без разбора. 404 — проекта нет."""
    with _factory(request, "techcards_uow_factory")() as uow:
        kitset = uow.kitsets.get(project)
        if kitset is None:
            raise HTTPException(status_code=404, detail={"message": f"Проекта «{project}» в ERP нет", "gone": True})
        drawings = []
        for document in uow.kitsets.documents(kitset.project):
            if document_kind(document) != "file":
                continue
            item = Drawing(id=document.id, index=document.item_index, name=document.file_name)
            if only is not None and document.id not in only:
                drawings.append(item)
                continue
            found = uow.kitsets.document_content(kitset.project, document.id)
            if found is None:
                drawings.append(replace(item, reason="Файл только на Диске — в ERP его нет"))
                continue
            pages, sizes, reason = _facts(found[1])
            drawings.append(replace(item, content=found[1], pages=pages, sizes=sizes, reason=reason))
    by_index: dict[str, list[Drawing]] = {}
    for drawing in drawings:
        by_index.setdefault(drawing.index.strip().upper(), []).append(drawing)
    assemblies = []
    for assembly in sorted(kitset.live_assemblies, key=lambda item: _natural(item.index)):
        files = sorted(by_index.get(assembly.index.strip().upper(), []), key=lambda item: (_natural(item.name), str(item.id)))
        assemblies.append((assembly.index, assembly.name, files))
    return kitset.project, assemblies


def _fresh(moment: datetime | None, now: datetime) -> bool:
    if moment is None:
        return False
    moment = moment.replace(tzinfo=now.tzinfo) if moment.tzinfo is None else moment
    return moment >= now - LIVE_FOR


def printers(warehouse_factory, actor_id: UUID | None, now: datetime) -> tuple[list[dict], dict | None]:
    """Очереди документов ПК на связи — как карточка МФУ их показывает; и выбор по умолчанию."""
    with warehouse_factory() as uow:
        session = uow.session
        agents = {row.machine_id: row for row in session.scalars(select(ScanAgentRow).where(ScanAgentRow.legacy.is_(False)))
                  if _fresh(row.last_seen, now)}
        rows = [row for row in session.scalars(select(PrinterRow).where(PrinterRow.kind == "document")
                                               .order_by(PrinterRow.machine_id, PrinterRow.name))
                if row.machine_id in agents and row.present and _fresh(row.last_seen, now) and not is_network_port(row.port)]
        found = []
        for machine_id, agent in sorted(agents.items(), key=lambda item: _natural(item[1].pc_name or item[0])):
            mine = [row for row in rows if row.machine_id == machine_id]
            primary = {names[0] for names in physical_groups([(row.name, row.driver) for row in mine])}
            found += [{"machine_id": machine_id, "pc": agent.pc_name or machine_id, "printer": row.name}
                      for row in mine if row.name in primary]
        last = session.execute(select(DocumentPrintJobRow.target_machine_id, DocumentPrintJobRow.target_printer)
                               .where(DocumentPrintJobRow.requester_id == actor_id)
                               .order_by(DocumentPrintJobRow.created_at.desc()).limit(1)).first() if actor_id else None
        label_host = session.scalar(select(LabelAgentRow.host).where(LabelAgentRow.id == 1)) or ""
    pick = None
    if last is not None:
        pick = next((item for item in found if (item["machine_id"], item["printer"]) == tuple(last)), None)
    if pick is None and label_host:
        host = label_host.strip().casefold()
        pick = next((item for item in found if item["pc"].strip().casefold() == host), None)
    pick = pick or (found[0] if found else None)
    return found, ({"machine_id": pick["machine_id"], "printer": pick["printer"]} if pick else None)


@router.get("/{project}/print-drawings")
def print_drawings_view(project: str, request: Request, principal: Person, now: Now) -> dict:
    number, assemblies = project_drawings(request, project)
    found, default = printers(_factory(request, "warehouse_uow_factory"), principal.actor.id, now)
    return {"project": number, "printers": found, "default": default,
            "limits": {"sheets": TOTAL_SHEETS, "jobs": TOTAL_JOBS, "per_job": document_print.SHEETS_MAX}, "assemblies": [
        {"index": index, "name": name, "files": [
            {"id": str(item.id), "name": item.name, "pages": item.pages, "sizes": item.sizes,
             "printable": item.printable, "reason": item.reason} for item in files]}
        for index, name, files in assemblies]}


def a4_placement(width: float, height: float) -> tuple[float, float, float, float, float]:
    """(ширина и высота А4 той же ориентации, масштаб, сдвиг x, сдвиг y) для листа width × height пт: лист уменьшен с
    сохранением пропорций внутри полей PICTURE_MARGIN_MM (5 мм) и поставлен по центру; меньший лист не увеличивается."""
    target_w, target_h = (A4_PT[1], A4_PT[0]) if width > height else A4_PT
    scale = min((target_w - 2 * MARGIN_PT) / width, (target_h - 2 * MARGIN_PT) / height, 1.0)
    return target_w, target_h, scale, (target_w - width * scale) / 2, (target_h - height * scale) / 2


def _fit_a4(page, writer):
    """Лист → А4 той же ориентации (`a4_placement`); лист, который уже А4, идёт как есть — его рамка ГОСТ и так в 5 мм
    от края."""
    from pypdf import PageObject, Transformation

    # pypdf 7 changes the content only of a page that belongs to a writer. One writer for all the sheets of a file: the
    # fonts and pictures they share go into the print file once.
    page = writer.add_page(page)
    page.transfer_rotation_to_content()
    box = page.mediabox
    width, height = float(box.width), float(box.height)
    target_w, target_h, scale, x, y = a4_placement(width, height)
    if abs(width - target_w) < 2 and abs(height - target_h) < 2:
        return page
    sheet = PageObject.create_blank_page(width=target_w, height=target_h)
    sheet.merge_transformed_page(page, Transformation().scale(scale).translate(
        x - float(box.left) * scale, y - float(box.bottom) * scale))
    return sheet


def _pdf(pages: list) -> bytes:
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_metadata({"/Creator": "Fraxis ERP Next"})
    for page in pages:
        writer.add_page(page)
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


@dataclass(frozen=True)
class Part:
    pdf: bytes
    pages: int
    first: str  # КБ первого листа части
    last: str


def parts(drawings: list[Drawing], *, paper: str, copies: int) -> list[Part]:
    """Листы выбранных файлов по порядку → части очереди: ≤ PAGES_MAX листов, листов × копий ≤ SHEETS_MAX, ≤ PDF_LIMIT
    байт. Ни один лист не пропадает: часть больше 20 МБ делится пополам, лист больше 20 МБ сам по себе — отказ."""
    from pypdf import PdfWriter

    per_job = min(document_print.PAGES_MAX, document_print.SHEETS_MAX // copies)
    sheets: list[tuple[object, str, str]] = []  # (лист, КБ, файл)
    for drawing in drawings:
        writer = PdfWriter()
        for page in _reader(drawing.content or b"").pages:
            sheets.append((_fit_a4(page, writer) if paper == "a4" else page, drawing.index, drawing.name))
    result: list[Part] = []

    def emit(chunk: list[tuple[object, str, str]]) -> None:
        pdf = _pdf([sheet for sheet, _index, _name in chunk])
        if len(pdf) <= document_print.PDF_LIMIT:
            result.append(Part(pdf=pdf, pages=len(chunk), first=chunk[0][1], last=chunk[-1][1]))
        elif len(chunk) == 1:
            raise WarehouseValidationError(f"Лист файла «{chunk[0][2]}» ({chunk[0][1]}) больше 20 МБ — очередь печати "
                                           "его не примет; ничего не напечатано")
        else:
            emit(chunk[:len(chunk) // 2])
            emit(chunk[len(chunk) // 2:])

    for start in range(0, len(sheets), per_job):
        emit(sheets[start:start + per_job])
    return result


class PrintInput(BaseModel):
    document_ids: list[UUID] = Field(min_length=1, max_length=500)
    machine_id: str = Field(min_length=1, max_length=80)
    printer: str = Field(min_length=1, max_length=255)
    paper: Literal["a4", "original"] = "a4"
    copies: int = Field(default=1, ge=1, le=document_print.COPIES_MAX)
    color: bool = False
    idempotency_key: str = Field(min_length=1, max_length=80, pattern=r"\S")


def _title(project: str, part: Part, number: int, total: int) -> str:
    span = part.first if part.first == part.last else f"{part.first}–{part.last}"
    return f"Чертежи {project} · {span}" + (f" · часть {number} из {total}" if total > 1 else "")


def _queued_before(warehouse, actor, key: str, base: dict) -> list[dict]:
    """Части, которые этот ключ уже поставил (все или ни одной — `enqueue_all`). PrintJobClosed — ключ другой печати."""
    jobs = []
    while True:
        found = document_print.requested(warehouse(), actor_id=actor.id, key=f"{key}#{len(jobs) + 1}",
                                         request=document_print.fingerprint({**base, "part": len(jobs) + 1}))
        if found is None:
            return jobs
        jobs.append(found)


def _answer(operation):
    try:
        return operation()
    except WarehouseValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except document_print.PrintJobClosed as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.post("/{project}/print-drawings")
def print_drawings(project: str, payload: PrintInput, request: Request, principal: Person, now: Now) -> dict:
    wanted = set(payload.document_ids)
    number, assemblies = project_drawings(request, project, only=wanted)
    chosen = [item for _index, _name, files in assemblies for item in files if item.id in wanted]
    if wanted - {item.id for item in chosen}:
        raise HTTPException(status_code=422, detail="Среди выбранных есть файлы не из этого проекта — обновите окно")
    blocked = [item for item in chosen if not item.printable]
    if blocked:
        raise HTTPException(status_code=422, detail=f"«{blocked[0].name}» не печатается: {blocked[0].reason}")
    sheets = sum(item.pages for item in chosen)
    per_job = min(document_print.PAGES_MAX, document_print.SHEETS_MAX // payload.copies)
    if sheets * payload.copies > TOTAL_SHEETS or -(-sheets // per_job) > TOTAL_JOBS:
        raise HTTPException(status_code=422, detail=TOO_MANY.format(sheets=sheets * payload.copies))
    warehouse = _factory(request, "warehouse_uow_factory")
    actor, key = principal.actor, _key_prefix(number) + payload.idempotency_key
    base = {"source": "project-drawings", "project": number, "machine_id": payload.machine_id, "printer": payload.printer,
            "paper": payload.paper, "copies": payload.copies, "color": payload.color,
            "documents": [str(item.id) for item in chosen],
            "sha256": [hashlib.sha256(item.content or b"").hexdigest() for item in chosen]}
    before = _answer(lambda: _queued_before(warehouse, actor, key, base))
    if before:
        return {"jobs": before, "files": len(chosen), "sheets": sum(job["pages"] for job in before)}
    cut = _answer(lambda: parts(chosen, paper=payload.paper, copies=payload.copies))
    if len(cut) > TOTAL_JOBS:
        raise HTTPException(status_code=422, detail=TOO_MANY.format(sheets=sheets * payload.copies))
    batch = [(part.pdf, _title(number, part, position, len(cut)), f"{key}#{position}",
              document_print.fingerprint({**base, "part": position})) for position, part in enumerate(cut, start=1)]
    try:
        jobs = _answer(lambda: document_print.enqueue_all(
            warehouse(), machine_id=payload.machine_id, printer=payload.printer, parts=batch, source="upload",
            copies=payload.copies, actor=actor, now=now, color=payload.color))
    except IntegrityError:
        # Два одновременных клика с одним ключом: выиграл другой — его задания, журнал пишет он.
        jobs = _answer(lambda: _queued_before(warehouse, actor, key, base))
        if not jobs:
            raise
        return {"jobs": jobs, "files": len(chosen), "sheets": sheets}
    _journal(request, warehouse, number, actor, now, files=len(chosen), sheets=sheets, copies=payload.copies,
             paper=payload.paper, color=payload.color, machine_id=payload.machine_id, printer=payload.printer, jobs=len(jobs))
    return {"jobs": jobs, "files": len(chosen), "sheets": sheets}


def _journal(request: Request, warehouse, project: str, actor, now: datetime, *, files: int, sheets: int, copies: int,
             paper: str, color: bool, machine_id: str, printer: str, jobs: int) -> None:
    """Запись в журнал проекта: кто и что отправил на печать, на каком ПК и принтере. Не записалась — печать уже в
    очереди, только лог."""
    from app.modules.production.plan_application import AddPlanEventCommand, add_plan_event

    factory = _factory(request, "production_uow_factory", required=False)
    if factory is None:
        return
    try:
        with warehouse() as uow:
            pc = uow.session.scalar(select(ScanAgentRow.pc_name).where(ScanAgentRow.machine_id == machine_id)) or machine_id
        text = (f"Печать чертежей: {files} файл., {sheets} л." + (f" × {copies} экз." if copies > 1 else "")
                + f", {'А4' if paper == 'a4' else 'формат файла'}, {'цветная' if color else 'ч/б'} — {pc} · {printer}"
                + (f", заданий {jobs}" if jobs > 1 else ""))
        add_plan_event(AddPlanEventCommand(project=project, kind="note", blocker="", text=text, deadline=None,
                                           known_projects=(project,), actor=actor, now=now), factory())
    except Exception:  # noqa: BLE001
        log.warning("Печать чертежей %s: запись в журнал проекта не удалась", project, exc_info=True)


def _key_prefix(project: str) -> str:
    """Ключ повтора заданий окна «Печать чертежей» начинается с проекта: по нему задание узнаётся как своё."""
    return f"drawings:{project}|"


def _own_job(request: Request, project: str, job_id: UUID, principal: Principal) -> None:
    """Задание этого человека из окна «Печать чертежей» этого проекта; иначе 404 (чужое не видно)."""
    with _factory(request, "techcards_uow_factory")() as uow:
        kitset = uow.kitsets.get(project)
    with _factory(request, "warehouse_uow_factory")() as uow:
        row = uow.session.execute(select(DocumentPrintJobRow.requester_id, DocumentPrintJobRow.idempotency_key, DocumentPrintJobRow.source)
                                  .where(DocumentPrintJobRow.id == job_id)).first()
    if (kitset is None or row is None or row.requester_id != principal.actor.id or row.source != "upload"
            or not (row.idempotency_key or "").startswith(_key_prefix(kitset.project))):
        raise HTTPException(status_code=404, detail="Задание печати не найдено")


@router.get("/{project}/print-drawings/jobs/{job_id}")
def print_drawings_job(project: str, job_id: UUID, request: Request, principal: Person, now: Now) -> dict:
    _own_job(request, project, job_id, principal)
    try:
        return document_print.job(_factory(request, "warehouse_uow_factory")(), job_id, now)
    except KeyError as error:  # задание исчезло между проверкой и чтением
        raise HTTPException(status_code=404, detail="Задание печати не найдено") from error


@router.delete("/{project}/print-drawings/jobs/{job_id}")
def cancel_print_drawings_job(project: str, job_id: UUID, request: Request, principal: Person, now: Now) -> dict:
    _own_job(request, project, job_id, principal)
    try:
        return document_print.cancel(_factory(request, "warehouse_uow_factory")(), job_id, now)
    except KeyError as error:
        raise HTTPException(status_code=404, detail="Задание печати не найдено") from error
