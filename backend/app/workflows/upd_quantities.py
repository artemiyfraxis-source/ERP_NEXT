"""The quantities of a recognised УПД at the acceptance: what the reader doubted is accepted only as the storekeeper's word.

The screens show a doubtful number («250?») and ask to type or confirm it; the server asks the same of every request. It
compares with the answer it stored for the scan itself, never with what the browser says was read: a doubtful row comes
with another number, or with `confirmed` and the number that was read. An unread quantity is never replaced by the ordered
one. What was read, what was accepted and by whom goes to the audit event of the acceptance and, as the storekeeper's
word, to the rows of «Реестр УПД» (`upd_scans.confirm_rows`), so the same УПД scanned again asks nothing."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select

from app.modules.procurement.document_items import unit_key
from app.modules.purchasing import upd_scans
from app.modules.receiving.domain import ReceivingLine
from app.modules.warehouse.domain import WarehouseValidationError
from app.modules.warehouse.receipts_application import scan_file_id
from app.modules.warehouse.scan_jobs import ScanJobRow
from app.shared.identity import Actor
from app.workflows.receiving_by_upd import Proposal, UpdRow, comparable, decimal_or_none, number_text, row_doubt

NO_QUANTITY = "укажите количество по УПД — в документе оно не прочитано"
CONFIRM = "количество {read} под сомнением ({doubt}) — сверьте с документом и подтвердите или введите верное"
CHANGED = "в документе прочитано {read}, а подтверждено {said} — откройте поставку заново"
log = logging.getLogger(__name__)


class QuantityRefused(ValueError):
    """The acceptance is refused: a quantity the reader doubted came without the storekeeper's word."""


@dataclass(frozen=True)
class Claim:
    """A line of the request: the УПД rows it takes (None — the request does not say) and what is said of its quantity."""

    line: ReceivingLine
    document_quantity: Decimal | None
    rows: tuple[tuple[int, Decimal | None], ...] | None = None
    read_quantity: Decimal | None = None
    confirmed: bool = False


@dataclass(frozen=True)
class Verdict:
    readings: dict[UUID, dict] = field(default_factory=dict)  # line → what the audit says of its doubtful quantity
    # (the row's name as printed, the storekeeper's number; None — as it was read) for the registry.
    decisions: tuple[tuple[str, Decimal | None], ...] = ()
    # The number is of a lot, maybe a part of the row: into the registry only when the row's own sum agrees with it.
    of_a_lot: bool = False


def stored_answer(warehouse_factory: Callable | None, file_id: UUID | None) -> dict:
    """The recognition's answer kept for a scanned file; {} — none (typed by hand, an old file)."""
    if warehouse_factory is None or file_id is None:
        return {}
    with warehouse_factory() as uow:
        result = uow.session.scalar(select(ScanJobRow.result).where(
            ScanJobRow.file_id == file_id, ScanJobRow.result != "").order_by(ScanJobRow.created_at.desc(), ScanJobRow.id))
    try:
        answer = json.loads(result) if result else {}
    except ValueError:
        return {}
    return answer if isinstance(answer, dict) else {}


def _doubts(rows: Sequence[UpdRow], proposal: Proposal) -> dict[int, str]:
    """Row → why its quantity is not accepted by itself. The room of a cheap row is judged against the order lines the
    proposal gave it, as the screen showed."""
    found = {}
    for row in rows:
        doubt = proposal.row_doubts.get(row.index) or row_doubt(row, comparable(row, row.unit)[0], ())
        if doubt:
            found[row.index] = doubt
    return found


def check_delivery(claims: Sequence[Claim], rows: Sequence[UpdRow], proposal: Proposal, actor: Actor) -> Verdict:
    """The quantities of «Принять по УПД» against the stored reading; QuantityRefused names the line."""
    doubts = _doubts(rows, proposal)
    by_index = {row.index: row for row in rows}
    offered = {item.line.id: item.rows for item in proposal.lines}
    taken = {index for claim in claims for index, _ in claim.rows or ()}
    shares: dict[UUID, list[tuple[int, Decimal | None]]] = {}
    for claim in claims:
        own = [(index, share) for index, share in claim.rows or () if index in by_index]
        # A doubtful row nobody claims still belongs to the line it was matched to: leaving it out is no way around.
        own += [(index, share) for index, share in offered.get(claim.line.id, ())
                if index not in taken and (claim.rows is None or index in doubts)]
        shares[claim.line.id] = own
    owners: dict[int, list[Claim]] = {}
    for claim in claims:
        for index, _ in shares[claim.line.id]:
            owners.setdefault(index, []).append(claim)

    readings: dict[UUID, dict] = {}
    for claim in claims:
        own = shares[claim.line.id]
        if not own:
            continue  # not of this document: as on «Провести поставку»
        if claim.document_quantity is None:
            raise QuantityRefused(f"{claim.line.legacy_id}: {NO_QUANTITY}")
        why = [doubts[index] for index, _ in own if index in doubts]
        if not why:
            continue
        read = _read(claim, own, by_index, owners)
        if read is not None and claim.document_quantity == read:
            if not claim.confirmed:
                raise QuantityRefused(f"{claim.line.legacy_id}: " + CONFIRM.format(read=number_text(read), doubt=why[0]))
            if claim.read_quantity is not None and claim.read_quantity != read:
                raise QuantityRefused(f"{claim.line.legacy_id}: " + CHANGED.format(
                    read=number_text(read), said=number_text(claim.read_quantity)))
        readings[claim.line.id] = {
            "doubt": "; ".join(dict.fromkeys(why)), "read": number_text(read), "accepted": number_text(claim.document_quantity),
            "confirmed": read is not None and claim.document_quantity == read, "by": actor.name,
        }
    return Verdict(readings, tuple(_decisions(doubts, by_index, owners, shares)))


def _read(claim: Claim, own: Sequence[tuple[int, Decimal | None]], rows: Mapping[int, UpdRow],
          owners: Mapping[int, list[Claim]]) -> Decimal | None:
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
               shares: Mapping[UUID, list[tuple[int, Decimal | None]]]):
    """A doubtful row's number as the storekeeper left it — only where it is his word about this very row."""
    for index in sorted(doubts):
        row, claims = rows[index], owners.get(index, [])
        name = row.upd_name or row.name
        if not claims or not name:
            continue
        if len(claims) == 1 and len(shares[claims[0].line.id]) == 1:
            [claim] = claims
            share = shares[claim.line.id][0][1]
            whole = comparable(row, claim.line.unit)[0]
            if whole and share is not None and share < whole:
                continue  # a part of the row is not in this delivery
            if whole == claim.document_quantity:
                yield name, None
            elif whole:  # in the units the document prints: the pack of the row undone
                yield name, claim.document_quantity * (row.invoice_quantity or row.quantity or whole) / whole
            else:
                yield name, claim.document_quantity
        elif all(_read(claim, shares[claim.line.id], rows, owners) == claim.document_quantity for claim in claims) and sum(
                (share or Decimal(0) for claim in claims for own, share in shares[claim.line.id] if own == index),
                Decimal(0)) == comparable(row, claims[0].line.unit)[0]:
            yield name, None


def check_intake(answer: Mapping, *, line_key: str, upd_name: str, quantity: Decimal | None, unit: str,
                 read_quantity: Decimal | None, confirmed: bool, actor: Actor) -> Verdict:
    """The same for one row of «Внести позиции»: found by its key in the stored answer, else by its printed name."""
    rows = [row for row in answer.get("lines") or [] if isinstance(row, dict)]
    found = [row for row in rows if line_key and row.get("source_line_key") == line_key]
    if not found and upd_name.strip():
        same = " ".join(upd_name.split()).casefold()
        found = [row for row in rows if " ".join(str(row.get("upd_name") or row.get("name") or "").split()).casefold() == same]
    if len(found) != 1:
        return Verdict()
    [row] = found
    read = decimal_or_none(row.get("quantity"))
    shelf_unit, invoiced = str(row.get("unit") or ""), decimal_or_none(row.get("invoice_quantity"))
    if invoiced is not None and unit_key(unit) != unit_key(shelf_unit) and unit_key(unit) == unit_key(str(row.get("invoice_unit") or "")):
        read, shelf_unit = invoiced, unit  # taken in as invoiced: 3 шт, not the 300 м of three rolls
    if not row.get("check") and read is not None:
        return Verdict()
    doubt = str(row.get("check") or "количество не прочитано")
    if read is not None and quantity == read:
        if not confirmed:
            raise QuantityRefused(CONFIRM.format(read=number_text(read), doubt=doubt).capitalize())
        if read_quantity is not None and read_quantity != read:
            raise QuantityRefused(CHANGED.format(read=number_text(read), said=number_text(read_quantity)).capitalize())
    same = read is not None and quantity == read
    typed = None if same else quantity * invoiced / read if quantity is not None and invoiced and read else quantity
    name = str(row.get("upd_name") or row.get("name") or "") if same or unit_key(unit) == unit_key(shelf_unit) else ""
    return Verdict({UUID(int=0): {"doubt": doubt, "read": number_text(read), "accepted": number_text(quantity),
                                  "confirmed": same, "by": actor.name}}, ((name, typed),) if name else (), of_a_lot=True)


def intake_verdict(warehouse_factory: Callable, receipt_id: UUID, payload, quantity: object, unit: str,
                   actor: Actor) -> tuple[dict, Verdict]:
    """(the stored answer, what of it concerns this line) for «Принять» of «Внести позиции»; WarehouseValidationError —
    refused. The delivery's own file counts; a merged or replaced one is named by the row itself."""
    row = payload.upd_row or payload.learning
    with warehouse_factory() as uow:
        receipt = uow.receipts.get(receipt_id)
    file_id = scan_file_id(receipt.scan_file) if receipt is not None and receipt.scan_file else None
    answer = stored_answer(warehouse_factory, file_id or getattr(row, "file_id", None))
    if not answer:
        return {}, Verdict()
    said = payload.upd_row
    try:
        return answer, check_intake(
            answer, line_key=row.source_line_key if row else "", upd_name=payload.upd_name,
            quantity=decimal_or_none(quantity), unit=unit,
            read_quantity=decimal_or_none(said.read_quantity) if said else None, confirmed=bool(said and said.confirmed),
            actor=actor)
    except QuantityRefused as error:
        raise WarehouseValidationError(str(error)) from error


def confirm_in_registry(purchasing_factory: Callable | None, document_ids: Sequence[str | None],
                        verdict: Verdict, actor: Actor, now: datetime) -> None:
    """The storekeeper's numbers into the registry's rows. Never raises: the goods are accepted whatever it says."""
    if purchasing_factory is None or not verdict.decisions:
        return
    for document_id in dict.fromkeys(item for item in document_ids if item):
        try:
            with purchasing_factory() as uow:
                if upd_scans.confirm_rows(uow, document_id, verdict.decisions, actor, now, of_a_lot=verdict.of_a_lot):
                    uow.commit()
        except Exception:  # noqa: BLE001
            log.exception("Подтверждённые количества не записаны в реестр УПД (%s)", document_id)
