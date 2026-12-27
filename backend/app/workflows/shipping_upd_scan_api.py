"""«Данные отправок → УПД сканом или файлом ЭДО» — HTTP contract (owner 28.10.2026).

The shipment's own УПД (we are the seller) is read the way «Склад → Поставка» reads a supplier's: the same scanner
queue of the warehouse PC agent, the same files and answers (`warehouse.scan_jobs_api`), under the SHIPPING edit
right — the manager (`pm`) has no warehouse right. Every route is scoped to a shipment:
- `POST /api/shipping/shipments/{id}/upd-scan/jobs` (scanner; answers `choose` / `no_agent` as the warehouse does),
  `GET|DELETE …/jobs/{job_id}`, `POST …/file` (multipart `file`: PDF / photo / ЭДО XML / ZIP),
  `POST …/merge` `{files}` («+ Страница»);
- `POST …/apply` `{version, scan_file, upd_number, upd_date, invoice_number, number?}` — the answer lands in the
  shipment: the stored scan becomes its УПД file, `upd_type` is ЭДО for an XML / ZIP; for a scan the ЭДО / БУМАГА already chosen on the shipment stays (БУМАГА for «БЕЗ УПД» or none), the
  document's own № and date are set (shipment version checked: 409 when stale), and the invoice № of «Основание»
  goes to the project card's «№ счёта» when it is empty. A different № already on the shipment is never overwritten
  silently: the answer is `{status: "conflict", current, found}` and nothing changed — repeat with `number:
  "replace"` (the document's №) or `"keep"` (the file and type only). Answer `{status: "applied", shipment, invoice}`.
  `seen` `{upd_type, upd_number, upd_date, upd_url}` — what the shipment had when the scan was started: a type, №, date or
  file somebody changed since and this document would replace is held — `{status: "held", changes: [{field, before, after,
  changed, by, at}]}`, nothing written; `agreed: true` — the person saw the list (the version still holds what he saw).
  With `seen` a different № is replaced only by an answer that names it: `number: "replace"` with `asked` — the № the
  person was shown. A closed or cancelled shipment is refused before any question.
  A sheet that is no УПД among the document's (`warehouse.scan_foreign`): the file is attached, but no №, date or invoice of
  the reading is written, whatever the request says; `remark` names the sheet and what was read of the others."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from app.modules.shipping import api as shipping
from app.modules.shipping.application import (
    UPD_FILE_URL_PREFIX,
    AttachUpdCommand,
    SetProjectAddresseeCommand,
    UpdateDocumentsCommand,
    attach_upd_file,
    check_upd_file,
    set_project_addressee,
    update_documents,
)
from app.modules.shipping.domain import Shipment, ShipmentStatus, UpdType
from app.modules.shipping.infrastructure import ShippingFileRow
from app.modules.warehouse import scan_jobs_api
from app.modules.warehouse.api import warehouse_uow_factory
from app.modules.warehouse.receipts_application import scan_file, scan_file_id, scan_recognition
from app.modules.warehouse.scan_foreign import set_aside
from app.modules.warehouse.scan_reading import Aside, reading_from_json
from app.shared.clock import shop_now
from app.shared.http_auth import Principal
from app.shared.persistence import AuditEventRow
from app.workflows.edo_receipt import is_edo_upload

router = APIRouter(prefix="/api/shipping/shipments/{shipment_id}/upd-scan", tags=["shipping"])
Editor = Annotated[Principal, Depends(shipping.shipping_editor_principal)]
Now = Annotated[datetime, Depends(shop_now)]
WarehouseFactory = Annotated[Callable, Depends(warehouse_uow_factory)]
ShippingFactory = Annotated[Callable, Depends(shipping.shipping_uow_factory)]
# «Сканирование документов» (owner 28.10.2026): the scanner job routes take it on top of the shipping edit right.
Scans = [Depends(scan_jobs_api.scan_edit_principal)]
NO_SCAN = "Скан УПД не найден — отсканируйте или выберите файл заново"
NOT_EDITABLE = "Отправка закрыта или отменена: УПД в неё не внести. Закрытую правит руководитель — «Исправить историю…» в карточке"


def _exists(shipment_id: UUID, uow_factory: Callable) -> None:
    with uow_factory() as uow:
        if uow.shipments.get(shipment_id) is None:
            raise HTTPException(status_code=404, detail="Отправка не найдена")


@router.post("/jobs", dependencies=Scans)
async def new_scan_job(shipment_id: UUID, request: Request, principal: Editor, now: Now, uow_factory: WarehouseFactory,
                       shipping_factory: ShippingFactory, payload: scan_jobs_api.ScanStartInput | None = None) -> dict:
    await run_in_threadpool(_exists, shipment_id, shipping_factory)
    return await run_in_threadpool(scan_jobs_api.new_scan_job, request, principal, now, uow_factory, payload)


@router.get("/jobs/{job_id}", dependencies=Scans)
def scan_job(shipment_id: UUID, job_id: UUID, request: Request, background: BackgroundTasks, principal: Editor,
             now: Now, uow_factory: WarehouseFactory) -> dict:
    return scan_jobs_api.scan_job(job_id, request, background, principal, now, uow_factory)


@router.delete("/jobs/{job_id}", dependencies=Scans)
def cancel_scan_job(shipment_id: UUID, job_id: UUID, principal: Editor, now: Now, uow_factory: WarehouseFactory) -> dict:
    return scan_jobs_api.cancel_scan_job(job_id, principal, now, uow_factory)


@router.post("/file")
async def scan_document(shipment_id: UUID, request: Request, background: BackgroundTasks, principal: Editor, now: Now,
                        uow_factory: WarehouseFactory, shipping_factory: ShippingFactory) -> dict:
    await run_in_threadpool(_exists, shipment_id, shipping_factory)
    return await scan_jobs_api.scan_receipt_document(request, background, principal, now, uow_factory)


@router.post("/merge")
async def merge_scans(shipment_id: UUID, payload: scan_jobs_api.ScanMergeInput, request: Request,
                      background: BackgroundTasks, principal: Editor, now: Now, uow_factory: WarehouseFactory,
                      shipping_factory: ShippingFactory) -> dict:
    await run_in_threadpool(_exists, shipment_id, shipping_factory)
    return await scan_jobs_api.merge_receipt_scans(payload, request, background, principal, now, uow_factory)


class SeenUpd(BaseModel):
    upd_type: str | None = Field(default=None, max_length=32)
    upd_number: str = Field(default="", max_length=255)
    upd_date: date | None = None
    upd_url: str = Field(default="", max_length=2048)


class ApplyInput(BaseModel):
    version: int = Field(ge=1)
    scan_file: str = Field(min_length=1, max_length=1024)
    upd_number: str = Field(default="", max_length=255)
    upd_date: date | None = None
    invoice_number: str = Field(default="", max_length=255)
    number: Literal["replace", "keep"] | None = None
    # PDF, выгруженный из ЭДО (Ульяна 29.10.2026: подписанные УПД из ЭДО у неё в PDF): тип выбран «ЭДО» — файл
    # остаётся ЭДО, хотя по байтам это скан.
    edo: bool = False
    seen: SeenUpd | None = None
    asked: str | None = Field(default=None, max_length=255)
    agreed: bool = False


# Who the journal names as the last to edit the documents: the event does not say which of the fields it changed.
_DOCUMENT_EVENTS = ("shipping.documents_updated", "shipping.history_corrected")


def _held(shipment: Shipment, payload: ApplyInput, take: bool, kind: UpdType, uow_factory: Callable) -> list[dict]:
    """Everything this document would replace, when somebody changed any of it since the scan was started — a № that is
    only different from the document's is on the list too; [] — nobody touched what it replaces, or the values are the
    same."""
    seen = payload.seen
    if seen is None or payload.agreed:
        return []
    found = payload.upd_number.strip()
    number, day, url = shipment.upd_number.strip(), shipment.upd_date, shipment.upd_url.strip()
    type_now = shipment.upd_type.value if shipment.upd_type else ""
    after_day = (payload.upd_date or day) if take else day
    replaced = [
        ("type", type_now, kind.value, "upd_type" in seen.model_fields_set and type_now != (seen.upd_type or "")),
        ("number", number, found if take else number, number != seen.upd_number.strip()),
        ("date", day.isoformat() if day else "", after_day.isoformat() if after_day else "", day != seen.upd_date),
        ("file", url, None, url != seen.upd_url.strip()),
    ]
    replaced = [row for row in replaced if row[1] != row[2]]
    if not any(changed for *_values, changed in replaced):
        return []
    with uow_factory() as uow:
        def last(field: str) -> dict:
            row = None
            if field == "file" and url.startswith(UPD_FILE_URL_PREFIX):  # the file itself knows who brought it
                row = next((found[1:] for found in uow.session.execute(
                    select(ShippingFileRow.id, ShippingFileRow.uploaded_by, ShippingFileRow.uploaded_at)
                    .where(ShippingFileRow.shipment_id == shipment.id)) if str(found[0]) == url[len(UPD_FILE_URL_PREFIX):]), None)
            row = row or uow.session.execute(
                select(AuditEventRow.actor_name, AuditEventRow.occurred_at)
                .where(AuditEventRow.aggregate_id == shipment.id, AuditEventRow.event_type.in_(_DOCUMENT_EVENTS))
                .order_by(AuditEventRow.occurred_at.desc()).limit(1)
            ).first()
            return {"by": row[0], "at": row[1].isoformat()} if row else {"by": "", "at": None}

        return [{"field": field, "before": before, "after": after, "changed": changed,
                 **(last(field) if changed else {"by": "", "at": None})}
                for field, before, after, changed in replaced]


def _strange(warehouse: Callable, file_id: UUID) -> Aside | None:
    reading = reading_from_json(scan_recognition(warehouse(), file_id))
    return set_aside(reading).aside if reading is not None else None


def _remark(aside: Aside) -> str:
    """Why the № and the date were not written, and what the person may type himself."""
    own = aside.own.found
    read = f"№ {own.upd_number}" + (f" от {own.upd_date:%d.%m.%Y}" if own.upd_date else "") if own.upd_number else ""
    return f"{aside.words}: файл приложен целиком, № и дата из него не внесены" + (
        f". На остальных листах прочитано: {read} — впишите в карточке, если верно" if read else "")


def _apply(shipment_id: UUID, payload: ApplyInput, principal: Principal, now: datetime, warehouse: Callable,
           uow_factory: Callable) -> dict:
    file_id = scan_file_id(payload.scan_file)
    stored = scan_file(warehouse(), file_id) if file_id is not None else None
    if stored is None:
        raise HTTPException(status_code=404, detail=NO_SCAN)
    file_name, content = stored
    with uow_factory() as uow:
        shipment = uow.shipments.get(shipment_id)
    if shipment is None:
        raise HTTPException(status_code=404, detail="Отправка не найдена")
    if shipment.version != payload.version:
        raise HTTPException(status_code=409, detail="Отгрузка изменилась после загрузки формы")
    if shipment.status in (ShipmentStatus.CLOSED, ShipmentStatus.CANCELLED):  # no question about what cannot be written
        raise HTTPException(status_code=422, detail=NOT_EDITABLE)
    if (aside := _strange(warehouse, file_id)) is not None:
        payload = payload.model_copy(update={"upd_number": "", "upd_date": None, "invoice_number": "", "number": None})
    found = payload.upd_number.strip()
    current = shipment.upd_number.strip()
    take = payload.number != "keep" and bool(found)
    number = found if take else current
    day = (payload.upd_date or shipment.upd_date) if take else shipment.upd_date
    # Выбранный на отправке тип ЭДО / БУМАГА файл не переписывает: PDF из ЭДО по байтам — скан, но отправка остаётся «ЭДО».
    # «БЕЗ УПД» или тип не выбран — файл УПД делает отправку бумажной (настоящий файл ЭДО — ЭДО): «БЕЗ УПД» с номером
    # и файлом противоречит сам себе.
    chosen = shipment.upd_type if shipment.upd_type in (UpdType.EDO, UpdType.PAPER) else UpdType.PAPER
    kind = UpdType.EDO if payload.edo or is_edo_upload(file_name, content) else chosen
    if changes := _held(shipment, payload, take, kind, uow_factory):
        return {"status": "held", "changes": changes}
    different = bool(found and current and found != current)
    unasked = payload.seen is not None and not payload.agreed and payload.number == "replace" and (payload.asked or "").strip() != current
    if different and (payload.number is None or unasked):
        return {"status": "conflict", "current": current, "found": found}
    actor = principal.actor

    def attach():
        check_upd_file(content, file_name)  # до первой записи: отказ файлу не должен оставить в отправке его № и дату
        documented = update_documents(UpdateDocumentsCommand(
            shipment_id=shipment_id, expected_version=payload.version, actor=actor, now=now, upd_type=kind,
            upd_number=number, upd_date=day, upd_url=shipment.upd_url, track_number=shipment.track_number,
        ), uow_factory())
        return attach_upd_file(AttachUpdCommand(
            shipment_id=shipment_id, expected_version=documented.version, actor=actor, now=now, file_name=file_name,
            content_type="", content=content,
        ), uow_factory())

    attached = shipping._run(attach)
    invoice = ""
    project = attached.lines[0].project if attached.lines else ""
    typed = payload.invoice_number.strip()
    if typed and project:
        with uow_factory() as uow:
            card = shipping._run(lambda: uow.addressees.get(project))
        if card is None or not card.invoice.strip():
            shipping._run(lambda: set_project_addressee(SetProjectAddresseeCommand(
                project=project, fields={"invoice": typed}, expected_version=None, actor=actor, now=now,
            ), uow_factory()))
            invoice = typed
    with uow_factory() as uow:
        fresh = uow.shipments.get(shipment_id) or attached
    return {"status": "applied", "shipment": shipping.shipment_answer(fresh, uow_factory), "invoice": invoice,
            **({"remark": _remark(aside)} if aside is not None else {})}


@router.post("/apply")
async def apply(shipment_id: UUID, payload: ApplyInput, principal: Editor, now: Now, warehouse: WarehouseFactory,
                uow_factory: ShippingFactory) -> dict:
    """The answer of the reading lands in the shipment: the scan becomes its УПД file, № and date are set."""
    return await run_in_threadpool(_apply, shipment_id, payload, principal, now, warehouse, uow_factory)
