"""«Печать чертежей…» из карточки проекта (владелец 09.12.2026: «надо внедрять кнопку что бы можно было печать сразу из
проекта»): PDF, вложенные в КБ проекта, уходят на МФУ цеха через очередь печати документов склада
(`warehouse/document_print.py`) — сервер сам читает файлы, браузер их не пересылает.

- `GET /api/techcards/kitsets/{project}/print-drawings` → `{project, assemblies: [{index, name, files: [{id, name,
  pages, sizes, printable, reason}]}], printers: [{machine_id, pc, printer}], default: {machine_id, printer} | null}`.
  Принтеры — очереди документов ПК, что на связи сейчас (без сетевых очередей и псевдонимов одного аппарата, как в
  карточке МФУ). По умолчанию — принтер последней печати этого человека, иначе МФУ склада (ПК, где стоит принтер
  этикеток склада), иначе первый.
- `POST …/print-drawings` `{document_ids, machine_id, printer, paper: a4|original, copies, color, idempotency_key}` →
  `{jobs, files, sheets}`. Порядок — КБ1 → КБn (натурально), внутри КБ — по имени файла; выбранное браузером
  порядок не задаёт. Задания режутся по пределам очереди (≤ 100 стр., стр. × копий ≤ 100, ≤ 20 МБ) — лист никогда не
  пропадает молча: лист, который один больше 20 МБ, отказывает всю печать до постановки в очередь. «А4» — каждый лист
  уменьшается на А4 той же ориентации здесь, на сервере (агент печатает SumatraPDF с настройками по умолчанию, а без
  неё — движком Windows: подгонку под лоток не гарантирует ни один путь). Ключ повтора `key` даёт части `key#1…`:
  повторный клик отвечает теми же заданиями и не печатает дважды. Новая печать пишется в журнал проекта.

Права: открыть карточку проекта («Проекты» просмотр) и печатать документы, как в карточке МФУ («Сканирование
документов» правка) — права не расширяются."""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from io import BytesIO
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.modules.techcards.kitsets import document_kind
from app.modules.warehouse import document_print
from app.modules.warehouse.devices import PrinterRow
from app.modules.warehouse.domain import WarehouseValidationError
from app.modules.warehouse.label_jobs import LabelAgentRow
from app.modules.warehouse.mfp_names import is_network_port, physical_groups
from app.modules.warehouse.scan_agents import LIVE_FOR, ScanAgentRow
from app.shared.clock import moscow_now
from app.shared.http_auth import Principal, projects_view_principal, section_allowed

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/techcards/kitsets", tags=["Проекты"])
Now = Annotated[datetime, Depends(moscow_now)]
Person = Annotated[Principal, Depends(projects_view_principal)]
NO_PRINT = "Печать документов вам не открыта: нужен раздел «Сканирование документов» на правку"
POINT_MM = 25.4 / 72
# ГОСТ 2.301 форматы, мм (короткая × длинная сторона).
FORMATS = (("А5", 148, 210), ("А4", 210, 297), ("А3", 297, 420), ("А2", 420, 594), ("А1", 594, 841), ("А0", 841, 1189))
A4_PT = (595.276, 841.89)


def _natural(value: str) -> list:
    return [int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", value or "")]


def _factory(request: Request, name: str, *, required: bool = True):
    factory = getattr(request.app.state, name, None)
    if callable(factory):
        return factory
    if required:
        raise HTTPException(status_code=503, detail="База ERP не настроена")
    return None


def _may_print(principal: Principal) -> None:
    if not section_allowed(principal, ("scan",), "edit"):
        raise HTTPException(status_code=403, detail=NO_PRINT)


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
    content: bytes | None
    pages: int = 0
    sizes: str = ""
    reason: str = ""

    @property
    def printable(self) -> bool:
        return not self.reason


def _read(document, content: bytes | None) -> Drawing:
    from pypdf import PdfReader

    base = dict(id=document.id, index=document.item_index, name=document.file_name, content=content)
    if content is None:
        return Drawing(**base, reason="Файл только на Диске — в ERP его нет")
    if not content.lstrip()[:5].startswith(b"%PDF-"):
        return Drawing(**base, reason="Не PDF — печатаются только PDF")
    try:
        reader = PdfReader(BytesIO(content))
        if reader.is_encrypted:
            return Drawing(**base, reason="PDF защищён паролем")
        counts: dict[str, int] = {}
        for page in reader.pages:
            box = page.mediabox
            name = size_name(float(box.width), float(box.height))
            counts[name] = counts.get(name, 0) + 1
        pages = len(reader.pages)
    except Exception:  # noqa: BLE001 — a broken attachment is shown as such, not a 500 of the whole window
        return Drawing(**base, reason="Файл не читается как PDF")
    if not pages:
        return Drawing(**base, reason="В PDF нет листов")
    sizes = " · ".join(name if count == 1 or len(counts) == 1 else f"{name} ×{count}" for name, count in counts.items())
    return Drawing(**base, pages=pages, sizes=sizes)


def project_drawings(request: Request, project: str) -> tuple[str, list[tuple[str, str, list[Drawing]]]]:
    """(номер проекта, [(КБ, наименование, [файлы КБ по имени])] по КБ натурально). 404 — проекта нет."""
    with _factory(request, "techcards_uow_factory")() as uow:
        kitset = uow.kitsets.get(project)
        if kitset is None:
            raise HTTPException(status_code=404, detail={"message": f"Проекта «{project}» в ERP нет", "gone": True})
        documents = [document for document in uow.kitsets.documents(kitset.project) if document_kind(document) == "file"]
        drawings = []
        for document in documents:
            found = uow.kitsets.document_content(kitset.project, document.id)
            drawings.append(_read(document, found[1] if found else None))
    by_index: dict[str, list[Drawing]] = {}
    for drawing in drawings:
        by_index.setdefault(drawing.index.strip().upper(), []).append(drawing)
    assemblies = []
    for assembly in sorted(kitset.assemblies, key=lambda item: _natural(item.index)):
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
        last = session.execute(select(document_print.DocumentPrintJobRow.target_machine_id,
                                      document_print.DocumentPrintJobRow.target_printer)
                               .where(document_print.DocumentPrintJobRow.requester_id == actor_id)
                               .order_by(document_print.DocumentPrintJobRow.created_at.desc()).limit(1)).first() if actor_id else None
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
    _may_print(principal)
    number, assemblies = project_drawings(request, project)
    found, default = printers(_factory(request, "warehouse_uow_factory"), principal.actor.id, now)
    return {"project": number, "printers": found, "default": default, "assemblies": [
        {"index": index, "name": name, "files": [
            {"id": str(item.id), "name": item.name, "pages": item.pages, "sizes": item.sizes,
             "printable": item.printable, "reason": item.reason} for item in files]}
        for index, name, files in assemblies]}


def _fit_a4(page):
    """Лист → А4 той же ориентации: уменьшен с сохранением пропорций и поставлен по центру; меньший лист — как есть,
    по центру А4."""
    from pypdf import PageObject, Transformation

    page.transfer_rotation_to_content()
    box = page.mediabox
    width, height = float(box.width), float(box.height)
    target_w, target_h = (A4_PT[1], A4_PT[0]) if width > height else A4_PT
    if abs(width - target_w) < 2 and abs(height - target_h) < 2:
        return page
    scale = min(target_w / width, target_h / height, 1.0)
    sheet = PageObject.create_blank_page(width=target_w, height=target_h)
    sheet.merge_transformed_page(page, Transformation().scale(scale).translate(
        (target_w - width * scale) / 2 - float(box.left) * scale, (target_h - height * scale) / 2 - float(box.bottom) * scale))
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
    from pypdf import PdfReader

    per_job = min(document_print.PAGES_MAX, document_print.SHEETS_MAX // copies)
    sheets: list[tuple[object, str, str]] = []  # (лист, КБ, файл)
    for drawing in drawings:
        for page in PdfReader(BytesIO(drawing.content or b"")).pages:
            sheets.append((_fit_a4(page) if paper == "a4" else page, drawing.index, drawing.name))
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
    idempotency_key: str = Field(min_length=1, max_length=100, pattern=r"\S")


def _title(project: str, part: Part, number: int, total: int) -> str:
    span = part.first if part.first == part.last else f"{part.first}–{part.last}"
    return f"Чертежи {project} · {span}" + (f" · часть {number} из {total}" if total > 1 else "")


@router.post("/{project}/print-drawings")
def print_drawings(project: str, payload: PrintInput, request: Request, principal: Person, now: Now) -> dict:
    _may_print(principal)
    number, assemblies = project_drawings(request, project)
    wanted = set(payload.document_ids)
    chosen = [item for _index, _name, files in assemblies for item in files if item.id in wanted]
    known = {item.id for item in chosen}
    if wanted - known:
        raise HTTPException(status_code=422, detail="Среди выбранных есть файлы не из этого проекта — обновите окно")
    blocked = [item for item in chosen if not item.printable]
    if blocked:
        raise HTTPException(status_code=422, detail=f"«{blocked[0].name}» не печатается: {blocked[0].reason}")
    warehouse = _factory(request, "warehouse_uow_factory")
    try:
        cut = parts(chosen, paper=payload.paper, copies=payload.copies)
    except WarehouseValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    base = {"source": "project-drawings", "project": number, "machine_id": payload.machine_id, "printer": payload.printer,
            "paper": payload.paper, "copies": payload.copies, "color": payload.color,
            "documents": [str(item.id) for item in chosen],
            "sha256": [hashlib.sha256(item.content or b"").hexdigest() for item in chosen], "parts": len(cut)}
    actor = principal.actor
    first_key = f"{payload.idempotency_key}#1"
    try:
        fresh = document_print.requested(warehouse(), actor_id=actor.id, key=first_key,
                                         request=document_print.fingerprint({**base, "part": 1})) is None
        jobs = []
        for position, part in enumerate(cut, start=1):
            # Части — по порядку: агент берёт задания по времени постановки, у каждой части своё.
            moment = now + timedelta(microseconds=position)

            def build(digest: str, part: Part = part, position: int = position, moment: datetime = moment) -> dict:
                return document_print.enqueue(warehouse(), machine_id=payload.machine_id, printer=payload.printer,
                                              pdf=part.pdf, title=_title(number, part, position, len(cut)),
                                              source="upload", copies=payload.copies, actor=actor, now=moment,
                                              key=f"{payload.idempotency_key}#{position}", request=digest,
                                              color=payload.color)

            jobs.append(document_print.queued(warehouse, actor=actor, key=f"{payload.idempotency_key}#{position}",
                                              request={**base, "part": position}, build=build))
    except WarehouseValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except document_print.PrintJobClosed as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    sheets = sum(part.pages for part in cut)
    if fresh:
        _journal(request, number, actor, now, files=len(chosen), sheets=sheets, copies=payload.copies,
                 paper=payload.paper, color=payload.color, where=f"{payload.printer}", jobs=len(jobs))
    return {"jobs": jobs, "files": len(chosen), "sheets": sheets}


def _journal(request: Request, project: str, actor, now: datetime, *, files: int, sheets: int, copies: int, paper: str,
             color: bool, where: str, jobs: int) -> None:
    """Запись в журнал проекта: кто и что отправил на печать. Не записалась — печать уже в очереди, только лог."""
    from app.modules.production.plan_application import AddPlanEventCommand, add_plan_event

    factory = _factory(request, "production_uow_factory", required=False)
    if factory is None:
        return
    text = (f"Печать чертежей: {files} файл., {sheets} л." + (f" × {copies} экз." if copies > 1 else "")
            + f", {'А4' if paper == 'a4' else 'формат файла'}, {'цветная' if color else 'ч/б'} — {where}"
            + (f", заданий {jobs}" if jobs > 1 else ""))
    try:
        add_plan_event(AddPlanEventCommand(project=project, kind="note", blocker="", text=text, deadline=None,
                                           known_projects=(project,), actor=actor, now=now), factory())
    except Exception:  # noqa: BLE001
        log.warning("Печать чертежей %s: запись в журнал проекта не удалась", project, exc_info=True)
