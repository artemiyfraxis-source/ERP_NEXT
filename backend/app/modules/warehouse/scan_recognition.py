"""«Отсканировать УПД»: the answer of a stored scan, made in the background and kept (owner 26.10.2026).

A model reads a page in 8–100 s — longer than a request may last behind the proxy (502). So nothing is recognised
inside a request: the scan (from the scanner agent, «Файл…» or a merge of sheets) gets a done scan job, the reading
runs as a background task (`recognise_job`), and the screen polls the job until its `result` is stored. Each file
keeps its own reading (`scan_reading`, since 26.10.2026 by the ERP's document reader, `app.shared.doc_reader`), so a
merge of sheets combines the kept readings — re-merged and re-checked as one document — and reads nothing again.

No reading is final (26.12.2026). `reread` queues the same stored file once more (a job with the mark `reread`); the better
of the two readings is shown and kept (`scan_reading.why_old_stays`). `pick_up_lost` reads a job whose process died before its
answer while no screen polls it. Every start is marked on the job first (`start_attempt`): two starts without an answer end
in «ошибка сервера». Neither ever changes the kept reading of a file whose delivery has accepted lots or is closed: what is
still to be accepted is counted from it.

The answer — `{scan_file, recognised: {supplier, inn, upd_number, upd_date, invoice_number, invoice_date}, lines:
[{article, name, upd_name, item_type, manufacturer, quantity, unit, packs, pack, pack_kind, supplier_code, source}],
note}` (`name` — our short name when a model gave one, `upd_name` — as printed; `remark` beside them when the PDF has
characters no reader knows, `app.shared.pdf_remark`): the УПД purchasing holds
under the recognised number first (header and lines from it), else the rows read off the scan, their articles snapped
to known ones (stock, purchasing, reference DB). A reading that is not whole adds `failure`: what stopped it, as codes
and in Russian (`scan_reading.failure`)."""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from uuid import UUID

from fastapi import Request
from sqlalchemy import or_, select, update

from app.shared.clock import shop_ago
from app.shared.doc_reader.transport import Cause
from app.shared.file_types import sniffed_type
from app.shared.identity import Actor
from app.shared.inn import OWN_INNS, inn_valid
from app.shared.pdf_remark import undecoded_text
from app.workflows.edo_receipt import EdoDelivery
from app.workflows.seller_inn import seller_inn
from app.workflows.stock_receipt import known_articles, upd_document

from . import receipt_learning, receipt_llm
from .application import UnitOfWork
from .domain import RECEIPT_SCAN_PATH, ReceiptConflict, WarehouseValidationError
from .infrastructure import StockLotRow, WarehouseReceiptFileRow, WarehouseReceiptRow
from .receipt_scan import NO_TEXT, RECOGNISED_KINDS, RecognisedUpd, parse_upd_text
from .reference_fields import item_types
from .receipts_application import (
    keep_scan_recognition,
    moment,
    scan_file,
    scan_recognition,
    upd_llm_settings,
)
from .scan_jobs import (
    DONE, ScanJob, ScanJobRow, add_done_job, get_job, recognition_try_lock, save_result, start_attempt, stored_result,
)
from .scan_reading import (
    NO_HEADER,
    SERVER,
    ScanReading,
    failure,
    merge_readings,
    read_scan,
    reading_from_json,
    reading_json,
    why,
    why_old_stays,
)
from .upd_lines import line_answer, line_from_item, snap_articles, split_row

OCR_LINES = "Строки прочитаны со скана ({count}) — сверьте артикулы и количество"
FAILED = "УПД не удалось распознать — заполните вручную"
KEPT_OLD = "Прочитать заново лучше не получилось ({why}) — показано прежнее чтение"
SETTLED = "Поставка уже принимается или закрыта — прочитанное заново в ней не сохранено"
NOT_A_SCAN = "Заново читается только скан УПД (PDF, JPG, PNG) — загрузите его через «Файл…»"
NO_FILE = "Скан не найден — загрузите его заново"
BEING_READ = "Этот скан сейчас читается — подождите ответа"
# A job is lost when nothing answered it for longer than a reading takes; an old one is nobody's any more.
LOST_AFTER, LOST_UNTIL = timedelta(minutes=10), timedelta(days=7)
LOST_EVERY = 60.0  # seconds between two looks of one process
log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ScanSources:
    """Where a scan's answer reads from besides the file: the purchasing УПД registry, and the known articles of the
    warehouse, purchasing and the reference DB (factories; None — that source is skipped)."""

    purchasing: Callable | None = None
    warehouse: Callable | None = None
    references: Callable | None = None


def _factory(request: Request, name: str):
    factory = getattr(request.app.state, name, None)
    return factory if callable(factory) else None


def scan_sources(request: Request, warehouse: Callable | None) -> ScanSources:
    return ScanSources(
        purchasing=_factory(request, "purchasing_uow_factory"), warehouse=warehouse,
        references=_factory(request, "references_uow_factory"),
    )


def recognised_dict(found: RecognisedUpd) -> dict:
    return {
        "supplier": found.supplier, "inn": found.inn, "upd_number": found.upd_number,
        "upd_date": found.upd_date.isoformat() if found.upd_date else None,
        "invoice_number": found.invoice_number,
        "invoice_date": found.invoice_date.isoformat() if found.invoice_date else None,
        "prd_number": found.prd_number,
        "prd_date": found.prd_date.isoformat() if found.prd_date else None,
    }


def scan_answer(sources: ScanSources, link: str, reading: ScanReading) -> dict:
    """What «Отсканировать УПД» answers for a read scan. Blocking (the registries) — off the event loop. A seller's
    ИНН failing its check digits is put right by the supplier directory or left out (`workflows.seller_inn`) — the
    note says which."""
    found, note = reading.found, reading.note
    inn = seller_inn(sources.purchasing, found.inn, found.supplier)
    found = replace(found, inn=inn.inn)
    source_supplier = {"supplier": found.supplier, "inn": found.inn}
    lines: list[dict] = []
    document = upd_document(
        sources.purchasing, number=found.upd_number, day=found.upd_date, inn=found.inn, seller=found.supplier,
    ) if found.upd_number else None
    # The legacy registry lookup also permits a near date. That is not supplier identity for learning.
    same_supplier = document is not None and (
        bool(found.inn and found.inn == document["inn"])
        or bool(not found.inn and receipt_learning.item_key(found.supplier)
                and receipt_learning.item_key(found.supplier) == receipt_learning.item_key(document["supplier"]))
    )
    if document is not None and found.inn and document["inn"] and found.inn != document["inn"]:
        document = None
    if document is not None:
        basis = parse_upd_text(document["basis"])
        found = RecognisedUpd(
            supplier=document["supplier"] or found.supplier,
            inn=document["inn"] or found.inn,
            upd_number=document["upd_number"] or found.upd_number,
            upd_date=document["upd_date"] or found.upd_date,
            invoice_number=found.invoice_number or basis.invoice_number,
            invoice_date=found.invoice_date or basis.invoice_date,
            prd_number=found.prd_number, prd_date=found.prd_date,
        )
        # The registry may contain human corrections. Only an unambiguous printed-name match carries raw evidence.
        raw_names: dict[str, list[tuple[int, dict]]] = {}
        for index, raw in enumerate(reading.lines, 1):
            raw_names.setdefault(receipt_learning.item_key(raw.name), []).append((index, line_answer(raw)))
        names = [receipt_learning.item_key(line.get("name", "")) for line in document["lines"]]
        for index, line in enumerate(map(split_row, document["lines"]), 1):
            key = names[index - 1]
            matches = raw_names.get(key, [])
            matched = same_supplier and len(matches) == 1 and names.count(key) == 1
            original = matches[0][1] if matched else {**line, "learning_eligible": False}
            lines.append({**line, "upd_name": line.get("name", ""), "original": original,
                          "source_line_key": f"line:{matches[0][0]}" if matched else f"registry:{index}"})
        note = "Найден УПД в документах закупки — шапка и строки взяты из него"
    if not lines and reading.lines:
        read = snap_articles(list(reading.lines), known_articles(sources.warehouse, sources.purchasing,
                                                                  sources.references))
        lines = [{**line_answer(line), "original": line_answer(raw)} for line, raw in zip(read, reading.lines)]
        read_note = OCR_LINES.format(count=len(lines))
        note = f"{NO_HEADER}. {read_note}" if note in (NO_TEXT, NO_HEADER) else note or read_note
    if document is None:
        for remark in (reading.warning, inn.remark):
            if remark:
                note = f"{note}. {remark}" if note else remark
    # What this reading says of its own rows; rows taken from the registry are as the registry has them.
    own = not (document and document["lines"])
    for remark in reading.checks if own else ():
        note = f"{note}. {remark}" if note else remark
    # Above the table, in both windows; not of a reading the purchasing registry stands in for.
    remark = undecoded_text(reading.undecoded) if document is None else ""
    return _learning_answer(sources, {"scan_file": link, "recognised": recognised_dict(found), "lines": lines,
                                      "source_supplier": source_supplier, "note": note,
                                      **({"missing": reading.missing} if reading.missing and own else {}),
                                      **({"remark": remark} if remark else {}),
                                      **({"failure": failed} if own and (failed := failure(reading)) else {})})


def _learning_answer(sources: ScanSources, answer: dict) -> dict:
    answer = receipt_learning.with_provenance(answer)
    inn = str(answer.get("source_supplier", answer["recognised"]).get("inn") or "")
    if sources.warehouse is not None and inn_valid(inn) and inn not in OWN_INNS:
        with sources.warehouse() as uow:
            for row in answer["lines"]:
                row["learning"] = receipt_learning.rule_suggestion(uow.session, f"inn:{inn}", row["original"])
    return answer


def edo_answer(sources: ScanSources, link: str, delivery: EdoDelivery,
               names: Callable[[list[str]], list[dict] | None] | None = None) -> dict:
    """The same answer for an ЭДО УПД: the header and the rows are in the file — no OCR. Only an invoice «Счёт …» of
    the basis is the delivery's invoice, as for a scan; the ПРД is the file's СвПРД. `names` — a text-only model call
    over the names (`receipt_llm.name_fields`) for the article, our short name, the type and the maker; it failing or
    not configured — the lines come as the file gives them."""
    basis = parse_upd_text(delivery.basis)
    found = RecognisedUpd(
        supplier=delivery.supplier[:255], inn=delivery.inn, upd_number=delivery.number[:64], upd_date=delivery.day,
        invoice_number=basis.invoice_number, invoice_date=basis.invoice_date,
        prd_number=delivery.prd_number, prd_date=delivery.prd_date,
    )
    fields: list[dict] | None = None
    if names is not None and delivery.items:
        try:
            fields = names([item.name for item in delivery.items])
        except Exception:  # noqa: BLE001 — the model is a help: the file's lines stand without it
            log.exception("УПД ЭДО: наименования не разобраны моделью")
    if not fields or len(fields) != len(delivery.items):
        fields = [{} for _ in delivery.items]
    rows = [line_from_item(item.name, item.code, item.unit, item.okei, item.quantity, **extra)
            for item, extra in zip(delivery.items, fields)]
    snapped = snap_articles(rows, known_articles(sources.warehouse, sources.purchasing, sources.references))
    return _learning_answer(sources, {
        "scan_file": link, "recognised": recognised_dict(found),
        "lines": [{**line_answer(row), "original": line_answer(raw)} for row, raw in zip(snapped, rows)],
        "note": delivery.note,
    })


def llm_config(uow_factory: Callable[[], UnitOfWork]) -> receipt_llm.LlmConfig:
    """The model API: the server env, else the administrator's saved settings, else the defaults."""
    return receipt_llm.llm_config(upd_llm_settings(uow_factory()))


def edo_names(uow_factory: Callable[[], UnitOfWork]) -> Callable[[list[str]], list[dict] | None]:
    """The text-only model call over an ЭДО file's names, with this server's model settings and item types."""
    def read(names: list[str]) -> list[dict] | None:
        config = llm_config(uow_factory)
        return receipt_llm.name_fields(config, names, item_types(uow_factory())) if config.ready else None

    return read


def _read_file(uow_factory: Callable[[], UnitOfWork], file_id: UUID,
               config: Callable[[], receipt_llm.LlmConfig]) -> ScanReading:
    found = scan_file(uow_factory(), file_id)
    content = found[1] if found else b""
    return read_scan(content, sniffed_type(content), config(), item_types(uow_factory()))


def file_reading(uow_factory: Callable[[], UnitOfWork], file_id: UUID, config: Callable[[], receipt_llm.LlmConfig],
                 keep: Callable[[UnitOfWork, UUID, str], object] = keep_scan_recognition) -> ScanReading:
    """The kept reading of a stored scan, else read now (model / tesseract) and kept. Blocking: seconds to minutes."""
    kept = reading_from_json(scan_recognition(uow_factory(), file_id))
    if kept is not None:
        return kept
    reading = _read_file(uow_factory, file_id, config)
    keep(uow_factory(), file_id, reading_json(reading))
    return reading


def readings_kept(uow_factory: Callable[[], UnitOfWork], files: list[UUID]) -> bool:
    return all(reading_from_json(scan_recognition(uow_factory(), file_id)) is not None for file_id in files)


def _settled(session, file_id: UUID) -> bool:
    """A delivery with this scan has accepted lots or is closed: its lists of what is on stock and what is not are
    counted from the kept reading."""
    return session.scalar(select(WarehouseReceiptRow.id).where(
        WarehouseReceiptRow.scan_file == f"{RECEIPT_SCAN_PATH}{file_id}",
        or_(WarehouseReceiptRow.closed_at.is_not(None),
            select(StockLotRow.id).where(StockLotRow.receipt_id == WarehouseReceiptRow.id).exists()),
    ).limit(1)) is not None


def keep_unless_settled(uow: UnitOfWork, file_id: UUID, recognition: str) -> bool:
    """The reading kept, unless a line was accepted meanwhile. The deliveries of the scan are locked first, by the
    statement every acceptance and closing of them starts with."""
    with uow:
        uow.session.execute(update(WarehouseReceiptRow).where(
            WarehouseReceiptRow.scan_file == f"{RECEIPT_SCAN_PATH}{file_id}",
        ).values(version=WarehouseReceiptRow.version).execution_options(synchronize_session=False))
        if _settled(uow.session, file_id):
            return False
        uow.receipts.keep_recognition(file_id, recognition)
        uow.commit()
    return True


def reread(uow: UnitOfWork, file_id: UUID, actor: Actor, now: datetime) -> ScanJob:
    """«Прочитать заново»: a job on the same stored file. While one of them waits for its answer it is given back — two
    presses, two people, one reading (the file's row is locked; the UNIQUE of 0281 holds it in any case). A scan of the
    МФУ card is no УПД; its jobs are purged after 30 days, and then a file is a УПД only if it was read as one or a
    delivery carries it. KeyError — no such file; WarehouseValidationError — no УПД scan; ReceiptConflict — a scanner job
    of another person, which only that person may poll, is being read."""
    with uow:
        session = uow.session
        # A write first: it serializes two requests on PostgreSQL and takes SQLite's writer before any read.
        held = session.execute(update(WarehouseReceiptFileRow).where(WarehouseReceiptFileRow.id == file_id)
                               .values(size=WarehouseReceiptFileRow.size).execution_options(synchronize_session=False))
        if not held.rowcount:
            raise KeyError(NO_FILE)
        kind, kept = session.execute(select(WarehouseReceiptFileRow.content_type, WarehouseReceiptFileRow.recognition)
                                     .where(WarehouseReceiptFileRow.id == file_id)).one()
        jobs = session.execute(select(
            ScanJobRow.id, ScanJobRow.purpose, ScanJobRow.reread, ScanJobRow.target_machine_id, ScanJobRow.requester_id,
            ScanJobRow.finished_at, (ScanJobRow.result == "").label("waits"),
        ).where(ScanJobRow.file_id == file_id).order_by(ScanJobRow.created_at, ScanJobRow.id)).all()
        known = jobs or kept or session.scalar(select(WarehouseReceiptRow.id).where(
            WarehouseReceiptRow.scan_file == f"{RECEIPT_SCAN_PATH}{file_id}").limit(1))
        if kind not in RECOGNISED_KINDS or not known or any(job.purpose != "upd" for job in jobs):
            raise WarehouseValidationError(NOT_A_SCAN)
        for job in jobs:
            if not job.waits or kept and not job.reread:  # its answer comes from the reading already kept
                continue
            if not job.target_machine_id or job.requester_id == actor.id:
                waiting = job.id
                break
            if moment(job.finished_at) > moment(now) - LOST_AFTER:
                raise ReceiptConflict(BEING_READ)
        else:
            waiting = add_done_job(session, file_id=file_id, requested_by=actor.name, now=now, reread=True).id
        uow.commit()
    return get_job(uow, waiting, now=now)


def _read_again(uow_factory: Callable[[], UnitOfWork], file_id: UUID, config: Callable[[], receipt_llm.LlmConfig],
                started: bool) -> tuple[ScanReading, str, dict]:
    """The file read once more: (the better reading, a remark for the note, what the answer says of the two)."""
    old = reading_from_json(scan_recognition(uow_factory(), file_id))
    new, crashed = ScanReading(RecognisedUpd(), note=NO_TEXT, causes=(Cause("crashed", SERVER),)), True
    try:
        if not started:
            raise RuntimeError("прежние попытки чтения оборвались")
        new, crashed = _read_file(uow_factory, file_id, config), False
    except Exception:  # noqa: BLE001 — the old reading is still there
        if old is None:
            raise
        log.exception("Повторное чтение скана УПД %s не удалось", file_id)
    stays = "" if old is None else why(new.causes) if crashed else why_old_stays(old, new)
    said = {"shown": "old" if stays else "new", "saved": False, "rows": len(new.lines), "rows_before": len(old.lines) if old else 0}
    if stays:
        return old, KEPT_OLD.format(why=stays), said
    said["saved"] = keep_unless_settled(uow_factory(), file_id, reading_json(new))
    return new, "" if said["saved"] else SETTLED, said


_last_look = [0.0]
_look = threading.Lock()


def pick_up_lost(uow_factory: Callable[[], UnitOfWork], sources: ScanSources, now: datetime,
                 clock: Callable[[], float] = time.monotonic) -> UUID | None:
    """One job that ended with a file and was never answered (the process died, the screen was closed), read now: the
    oldest first, one at a time, looked for at most every LOST_EVERY seconds. A file that kills its readings is
    answered with an error at its third start, so it holds the others up twice at most. → the job's id."""
    if not _look.acquire(blocking=False):
        return None  # this process is reading a lost one
    try:
        if _last_look[0] and clock() - _last_look[0] < LOST_EVERY:
            return None
        _last_look[0] = clock()
        uow = uow_factory()
        with uow:
            waiting = uow.session.execute(
                select(ScanJobRow.id, ScanJobRow.file_id)
                .join(WarehouseReceiptFileRow, WarehouseReceiptFileRow.id == ScanJobRow.file_id).where(
                    ScanJobRow.status == DONE, ScanJobRow.purpose == "upd", ScanJobRow.result == "",
                    ScanJobRow.finished_at < shop_ago(now, LOST_AFTER), ScanJobRow.finished_at > shop_ago(now, LOST_UNTIL),
                    WarehouseReceiptFileRow.content_type.in_(RECOGNISED_KINDS),
                ).order_by(ScanJobRow.finished_at, ScanJobRow.id)).all()
            lost = [job.id for job in waiting if not _settled(uow.session, job.file_id)]
        for job_id in lost:  # one another process is still reading (a merge of many sheets) is passed over
            if recognise_job(uow_factory, sources, get_job(uow_factory(), job_id, now=now), lost=True):
                log.info("Скан УПД: задание %s оставалось без ответа — прочитано", job_id)
                return job_id
        return None
    finally:
        _look.release()


def recognise_job(uow_factory: Callable[[], UnitOfWork], sources: ScanSources, job: ScanJob,
                  pages: list[UUID] | None = None, *, lost: bool = False) -> bool:
    """The background task: the done job's file read (or, for a merge, its sheets' kept readings combined), the
    answer stored once. Any failure stores an answer that asks to fill the delivery by hand — the poll never hangs.
    `lost` — nobody waits for it: a delivery accepted by hand meanwhile keeps its lists. False — nothing to do here."""
    # A plain scan of the МФУ card (0214) is never read: it is no УПД.
    if job.status != DONE or job.file_id is None or job.result or job.purpose != "upd":
        return False
    # One reading per job in every API process (ERP_API_WORKERS > 1): the upload's task and the screen's poll may land
    # in different processes, and a model call is paid — a second one that finds the lock taken just leaves.
    with recognition_try_lock(uow_factory(), job.id) as got:
        if not got or stored_result(uow_factory(), job.id):
            return False
        started = start_attempt(uow_factory(), job.id)
        link = f"{RECEIPT_SCAN_PATH}{job.file_id}"
        settings: list[receipt_llm.LlmConfig] = []

        def config() -> receipt_llm.LlmConfig:
            if not settings:
                settings.append(llm_config(uow_factory))
            return settings[0]

        remark, said = "", {}
        try:
            if job.reread:
                reading, remark, said = _read_again(uow_factory, job.file_id, config, started)
            elif not started:
                raise RuntimeError("прежние попытки чтения оборвались")
            elif pages:
                readings = [file_reading(uow_factory, page, config) for page in pages]
                reading = merge_readings(readings, item_types(uow_factory()))
                keep_scan_recognition(uow_factory(), job.file_id, reading_json(reading))
            elif lost:
                reading = file_reading(uow_factory, job.file_id, config, keep_unless_settled)
            else:
                reading = file_reading(uow_factory, job.file_id, config)
            answer = scan_answer(sources, link, reading)
            if said:
                answer = {**answer, "note": ". ".join(filter(None, (remark, answer["note"]))), "reread": said}
        except Exception:  # noqa: BLE001 — the storekeeper fills the delivery by hand rather than waits forever
            log.exception("Распознавание скана УПД по заданию %s не удалось", job.id)
            answer = {"scan_file": link, "recognised": recognised_dict(RecognisedUpd()), "lines": [], "note": FAILED,
                      "failure": failure(ScanReading(RecognisedUpd(), causes=(Cause("crashed", SERVER),)))}
        save_result(uow_factory(), job.id, json.dumps(answer, ensure_ascii=False))
        return True


def job_view(job: ScanJob) -> dict:
    """The job as the screen polls it: `result` once stored; `recognising` — done, the answer is being made."""
    return {
        "id": str(job.id), "status": job.status, "error": job.error,
        "result": json.loads(job.result) if job.result else None,
        "recognising": job.status == DONE and not job.result,
        "scan_file": f"{RECEIPT_SCAN_PATH}{job.file_id}" if job.file_id else "",
    }
