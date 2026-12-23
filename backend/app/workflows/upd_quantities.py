"""The quantities of a recognised УПД at the acceptance: what the reader doubted is accepted only as the storekeeper's word.

The screens show a doubtful number («250?») and ask to type or confirm it; the server asks the same of every request. It
judges by what it stored itself — the scan's answer, the rows of «Реестр УПД» with their doubts (`upd_doubts`), its own
proposal of which row goes to which line — never by quantities, shares or flags of the request. A doubtful number is taken
as another one typed, or with `confirmed` and the number that was shown. An unread quantity is never replaced by the
ordered one. What was read, what was accepted and by whom goes to the audit event of the acceptance and, as the
storekeeper's word, to the rows of the registry (`upd_scans.confirm_rows`), so the same УПД scanned again asks nothing."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select

from app.modules.procurement.document_items import unit_key
from app.modules.purchasing import upd_scans
from app.modules.purchasing.upd_doubts import name_key
from app.modules.purchasing.upd_scans import Decision
from app.modules.receiving.domain import ReceivingLine
from app.modules.warehouse.domain import RECEIPT_SCAN_PATH, WarehouseValidationError
from app.modules.warehouse.receipts_application import scan_file_id, scan_recognition
from app.modules.warehouse.scan_jobs import ScanJobRow
from app.modules.warehouse.scan_reading import reading_from_json
from app.shared.identity import Actor
from app.workflows.receiving_by_upd import Proposal, UpdRow, comparable, decimal_or_none, number_text, row_doubt, rows_from
from app.workflows.stock_receipt import upd_document

NO_NUMBER = "укажите количество по УПД"
NO_QUANTITY = f"{NO_NUMBER} — в документе оно не прочитано"
CONFIRM = "количество {read} под сомнением ({doubt}) — сверьте с документом и подтвердите или введите верное"
CHANGED = "в документе прочитано {read}, а подтверждено {said} — сверьте с документом и подтвердите ещё раз"
UNREAD = "количество не прочитано"
CODE = "quantity_check"  # a refused request says which line and what number to confirm: the screen shows «Верно»
log = logging.getLogger(__name__)


class QuantityRefused(ValueError):
    """The acceptance is refused: a quantity the reader doubted came without the storekeeper's word. `read` — the number
    to confirm, in the line's unit; None — there is none, it is to be typed."""

    def __init__(self, message: str, read: Decimal | None = None, line_id: UUID | None = None) -> None:
        super().__init__(message)
        self.read, self.line_id = read, line_id

    def detail(self) -> dict:
        """The answer's `detail`: the text and what the screen needs to ask for the word."""
        return {"code": CODE, "message": str(self), "read_quantity": number_text(self.read),
                **({"line_id": str(self.line_id)} if self.line_id else {})}


@dataclass(frozen=True)
class Claim:
    """A line of the request: the УПД rows the storekeeper gave it (None — the request does not say) and what is said of
    its quantity. How much of a row is the line's is the server's own proposal, never the request's."""

    line: ReceivingLine
    document_quantity: Decimal | None
    rows: tuple[int, ...] | None = None
    read_quantity: Decimal | None = None
    confirmed: bool = False


@dataclass(frozen=True)
class Verdict:
    readings: dict[UUID, dict] = field(default_factory=dict)  # line → what the audit says of its doubtful quantity
    decisions: tuple[Decision, ...] = ()  # the storekeeper's numbers for the registry


def scan_answer_of(warehouse_factory: Callable | None, file_id: UUID | None, purchasing_factory: Callable | None = None) -> dict:
    """The recognition's answer kept for a scanned file. The jobs are kept for 30 days: after that it is made again from
    the reading kept with the file. {} — nothing was read (typed by hand, an old file)."""
    if warehouse_factory is None or file_id is None:
        return {}
    with warehouse_factory() as uow:
        result = uow.session.scalar(select(ScanJobRow.result).where(
            ScanJobRow.file_id == file_id, ScanJobRow.result != "").order_by(ScanJobRow.created_at.desc(), ScanJobRow.id))
    try:
        answer = json.loads(result) if result else None
    except ValueError:
        answer = None
    if answer is None:
        from app.modules.warehouse.scan_recognition import ScanSources, scan_answer  # it reads the registry through us

        reading = reading_from_json(scan_recognition(warehouse_factory(), file_id))
        if reading is None or not reading.lines:
            return {}
        answer = scan_answer(ScanSources(purchasing=purchasing_factory, warehouse=warehouse_factory),
                             f"{RECEIPT_SCAN_PATH}{file_id}", reading)
    return answer if isinstance(answer, dict) else {}


def nth_of_name(rows: Sequence[UpdRow]) -> dict[int, int]:
    """Row → which of the rows of its printed name it is: two rows may be one name."""
    seen: dict[str, int] = {}
    found = {}
    for row in rows:
        key = name_key(row.upd_name or row.name)
        found[row.index] = seen.get(key, 0)
        seen[key] = found[row.index] + 1
    return found


def with_registry_doubts(rows: Sequence[UpdRow], registry: Sequence[Mapping]) -> list[UpdRow]:
    """The rows of an answer with the doubts the registry holds about the same document's rows now."""
    held = rows_from(registry)
    places = nth_of_name(held)
    by_place = {(name_key(row.name), places[row.index]): row for row in held if row.check}
    own = nth_of_name(rows)
    return [replace(row, check=row.check or found.check)
            if (found := by_place.get((name_key(row.upd_name or row.name), own[row.index]))) else row for row in rows]


def _doubts(rows: Sequence[UpdRow], proposal: Proposal) -> dict[int, str]:
    """Row → why its quantity is not accepted by itself. The room of a cheap row is judged against the order lines the
    proposal gave it, as the screen showed."""
    found = {}
    for row in rows:
        doubt = proposal.row_doubts.get(row.index) or row_doubt(row, comparable(row, row.unit)[0], ())
        if doubt:
            found[row.index] = doubt
    return found


def check_delivery(claims: Sequence[Claim], rows: Sequence[UpdRow], proposal: Proposal, actor: Actor,
                   unlinked: Collection[int] = (), *, every_line: bool = True) -> Verdict:
    """The quantities of «Принять по УПД» against the stored reading; QuantityRefused names the line. `unlinked` — the
    rows the storekeeper took off this delivery («— не принимать —»): a line he then ticks by hand has a number of his
    own, which says nothing about the row — it is noted in the journal and never written into the document. `every_line` — a line
    without a number is refused though its row is in no doubt; False — for a document the request does not speak of."""
    doubts = _doubts(rows, proposal)
    by_index = {row.index: row for row in rows}
    offered = {item.line.id: dict(item.rows) for item in proposal.lines}
    taken = {index for claim in claims for index in claim.rows or ()}
    shares: dict[UUID, list[tuple[int, Decimal | None]]] = {}
    for claim in claims:
        proposed = offered.get(claim.line.id, {})
        own = [(index, proposed.get(index)) for index in claim.rows or () if index in by_index and index not in unlinked]
        # A doubtful row nobody claims still belongs to the line it was matched to: leaving it out is no way around.
        own += [(index, share) for index, share in proposed.items()
                if index not in taken and index not in unlinked and (claim.rows is None or index in doubts)]
        shares[claim.line.id] = own
    owners: dict[int, list[Claim]] = {}
    for claim in claims:
        for index, _ in shares[claim.line.id]:
            owners.setdefault(index, []).append(claim)

    readings: dict[UUID, dict] = {}
    for claim in claims:
        own = shares[claim.line.id]
        if not own:  # not of this document: as on «Провести поставку»
            left = [index for index in offered.get(claim.line.id, {}) if index in unlinked and index in doubts]
            if left:
                readings[claim.line.id] = {
                    "doubt": doubts[left[0]], "read": number_text(comparable(by_index[left[0]], claim.line.unit)[0]),
                    "accepted": number_text(claim.document_quantity), "confirmed": False, "unlinked": True, "by": actor.name}
            continue
        read = _read(claim, own, by_index)
        why = [doubts[index] for index, _ in own if index in doubts]
        if claim.document_quantity is None and (why or every_line):
            raise QuantityRefused(f"{claim.line.legacy_id}: {NO_QUANTITY if read is None else NO_NUMBER}", read, claim.line.id)
        if not why:
            continue
        same = _word_given(claim.document_quantity, read, claim.read_quantity, claim.confirmed, why[0],
                           lambda text: QuantityRefused(f"{claim.line.legacy_id}: {text}", read, claim.line.id))
        readings[claim.line.id] = {
            "doubt": "; ".join(dict.fromkeys(why)), "read": number_text(read), "accepted": number_text(claim.document_quantity),
            "confirmed": same, "by": actor.name,
        }
    return Verdict(readings, tuple(_decisions(doubts, by_index, owners, shares, nth_of_name(rows))))


def _word_given(quantity: Decimal | None, read: Decimal | None, said: Decimal | None, confirmed: bool, doubt: str,
                refused: Callable[[str], QuantityRefused]) -> bool:
    """Whether the accepted number is the one read (and confirmed); False — the storekeeper typed another. The word
    carries the number he saw: another one than is read now confirms nothing."""
    if confirmed and said is not None and said != read and quantity == said and read is not None:
        raise refused(CHANGED.format(read=number_text(read), said=number_text(said)))
    if read is None or quantity != read:
        return False
    if not confirmed or said is None:
        raise refused(CONFIRM.format(read=number_text(read), doubt=doubt))
    if said != read:
        raise refused(CHANGED.format(read=number_text(read), said=number_text(said)))
    return True


def _read(claim: Claim, own: Sequence[tuple[int, Decimal | None]], rows: Mapping[int, UpdRow]) -> Decimal | None:
    """The number the document gave this line: the whole of a row that is only its, its share of a divided one."""
    total = Decimal(0)
    for index, share in own:
        whole = comparable(rows[index], claim.line.unit)[0]
        if whole is None:
            return None
        divided = share is not None and share < whole  # to another line, or to one left out of this delivery
        total += share if divided else whole
    return total


def _decisions(doubts: Mapping[int, str], rows: Mapping[int, UpdRow], owners: Mapping[int, list[Claim]],
               shares: Mapping[UUID, list[tuple[int, Decimal | None]]], nth: Mapping[int, int]):
    """A doubtful row's number as the storekeeper left it — only where it is his word about this very row. In the units
    the document prints: the pack of the row undone."""
    for index in sorted(doubts):
        row, claims = rows[index], owners.get(index, [])
        name = row.upd_name or row.name
        if not claims or not name:
            continue
        printed = row.invoice_quantity or row.quantity
        whole = comparable(row, claims[0].line.unit)[0]
        if len(claims) == 1 and len(shares[claims[0].line.id]) == 1:
            [claim] = claims
            share = shares[claim.line.id][0][1]
            if whole and share is not None and share < whole:
                continue  # a part of the row is not in this delivery
            quantity = claim.document_quantity
            yield Decision(name, nth[index], printed if whole == quantity else quantity * printed / whole if whole else quantity)
        elif printed and all(_read(claim, shares[claim.line.id], rows) == claim.document_quantity for claim in claims) and sum(
                (share or Decimal(0) for claim in claims for own, share in shares[claim.line.id] if own == index),
                Decimal(0)) == whole:
            yield Decision(name, nth[index], printed)


def _numbers(row: Mapping, unit: str) -> list[Decimal]:
    """What was read of a row of the answer, in the unit it is taken in: on the shelf (300 м) or as invoiced (3 шт)."""
    shelf, invoiced = decimal_or_none(row.get("quantity")), decimal_or_none(row.get("invoice_quantity"))
    if unit_key(unit) == unit_key(str(row.get("unit") or "")) or invoiced is None:
        return [shelf] if shelf is not None else []
    return [invoiced] if unit_key(unit) == unit_key(str(row.get("invoice_unit") or "")) else [
        number for number in (shelf, invoiced) if number is not None]


def check_intake(rows: Sequence[Mapping], *, line_key: str, upd_name: str, quantity: Decimal | None, unit: str,
                 read_quantity: Decimal | None, confirmed: bool, actor: Actor) -> Verdict:
    """The same for one row of «Внести позиции». The row is found by its key, else by its printed name. When neither says
    which one it is (two rows of one name, a name changed), a number that was read in doubt anywhere among them is not
    taken without the word either."""
    rows = [row for row in rows if isinstance(row, Mapping)]
    names = [name_key(row.get("upd_name") or row.get("name")) for row in rows]
    wanted = name_key(upd_name)
    found = [index for index, row in enumerate(rows) if line_key and row.get("source_line_key") == line_key
             and wanted in ("", names[index])] or [index for index, name in enumerate(names) if wanted and name == wanted]
    if len(found) != 1:
        held = [index for index in found or range(len(rows)) if rows[index].get("check") and quantity in _numbers(rows[index], unit)]
        if not held:
            return Verdict()
        sure = len(found) > 1 and len(held) == 1
        found = held[:1]
    else:
        sure = True
    [index] = found
    row = rows[index]
    numbers = _numbers(row, unit)
    read = quantity if quantity in numbers else numbers[0] if numbers else None
    if not row.get("check") and read is not None:
        return Verdict()
    doubt = str(row.get("check") or UNREAD)
    units = {unit_key(str(row.get(name) or "")) for name in ("unit", "invoice_unit")} - {""}
    foreign = read is not None and bool(units) and unit_key(unit) not in units
    if foreign and quantity != read:  # a supplier's rule turned the doubtful number into another unit: 3 рул → 300 м
        if not confirmed or read_quantity is None:
            raise QuantityRefused(CONFIRM.format(read=f"{number_text(read)} {row.get('unit') or ''}".strip(), doubt=doubt).capitalize(), quantity)
        return Verdict({UUID(int=0): {"doubt": doubt, "read": number_text(read), "accepted": number_text(quantity),
                                      "confirmed": quantity == read_quantity, "by": actor.name}})
    same = _word_given(quantity, read, read_quantity, confirmed, doubt,
                       lambda text: QuantityRefused(text[:1].upper() + text[1:], read))
    printed = decimal_or_none(row.get("invoice_quantity")) or decimal_or_none(row.get("quantity"))
    decisions = (Decision(str(row.get("upd_name") or row.get("name") or ""), names[:index].count(names[index]),
                          printed if same else quantity * printed / read if printed and read else quantity, whole=same),
                 ) if sure and names[index] and quantity is not None else ()
    return Verdict({UUID(int=0): {"doubt": doubt, "read": number_text(read), "accepted": number_text(quantity),
                                  "confirmed": same, "by": actor.name}}, decisions)


class QuantityHeld(WarehouseValidationError):
    """«Принять» of «Внести позиции» refused for its quantity: `detail` — what the screen asks for."""

    def __init__(self, refused: QuantityRefused) -> None:
        super().__init__(str(refused))
        self.detail = refused.detail()


def intake_verdict(warehouse_factory: Callable, purchasing_factory: Callable | None, receipt_id: UUID, payload,
                   quantity: object, unit: str, actor: Actor) -> tuple[list[str], Verdict]:
    """(the registry documents the delivery is of, what of them concerns this line) for «Принять» of «Внести позиции»;
    QuantityHeld — refused. The row is looked up in the scan it came from, in the delivery's own scan and in the УПД the
    registry holds under the delivery's number: a doubt in any of them holds, whatever the request says of the scan."""
    row = payload.upd_row or payload.learning
    with warehouse_factory() as uow:
        receipt = uow.receipts.get(receipt_id)
    files = [getattr(row, "file_id", None), scan_file_id(receipt.scan_file) if receipt is not None and receipt.scan_file else None]
    answers = [scan_answer_of(warehouse_factory, file_id, purchasing_factory) for file_id in dict.fromkeys(filter(None, files))]
    named = upd_document(purchasing_factory, number=receipt.upd_number or "", day=receipt.upd_date,
                         inn=receipt.supplier_inn or "", seller=receipt.supplier or "") if receipt is not None else None
    said = payload.upd_row
    verdict = Verdict()
    try:
        for rows in [answer.get("lines") or [] for answer in answers] + [named["lines"] if named else []]:
            found = check_intake(
                rows, line_key=row.source_line_key if row else "", upd_name=payload.upd_name,
                quantity=decimal_or_none(quantity), unit=unit,
                read_quantity=decimal_or_none(said.read_quantity) if said else None, confirmed=bool(said and said.confirmed),
                actor=actor)
            verdict = verdict if verdict.readings else found
    except QuantityRefused as error:
        raise QuantityHeld(error) from error
    documents = [str(answer["registry_document"]) for answer in answers if answer.get("registry_document")]
    return list(dict.fromkeys(documents + ([named["id"]] if named else []))), verdict


def confirm_in_registry(purchasing_factory: Callable | None, document_ids: Sequence[str | None],
                        verdict: Verdict, actor: Actor, now: datetime) -> None:
    """The storekeeper's numbers into the registry's rows. Never raises: the goods are accepted whatever it says."""
    if purchasing_factory is None or not verdict.decisions:
        return
    for document_id in dict.fromkeys(item for item in document_ids if item):
        try:
            with purchasing_factory() as uow:
                if upd_scans.confirm_rows(uow, document_id, verdict.decisions, actor, now):
                    uow.commit()
        except Exception:  # noqa: BLE001
            log.exception("Подтверждённые количества не записаны в реестр УПД (%s)", document_id)
