"""Document printing on the МФУ of the warehouse (owner 20.11.2026: «я хочу и печатать на нём»), migration 0214.

The МФУ hangs on the warehouse Windows PC like the TSC; the agent of that PC reports its Windows queue as a printer of
kind 'document' (agent 2.12.0) and prints a PDF there: it renders each page with the Windows PDF engine and sends the
pages to the queue `copies` times, collated. A job names the exact PC and queue (FK to the printer row).

Status machine, held by CHECK constraints and the conditional UPDATEs below:
    pending ──claim──▶ taken ──receipt──▶ spooled | failed
       │                 └── lease ran out ──▶ unknown (the operator checks the tray; never printed twice)
       └── «Отменить» ──▶ cancelled
While it prints, the agent extends the lease every 30 s (`extend`), so a long document is not taken for lost. A late
receipt of an `unknown` job is still taken: it says what really happened. Finished jobs older than 30 days are purged on
claim (their PDFs with them).

«Печать», «Пробная страница» and «Напечатать копию» carry a retry key (review of PR #1005, like the marking batches): the
same key with the same request answers the job it made — a retry after a lost answer prints nothing twice — and the same
key with another request is refused (409). The key is unique per person (partial unique index)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, LargeBinary, String, Text, Uuid,
    delete, false, func, select, text, true, update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.clock import shop_ago, shop_ahead
from app.shared.doc_reader.pages import PICTURE_FORMATS
from app.shared.persistence import Base

from .domain import WarehouseValidationError
from .scan_agents import LIVE_FOR, ScanAgentRow
from .scan_jobs import _session

PDF_LIMIT = 20 * 1024 * 1024
PAGES_MAX = 100
COPIES_MAX = 50
SHEETS_MAX = 100  # pages × copies: one job keeps the agent from labels and scans for minutes (review of PR #1005)
PIXELS_MAX = 40_000_000  # a JPG / PNG to print: A4 at 600 dpi is 35 Mpx; checked before the picture is decoded
LEASE = timedelta(minutes=5)  # the agent extends it every 30 s while it prints (`extend`)
KEY_WHERE = "idempotency_key IS NOT NULL"
KEEP_FINISHED = timedelta(days=30)
ERROR_MAX = 2000
RECENT = 20
NO_ANSWER = "Агент не подтвердил печать — проверьте лоток МФУ, прежде чем печатать снова"
NO_REASON = "Агент не напечатал документ и не сказал почему"
CANCELLED_TEXT = "Отменено"
OPEN = ("pending", "taken")
FINISHED = ("spooled", "failed", "unknown", "cancelled")
_FONTS = Path(__file__).resolve().parents[2] / "assets" / "fonts"


class DocumentPrintJobRow(Base):
    __tablename__ = "warehouse_document_print_jobs"
    __table_args__ = (
        ForeignKeyConstraint(["target_machine_id", "target_printer"], ["warehouse_agent_printers.machine_id",
                             "warehouse_agent_printers.name"], name="fk_document_print_job_printer", ondelete="RESTRICT"),
        CheckConstraint("status IN ('pending', 'taken', 'spooled', 'failed', 'unknown', 'cancelled')",
                        name="ck_document_print_job_status"),
        # 'passport' (0229): the ОТК passport of an item — printed duplex and in colour (agent 2.13.7).
        CheckConstraint("source IN ('upload', 'test', 'scan', 'passport')", name="ck_document_print_job_source"),
        # 0231: a passport is always printed in colour.
        CheckConstraint("source <> 'passport' OR color", name="ck_document_print_job_passport_color"),
        # 0267: a passport is always a duplex sheet.
        CheckConstraint("source <> 'passport' OR duplex", name="ck_document_print_job_passport_duplex"),
        CheckConstraint("trim(title) <> ''", name="ck_document_print_job_title"),
        CheckConstraint("length(pdf) BETWEEN 1 AND 20971520", name="ck_document_print_job_pdf"),
        CheckConstraint("length(sha256) = 64", name="ck_document_print_job_sha256"),
        CheckConstraint("pages BETWEEN 1 AND 100 AND copies BETWEEN 1 AND 50 AND pages * copies <= 100",
                        name="ck_document_print_job_amount"),
        CheckConstraint("trim(target_printer) <> ''", name="ck_document_print_job_printer"),
        CheckConstraint("(status = 'pending' AND taken_at IS NULL AND attempt IS NULL AND claim_token_id IS NULL) "
                        "OR (status = 'cancelled' AND taken_at IS NULL AND attempt IS NULL) "
                        "OR (status NOT IN ('pending', 'cancelled') AND taken_at IS NOT NULL AND attempt IS NOT NULL)",
                        name="ck_document_print_job_taken"),
        CheckConstraint("(status = 'taken') = (lease_until IS NOT NULL)", name="ck_document_print_job_lease"),
        CheckConstraint("(status IN ('pending', 'taken')) = (finished_at IS NULL)", name="ck_document_print_job_finished"),
        CheckConstraint("status NOT IN ('failed', 'unknown', 'cancelled') OR trim(error) <> ''",
                        name="ck_document_print_job_error"),
        CheckConstraint("(idempotency_key IS NULL) = (fingerprint IS NULL)", name="ck_document_print_job_request"),
        CheckConstraint("idempotency_key IS NULL OR (trim(idempotency_key) <> '' AND requester_id IS NOT NULL "
                        "AND length(fingerprint) = 64)", name="ck_document_print_job_key"),
        Index("ix_document_print_jobs_target", "target_machine_id", "target_printer", "status", "created_at"),
        Index("uq_document_print_job_request", "requester_id", "idempotency_key", unique=True,
              sqlite_where=text(KEY_WHERE), postgresql_where=text(KEY_WHERE)),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_by: Mapped[str] = mapped_column(String(255), nullable=False)
    requester_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    source: Mapped[str] = mapped_column(String(8), nullable=False)
    pdf: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, deferred=True)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    pages: Mapped[int] = mapped_column(Integer, nullable=False)
    copies: Mapped[int] = mapped_column(Integer, nullable=False)
    target_machine_id: Mapped[str] = mapped_column(String(80), nullable=False)
    target_printer: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    taken_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempt: Mapped[str | None] = mapped_column(String(36), nullable=True)
    claim_token_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    error: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # 0231 (owner 02.12.2026): цветная (TRUE) или ч/б печать; агент — SumatraPDF color / monochrome или драйвер.
    color: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    # 0267 (owner 17.12.2026): двусторонняя печать (переворот по длинной стороне); прежние задания — как печатались
    # (двусторонними были только паспорта).
    duplex: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())


class PassportPrinterRow(Base):
    """Which document queue of which PC prints the ОТК passports, and whether a passport is printed right after a
    passing measurement (0229; owner 02.12.2026: «паспорт должен так же печататься, как сегодня — после замера»)."""

    __tablename__ = "warehouse_passport_printer"
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_passport_printer_single_row"),
        CheckConstraint("trim(printer) <> ''", name="ck_passport_printer_name"),
        CheckConstraint("trim(updated_by) <> ''", name="ck_passport_printer_by"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    machine_id: Mapped[str] = mapped_column(String(80), ForeignKey("warehouse_scan_agents.machine_id", ondelete="CASCADE"),
                                            nullable=False)
    printer: Mapped[str] = mapped_column(String(255), nullable=False)
    auto_print: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    updated_by: Mapped[str] = mapped_column(String(255), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PrintJobClosed(Exception):
    """The job is not waiting for this answer, or a retry key was used for another request (409)."""


def fingerprint(request: dict) -> str:
    """What a request asks for, to tell its retry from another request under the same key."""
    return hashlib.sha256(json.dumps(request, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def more_pages_than(reader, limit: int) -> bool:
    """Whether a PDF (pypdf's reader) has more than `limit` pages: its page tree is walked only until that is known,
    the pages themselves are not read. A branch met twice is walked once."""
    seen: dict[int, object] = {}
    waiting, pages = [reader.root_object["/Pages"]], 0
    while waiting:
        node = waiting.pop().get_object()
        if not isinstance(node, dict):
            continue
        if node.get("/Type") == "/Page" or "/Kids" not in node:
            pages += 1
            if pages > limit:
                return True
        elif id(node) not in seen:
            seen[id(node)] = node
            kids = node["/Kids"].get_object()
            waiting.extend(kids if isinstance(kids, list) else ())
    return False


def pdf_pages(content: bytes) -> int:
    """Pages of a PDF ERP sends to the printer, PAGES_MAX + 1 — more than PAGES_MAX, however many (they are not read);
    WarehouseValidationError — not a PDF it can print."""
    from pypdf import PdfReader

    if not content.lstrip()[:5].startswith(b"%PDF-"):
        raise WarehouseValidationError("Печатать можно PDF, JPG или PNG")
    try:
        reader = PdfReader(BytesIO(content))
        if reader.is_encrypted:
            raise WarehouseValidationError("PDF защищён паролем — снимите защиту и загрузите снова")
        if more_pages_than(reader, PAGES_MAX):
            return PAGES_MAX + 1
        return len(reader.pages)
    except WarehouseValidationError:
        raise
    except Exception:  # noqa: BLE001 — pypdf raises many types on damaged files
        raise WarehouseValidationError("Файл не читается как PDF") from None


PICTURE_MARGIN_MM = 5.0


def picture_on_a4(content: bytes) -> bytes:
    """A JPG / PNG to print is one A4 sheet, turned to the picture's long side, the picture fitted 5 mm in from the
    edges with its proportions kept. Its own dpi no longer sizes the page (07.12.2026: a PNG without dpi became a
    101×143 mm page — the МФУ took the job and printed nothing). The caller has checked it with `as_pdf(max_pixels=…)`."""
    from fpdf import FPDF
    from PIL import Image

    with Image.open(BytesIO(content), formats=PICTURE_FORMATS) as picture:
        width, height = picture.size
        if picture.mode in ("L", "RGB"):
            page = picture.copy()
        else:  # transparency goes onto white paper, not black
            rgba = picture.convert("RGBA")
            page = Image.new("RGB", rgba.size, "white")
            page.paste(rgba, mask=rgba.getchannel("A"))
    pdf = FPDF(orientation="L" if width > height else "P", unit="mm", format="A4")
    pdf.set_creator("Fraxis ERP Next")
    pdf.set_auto_page_break(False)
    pdf.add_page()
    scale = min((pdf.w - 2 * PICTURE_MARGIN_MM) / width, (pdf.h - 2 * PICTURE_MARGIN_MM) / height)
    shown_w, shown_h = width * scale, height * scale
    pdf.image(page, x=(pdf.w - shown_w) / 2, y=(pdf.h - shown_h) / 2, w=shown_w, h=shown_h)
    return bytes(pdf.output())


def test_page(printer: str, pc: str, who: str, now: datetime) -> bytes:
    """«Пробная страница»: A4 with the queue, the PC, who and when — and a frame 10 mm in from the sheet's edges."""
    from fpdf import FPDF

    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_creator("Fraxis ERP Next")
    pdf.set_title("Пробная страница")
    pdf.add_font("DejaVu", "", str(_FONTS / "DejaVuSans.ttf"))
    pdf.add_font("DejaVu", "B", str(_FONTS / "DejaVuSans-Bold.ttf"))
    pdf.set_auto_page_break(False)
    pdf.add_page()
    pdf.set_line_width(0.4)
    pdf.rect(10, 10, 190, 277)
    pdf.set_xy(20, 24)
    pdf.set_font("DejaVu", "B", 20)
    pdf.cell(0, 10, "Пробная страница ERP", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("DejaVu", "", 12)
    for line in (f"Принтер: {printer}", f"ПК: {pc or '—'}", f"Отправил: {who or '—'}", f"Время: {now:%d.%m.%Y %H:%M}",
                 "Рамка — 10 мм от края листа: если её видно целиком, поля в порядке."):
        pdf.set_x(20)
        pdf.multi_cell(170, 7, line, new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())


def duplex_of(duplex: bool | None, pages: int, source: str) -> bool:
    """Двусторонняя ли печать: паспорт — всегда; иначе как выбрано, а не выбрано — двусторонняя от 2 страниц."""
    if source == "passport":
        return True
    return pages >= 2 if duplex is None else bool(duplex)


def with_blank_for_copies(pdf: bytes, pages: int, copies: int, duplex: bool) -> tuple[bytes, int]:
    """Двусторонние копии нечётного документа: после последней страницы — пустая того же размера (как у паспортов ОТК),
    иначе первая страница копии 2 легла бы на оборот последней страницы копии 1. Возвращает (PDF, страниц в нём):
    `pages` задания и контрольная сумма относятся к дополненному файлу — агент сверяет их с тем, что видит Windows."""
    if not duplex or copies < 2 or pages % 2 == 0:
        return pdf, pages
    from pypdf import PdfReader, PdfWriter

    reader = PdfReader(BytesIO(pdf))
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    box = reader.pages[-1].mediabox
    writer.add_blank_page(width=float(box.width), height=float(box.height))
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue(), pages + 1


def _printer(session, machine_id: str, printer: str, now: datetime):
    from .devices import PrinterRow

    return session.scalar(select(PrinterRow).join(ScanAgentRow).where(
        PrinterRow.machine_id == machine_id, PrinterRow.name == printer, PrinterRow.kind == "document",
        PrinterRow.present.is_(True), PrinterRow.last_seen >= shop_ago(now, LIVE_FOR), ScanAgentRow.legacy.is_(False)))


def enqueue(uow, *, machine_id: str, printer: str, pdf: bytes, title: str, source: str, copies: int, actor,
            now: datetime, key: str | None = None, request: str | None = None, color: bool = True,
            duplex: bool | None = None, wait_for_printer: bool = False) -> dict:
    """One PDF to the МФУ's queue (`key` / `request` — the retry key and the request's fingerprint, see `queued`).
    WarehouseValidationError — the printer is not reported now (unless `wait_for_printer`: the job then waits in the
    queue and the agent takes it when the printer is reported again), too many sheets, not a printable PDF."""
    if not pdf or len(pdf) > PDF_LIMIT:
        raise WarehouseValidationError("Файл для печати — до 20 МБ")
    if not 1 <= copies <= COPIES_MAX:
        raise WarehouseValidationError(f"Копий — от 1 до {COPIES_MAX}")
    pages = pdf_pages(pdf)
    if not 1 <= pages <= PAGES_MAX:
        amount = f"больше {PAGES_MAX}" if pages > PAGES_MAX else str(pages)
        raise WarehouseValidationError(f"В документе {amount} стр. — печатаем до {PAGES_MAX}")
    if pages * copies > SHEETS_MAX:
        raise WarehouseValidationError(f"{pages} стр. × {copies} копий — больше {SHEETS_MAX} листов за раз")
    two_sided = duplex_of(duplex, pages, source)
    pdf, printed = with_blank_for_copies(pdf, pages, copies, two_sided)
    if printed != pages and printed * copies > SHEETS_MAX:
        raise WarehouseValidationError(
            f"{pages} стр. × {copies} копий с двух сторон (с пустой страницей — {printed}) — больше {SHEETS_MAX} листов за раз")
    pages = printed
    title = " ".join(str(title or "").split())[:255] or "Документ.pdf"
    with uow:
        session = _session(uow)
        if not wait_for_printer and _printer(session, machine_id, printer, now) is None:
            raise WarehouseValidationError("МФУ сейчас не на связи — проверьте, что МФУ и ПК включены")
        row = DocumentPrintJobRow(id=uuid4(), created_at=now, created_by=actor.name[:255] or "—", requester_id=actor.id,
                                  title=title, source=source, pdf=pdf, sha256=hashlib.sha256(pdf).hexdigest(),
                                  pages=pages, copies=copies, target_machine_id=machine_id, target_printer=printer,
                                  status="pending", error="", idempotency_key=key or None,
                                  fingerprint=request if key else None, color=bool(color) or source == "passport",
                                  duplex=two_sided)
        session.add(row)
        session.flush()
        view = _view(row)
        uow.commit()
    return view


def enqueue_all(uow, *, machine_id: str, printer: str, parts: list[tuple[bytes, str, str, str]], source: str, copies: int,
                actor, now: datetime, color: bool, duplex: bool = False) -> list[dict]:
    """Several PDFs `(pdf, title, retry key, request fingerprint)` to one МФУ queue in ONE transaction — all or none
    («Печать чертежей» проекта, 09.12.2026: part 2 refused must not leave part 1 printing). The i-th job is created at
    now + i µs, so the agent (`claim`, oldest first) takes them in order. Errors as `enqueue`; IntegrityError — a twin
    request with the same keys won the unique index (nothing of this call is kept)."""
    if not parts:
        raise WarehouseValidationError("Нечего печатать")
    if not 1 <= copies <= COPIES_MAX:
        raise WarehouseValidationError(f"Копий — от 1 до {COPIES_MAX}")
    checked = []
    for pdf, title, key, request in parts:
        if not pdf or len(pdf) > PDF_LIMIT:
            raise WarehouseValidationError("Файл для печати — до 20 МБ")
        pages = pdf_pages(pdf)
        if not 1 <= pages <= PAGES_MAX:
            raise WarehouseValidationError(f"В одном задании не больше {PAGES_MAX} страниц")
        if pages * copies > SHEETS_MAX:
            raise WarehouseValidationError(f"{pages} стр. × {copies} копий — больше {SHEETS_MAX} листов за раз")
        pdf, printed = with_blank_for_copies(pdf, pages, copies, duplex_of(duplex, pages, source))
        if printed * copies > SHEETS_MAX:
            raise WarehouseValidationError(f"{pages} стр. × {copies} копий — больше {SHEETS_MAX} листов за раз")
        pages = printed
        checked.append((pdf, " ".join(str(title or "").split())[:255] or "Документ.pdf", key, request, pages))
    with uow:
        session = _session(uow)
        if _printer(session, machine_id, printer, now) is None:
            raise WarehouseValidationError("МФУ сейчас не на связи — проверьте, что МФУ и ПК включены")
        rows = [DocumentPrintJobRow(id=uuid4(), created_at=shop_ahead(now, timedelta(microseconds=position)),
                                    created_by=actor.name[:255] or "—", requester_id=actor.id, title=title, source=source,
                                    pdf=pdf, sha256=hashlib.sha256(pdf).hexdigest(), pages=pages, copies=copies,
                                    target_machine_id=machine_id, target_printer=printer, status="pending", error="",
                                    idempotency_key=key, fingerprint=request, color=bool(color),
                                    duplex=duplex_of(duplex, pages, source))
                for position, (pdf, title, key, request, pages) in enumerate(checked, start=1)]
        session.add_all(rows)
        session.flush()
        views = [_view(row) for row in rows]
        uow.commit()
    return views


def requested(uow, *, actor_id: UUID, key: str | None, request: str) -> dict | None:
    """The job an earlier request with this retry key made, or None. PrintJobClosed — the key was used for another
    request."""
    if not key:
        return None
    with uow:
        row = _session(uow).scalar(select(DocumentPrintJobRow).where(DocumentPrintJobRow.requester_id == actor_id,
                                                                     DocumentPrintJobRow.idempotency_key == key))
        if row is None:
            return None
        if row.fingerprint != request:
            raise PrintJobClosed("Ключ запроса уже использован для другой печати — обновите страницу")
        return _view(row)


def job_with_key(uow, key: str) -> dict | None:
    """The job made with this retry key by anybody (an automatic print that must go out once per event, whoever's
    decision triggered it), or None."""
    with uow:
        row = _session(uow).scalar(select(DocumentPrintJobRow).where(DocumentPrintJobRow.idempotency_key == key)
                                   .order_by(DocumentPrintJobRow.created_at).limit(1))
        return _view(row) if row is not None else None


def queued(uow_factory, *, actor, key: str | None, request: dict, build: Callable[[str], dict]) -> dict:
    """«Печать», «Пробная страница», «Напечатать копию» with a retry key: the job this key made already, or
    `build(fingerprint)` — the new one. A concurrent twin that wins the unique index answers its own job."""
    digest = fingerprint(request)
    found = requested(uow_factory(), actor_id=actor.id, key=key, request=digest)
    if found is not None:
        return found
    try:
        return build(digest)
    except IntegrityError:
        found = requested(uow_factory(), actor_id=actor.id, key=key, request=digest)
        if found is None:
            raise
        return found


def _expire(session, now: datetime) -> None:
    session.execute(update(DocumentPrintJobRow).where(DocumentPrintJobRow.status == "taken",
        DocumentPrintJobRow.lease_until < now).values(status="unknown", lease_until=None, finished_at=now, error=NO_ANSWER)
        .execution_options(synchronize_session=False))


def claim(uow, *, machine_id: str, token_id: UUID, printers: list[str], now: datetime) -> dict | None:
    """The oldest pending job for one of this PC's document queues it asks for; it is taken for LEASE with a new
    attempt id. A taken job is never handed out again."""
    import base64

    with uow:
        session = _session(uow)
        _expire(session, now)
        session.execute(delete(DocumentPrintJobRow).where(DocumentPrintJobRow.status.in_(FINISHED),
                                                          DocumentPrintJobRow.finished_at < shop_ago(now, KEEP_FINISHED)))
        result = None
        for _attempt in range(5):  # another poll may take the same row between the read and the write
            candidate = session.scalar(select(DocumentPrintJobRow.id).where(
                DocumentPrintJobRow.status == "pending", DocumentPrintJobRow.target_machine_id == machine_id,
                DocumentPrintJobRow.target_printer.in_(printers or [""]))
                .order_by(DocumentPrintJobRow.created_at, DocumentPrintJobRow.id).limit(1).with_for_update(skip_locked=True))
            if candidate is None:
                break
            attempt = str(uuid4())
            taken = session.execute(update(DocumentPrintJobRow).where(DocumentPrintJobRow.id == candidate,
                DocumentPrintJobRow.status == "pending").values(status="taken", taken_at=now, lease_until=shop_ahead(now, LEASE),
                attempt=attempt, claim_token_id=token_id).execution_options(synchronize_session=False))
            if taken.rowcount == 1:
                row = session.get(DocumentPrintJobRow, candidate, populate_existing=True)
                # A passport is one duplex sheet in colour (agent 2.13.7); colour or ч/б as chosen (0231, agent 2.13.8).
                result = {"id": str(row.id), "attempt": attempt, "printer": row.target_printer, "title": row.title,
                          "pages": row.pages, "copies": row.copies, "sha256": row.sha256,
                          "duplex": bool(row.duplex), "color": bool(row.color),
                          "pdf_b64": base64.b64encode(row.pdf).decode("ascii")}
                break
        uow.commit()
    return result


def report(uow, job_id: UUID, *, machine_id: str, token_id: UUID, attempt: str, outcome: str, message: str,
           now: datetime) -> str:
    """The agent's receipt: spooled (Windows took every page) or failed. Idempotent; a late receipt of an `unknown` job
    replaces the guess with what happened. KeyError / PermissionError / PrintJobClosed."""
    if outcome not in ("spooled", "failed"):
        raise ValueError("Неизвестный результат печати")
    text = " ".join(str(message or "").split())[:ERROR_MAX]
    with uow:
        session = _session(uow)
        row = session.scalar(select(DocumentPrintJobRow).where(DocumentPrintJobRow.id == job_id).with_for_update())
        if row is None:
            raise KeyError("Задание печати не найдено")
        if row.target_machine_id != machine_id or row.claim_token_id != token_id:
            raise PermissionError("Задание выдано другому агенту")
        if row.attempt != attempt:
            raise PrintJobClosed("Попытка печати устарела")
        if row.status == outcome:
            return row.status
        if row.status not in ("taken", "unknown"):
            raise PrintJobClosed("Результат уже записан")
        row.status, row.lease_until, row.finished_at = outcome, None, now
        row.error = "" if outcome == "spooled" else (text or NO_REASON)
        uow.commit()
        return outcome


def extend(uow, job_id: UUID, *, machine_id: str, token_id: UUID, attempt: str, now: datetime) -> datetime:
    """The agent still prints this job: its lease runs LEASE from now. KeyError / PermissionError / PrintJobClosed — the
    attempt is stale, the job was answered or its lease ran out before (it is `unknown`, the receipt still counts)."""
    with uow:
        session = _session(uow)
        _expire(session, now)
        row = session.scalar(select(DocumentPrintJobRow).where(DocumentPrintJobRow.id == job_id).with_for_update()
                             .execution_options(populate_existing=True))
        if row is None:
            raise KeyError("Задание печати не найдено")
        if row.target_machine_id != machine_id or row.claim_token_id != token_id:
            raise PermissionError("Задание выдано другому агенту")
        if row.attempt != attempt:
            raise PrintJobClosed("Попытка печати устарела")
        if row.status != "taken":
            raise PrintJobClosed("Задание уже не ждёт печати")
        row.lease_until = lease_until = shop_ahead(now, LEASE)
        uow.commit()
        return lease_until


def cancel(uow, job_id: UUID, now: datetime) -> dict:
    with uow:
        session = _session(uow)
        row = session.get(DocumentPrintJobRow, job_id)
        if row is None:
            raise KeyError("Задание печати не найдено")
        session.execute(update(DocumentPrintJobRow).where(DocumentPrintJobRow.id == job_id,
            DocumentPrintJobRow.status == "pending").values(status="cancelled", finished_at=now, error=CANCELLED_TEXT)
            .execution_options(synchronize_session=False))
        row = session.get(DocumentPrintJobRow, job_id, populate_existing=True)
        view = _view(row)
        uow.commit()
    return view


def _view(row: DocumentPrintJobRow) -> dict:
    return {"id": str(row.id), "title": row.title, "source": row.source, "pages": row.pages, "copies": row.copies,
            "color": bool(row.color), "duplex": bool(row.duplex),
            "printer": row.target_printer, "status": row.status, "error": row.error or "", "by": row.created_by,
            "at": row.created_at.isoformat(), "finished_at": row.finished_at.isoformat() if row.finished_at else None}


def recent(uow, machine_id: str, now: datetime, limit: int = RECENT) -> list[dict]:
    with uow:
        session = _session(uow)
        _expire(session, now)
        rows = list(session.scalars(select(DocumentPrintJobRow).where(DocumentPrintJobRow.target_machine_id == machine_id)
                                    .order_by(DocumentPrintJobRow.created_at.desc(), DocumentPrintJobRow.id).limit(limit)))
        views = [_view(row) for row in rows]
        uow.commit()
    return views


def job(uow, job_id: UUID, now: datetime) -> dict:
    with uow:
        session = _session(uow)
        _expire(session, now)
        row = session.get(DocumentPrintJobRow, job_id, populate_existing=True)
        if row is None:
            raise KeyError("Задание печати не найдено")
        view = _view(row)
        uow.commit()
    return view


# --- ОТК passports (0229) ---------------------------------------------------------------------------------------------

NO_PASSPORT_PRINTER = "Принтер паспортов ОТК не выбран — выберите его в «Оборудование» → МФУ ПК ОТК"


def passport_printer(uow, now: datetime) -> dict | None:
    """The chosen passport printer: {machine_id, pc, printer, auto_print, online}; None — not chosen."""
    with uow:
        session = _session(uow)
        row = session.get(PassportPrinterRow, 1)
        if row is None:
            return None
        agent = session.get(ScanAgentRow, row.machine_id)
        online = _printer(session, row.machine_id, row.printer, now) is not None
        return {"machine_id": row.machine_id, "pc": (agent.pc_name if agent else "") or row.machine_id,
                "printer": row.printer, "auto_print": row.auto_print, "online": online}


def set_passport_printer(uow, *, machine_id: str, printer: str | None, auto_print: bool, actor, now: datetime) -> None:
    """Choose this PC's document queue for the ОТК passports (`printer` None — print passports nowhere through ERP).
    WarehouseValidationError — the queue is not a document printer this PC has reported."""
    from .devices import PrinterRow

    with uow:
        session = _session(uow)
        row = session.get(PassportPrinterRow, 1)
        if printer is None:
            if row is not None and row.machine_id == machine_id:
                session.delete(row)
            uow.commit()
            return
        known = session.scalar(select(PrinterRow).where(PrinterRow.machine_id == machine_id, PrinterRow.name == printer,
                                                        PrinterRow.kind == "document"))
        if known is None:
            raise WarehouseValidationError("Этот ПК не сообщал такой принтер документов")
        if row is None:
            row = PassportPrinterRow(id=1)
            session.add(row)
        row.machine_id, row.printer, row.auto_print = machine_id, printer, bool(auto_print)
        row.updated_by, row.updated_at = (actor.name or "—")[:255], now
        uow.commit()


def enqueue_passport(uow_factory, *, pdf: bytes, title: str, actor, now: datetime, key: str,
                     automatic: bool = False) -> dict | None:
    """The passport PDF to the chosen passport printer, once per `key` (a retry or a repeated event answers the job it
    made). `automatic` — right after a passing measurement: skipped (None) when «сразу после замера» is off.
    WarehouseValidationError — no printer chosen or the PDF is not printable; an offline printer only delays printing."""
    chosen = passport_printer(uow_factory(), now)
    if chosen is None:
        raise WarehouseValidationError(NO_PASSPORT_PRINTER)
    if automatic and not chosen["auto_print"]:
        return None
    # Принтер не на связи — задание всё равно встаёт в очередь (02.12.2026): агент заберёт его, когда принтер вернётся.
    request = {"source": "passport", "key": key, "sha256": hashlib.sha256(pdf).hexdigest(),
               "machine_id": chosen["machine_id"], "printer": chosen["printer"]}
    return queued(uow_factory, actor=actor, key=key, request=request, build=lambda digest: enqueue(
        uow_factory(), machine_id=chosen["machine_id"], printer=chosen["printer"], pdf=pdf, title=title,
        source="passport", copies=1, actor=actor, now=now, key=key, request=digest, wait_for_printer=True))


def passport_waiting(uow, now: datetime) -> dict:
    """Passports queued but not printed: {waiting, printer, pc, online}; `printer` None — no passport printer chosen."""
    chosen = passport_printer(uow, now)
    if chosen is None:
        return {"waiting": 0, "printer": None, "pc": None, "online": False}
    with uow:
        waiting = _session(uow).scalar(select(func.count()).select_from(DocumentPrintJobRow).where(
            DocumentPrintJobRow.source == "passport", DocumentPrintJobRow.status == "pending",
            DocumentPrintJobRow.target_machine_id == chosen["machine_id"])) or 0
    return {"waiting": int(waiting), "printer": chosen["printer"], "pc": chosen["pc"], "online": chosen["online"]}
