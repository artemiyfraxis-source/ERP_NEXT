"""«Отсканировать УПД»: the answer of a stored scan, made in the background and kept (owner 26.10.2026).

A model reads a page in 8–100 s — longer than a request may last behind the proxy (502). So nothing is recognised
inside a request: the scan (from the scanner agent, «Файл…» or a merge of sheets) gets a done scan job, the reading
runs as a background task (`recognise_job`), and the screen polls the job until its `result` is stored. Each file
keeps its own reading (`scan_reading`, since 26.10.2026 by the ERP's document reader, `app.shared.doc_reader`), so a
merge of sheets combines the kept readings — re-merged and re-checked as one document — and reads nothing again.

No reading is final (26.12.2026). `reread` queues the same stored file once more (a job with the mark `reread`);
`pick_up_lost` reads a job whose process died before its answer while no screen polls it. A file is read by one of its jobs
at a time (the lock is the file's), and every start is marked on the job first (`start_attempt`): two starts without an
answer end in «ошибка сервера».

ONE writer of the kept reading, `keep_reading`, whoever read the file: the better of the two readings stays
(`scan_reading.better_reading`). A reading that is FIRST AND IN TIME — of a job no older than LOST_AFTER when it starts, no
reread and no pickup — is kept even while lines of its delivery are being accepted: the storekeeper's window waits for it.
Any other never changes the reading of a file whose delivery has accepted lots or is closed — what is still to be accepted
is counted from it; the answer stays with the job and says so (`settled`).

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
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from io import BytesIO
from uuid import UUID

from fastapi import Request
from sqlalchemy import or_, select, update

from app.shared.clock import elapsed, shop_ago, shop_day, shop_midnight, shop_now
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
    EDO_KINDS,
    moment,
    scan_file,
    scan_labels,
    scan_recognition,
    upd_llm_settings,
)
from .scan_foreign import merge_sheets, set_aside
from .scan_jobs import (
    DONE, ScanJob, ScanJobRow, add_done_job, being_read, get_job, pickup_try_lock, pickups_since, recognition_lock,
    recognition_try_lock, save_result, start_attempt, stored_result,
)
from .scan_reading import (
    KEPT_OLD,
    NO_HEADER,
    SERVER,
    ScanReading,
    better_reading,
    failure,
    read_scan,
    reading_from_json,
    reading_json,
    why,
)
from .upd_lines import line_answer, line_from_item, snap_articles, split_row

OCR_LINES = "Строки прочитаны со скана ({count}) — сверьте артикулы и количество"
FAILED = "УПД не удалось распознать — заполните вручную"
SETTLED = "Поставка уже принимается или закрыта — прочитанное в ней не сохранено"
NOT_A_SCAN = "Заново читается только скан УПД (PDF, JPG, PNG) — загрузите его через «Файл…»"
EDO_EXACT = "Это файл ЭДО: он прочитан точно, заново читать нечего. Строки правьте в таблице, другой документ — через «Файл…»"
NO_FILE = "Скан не найден — загрузите его заново"
BEING_READ = "Этот скан сейчас читается — подождите ответа"
BROKEN_OFF = "прежние попытки чтения оборвались"  # for the server's log
# A job is lost when nothing answered it for longer than a reading takes; an old one is nobody's any more.
LOST_AFTER, LOST_UNTIL = timedelta(minutes=10), timedelta(days=7)
LOST_EVERY = 60.0  # seconds between two looks of one process
PICKUPS_A_DAY = 30  # paid readings the pickup may start in a shop day, all processes together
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
    """What «Отсканировать УПД» answers for a read scan. A sheet that is no УПД among the document's (`scan_foreign`): the
    answer is of the others, `foreign` names it and carries its rows — such an answer is a question, never placed."""
    aside = set_aside(reading).aside
    if aside is None:
        return _answer(sources, link, reading)
    return {**_answer(sources, link, aside.own), "foreign": {
        "words": aside.words, "places": list(dict.fromkeys(aside.places)), "everything": aside.everything,
        "rows": [{**line_answer(line), "sheet": place, **({"unsure": True} if place in aside.unsure else {})} for place, line in aside.rows],
        # goods come with a waybill or a receipt too: the whole document as it was read, for «внести как есть»
        **({"as_is": _answer(sources, link, replace(reading, aside=None))} if aside.everything else {})}}


def _answer(sources: ScanSources, link: str, reading: ScanReading) -> dict:
    """Blocking (the registries) — off the event loop. A seller's ИНН failing its check digits is put right by the supplier
    directory or left out (`workflows.seller_inn`) — the note says which."""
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


@dataclass(frozen=True)
class Kept:
    """What came of a reading: the one to answer with, what the note says of it, and — `settled` — that the delivery of
    the scan did not take it. `shown` «old» — the reading kept before; `rows_before` — how many rows that one has."""

    reading: ScanReading
    remark: str = ""
    settled: bool = False
    shown: str = "new"
    rows: int = 0
    rows_before: int = 0


def _settled(session, file_id: UUID) -> bool:
    """A delivery with this scan has accepted lots or is closed: its lists of what is on stock and what is not are
    counted from the kept reading."""
    return session.scalar(select(WarehouseReceiptRow.id).where(
        WarehouseReceiptRow.scan_file == f"{RECEIPT_SCAN_PATH}{file_id}",
        or_(WarehouseReceiptRow.closed_at.is_not(None),
            select(StockLotRow.id).where(StockLotRow.receipt_id == WarehouseReceiptRow.id).exists()),
    ).limit(1)) is not None


def keep_reading(uow: UnitOfWork, file_id: UUID, new: ScanReading, in_time: bool) -> Kept:
    """The only writer of a file's kept reading: compared with what is kept and written in one transaction. The deliveries
    of the scan are locked first, by the statement every acceptance and closing of them starts with, then the file.
    `in_time` — a first reading somebody waits for: kept whatever its delivery has come to."""
    with uow:
        uow.session.execute(update(WarehouseReceiptRow).where(
            WarehouseReceiptRow.scan_file == f"{RECEIPT_SCAN_PATH}{file_id}",
        ).values(version=WarehouseReceiptRow.version).execution_options(synchronize_session=False))
        _hold_file(uow.session, file_id)
        old = reading_from_json(uow.receipts.recognition(file_id))
        shown, remark = (new, "") if old is None else better_reading(old, new)
        rows = {"rows": len(new.lines), "rows_before": len(old.lines) if old else 0}
        if shown is old:
            return Kept(shown, remark, shown="old", **rows)
        if not in_time and _settled(uow.session, file_id):
            return Kept(shown, ". ".join(filter(None, (SETTLED, remark))), settled=True, **rows)
        uow.receipts.keep_recognition(file_id, reading_json(shown))
        uow.commit()
    return Kept(shown, remark, **rows)


def _hold_file(session, file_id: UUID) -> bool:
    """The file's row held until the transaction ends (SQLite: its writer taken). False — no such file."""
    return bool(session.execute(update(WarehouseReceiptFileRow).where(WarehouseReceiptFileRow.id == file_id)
                                .values(size=WarehouseReceiptFileRow.size)
                                .execution_options(synchronize_session=False)).rowcount)


def file_reading(uow_factory: Callable[[], UnitOfWork], file_id: UUID, config: Callable[[], receipt_llm.LlmConfig],
                 in_time: bool) -> Kept:
    """The kept reading of a stored scan, else read now (model / tesseract) and kept. Blocking: seconds to minutes."""
    kept = reading_from_json(scan_recognition(uow_factory(), file_id))
    if kept is not None:
        return Kept(kept)
    new = set_aside(_read_file(uow_factory, file_id, config), lambda: item_types(uow_factory()))
    return keep_reading(uow_factory(), file_id, new, in_time)


def sheet_reading(uow_factory: Callable[[], UnitOfWork], file_id: UUID,
                  config: Callable[[], receipt_llm.LlmConfig]) -> ScanReading:
    """The reading of one sheet of a merge; the sheet's own job may be at it right now — then waited for, not paid twice.
    Never «in time» for the sheet itself: it may be an old file with a delivery of its own, the merge takes the reading."""
    kept = reading_from_json(scan_recognition(uow_factory(), file_id))
    if kept is not None:
        return kept
    with recognition_lock(uow_factory(), file_id):
        return file_reading(uow_factory, file_id, config, in_time=False).reading


def readings_kept(uow_factory: Callable[[], UnitOfWork], files: list[UUID]) -> bool:
    return all(reading_from_json(scan_recognition(uow_factory(), file_id)) is not None for file_id in files)


def reread(uow: UnitOfWork, file_id: UUID, actor: Actor, now: datetime) -> ScanJob:
    """«Прочитать заново»: a job on the same stored file — or the one that waits for its answer: two presses, two people, a
    press while the file is being read or its answer put together are one reading. The presses go one after another (the
    file's row is held; the UNIQUE of 0281 holds one waiting reread in any case). A scan of the МФУ card is no УПД; its
    jobs are purged after 30 days, and then a file is a УПД only if it was read as one or a delivery carries it. KeyError
    — no such file; WarehouseValidationError — no УПД scan; ReceiptConflict — it is being read for a job this person may
    not poll (another person's scanner, a merge)."""
    with uow:
        session = uow.session
        if not _hold_file(session, file_id):
            raise KeyError(NO_FILE)
        kind, kept = session.execute(select(WarehouseReceiptFileRow.content_type, WarehouseReceiptFileRow.recognition)
                                     .where(WarehouseReceiptFileRow.id == file_id)).one()
        jobs = session.execute(select(
            ScanJobRow.id, ScanJobRow.purpose, ScanJobRow.reread, ScanJobRow.target_machine_id, ScanJobRow.requester_id,
            ScanJobRow.finished_at, (ScanJobRow.result == "").label("waits"),
        ).where(ScanJobRow.file_id == file_id).order_by(ScanJobRow.created_at, ScanJobRow.id)).all()
        known = jobs or kept or session.scalar(select(WarehouseReceiptRow.id).where(
            WarehouseReceiptRow.scan_file == f"{RECEIPT_SCAN_PATH}{file_id}").limit(1))
        if kind in EDO_KINDS:
            raise WarehouseValidationError(EDO_EXACT)
        if kind not in RECOGNISED_KINDS or not known or any(job.purpose != "upd" for job in jobs):
            raise WarehouseValidationError(NOT_A_SCAN)
        waiting = [job for job in jobs if job.waits]
        mine = [job.id for job in waiting if not job.target_machine_id or job.requester_id == actor.id]
        busy = being_read(session, file_id)
        if not busy:  # a job that will read the file; one whose reading is kept already would not
            mine = [job.id for job in waiting if job.id in mine and (job.reread or not kept)]
            soon = [job for job in waiting if not kept and moment(job.finished_at) > moment(now) - LOST_AFTER]
        if not mine and (busy or soon):
            raise ReceiptConflict(BEING_READ)
        job_id = mine[0] if mine else add_done_job(session, file_id=file_id, requested_by=actor.name, now=now, reread=True).id
        uow.commit()
    return get_job(uow, job_id, now=now)


def _read_again(uow_factory: Callable[[], UnitOfWork], file_id: UUID, config: Callable[[], receipt_llm.LlmConfig],
                started: bool) -> Kept:
    """The file read once more; it failing altogether, the reading kept before is answered with."""
    try:
        if not started:
            raise RuntimeError(BROKEN_OFF)
        new = _read_file(uow_factory, file_id, config)
        kept = reading_from_json(scan_recognition(uow_factory(), file_id))
        # what the first reading told apart stays told apart: the sheets' names, and a page this reading calls УПД
        new = set_aside(new, lambda: item_types(uow_factory()), before=set_aside(kept).aside if kept is not None else None)
    except Exception:  # noqa: BLE001 — the old reading is still there
        old = reading_from_json(scan_recognition(uow_factory(), file_id))
        if old is None:
            raise
        log.exception("Повторное чтение скана УПД %s не удалось", file_id)
        return Kept(old, KEPT_OLD.format(why=why((Cause("crashed", SERVER),))), shown="old", rows_before=len(old.lines))
    return keep_reading(uow_factory(), file_id, new, in_time=False)


_last_look = [0.0]


def pick_up_lost(uow_factory: Callable[[], UnitOfWork], sources: ScanSources, now: datetime,
                 clock: Callable[[], float] = time.monotonic) -> UUID | None:
    """One job that ended with a file and was never answered (the process died, the screen was closed), read now: the
    oldest first; one at a time in all processes; PICKUPS_A_DAY paid readings a day at most; looked for every LOST_EVERY
    seconds. A file that kills its readings is answered with an error at its third start, so it holds the others up twice
    at most. → the job's id."""
    if _last_look[0] and clock() - _last_look[0] < LOST_EVERY:
        return None
    _last_look[0] = clock()
    with pickup_try_lock(uow_factory()) as got:
        if not got or pickups_since(uow_factory(), shop_midnight(shop_day(now))) >= PICKUPS_A_DAY:
            return None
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
        for job_id in lost:  # one whose file is being read right now is passed over
            if recognise_job(uow_factory, sources, get_job(uow_factory(), job_id, now=now), None, now, picked_up=True):
                log.info("Скан УПД: задание %s оставалось без ответа — прочитано", job_id)
                return job_id
    return None


def _sheets(uow_factory: Callable[[], UnitOfWork], files: Sequence[UUID]) -> list[tuple[str, int]]:
    """The file name and the page count of each sheet of a merge."""
    names = scan_labels(uow_factory(), files)
    return [(names.get(file_id, ("", ""))[0], _page_count(uow_factory, file_id)) for file_id in files]


def _page_count(uow_factory: Callable[[], UnitOfWork], file_id: UUID) -> int:
    from pypdf import PdfReader

    found = scan_file(uow_factory(), file_id)
    try:
        return len(PdfReader(BytesIO(found[1])).pages) if found else 1
    except Exception:  # noqa: BLE001 — pypdf raises many types; the merge itself has read the file
        return 1


def recognise_job(uow_factory: Callable[[], UnitOfWork], sources: ScanSources, job: ScanJob,
                  pages: list[UUID] | None = None, now: datetime | None = None, *, picked_up: bool = False) -> bool:
    """The background task: the done job's file read (or, for a merge, its sheets' kept readings combined), the
    answer stored once. Any failure stores an answer that asks to fill the delivery by hand — the poll never hangs.
    `now` — when it was asked for; `picked_up` — by the pickup. False — nothing to do here."""
    # A plain scan of the МФУ card (0214) is never read: it is no УПД.
    if job.status != DONE or job.file_id is None or job.result or job.purpose != "upd":
        return False
    # One reading per file in every API process (ERP_API_WORKERS > 1): the upload's task, the screen's poll, a reread and the
    # pickup may land in different processes, and a model call is paid — a second one that finds the lock taken just leaves;
    # asked again, it is answered from the reading kept meanwhile.
    with recognition_try_lock(uow_factory(), job.file_id) as got:
        if not got or stored_result(uow_factory(), job.id):
            return False
        paid = job.reread or not scan_recognition(uow_factory(), job.file_id)
        now = now or shop_now()
        started = start_attempt(uow_factory(), job.id, now if picked_up and paid else None)
        in_time = not (job.reread or picked_up) and job.finished_at is not None and elapsed(job.finished_at, now) <= LOST_AFTER
        link = f"{RECEIPT_SCAN_PATH}{job.file_id}"
        settings: list[receipt_llm.LlmConfig] = []

        def config() -> receipt_llm.LlmConfig:
            if not settings:
                settings.append(llm_config(uow_factory))
            return settings[0]

        try:
            if job.reread:
                kept = _read_again(uow_factory, job.file_id, config, started)
            elif not started:
                raise RuntimeError(BROKEN_OFF)
            elif pages:
                readings = [sheet_reading(uow_factory, page, config) for page in pages]
                merged = merge_sheets(readings, lambda: _sheets(uow_factory, pages), item_types(uow_factory()))
                kept = keep_reading(uow_factory(), job.file_id, merged, in_time)
            else:
                kept = file_reading(uow_factory, job.file_id, config, in_time)
            answer = scan_answer(sources, link, set_aside(kept.reading, lambda: item_types(uow_factory())))
            answer = {**answer, "note": ". ".join(filter(None, (kept.remark, answer["note"]))),
                      **({"settled": True} if kept.settled else {}),
                      **({"reread": {"shown": kept.shown, "rows": kept.rows, "rows_before": kept.rows_before}} if job.reread else {})}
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
