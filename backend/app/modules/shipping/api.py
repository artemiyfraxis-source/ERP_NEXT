"""HTTP contract for finished goods and shipment execution."""

from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from app.shared.clock import shop_now
from app.shared.project_number import normalize_project_number
from app.shared.http_auth import (
    Principal, require_full_access, require_section, section_allowed, shipping_manager_principal, shipping_view_principal,
    shipping_warehouse_principal,
)
from app.shared.persistence import lost_race
from app.shared.stored_files import decode_upload, file_response

from app.workflows.ship_no_upd import ApproveNoUpd, NoUpdRefused, approve_shipment_without_upd, client_key, no_upd_approvers
from app.workflows.shipping_storekeeper import storekeeper_ids
from app.workflows.shipping_packing import known_pack_items, pack_item_details

from .application import (
    ItemAddresseeChange, set_item_addressees,
    AttachCardUpdCommand, AttachUpdCommand, attach_upd_file, store_card_upd_file, UPD_FILE_URL_PREFIX, upd_file_url,
    BeyondOrder, ConcurrentShippingUpdate, CreateShipmentCommand, DropProjectCommand, EditHeadCommand, HistoryCorrectionCommand,
    IssueDocumentCommand, LayOutCommand, MergeShipmentsCommand, merge_shipments, PickCommand, PackPermissionChange, SetPackPermissionsCommand, set_pack_permissions, PackProjectCommand, ProjectShipCommand, ProjectShipLine, QueueProjectCommand, RegisterGoodCommand,
    RequestedGood, StockLotRequest, RollbackAcceptanceCommand, RollbackShippedCommand, SetProjectAddresseeCommand, SetRequestedCommand, SetTkNoteCommand, ShipmentCommand,
    ShipCommand, ShippingConflict, ShippingPermissionError, UnitOfWork, UnpickCommand, UpdUpload, UpdateDocumentsCommand, cancel_shipment,
    close_shipment, correct_shipment_history, create_shipment, drop_project, edit_shipment_head, issue_document, lay_out_shipment, mark_shipped, pack_project,
    pack_shipment, pick_shipment, queue_project, register_good, rollback_acceptance, rollback_shipped, store_project_addressee, not_closed_why, set_requested, set_tk_note,
    ship_project, unpick_line, update_documents,
)
from .customers_api import add_customer_routes
from .item_correction import CorrectionNote
from .suggestions import addressee_suggestions
from .documents import build_box_labels, build_delivery_note, build_packing_lists, storekeeper_signature
from .domain import (
    ADDRESSEE_CARD_FIELDS, ID_FIELDS, ItemAddressee, delivery_records, item_delivery,
    ADDRESSEE_REQUISITE_FIELDS, DeliveryTerms, FinishedGood, PackPermission, ProjectAddressee, ProjectAssembly, Shipment, ShipmentStatus,
    ShippingValidationError, UpdType, no_upd_offered, shipping_gap_codes, shipping_gaps, pickup_mentions, total_gross, weight_warnings,
)


router = APIRouter(prefix="/api/shipping", tags=["shipping"])
# SUPPLYMAP `portalIssueGuard_(…, 'ship')`: упаковать в карточке проекта, сформировать отгрузочные и
# поправить «Заказано» может и менеджер («Отгрузка»), и кладовщик («Отгрузка — склад») — правка любого из двух.
shipping_editor_principal = require_section(("shipping", "shipping_goods"), "edit")
shipping_history_principal = require_full_access("Исправлять историю отгрузки может только администратор")
Quantity = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=6)]


class GoodPayload(BaseModel):
    project: str = Field(min_length=1, max_length=255)
    item_index: str = Field(min_length=1, max_length=255)
    customer: str = Field(default="", max_length=512)
    article: str = Field(default="", max_length=255)
    name: str = Field(min_length=1, max_length=512)
    ordered: Quantity
    unit: str = Field(default="шт", min_length=1, max_length=64)
    note: str = Field(default="", max_length=5000)


class AssemblyPayload(BaseModel):
    item_index: str = Field(default="", max_length=255)
    name: str = Field(default="", max_length=512)
    run: Decimal = Field(default=Decimal("0"), max_digits=18, decimal_places=6)
    article: str = Field(default="", max_length=255)


class ProjectQueuePayload(BaseModel):
    project: str = Field(min_length=1, max_length=255)
    customer: str = Field(default="", max_length=512)
    assemblies: list[AssemblyPayload] = Field(default_factory=list, max_length=1000)


class ProjectDropPayload(BaseModel):
    project: str = Field(min_length=1, max_length=255)


class PackPermissionLinePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_index: str = Field(min_length=1, max_length=255)
    quantity: Decimal = Field(ge=0, max_digits=18, decimal_places=6, allow_inf_nan=False)
    version: int = Field(ge=0)


class PackPermissionsPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project: str = Field(min_length=1, max_length=255)
    lines: list[PackPermissionLinePayload] = Field(min_length=1, max_length=500)


class ShipmentLinePayload(BaseModel):
    good_id: UUID
    quantity: Quantity
    # ГРН акта приёмки, из которого набрать; пусто — акты КБ по FIFO.
    grn: str = Field(default="", max_length=32)


class StockLotTakePayload(BaseModel):
    """Штуки партии запаса без заказа (`GET /api/shipping/stock-lots`) в КБ этой заявки."""

    lot_id: UUID
    good_id: UUID
    quantity: Quantity


class ShipmentPayload(BaseModel):
    """Empty receiver, point, contact, phone, terms, carrier and УПД type inherit the project card."""

    customer: str = Field(default="", max_length=512)
    receiver: str = Field(default="", max_length=512)
    shipping_point: str = Field(default="", max_length=5000)
    contact: str = Field(default="", max_length=255)
    phone: str = Field(default="", max_length=128)
    terms: DeliveryTerms | None = None
    carrier: str = Field(default="", max_length=255)
    deadline: date | None = None
    upd_type: UpdType | None = None
    upd_number: str = Field(default="", max_length=255)
    upd_date: date | None = None
    upd_url: str = Field(default="", max_length=5000)
    note: str = Field(default="", max_length=5000)
    no_docs: bool = False
    # Заявка сверх остатка заказа — только с подтверждением (иначе 409 `kind: "beyond_order"`).
    confirm_beyond_order: bool = False
    lines: list[ShipmentLinePayload] = Field(min_length=1, max_length=500)
    # Запас без заказа в КБ заявки (0233): только один проект на заявку и только с заголовком Idempotency-Key.
    stock_lots: list[StockLotTakePayload] = Field(default_factory=list, max_length=500)
    # Записи справочника заказчиков: их текст встаёт в поля; null снимает ссылку, текст остаётся.
    address_id: UUID | None = None
    contact_id: UUID | None = None


class AddresseePayload(BaseModel):
    """Card edit: only the sent fields change; an empty value erases the stored one."""

    project: str = Field(min_length=1, max_length=255)
    version: int | None = Field(default=None, ge=0)
    receiver: str | None = Field(default=None, max_length=512)
    shipping_point: str | None = Field(default=None, max_length=5000)
    contact: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=128)
    terms: DeliveryTerms | None = None
    carrier: str | None = Field(default=None, max_length=255)
    upd_type: UpdType | None = None
    po: str | None = Field(default=None, max_length=255)
    contract: str | None = Field(default=None, max_length=255)
    spec: str | None = Field(default=None, max_length=255)
    invoice: str | None = Field(default=None, max_length=255)
    pays: str | None = Field(default=None, max_length=255)
    customer_address: str | None = Field(default=None, max_length=5000)
    hours: str | None = Field(default=None, max_length=255)
    # План отгрузки: дата (null стирает) и комментарий; новая отправка берёт их, если свои пусты.
    plan_date: date | None = None
    note: str | None = Field(default=None, max_length=5000)
    # Бумажная УПД, приложенная заранее (ссылка из POST /upd-files с `project`); пустая строка убирает её.
    upd_url: str | None = Field(default=None, max_length=1024)
    # № и дата УПД проекта (0162): новая отправка без своего № берёт их; пустое / null стирает.
    upd_number: str | None = Field(default=None, max_length=255)
    upd_date: date | None = None
    # Записи справочника заказчиков: их текст встаёт в поля; null снимает ссылку, текст остаётся.
    address_id: UUID | None = None
    contact_id: UUID | None = None


DeliveryField = Literal["receiver", "shipping_point", "contact", "phone", "terms", "carrier", "upd_type"]


class ItemDeliveryFields(BaseModel):
    model_config = ConfigDict(extra="forbid")
    receiver: str | None = Field(default=None, max_length=512)
    shipping_point: str | None = Field(default=None, max_length=5000)
    contact: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=128)
    terms: DeliveryTerms | None = None
    carrier: str | None = Field(default=None, max_length=255)
    upd_type: UpdType | None = None
    # Записи справочника заказчиков: их текст встаёт в поля; null снимает ссылку, текст остаётся.
    address_id: UUID | None = None
    contact_id: UUID | None = None


class ItemAddresseeLinePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_index: str = Field(min_length=1, max_length=255)
    version: int = Field(ge=0)
    fields: ItemDeliveryFields = Field(default_factory=ItemDeliveryFields)
    inherit: list[DeliveryField] = Field(default_factory=list, max_length=7)


class ItemAddresseePayload(ItemAddresseeLinePayload):
    project: str = Field(min_length=1, max_length=255)


class ItemAddresseesPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project: str = Field(min_length=1, max_length=255)
    items: list[ItemAddresseeLinePayload] = Field(min_length=1, max_length=500)


class ApproveNoUpdPayload(BaseModel):
    version: int = Field(ge=1)
    approver_id: UUID
    pin: str = Field(min_length=1, max_length=64)


class ProjectPackPayload(BaseModel):
    project: str = Field(min_length=1, max_length=255)
    lines: list[ShipmentLinePayload] = Field(min_length=1, max_length=500)


class VersionPayload(BaseModel):
    version: int = Field(ge=1)


class IssueDocumentPayload(VersionPayload):
    document: Literal["pl", "dn"]


class UnpickPayload(VersionPayload):
    line_id: UUID


class PickPayload(VersionPayload):
    """Строка → ГРН акта, из которого её набрать; неприсланные строки — акты КБ по FIFO."""
    grns: dict[UUID, Annotated[str, Field(max_length=32)]] = Field(default_factory=dict, max_length=500)


class DocumentsPayload(VersionPayload):
    upd_type: UpdType | None = None
    upd_number: str = Field(default="", max_length=255)
    upd_date: date | None = None
    upd_url: str = Field(default="", max_length=5000)
    track_number: str = Field(default="", max_length=255)


class HeadPayload(VersionPayload):
    """Patch supplied fields, or explicitly refresh all delivery fields from current KB sources."""
    receiver: str | None = Field(default=None, max_length=512)
    shipping_point: str | None = Field(default=None, max_length=1000)
    contact: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=255)
    terms: DeliveryTerms | None = None
    carrier: str | None = Field(default=None, max_length=255)
    deadline: date | None = None
    note: str | None = Field(default=None, max_length=5000)
    refresh_delivery: bool = False
    # Записи справочника заказчиков: их текст встаёт в поля; null снимает ссылку, текст остаётся.
    address_id: UUID | None = None
    contact_id: UUID | None = None


class TkNotePayload(VersionPayload):
    tk_note: str = Field(default="", max_length=5000)


class RequestedPayload(VersionPayload):
    quantity: Quantity


class HistoryCorrectionPayload(VersionPayload):
    """Only supplied text fields change; null is invalid and an empty string clears."""
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=2000)
    source: str = Field(min_length=1, max_length=2000)
    receiver: str = Field(default="", max_length=512)
    shipping_point: str = Field(default="", max_length=5000)
    contact: str = Field(default="", max_length=255)
    phone: str = Field(default="", max_length=128)
    carrier: str = Field(default="", max_length=255)
    track_number: str = Field(default="", max_length=255)

    @field_validator("reason", "source")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Укажите причину и источник исправления")
        return value.strip()


class BoxItemPayload(BaseModel):
    item_index: str = Field(max_length=255)
    quantity: Decimal = Field(ge=0, max_digits=18, decimal_places=6)


class BoxPayload(BaseModel):
    kind: str = Field(default="", max_length=255)
    dims: str = Field(default="", max_length=255)
    net: str = Field(default="", max_length=64)
    gross: str = Field(default="", max_length=64)
    seal: str = Field(default="", max_length=255)
    items: list[BoxItemPayload] = Field(default_factory=list, max_length=500)


class BoxesPayload(VersionPayload):
    boxes: list[BoxPayload] = Field(max_length=30)
    tk_note: str = Field(default="", max_length=5000)


class UpdFilePayload(BaseModel):
    """Файл УПД: к отправке (`shipment_id` + `version`) или к данным отправки проекта (`project`), хранилище одно."""

    shipment_id: UUID | None = None
    version: int | None = Field(default=None, ge=1)
    project: str | None = Field(default=None, max_length=255)
    file_name: str = Field(min_length=1, max_length=512)
    content_type: str = Field(default="", max_length=255)
    content_base64: str = Field(min_length=1, max_length=28_000_000)


class ProjectShipLinePayload(BaseModel):
    good_id: UUID
    version: int = Field(ge=1)
    quantity: Quantity
    grn: str = Field(default="", max_length=32)


class ProjectShipAddresseePayload(BaseModel):
    """Правленые поля карточки проекта; неприсланное не меняется, пустое стирает."""

    receiver: str | None = Field(default=None, max_length=512)
    shipping_point: str | None = Field(default=None, max_length=5000)
    contact: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=128)
    terms: DeliveryTerms | None = None
    carrier: str | None = Field(default=None, max_length=255)
    upd_type: UpdType | None = None
    # Записи справочника заказчиков: их текст встаёт в поля; null снимает ссылку, текст остаётся.
    address_id: UUID | None = None
    contact_id: UUID | None = None


class ProjectShipDocumentsPayload(BaseModel):
    upd_number: str = Field(default="", max_length=255)
    upd_date: date | None = None
    deadline: date | None = None


class UpdUploadPayload(BaseModel):
    file_name: str = Field(min_length=1, max_length=512)
    content_type: str = Field(default="", max_length=255)
    content_base64: str = Field(min_length=1, max_length=28_000_000)


class ProjectShipPayload(BaseModel):
    """«Отгрузить» / «Упаковать, отгрузить позже»: всё, что раньше уходило четырьмя запросами."""

    project: str = Field(min_length=1, max_length=255)
    lines: list[ProjectShipLinePayload] = Field(min_length=1, max_length=500)
    addressee_version: int = Field(ge=0)
    addressee: ProjectShipAddresseePayload | None = None
    documents: ProjectShipDocumentsPayload = Field(default_factory=ProjectShipDocumentsPayload)
    upd_file: UpdUploadPayload | None = None
    ship: bool = False
    # Сверх остатка заказа — только с подтверждением (иначе 409 `kind: "beyond_order"`).
    confirm_beyond_order: bool = False
    # «Куда упаковать» (владелец 03.12.2026): открытая отправка проекта и её версия; без них — новая отправка.
    shipment_id: UUID | None = None
    shipment_version: int | None = Field(default=None, ge=1)


class MergePayload(VersionPayload):
    """«Объединить с PL…»: `version` — объединяемой отправки, `into_version` — той, в которую она переходит."""

    into_id: UUID
    into_version: int = Field(ge=1)


def shipping_uow_factory(request: Request) -> Callable[[], UnitOfWork]:
    factory = getattr(request.app.state, "shipping_uow_factory", None)
    if not callable(factory):
        raise HTTPException(status_code=503, detail="База ERP не настроена")
    return factory


def _number(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _good_result(good: FinishedGood) -> dict:
    return {
        "id": str(good.id), "version": good.version, "project": good.project,
        "item_index": good.item_index, "customer": good.customer, "article": good.article,
        "name": good.name, "ordered": _number(good.ordered), "unit": good.unit,
        "accepted": _number(good.accepted), "shipped": _number(good.shipped),
        "remaining": _number(good.remaining), "sent": _number(good.sent), "before_erp": _number(good.before_erp),
        # Упаковано в отправки и ещё не уехало (`shipped` — набранное вместе с уехавшим; `sent` — только уехавшее).
        "in_shipments": _number(good.shipped - good.sent),
        "received_at": good.received_at.isoformat() if good.received_at else None,
        "grn": good.grn, "note": good.note, "location": good.location,
    }


def _record_ids(item) -> dict:
    """Из каких записей справочника заказчиков взяты адрес и получатель; null — текст вписан сам."""
    return {key: str(getattr(item, key)) if getattr(item, key) else None for key in ID_FIELDS}


def _addressee_result(addressee: ProjectAddressee) -> dict:
    return {
        "project": addressee.project, "version": addressee.version, "receiver": addressee.receiver,
        "shipping_point": "" if addressee.terms == DeliveryTerms.PICKUP else addressee.shipping_point,
        "contact": addressee.contact, "phone": addressee.phone,
        "terms": addressee.terms.value if addressee.terms else None,
        "carrier": "" if addressee.terms == DeliveryTerms.PICKUP else addressee.carrier,
        "upd_type": addressee.upd_type.value if addressee.upd_type else None,
        "updated_by": addressee.updated_by,
        "updated_at": addressee.updated_at.isoformat() if addressee.updated_at else None,
        **{key: getattr(addressee, key) for key in ADDRESSEE_REQUISITE_FIELDS},
        "plan_date": addressee.plan_date.isoformat() if addressee.plan_date else None, "note": addressee.note,
        "upd_url": addressee.upd_url, "upd_file_name": "",
        "upd_number": addressee.upd_number, "upd_date": addressee.upd_date.isoformat() if addressee.upd_date else None,
        # Флаг «упаковывать» по проекту (0162) — история: упаковку разрешает лимит по КБ (0169), ERP флаг не ставит.
        "pack_decided": addressee.pack_decided, "pack_decided_by": addressee.pack_decided_by,
        "pack_decided_at": addressee.pack_decided_at.isoformat() if addressee.pack_decided_at else None,
        # Чего не хватает в данных отправки — те же правила, что у отправки: слова и коды (`GAP_*` в domain.py).
        "dispatch_gaps": list(addressee.dispatch_gaps()),
        "dispatch_gap_codes": list(addressee.dispatch_gap_codes()),
        **_record_ids(addressee),
    }


def _file_id(url: str) -> UUID | None:
    if not url.startswith(UPD_FILE_URL_PREFIX):
        return None
    try:
        return UUID(url[len(UPD_FILE_URL_PREFIX):])
    except ValueError:
        return None


def _addressee_results(addressees, uow_factory: Callable[[], UnitOfWork]) -> list[dict]:
    """Карточки с подписью файла УПД («УПД: имя файла») — имена читаются одним запросом."""
    results = [_addressee_result(addressee) for addressee in addressees]
    ids = {result["project"]: _file_id(result["upd_url"]) for result in results}
    wanted = [file_id for file_id in ids.values() if file_id is not None]
    if wanted:
        with uow_factory() as uow: names = uow.files.names(wanted)
        for result in results:
            file_id = ids[result["project"]]
            result["upd_file_name"] = names.get(file_id, "") if file_id is not None else ""
    return results


def _shipment_result(shipment: Shipment) -> dict:
    return {
        "id": str(shipment.id), "number": shipment.number, "version": shipment.version,
        "created_at": shipment.created_at.isoformat(), "status": shipment.status.value,
        "delivery_snapshot_at": shipment.delivery_snapshot_at.isoformat() if shipment.delivery_snapshot_at else None,
        "customer": shipment.customer, "receiver": shipment.receiver,
        "shipping_point": "" if shipment.terms == DeliveryTerms.PICKUP else shipment.shipping_point,
        "contact": shipment.contact, "phone": shipment.phone, "terms": shipment.terms.value if shipment.terms else None,
        "carrier": "" if shipment.terms == DeliveryTerms.PICKUP else shipment.carrier,
        "deadline": shipment.deadline.isoformat() if shipment.deadline else None,
        "upd_type": shipment.upd_type.value if shipment.upd_type else None, "upd_number": shipment.upd_number,
        "upd_date": shipment.upd_date.isoformat() if shipment.upd_date else None,
        "upd_url": shipment.upd_url, "pl_number": shipment.pl_number,
        "dn_number": shipment.dn_number, "track_number": shipment.track_number, "track_required": shipment.track_required,
        "packed_at": shipment.packed_at.isoformat() if shipment.packed_at else None,
        "shipped_at": shipment.shipped_at.isoformat() if shipment.shipped_at else None,
        "manager": shipment.manager, "note": shipment.note, "tk_note": shipment.tk_note,
        "places": len(shipment.boxes), "weight": total_gross(shipment.boxes),
        "inherited": sorted(shipment.inherited),
        "customer_id": str(shipment.customer_id) if shipment.customer_id else None, **_record_ids(shipment),
        # Чего не хватает: `missing_data` — что вносит менеджер (с этим печатается DN), `missing_ship` — ещё и трек ТК
        # для «Отгрузить». Один список на сервере (`shipping_gaps`), экраны его только показывают.
        "missing_data": list(shipping_gaps(shipment, with_track=False)),
        "missing_ship": list(shipping_gaps(shipment)),
        # Те же пробелы кодами (`GAP_*`): «upd_number» — УПД есть, нет лишь №; «upd_type» / «upd_file» /
        # «no_upd_approval» — самого УПД нет. `no_upd_offered` — предлагать ли «Без УПД…» по PIN (только второе).
        "missing_data_codes": list(shipping_gap_codes(shipment, with_track=False)),
        "missing_ship_codes": list(shipping_gap_codes(shipment)),
        "no_upd_offered": no_upd_offered(shipment),
        # «Можно вписать трек» (Упакована + УПД + ТК) и «На отгрузку» (всё, трек тоже): то же правило, что у гейтов.
        "ready_for_track": shipment.ready_for_track, "ready_to_ship": shipment.ready_to_ship,
        "no_upd_approved_by": shipment.no_upd_approved_by,
        "no_upd_approved_at": shipment.no_upd_approved_at.isoformat() if shipment.no_upd_approved_at else None,
        "boxes": [{
            "place": box.place, "kind": box.kind, "dims": box.dims, "net": box.net, "gross": box.gross,
            "seal": box.seal,
            "items": [{"item_index": item.item_index, "quantity": _number(item.quantity)} for item in box.items],
        } for box in shipment.boxes],
        "lines": [{
            "id": str(line.id), "good_id": str(line.finished_good_id),
            "project": line.project, "item_index": line.item_index, "article": line.article,
            "name": line.name, "requested": _number(line.requested),
            "picked": _number(line.picked), "shortage": _number(line.shortage),
            # `grn` — первый ГРН (совместимость), `grns` — все ГРН строки, `lots` — сколько штук из какого акта (0173).
            "unit": line.unit, "grn": line.grns[0] if line.grns else None, "grns": list(line.grns),
            # `transfer_id` — штуки из запаса без заказа (0233), под ГРН партии запаса.
            "lots": [{"grn": lot.grn, "quantity": _number(lot.quantity), "act_id": str(lot.act_id) if lot.act_id else None,
                      "transfer_id": str(lot.transfer_id) if lot.transfer_id else None}
                     for lot in line.lots],
        } for line in shipment.lines],
    }


def shipment_answer(shipment: Shipment, uow_factory: Callable[[], UnitOfWork]) -> dict:
    """Отправка в ответе, который мог её закрыть. `not_closed_why` — только у отгруженной, где есть всё, а файл — не УПД."""
    result = _shipment_result(shipment)
    if shipment.status != ShipmentStatus.SHIPPED:
        return result
    with uow_factory() as uow:
        why = not_closed_why(shipment, uow)
    return {**result, **({"not_closed_why": why} if why else {})}


def correction_note(note: CorrectionNote) -> dict:
    """«исправлено: КБ7 → КБ5, 58 шт, причина» (0272): `quantity` — в этой отправке, `total` — по исправлению всего."""
    return {
        "id": str(note.id), "version": note.version, "from": note.from_item, "to": note.to_item, "from_grn": note.from_grn,
        "to_grn": note.to_grn, "quantity": _number(note.quantity), "total": _number(note.total), "unit": note.unit,
        "reason": note.reason, "actor": note.actor, "created_at": note.created_at.isoformat(),
        "undone_at": note.undone_at.isoformat() if note.undone_at else None, "undone_by": note.undone_by,
        "undo_reason": note.undo_reason,
    }


PICKUP_WARNING = "Самовывоз: перевозчик и адрес не сохраняются"


def _pickup_warnings(typed: dict, terms: DeliveryTerms | None) -> list[str]:
    """Перевозчик или адрес набраны, а условие — самовывоз: домен их не хранит; человеку об этом говорят, а не молчат."""
    # «Самовывоз» в поле перевозчика ставит сам экран как метку условия — это не набранный перевозчик.
    carrier = str(typed.get("carrier") or "").strip()
    typed_carrier = bool(carrier) and carrier.casefold() != "самовывоз"
    if terms == DeliveryTerms.PICKUP and (typed_carrier or str(typed.get("shipping_point") or "").strip()):
        return [PICKUP_WARNING]
    return []


def _reprint_warnings(before: Shipment | None, after: Shipment) -> list[str]:
    """В отправку, которая уже на бумаге или у ТК, выбрали запись справочника или взяли доставку КБ заново, и данные стали
    другими: на бумаге — прежние."""
    if before is None or before.delivery() == after.delivery():
        return []
    papers = [number for number in (after.pl_number, after.dn_number) if number]
    if papers:
        return [f"Данные доставки изменены: перепечатайте {', '.join(papers)}"]
    return [f"Данные доставки изменены, а трек {after.track_number} записан по прежним: проверьте его"] if after.track_number.strip() else []


def _beyond_order(operation):
    """Заявка или упаковка сверх остатка заказа без подтверждения — 409 со структурой: `detail` словами, `kind`
    «beyond_order», `remainder` и `requested` первой строки и `rows` по всем КБ; ничего не записано. Повтор — с
    `confirm_beyond_order: true` (как `confirm_beyond_tasks` у приёмки). Ручка, не разбирающая ответ, получает
    обычный 409 со словами (см. `_run`)."""
    return _run(operation, structured_beyond_order=True)


def _run(operation, *, structured_beyond_order: bool = False):
    try:
        return operation()
    except BeyondOrder as error:
        if not structured_beyond_order:
            raise HTTPException(status_code=409, detail=str(error)) from error
        return JSONResponse(status_code=409, content={
            "detail": str(error), "kind": error.kind, "remainder": error.rows[0]["remainder"],
            "requested": error.rows[0]["requested"], "rows": error.rows,
        })
    except ShippingValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except ConcurrentShippingUpdate as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ShippingPermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except ShippingConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except (IntegrityError, StaleDataError) as error:
        raise HTTPException(status_code=409, detail="Конкурентное изменение: обновите данные") from error
    except DBAPIError as error:
        # PostgreSQL снял одну из двух операций, ждавших друг друга (40P01 / 40001): она откачена целиком, повтор поможет.
        if not lost_race(error):
            raise
        raise HTTPException(status_code=409, detail="Эти данные сейчас меняет другая операция — повторите действие") from error


@router.get("/goods")
def goods(
    _principal: Annotated[Principal, Depends(shipping_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)],
    limit: Annotated[int, Query(ge=1, le=1000)] = 500,
) -> dict:
    with uow_factory() as uow: rows = uow.goods.list(limit)
    return {"goods": [_good_result(good) for good in rows]}


@router.post("/project-queue")
def queue_project_goods(
    payload: ProjectQueuePayload,
    principal: Annotated[Principal, Depends(shipping_manager_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)],
) -> dict:
    result = _run(lambda: queue_project(QueueProjectCommand(
        project=payload.project, customer=payload.customer,
        assemblies=tuple(ProjectAssembly(item_index=item.item_index, name=item.name, run=item.run, article=item.article) for item in payload.assemblies),
        actor=principal.actor, now=now,
    ), uow_factory()))
    return {"added": result.added, "updated": result.updated, "skipped": list(result.skipped)}


@router.post("/project-queue/drop")
def drop_project_goods(
    payload: ProjectDropPayload,
    principal: Annotated[Principal, Depends(shipping_manager_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)],
) -> dict:
    result = _run(lambda: drop_project(DropProjectCommand(project=payload.project, actor=principal.actor, now=now), uow_factory()))
    return {"deleted": result.deleted, "kept": result.kept}


@router.post("/goods")
def add_good(
    payload: GoodPayload,
    principal: Annotated[Principal, Depends(shipping_manager_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)],
) -> dict:
    good = _run(lambda: register_good(RegisterGoodCommand(**payload.model_dump(), actor=principal.actor, now=now), uow_factory()))
    return {"good": _good_result(good)}


# «Принять» одной КБ (POST /goods/{good_id}/accept) — в app/workflows/finished_goods_api.py: предел «сдано цехом»
# читается из производства, поэтому приёмка живёт в межмодульном сценарии вместе с пакетной «Из производства».


@router.get("/project-addressee")
def project_addressee(
    _principal: Annotated[Principal, Depends(shipping_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)],
    project: Annotated[str, Query(min_length=1, max_length=255)],
) -> dict:
    name = project.strip()
    if not name:
        raise HTTPException(status_code=422, detail="Проект обязателен")
    with uow_factory() as uow: addressee = _run(lambda: uow.addressees.get(name))
    return {"addressee": _addressee_results([addressee or ProjectAddressee(project=name)], uow_factory)[0]}


@router.get("/projects/{project}/addressee-suggestions")
def project_addressee_suggestions(
    project: str,
    _principal: Annotated[Principal, Depends(shipping_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)],
    customer: Annotated[str, Query(max_length=512)] = "",
) -> dict:
    """Прошлые карточки доставки того же заказчика — подсказка для пустой карточки; ничего не сохраняет."""
    name = project.strip()
    if not name or len(name) > 255:
        raise HTTPException(status_code=422, detail="Проект обязателен, не более 255 символов")
    with uow_factory() as uow: found = _run(lambda: addressee_suggestions(name, customer, uow))
    results = _addressee_results([item.card for item in found], uow_factory)
    return {"project": name, "suggestions": [
        {"source": item.source, "project": item.project, "customer": item.customer, "updated_at": result["updated_at"], "addressee": result}
        for item, result in zip(found, results)]}


add_customer_routes(router, editor=shipping_editor_principal, uow_factory=shipping_uow_factory, run=_run)


@router.get("/project-addressees")
def project_addressees(
    _principal: Annotated[Principal, Depends(shipping_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)],
    project: Annotated[list[str] | None, Query()] = None,
) -> dict:
    """All project cards at once, like `portalShipList` returns `projects` for the «Проекты» tab."""
    names = list(dict.fromkeys(name.strip() for name in project)) if project is not None else None
    if names is not None:
        if any(not name or len(name) > 255 for name in names):
            raise HTTPException(status_code=422, detail="Проект обязателен, не более 255 символов")
    with uow_factory() as uow: rows = _run(lambda: uow.addressees.list(names))
    if names is not None:
        stored = {normalize_project_number(row.project): row for row in rows}
        rows = [stored.get(normalize_project_number(name)) or ProjectAddressee(project=name) for name in names]
    results = _addressee_results(rows, uow_factory)
    if names is not None:
        for result, name in zip(results, names):
            result["project"] = name
    return {"addressees": results}


def _item_addressees_result(project: str, uow_factory) -> dict:
    with uow_factory() as uow:
        project = normalize_project_number(project)
        if not project:
            raise ShippingValidationError("Проект обязателен")
        card = uow.addressees.get(project)
        stored = {item.item_index: item for item in uow.item_addressees.for_project(project)}
        rows = []
        for index, details in sorted(pack_item_details(uow, project).items()):
            item = stored.get(index) or ItemAddressee(project, index)
            values, provenance = item_delivery(card, item, details.get("customer", ""))
            from_project = item_delivery(card, None, details.get("customer", ""))[0]
            rows.append({
                "project": project, "item_index": index, "name": details["name"], "version": item.version,
                "overrides": {key: getattr(item, key) for key in ADDRESSEE_CARD_FIELDS if key in item.overridden},
                "effective": values, "provenance": provenance,
                # Что было бы без своего у КБ — для «как в проекте» в окне доставки КБ.
                "project_values": from_project,
                # Ссылки самой КБ и те, что действуют с учётом карточки проекта.
                **_record_ids(item),
                "effective_records": {key: str(value) if value else None for key, value in delivery_records(card, item, provenance).items()
                                      if key in ID_FIELDS},
                "updated_by": item.updated_by, "updated_at": item.updated_at.isoformat() if item.updated_at else None,
            })
        return {"project": project, "items": rows}


@router.get("/item-addressees")
def item_addressees(
    _principal: Annotated[Principal, Depends(shipping_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)],
    project: Annotated[str, Query(min_length=1, max_length=255)],
) -> dict:
    return _run(lambda: _item_addressees_result(project, uow_factory))


def _save_items(project, items, principal, now, uow_factory):
    set_item_addressees(project, [ItemAddresseeChange(
        item_index=item.item_index, version=item.version,
        fields=item.fields.model_dump(exclude_unset=True), inherit=tuple(item.inherit),
    ) for item in items], principal.actor, now, uow_factory(), known_pack_items)
    result = _item_addressees_result(project, uow_factory)
    effective = {row["item_index"]: row["effective"]["terms"] for row in result["items"]}
    # Вписали адрес или перевозчика, а действует самовывоз (свой или проекта): домен их не хранит — ответ об этом говорит.
    said = [text for item in items for words in (_pickup_warnings, pickup_mentions)
            for text in words(item.fields.model_dump(exclude_unset=True), effective.get(item.item_index))]
    return {**result, "warnings": list(dict.fromkeys(said))}


@router.put("/item-addressee")
def save_item_addressee(
    payload: ItemAddresseePayload,
    principal: Annotated[Principal, Depends(shipping_editor_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)],
) -> dict:
    return _run(lambda: _save_items(payload.project, [payload], principal, now, uow_factory))


@router.put("/item-addressees/bulk")
def save_item_addressees(
    payload: ItemAddresseesPayload,
    principal: Annotated[Principal, Depends(shipping_editor_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)],
) -> dict:
    return _run(lambda: _save_items(payload.project, payload.items, principal, now, uow_factory))


@router.post("/project-pack")
def pack_project_goods(
    payload: ProjectPackPayload,
    principal: Annotated[Principal, Depends(shipping_editor_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)],
) -> dict:
    shipment = _run(lambda: pack_project(PackProjectCommand(
        project=payload.project,
        lines=tuple(RequestedGood(good_id=line.good_id, quantity=line.quantity, grn=line.grn) for line in payload.lines),
        actor=principal.actor, now=now,
    ), uow_factory()))
    return {"shipment": _shipment_result(shipment)}


def _pack_permissions_result(project: str, uow_factory) -> dict:
    with uow_factory() as uow:
        goods = uow.goods.for_project(project)
        permissions = {item.item_index: item for item in uow.pack_permissions.for_project(project)}
        details = pack_item_details(uow, project)
        indexes = details.keys() | permissions.keys()
        results = []
        for item_index in sorted(indexes):
            consumed = sum((good.shipped for good in goods if good.item_index == item_index), Decimal("0"))
            physical = sum((good.remaining for good in goods if good.item_index == item_index), Decimal("0"))
            permission = permissions.get(item_index) or PackPermission(project, item_index, quantity=consumed)
            results.append({
                "item_index": item_index, "quantity": _number(permission.quantity), "consumed": _number(consumed),
                "name": details.get(item_index, {}).get("name", item_index),
                "unit": details.get(item_index, {}).get("unit", ""),
                "remaining": _number(permission.remaining(consumed)), "physical_remaining": _number(physical),
                "version": permission.version, "updated_by": permission.updated_by,
                "updated_at": permission.updated_at.isoformat() if permission.updated_at else None,
            })
        return {"project": project, "permissions": results}


@router.get("/project-pack-permissions")
def get_pack_permissions(
    project: Annotated[str, Query(min_length=1, max_length=255)],
    principal: Annotated[Principal, Depends(shipping_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)],
) -> dict:
    return _pack_permissions_result(project, uow_factory)


@router.post("/project-pack-permissions")
def change_pack_permissions(
    payload: PackPermissionsPayload,
    principal: Annotated[Principal, Depends(shipping_editor_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)],
) -> dict:
    _run(lambda: set_pack_permissions(SetPackPermissionsCommand(
        project=payload.project,
        lines=tuple(PackPermissionChange(line.item_index, line.quantity, line.version) for line in payload.lines),
        actor=principal.actor, now=now,
    ), uow_factory(), known_pack_items))
    return _pack_permissions_result(payload.project, uow_factory)


@router.post("/project-ship")
def ship_project_goods(
    payload: ProjectShipPayload,
    principal: Annotated[Principal, Depends(shipping_editor_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=255)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)],
) -> dict:
    """Карточка адресата, отправка, файл УПД и отгрузка — одна транзакция; повтор с тем же ключом не дублирует."""
    if payload.ship and not section_allowed(principal, ("shipping_goods",), "edit"):
        raise HTTPException(status_code=403, detail="Отгрузить может склад (раздел «Отгрузка — склад»)")
    fields = payload.addressee.model_dump(exclude_unset=True) if payload.addressee is not None else {}
    fields = {key: value.value if hasattr(value, "value") else value for key, value in fields.items()}
    upload = None
    if payload.upd_file is not None:
        upload = UpdUpload(
            file_name=payload.upd_file.file_name, content_type=payload.upd_file.content_type,
            content=decode_upload(payload.upd_file.content_base64, "Файл УПД повреждён"),
        )
    result = _beyond_order(lambda: ship_project(ProjectShipCommand(
        idempotency_key=idempotency_key, project=payload.project,
        lines=tuple(ProjectShipLine(good_id=line.good_id, version=line.version, quantity=line.quantity, grn=line.grn) for line in payload.lines),
        addressee_version=payload.addressee_version, addressee_fields=fields,
        deadline=payload.documents.deadline, upd_number=payload.documents.upd_number, upd_date=payload.documents.upd_date,
        upd_file=upload, ship=payload.ship, as_manager=section_allowed(principal, ("shipping",), "edit"),
        actor=principal.actor, now=now, shipment_id=payload.shipment_id, shipment_version=payload.shipment_version,
        confirm_beyond_order=payload.confirm_beyond_order,
    ), uow_factory()))
    if isinstance(result, JSONResponse):
        return result
    status = result.shipment.status.value
    return {
        "shipment": _shipment_result(result.shipment), "shipped": status in {"Отгружена", "Закрыта"},
        "closed": status == "Закрыта", "why": result.why, "replayed": result.replayed,
        # Упаковано в существующую отправку; `reissued` — её PL/DN уже были: перепечатать с новым составом.
        "added": result.added, "reissued": result.reissued,
        # Упаковано в отправку с УПД: «Проверьте УПД № … — в нём должны быть и новые КБ».
        "warning": result.warning,
    }


@router.put("/project-addressee")
def save_project_addressee(
    payload: AddresseePayload,
    # Карточку (и план отгрузки) правят и менеджер, и склад (владелец 14.10.2026).
    principal: Annotated[Principal, Depends(shipping_editor_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)],
) -> dict:
    fields = payload.model_dump(exclude={"project", "version"}, exclude_unset=True)
    fields = {key: value.value if hasattr(value, "value") else value for key, value in fields.items()}
    addressee, said = _run(lambda: store_project_addressee(SetProjectAddresseeCommand(
        project=payload.project, fields=fields, expected_version=payload.version,
        actor=principal.actor, now=now,
    ), uow_factory()))
    return {"addressee": _addressee_results([addressee], uow_factory)[0],
            "warnings": [*_pickup_warnings(fields, addressee.terms), *pickup_mentions(fields, addressee.terms), *said]}


@router.get("/shipments")
def shipments(
    _principal: Annotated[Principal, Depends(shipping_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)],
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
    shipment: UUID | None = None,
) -> dict:
    with uow_factory() as uow:
        if shipment is not None:
            selected = uow.shipments.get(shipment)
            if selected is None:
                raise HTTPException(status_code=404, detail="Отгрузка не найдена")
            rows = [selected]
        else:
            # Repository applies shipment-day ordering before the bounded journal selection.
            rows = uow.shipments.list(limit)
        notes = uow.corrections.notes_of_shipments([item.id for item in rows])
        # Почему отгруженная не закрылась — только в ответе об одной отправке: ради него читается весь файл УПД (до 20 МБ), а
        # список доска перечитывает постоянно.
        why = not_closed_why(rows[0], uow) if shipment is not None else ""
    # `corrections` — только в списке и только у исправленных: ответы команд отправки его не несут, экран оставляет прежнее.
    return {"shipments": [
        {**_shipment_result(item), **({"corrections": [correction_note(note) for note in notes[item.id]]} if item.id in notes else {}),
         **({"not_closed_why": why} if why else {})}
        for item in rows]}


@router.post("/shipments")
def add_shipment(
    payload: ShipmentPayload,
    principal: Annotated[Principal, Depends(shipping_manager_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", max_length=255)] = "",
) -> dict:
    """«Заявка на отгрузку». `stock_lots` — штуки запаса без заказа в её КБ: передаются в той же транзакции и набираются
    первыми. С `Idempotency-Key` повтор с тем же телом отдаёт ту же заявку, с другим — 409; с `stock_lots` ключ обязателен."""
    data = payload.model_dump(exclude={"lines", "stock_lots"})
    shipment = _beyond_order(lambda: create_shipment(CreateShipmentCommand(
        **data, lines=tuple(RequestedGood(good_id=line.good_id, quantity=line.quantity, grn=line.grn) for line in payload.lines),
        actor=principal.actor, now=now, grant_pack=True,
        stock_lots=tuple(StockLotRequest(lot_id=item.lot_id, good_id=item.good_id, quantity=item.quantity)
                         for item in payload.stock_lots),
        idempotency_key=idempotency_key,
    ), uow_factory()))
    if isinstance(shipment, JSONResponse):
        return shipment
    return {"shipment": _shipment_result(shipment),
            "warnings": [*_pickup_warnings(data, shipment.terms), *pickup_mentions(data, shipment.terms)]}


def _command(shipment_id: UUID, payload: VersionPayload, principal: Principal, now: datetime) -> ShipmentCommand:
    return ShipmentCommand(shipment_id=shipment_id, expected_version=payload.version, actor=principal.actor, now=now)


@router.post("/shipments/{shipment_id}/pick")
def pick(shipment_id: UUID, payload: PickPayload, principal: Annotated[Principal, Depends(shipping_warehouse_principal)], now: Annotated[datetime, Depends(shop_now)], uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)]) -> dict:
    shipment = _run(lambda: pick_shipment(PickCommand(
        shipment_id=shipment_id, expected_version=payload.version, actor=principal.actor, now=now, grns=dict(payload.grns),
    ), uow_factory()))
    return {"shipment": _shipment_result(shipment)}


@router.post("/shipments/{shipment_id}/unpick")
def unpick(shipment_id: UUID, payload: UnpickPayload, principal: Annotated[Principal, Depends(shipping_warehouse_principal)], now: Annotated[datetime, Depends(shop_now)], uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)]) -> dict:
    shipment = _run(lambda: unpick_line(UnpickCommand(shipment_id=shipment_id, expected_version=payload.version, line_id=payload.line_id, actor=principal.actor, now=now), uow_factory()))
    return {"shipment": _shipment_result(shipment)}


@router.post("/shipments/{shipment_id}/pack")
def pack(shipment_id: UUID, payload: VersionPayload, principal: Annotated[Principal, Depends(shipping_warehouse_principal)], now: Annotated[datetime, Depends(shop_now)], uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)]) -> dict:
    shipment = _run(lambda: pack_shipment(_command(shipment_id, payload, principal, now), uow_factory()))
    return {"shipment": _shipment_result(shipment)}


@router.post("/shipments/{shipment_id}/issue-document")
# «Сформировать» PL или DN отдельно (владелец 20.11.2026); редактор — менеджер ИЛИ склад, как у «Короба и PL/DN».
def issue_shipment_document(shipment_id: UUID, payload: IssueDocumentPayload, principal: Annotated[Principal, Depends(shipping_editor_principal)], now: Annotated[datetime, Depends(shop_now)], uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)]) -> dict:
    shipment = _run(lambda: issue_document(IssueDocumentCommand(
        shipment_id=shipment_id, expected_version=payload.version, actor=principal.actor, now=now, document=payload.document,
    ), uow_factory()))
    return {"shipment": _shipment_result(shipment)}


@router.put("/shipments/{shipment_id}/documents")
# Редактор — менеджер ИЛИ склад (как блок «ship-docs» на экране): кладовщик вписывает трек и печатает/прикладывает УПД
# (Shipment.gs:840-850), менеджер ждёт трек — уведомление уходит ему.
def documents(shipment_id: UUID, payload: DocumentsPayload, principal: Annotated[Principal, Depends(shipping_editor_principal)], now: Annotated[datetime, Depends(shop_now)], uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)]) -> dict:
    shipment = _run(lambda: update_documents(UpdateDocumentsCommand(
        shipment_id=shipment_id, expected_version=payload.version, actor=principal.actor, now=now,
        upd_type=payload.upd_type, upd_number=payload.upd_number, upd_date=payload.upd_date,
        upd_url=payload.upd_url, track_number=payload.track_number if "track_number" in payload.model_fields_set else None,
    ), uow_factory()))
    return {"shipment": shipment_answer(shipment, uow_factory)}


@router.put("/shipments/{shipment_id}/head")
def head(shipment_id: UUID, payload: HeadPayload, principal: Annotated[Principal, Depends(shipping_editor_principal)], now: Annotated[datetime, Depends(shop_now)], uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)]) -> dict:
    fields = {key: getattr(payload, key) for key in payload.model_fields_set if key not in {"version", "refresh_delivery"}}
    before = None
    if payload.refresh_delivery or any(fields.get(key) for key in ID_FIELDS):
        with uow_factory() as uow: before = uow.shipments.get(shipment_id)
    shipment = _run(lambda: edit_shipment_head(EditHeadCommand(
        shipment_id=shipment_id, expected_version=payload.version, actor=principal.actor, now=now, fields=fields,
        refresh_delivery=payload.refresh_delivery,
    ), uow_factory()))
    return {"shipment": _shipment_result(shipment),
            "warnings": [*_pickup_warnings(fields, shipment.terms), *pickup_mentions(fields, shipment.terms), *_reprint_warnings(before, shipment)]}


@router.put("/shipments/{shipment_id}/tk-note")
def tk_note(shipment_id: UUID, payload: TkNotePayload, principal: Annotated[Principal, Depends(shipping_editor_principal)], now: Annotated[datetime, Depends(shop_now)], uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)]) -> dict:
    """«Для перевозчика» без раскладки по коробам: права и проверка версии — как у шапки отправки."""
    shipment = _run(lambda: set_tk_note(SetTkNoteCommand(
        shipment_id=shipment_id, expected_version=payload.version, actor=principal.actor, now=now, tk_note=payload.tk_note,
    ), uow_factory()))
    return {"shipment": _shipment_result(shipment)}


@router.post("/shipments/{shipment_id}/history-correction")
def history_correction(
    shipment_id: UUID, payload: HistoryCorrectionPayload,
    principal: Annotated[Principal, Depends(shipping_history_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)],
) -> dict:
    fields = payload.model_dump(exclude_unset=True, exclude={"version", "reason", "source"})
    shipment = _run(lambda: correct_shipment_history(HistoryCorrectionCommand(
        shipment_id=shipment_id, expected_version=payload.version, actor=principal.actor, now=now,
        fields=fields, reason=payload.reason, source=payload.source,
        allowed=principal.full_access and not principal.service,
    ), uow_factory()))
    return {"shipment": shipment_answer(shipment, uow_factory)}


class ShipPayload(VersionPayload):
    """`missing_reason` — «Отгрузить без данных» (руководитель); `ship_date` — фактическая дата отгрузки."""
    missing_reason: str | None = Field(default=None, max_length=2000)
    ship_date: date | None = None


@router.post("/shipments/{shipment_id}/ship")
def ship(shipment_id: UUID, payload: ShipPayload, principal: Annotated[Principal, Depends(shipping_warehouse_principal)], now: Annotated[datetime, Depends(shop_now)], uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)]) -> dict:
    result = _run(lambda: mark_shipped(ShipCommand(
        shipment_id=shipment_id, expected_version=payload.version, actor=principal.actor, now=now,
        missing_reason=payload.missing_reason, ship_date=payload.ship_date,
        allowed_missing=principal.full_access and not principal.service,
    ), uow_factory()))
    return {"shipment": shipment_answer(result.shipment, uow_factory), "closed": result.shipment.status.value == "Закрыта", "why": result.why}


@router.get("/no-upd-approvers")
def approvers_without_upd(
    _principal: Annotated[Principal, Depends(shipping_view_principal)],
    request: Request,
) -> dict:
    """Кто может разрешить отгрузку без УПД своим PIN: [{id, name}]."""
    return {"approvers": [{"id": str(item.id), "name": item.name} for item in no_upd_approvers(_identity(request)())]}


@router.post("/shipments/{shipment_id}/approve-no-upd")
def approve_without_upd(
    shipment_id: UUID,
    payload: ApproveNoUpdPayload,
    principal: Annotated[Principal, Depends(shipping_editor_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    request: Request,
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)],
) -> dict:
    """«Отгрузить без УПД»: разрешающий выбирает себя и вводит свой PIN; неверный PIN — неудачная попытка входа."""
    identity = _identity(request)
    try:
        shipment = _run(lambda: approve_shipment_without_upd(ApproveNoUpd(
            shipment_id=shipment_id, expected_version=payload.version, approver_id=payload.approver_id,
            pin=payload.pin, actor=principal.actor, now=now, client_key=client_key(request),
        ), identity, uow_factory))
    except NoUpdRefused as error:
        raise HTTPException(status_code=error.status, detail=str(error)) from error
    return {"shipment": _shipment_result(shipment)}


def _identity(request: Request) -> Callable[[], object]:
    factory = getattr(request.app.state, "identity_uow_factory", None)
    if not callable(factory):
        raise HTTPException(status_code=503, detail="База ERP не настроена")
    return factory


class UnshipPayload(VersionPayload):
    reason: str = Field(min_length=1, max_length=2000)


@router.post("/shipments/{shipment_id}/unship")
def unship(shipment_id: UUID, payload: UnshipPayload, principal: Annotated[Principal, Depends(shipping_editor_principal)], now: Annotated[datetime, Depends(shop_now)], uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)]) -> dict:
    """Откат «Отгружено»: только руководитель (администратор), с причиной; штуки КБ — снова «Упаковано»."""
    shipment = _run(lambda: rollback_shipped(RollbackShippedCommand(
        shipment_id=shipment_id, expected_version=payload.version, actor=principal.actor, now=now,
        reason=payload.reason, allowed=principal.full_access and not principal.service,
    ), uow_factory()))
    return {"shipment": _shipment_result(shipment)}


class RollbackAcceptancePayload(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)


@router.post("/acts/{grn}/rollback")
def rollback_accepted(
    grn: str, payload: RollbackAcceptancePayload,
    principal: Annotated[Principal, Depends(shipping_editor_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=255)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)],
) -> dict:
    """«Откатить приёмку» акта ГРН: тот же гейт, что у «Откатить отгрузку» (руководитель, с причиной); штуки акта —
    снова «В производстве». 409 — акт уже откачен, после него есть неоткаченный акт или его штуки уже набраны /
    упакованы / уехали; тот же ключ повтора — `replayed: true` без новой записи."""
    result = _run(lambda: rollback_acceptance(RollbackAcceptanceCommand(
        grn=grn, reason=payload.reason, allowed=principal.full_access and not principal.service,
        idempotency_key=idempotency_key, actor=principal.actor, now=now,
    ), uow_factory()))
    return {"good": _good_result(result.good), "grn": result.grn, "quantity": _number(result.quantity), "replayed": result.replayed}


@router.put("/shipments/{shipment_id}/lines/{line_id}")
def change_requested(shipment_id: UUID, line_id: UUID, payload: RequestedPayload, principal: Annotated[Principal, Depends(shipping_editor_principal)], now: Annotated[datetime, Depends(shop_now)], uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)]) -> dict:
    shipment = _run(lambda: set_requested(SetRequestedCommand(
        shipment_id=shipment_id, expected_version=payload.version, line_id=line_id, quantity=payload.quantity,
        actor=principal.actor, now=now,
    ), uow_factory()))
    return {"shipment": _shipment_result(shipment)}


@router.put("/shipments/{shipment_id}/boxes")
def lay_out(shipment_id: UUID, payload: BoxesPayload, principal: Annotated[Principal, Depends(shipping_editor_principal)], now: Annotated[datetime, Depends(shop_now)], uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)]) -> dict:
    shipment = _run(lambda: lay_out_shipment(LayOutCommand(
        shipment_id=shipment_id, expected_version=payload.version, actor=principal.actor, now=now,
        boxes=tuple(box.model_dump() for box in payload.boxes), tk_note=payload.tk_note,
    ), uow_factory()))
    return {"shipment": _shipment_result(shipment), "warnings": weight_warnings(shipment.boxes)}


@router.get("/shipments/{shipment_id}/print")
def print_documents(
    shipment_id: UUID,
    document: Annotated[str, Query(pattern="^(pl|dn)$")],
    _principal: Annotated[Principal, Depends(shipping_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)],
) -> dict:
    """PL (лист на каждый короб) или DN — по актуальным данным отправки; повторная печать = перевыпуск."""
    with uow_factory() as uow:
        shipment = uow.shipments.get(shipment_id)
        if shipment is None:
            raise HTTPException(status_code=404, detail="Отгрузка не найдена")
        # Заказчик DN — как в реестре отгрузок: из заявки, иначе из позиции ГП, иначе получатель.
        goods = (uow.goods.get(line.finished_good_id) for line in shipment.lines)
        customer = shipment.customer or next((good.customer for good in goods if good and good.customer), "") or shipment.receiver
        # «Штамп / подпись кладовщика» — кладовщик, который упаковал (владелец 13.10 и 22.10.2026): не менеджер
        # отправки и не любой, кто нажал «упаковать»; кладовщика среди упаковавших нет — клетка для руки.
        packers = uow.shipments.packers(shipment_id)
        packer = storekeeper_signature(packers, storekeeper_ids(uow.session, [actor for actor, _ in packers]))
        # Реквизиты формы 04.1 (заказ, договор, счёт, кто платит, адрес заказчика, время работы) — карточка проекта.
        project = next((line.project for line in shipment.lines if line.project), "")
        card = _run(lambda: uow.addressees.get(project)) if project else None
    try:
        forms = (build_packing_lists(shipment, packer, customer, card) if document == "pl"
                 else [build_delivery_note(shipment, customer, packer, card)])
    except ShippingValidationError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {"forms": [form.to_dict() for form in forms]}


@router.get("/shipments/{shipment_id}/labels")
def print_labels(
    shipment_id: UUID,
    _principal: Annotated[Principal, Depends(shipping_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)],
) -> dict:
    """«Печать этикеток»: этикетка на каждый короб по актуальным данным отправки."""
    with uow_factory() as uow:
        shipment = uow.shipments.get(shipment_id)
        if shipment is None:
            raise HTTPException(status_code=404, detail="Отгрузка не найдена")
    try:
        labels = build_box_labels(shipment)
    except ShippingValidationError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {"labels": [label.to_dict() for label in labels]}


@router.post("/shipments/{shipment_id}/close")
def close(shipment_id: UUID, payload: VersionPayload, principal: Annotated[Principal, Depends(shipping_warehouse_principal)], now: Annotated[datetime, Depends(shop_now)], uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)]) -> dict:
    shipment = _run(lambda: close_shipment(_command(shipment_id, payload, principal, now), uow_factory()))
    return {"shipment": _shipment_result(shipment)}


@router.post("/shipments/{shipment_id}/cancel")
def cancel(shipment_id: UUID, payload: VersionPayload, principal: Annotated[Principal, Depends(shipping_manager_principal)], now: Annotated[datetime, Depends(shop_now)], uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)]) -> dict:
    shipment = _run(lambda: cancel_shipment(_command(shipment_id, payload, principal, now), uow_factory()))
    return {"shipment": _shipment_result(shipment)}


@router.post("/shipments/{shipment_id}/merge")
def merge(shipment_id: UUID, payload: MergePayload, principal: Annotated[Principal, Depends(shipping_editor_principal)], now: Annotated[datetime, Depends(shop_now)], uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)]) -> dict:
    """«Объединить с PL…»: всё из `shipment_id` переходит в `into_id`, она — «Отменена»; ответ — итоговая отправка."""
    shipment = _run(lambda: merge_shipments(MergeShipmentsCommand(
        shipment_id=shipment_id, expected_version=payload.version, actor=principal.actor, now=now,
        into_id=payload.into_id, into_version=payload.into_version,
    ), uow_factory()))
    return {"shipment": _shipment_result(shipment)}


@router.post("/upd-files")
def upload_upd(
    payload: UpdFilePayload,
    principal: Annotated[Principal, Depends(shipping_editor_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)],
) -> dict:
    """`portalShipUpdFile`: файл УПД к отправке, ссылка на него встаёт в отправку. С `project` вместо отправки —
    бумажная УПД к данным отправки проекта (владелец 14.10.2026): возвращается ссылка, в карточку её ставит PUT
    /project-addressee с `upd_url`."""
    content = decode_upload(payload.content_base64, "Файл УПД повреждён")
    if payload.shipment_id is None:
        project = str(payload.project or "").strip()
        if not project:
            raise HTTPException(status_code=422, detail="Укажите отправку или проект")
        stored = _run(lambda: store_card_upd_file(AttachCardUpdCommand(
            project=project, file_name=payload.file_name, content_type=payload.content_type, content=content,
            actor=principal.actor, now=now,
        ), uow_factory()))
        return {"file": {"id": str(stored.id), "url": upd_file_url(stored.id), "name": stored.file_name}}
    if payload.version is None:
        raise HTTPException(status_code=422, detail="Не передана версия отправки")
    shipment = _run(lambda: attach_upd_file(AttachUpdCommand(
        shipment_id=payload.shipment_id, expected_version=payload.version, actor=principal.actor, now=now,
        file_name=payload.file_name, content_type=payload.content_type, content=content,
    ), uow_factory()))
    return {"shipment": shipment_answer(shipment, uow_factory)}


@router.get("/files/{file_id}")
def download_file(
    file_id: UUID,
    _principal: Annotated[Principal, Depends(shipping_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(shipping_uow_factory)],
) -> Response:
    with uow_factory() as uow:
        found = uow.files.get(file_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Файл не найден")
    meta, content = found
    return file_response(content, meta.file_name)
