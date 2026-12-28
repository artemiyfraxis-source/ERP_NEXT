"""Quality-control, serial-number, and measurement-instrument use cases."""

from __future__ import annotations

from dataclasses import dataclass, field, fields, replace
from datetime import datetime, timezone
from decimal import Decimal
import re
from typing import Any, Callable, Protocol, Sequence
from uuid import UUID, uuid4

from app.shared.events import AuditEvent, OutboxMessage
from app.shared.clock import SHOP_TZ
from app.shared.identity import Actor

from .application import ConcurrentProductionUpdate, ProductionRepository
from .domain import ProductionTask, ProductionValidationError
from .instrument_serials import InstrumentSerialContext, assign_in_house_serial
from .instrument_validity import due_day, stored_day
from .execution import AppendOnlyRepository, BoxRepository, DefectRepository
from .qc_pieces import check_by_box, close_rework_box, decide_pieces, locked_reject, rework_box_pieces
from .traceability import (
    DefectDisposition,
    InstrumentCategory,
    InstrumentStatus,
    InstrumentKind,
    InstrumentFile,
    InstrumentFileKind,
    MeasurementInstrument,
    ProductionBox,
    category_fits,
    instrument_number_key,
    normalize_instrument_number,
    default_category,
    QcDecision,
    QcInspection,
    SerialStatus,
    SerialUnit,
)
from .vswr import VswrRepository


class InstrumentRepository(Protocol):
    def lock_tree(self) -> None: ...
    def get(self, instrument_id: UUID) -> MeasurementInstrument | None: ...
    def list(self) -> Sequence[MeasurementInstrument]: ...
    def by_inventory_number(self, number: str) -> MeasurementInstrument | None: ...  # живой номер, иначе прежний
    def retired_numbers(self) -> Sequence[str]: ...  # прежние номера (0241) — повторно не выдаются
    def previous_numbers(self, instrument_ids: Sequence[UUID] | None = None) -> dict[UUID, list[str]]: ...
    def record_number_change(self, instrument_id: UUID, old_number: str, new_number: str, *,
                             renamed_at: datetime, actor: str) -> None: ...  # прежний номер → история (0241)
    def save(self, instrument: MeasurementInstrument) -> None: ...
    def serial_contexts(self, instrument_ids: Sequence[UUID]) -> dict[UUID, InstrumentSerialContext]: ...


class InstrumentFileRepository(Protocol):
    def list(self) -> Sequence[InstrumentFile]: ...
    def get(self, instrument_id: UUID, file_id: UUID) -> InstrumentFile | None: ...
    def add(self, file: InstrumentFile) -> None: ...
    def delete(self, instrument_id: UUID, file_id: UUID) -> bool: ...


class SerialRepository(Protocol):
    def ensure_task(self, task_id: UUID, task_number: str, quantity: int) -> bool: ...
    def list_for_task(self, task_id: UUID) -> Sequence[SerialUnit]: ...
    def by_position(self, task_id: UUID, position: int) -> SerialUnit | None: ...
    def by_factory_number(self, factory_number: str) -> SerialUnit | None: ...
    # Изделия с последним замером КСВН «не годно» идут в брак первыми (vswr.py).
    def assign_qc(self, task_id: UUID, box_id: UUID, accepted: int, rejected: int) -> Sequence[SerialUnit]: ...
    def assign_qc_items(self, box_id: UUID, accepted: Sequence[UUID], rejected: Sequence[UUID]) -> Sequence[SerialUnit]: ...
    # Коробка R после доработки брака коробки (`qc_pieces`): её же изделия; замеры до выдачи в доработку не в счёт.
    def assign_qc_rework(self, box_id: UUID, accepted: int, rejected: int, pieces: frozenset[UUID]) -> Sequence[SerialUnit]: ...
    # Изделия брака коробки из одного места в другое (статус, коробка); сколько передвинуто — меньше: их уже изменили.
    def relocate(self, serial_ids: Sequence[UUID], expected: tuple[SerialStatus, UUID | None],
                 target: tuple[SerialStatus, UUID | None]) -> int: ...
    def by_number(self, text: str) -> SerialUnit | None: ...


class QcRepository(Protocol):
    def by_box(self, box_id: UUID) -> QcInspection | None: ...
    def get(self, inspection_id: UUID) -> QcInspection | None: ...
    def list_rejections(self) -> Sequence[QcInspection]: ...
    def inspected_box_ids(self) -> set[UUID]: ...
    def decision_for(self, inspection_id: UUID) -> QcDecision | None: ...
    def add(self, inspection: QcInspection) -> None: ...
    def add_decision(self, decision: QcDecision) -> None: ...  # «Списание» закрывает строки журнала брака (0269)
    def add_rejected_pieces(self, inspection_id: UUID, serial_ids: Sequence[UUID]) -> None: ...
    # Журнал брака коробки, шаг T2 (`qc_pieces`): каждое изменение — с условием на прежнее состояние строки; вернуть
    # меньше строк, чем просили, — значит их уже изменили (вызывающий отказывает 409).
    def pieces_in_rework_box(self, box_id: UUID) -> Sequence[Any]: ...
    def release_pieces(self, inspection_id: UUID, serial_ids: Sequence[UUID], released_at: datetime) -> int: ...
    def set_rework_box(self, inspection_id: UUID, serial_ids: Sequence[UUID], box_id: UUID) -> int: ...
    def close_rework_pieces(self, box_id: UUID, serial_ids: Sequence[UUID], outcome: Any, closed_at: datetime,
                            closed_by: str) -> int: ...
    def replace_decision(self, before: QcDecision, after: QcDecision) -> bool: ...
    def rejected_by_items(self, inspection_id: UUID) -> bool: ...  # брак решён по изделиям (`qc_pieces.items_refusal`)
    def box_rejects(self, task_id: UUID) -> list[tuple[UUID, datetime, str]]: ...  # для сплошного контроля (`qc_items.escalation`)


class QualityUnitOfWork(Protocol):
    production: ProductionRepository
    boxes: BoxRepository
    defects: DefectRepository
    instruments: InstrumentRepository
    instrument_files: InstrumentFileRepository
    serials: SerialRepository
    qc: QcRepository
    vswr: VswrRepository
    audit: AppendOnlyRepository
    def __enter__(self): ...
    def __exit__(self, exc_type, exc, traceback): ...
    def commit(self) -> None: ...


@dataclass(frozen=True)
class RegisterInstrumentCommand:
    inventory_number: str
    name: str
    instrument_type: str
    verification_number: str | None
    verified_at: datetime | None
    verification_due: datetime | None
    actor: Actor
    now: datetime
    status: InstrumentStatus = InstrumentStatus.ACTIVE
    kind: InstrumentKind = InstrumentKind.MEASURING
    parent_id: UUID | None = None
    serial_number: str = ""
    manufacturer: str = ""
    doc_designation: str = ""
    quantity: int = 1
    storage_location: str = ""
    warehouse_grn: str = ""
    warehouse_writeoff_id: UUID | None = None
    vna_app: str = ""
    article: str = ""
    notes: str = ""
    measurement_category: str = ""
    custom_fields: dict = field(default_factory=dict)
    category: InstrumentCategory | None = None  # не задана — по виду
    source: str = "quality"
    legacy_unit_id: UUID | None = None


@dataclass(frozen=True)
class UpdateInstrumentCommand:
    instrument_id: UUID
    expected_version: int
    changes: dict
    actor: Actor
    now: datetime
    source: str = "quality"
    legacy_unit_id: UUID | None = None


@dataclass(frozen=True)
class InspectBoxCommand:
    box_id: UUID
    expected_version: int
    accepted: int
    rejected: int
    defect_character: str
    defect_description: str
    instrument_ids: tuple[UUID, ...]
    actor: Actor
    now: datetime
    # ОТК по изделиям (0224, `qc_items.finalize_task_boxes`): номера изделий решены поштучно — в коробку идут именно они.
    accepted_serial_ids: tuple[UUID, ...] = ()
    rejected_serial_ids: tuple[UUID, ...] = ()
    # Номер брака коробки, решённой по изделиям, — номер «Б-N» списанного изделия, а не новый.
    defect_number: str | None = None
    # Чем закрыта коробка, если не решением ОТК («закрыта сдачей»), — в журнал приёмки; "" — решением.
    note: str = ""
    # Проверка годных при приёмке коробки партией (в транзакции, после выбора номеров): исключение — отказ всей
    # приёмки. Сюда приходит запрет принимать сборку без годного замера КСВН, которого требует ЭТК
    # (`workflows/otk_sample.box_vswr_guard`): самому модулю ЭТК не видна.
    accepted_guard: Callable[[Any, ProductionTask, Sequence[SerialUnit]], None] | None = None


@dataclass(frozen=True)
class DecideQcRejectionCommand:
    inspection_id: UUID
    disposition: DefectDisposition
    act_reference: str
    actor: Actor
    now: datetime
    # «Использовать как есть» брака коробки — почему нельзя ("" — можно): то же правило класса дефектов СТО ФРАК-001-2026
    # п. 5.3.7, что у брака изделия (`workflows.qc_batch_accept.box_use_as_is_refusal`); None — без проверки.
    use_as_is_refusal: Callable[[QcInspection], str] | None = None
    # «Как есть» принимает изделия новой коробкой C (`qc_pieces.concede_pieces`) — через ту же проверку годного замера
    # КСВН, что приёмка коробки (`workflows/otk_sample.box_vswr_guard`); None — без проверки.
    accepted_guard: Callable[[Any, ProductionTask, Sequence[SerialUnit]], None] | None = None
    # Версия брака (`qc_pieces.pieces_version`), которую видел человек; None — без сверки (окно решения до шага T2).
    version: str | None = None


def _audit(aggregate_id: UUID, event_type: str, actor: Actor, now: datetime, details: dict, uow: QualityUnitOfWork) -> None:
    uow.audit.add(AuditEvent(
        id=uuid4(), aggregate_id=aggregate_id, event_type=event_type,
        actor=actor, occurred_at=now, details=details,
    ))


INSTRUMENT_EDITABLE = frozenset(field.name for field in fields(MeasurementInstrument)) - {"id", "version", "warehouse_writeoff_id"}
MAX_INSTRUMENT_FILE_SIZE = 20 * 1024 * 1024
INSTRUMENT_RENUMBERED = "production.instrument_renumbered"  # то же событие пишет скрипт перенумерации ИО/ВО


def next_instrument_number(repository: InstrumentRepository,
                           category: InstrumentCategory = InstrumentCategory.MEASURING) -> str:
    """Своя последовательность у каждой категории (0240): «СИ.119», «ИО.001», «ВО.001». Максимум берётся и по живым
    номерам, и по прежним (0241): номер «СИ.118», ставший псевдонимом «ВО.096», не выдаётся повторно."""
    prefix = InstrumentCategory(category).value
    taken = [item.inventory_number for item in repository.list()] + list(repository.retired_numbers())
    numbers = [int(match[1]) for number in taken if (match := re.fullmatch(prefix + r"\.([0-9]{3,})", number))]
    return f"{prefix}.{max(numbers, default=0) + 1:03d}"


def next_instrument_numbers(repository: InstrumentRepository) -> dict[str, str]:
    return {category.value: next_instrument_number(repository, category) for category in InstrumentCategory}


def _evidence(item: MeasurementInstrument) -> str:
    """У ИО номер и даты в полях поверки — аттестация (0240)."""
    return "аттестации" if item.category is InstrumentCategory.TEST else "поверки"


def _validated_instrument(item: MeasurementInstrument, repository: InstrumentRepository, *,
                          stored_number: str | None = None) -> MeasurementInstrument:
    """`stored_number` — the number the record has now (None for a new record): an unchanged number is kept as it is
    stored, a new or changed one is saved in its canonical spelling."""
    limits = {"inventory_number": 128, "name": 255, "instrument_type": 255, "serial_number": 128,
              "manufacturer": 255, "storage_location": 255, "warehouse_grn": 32,
              "article": 512, "measurement_category": 255}
    cleaned = {}
    for key in (*limits, "doc_designation", "notes"):
        value = getattr(item, key)
        if not isinstance(value, str) or (key in limits and len(value.strip()) > limits[key]):
            raise ProductionValidationError("Некорректное текстовое поле СИ")
        cleaned[key] = value.strip()
    if cleaned["inventory_number"] != stored_number:
        # Новый или изменённый номер — в каноническом написании: «во.50» → «ВО.050» (иначе следующий номер серии и
        # поиск видели бы два разных номера). Уже хранимый нестандартный номер («СИ.0035») правка других полей не трогает.
        cleaned["inventory_number"] = (normalize_instrument_number(cleaned["inventory_number"])
                                       or cleaned["inventory_number"])
    if not isinstance(item.custom_fields, dict) or any(
            not isinstance(key, str) or not key.strip() or not isinstance(value, str)
            for key, value in item.custom_fields.items()):
        raise ProductionValidationError("Дополнительные поля СИ должны быть объектом с текстовыми значениями")
    cleaned["custom_fields"] = dict(item.custom_fields)
    if item.kind is InstrumentKind.ACCESSORY and not cleaned["instrument_type"]:
        cleaned["instrument_type"] = "Принадлежность"
    item = replace(item, **cleaned)
    if not all((item.inventory_number, item.name, item.instrument_type)):
        raise ProductionValidationError("Для СИ обязательны номер, наименование и тип")
    if not isinstance(item.kind, InstrumentKind) or not isinstance(item.status, InstrumentStatus):
        raise ProductionValidationError("Недопустимый вид или статус СИ")
    if not isinstance(item.category, InstrumentCategory):
        raise ProductionValidationError("Недопустимая категория СИ")
    if not category_fits(item.kind, item.category):
        raise ProductionValidationError(
            "Категория ВО — для принадлежности и средства контроля; СИ и ИО — для средства измерений")
    if item.vna_app not in ("", "S2VNA", "Arinst VL"):
        raise ProductionValidationError("Недопустимая программа ВАЦ")
    if item.vna_app and item.kind is not InstrumentKind.MEASURING:
        raise ProductionValidationError("Программу ВАЦ можно указать только для средства измерений")
    if type(item.quantity) is not int or not 1 <= item.quantity <= 2_147_483_647:
        raise ProductionValidationError("Количество должно быть целым положительным числом")
    if item.kind is InstrumentKind.MEASURING and item.quantity != 1:
        raise ProductionValidationError("Средство измерений учитывается поштучно: количество 1")
    evidence = (item.verification_number, item.verified_at, item.verification_due)
    if item.kind is InstrumentKind.CONTROL:
        if any(value is not None for value in evidence) or item.status is InstrumentStatus.UNVERIFIED:
            raise ProductionValidationError("Средство контроля не подлежит поверке")
    elif item.kind is InstrumentKind.ACCESSORY:
        if any(value is not None for value in evidence) or item.status is InstrumentStatus.UNVERIFIED:
            raise ProductionValidationError("Принадлежность не подлежит поверке")
        if any(child.parent_id == item.id for child in repository.list()):
            raise ProductionValidationError("СИ с дочерними записями нельзя сделать принадлежностью")
    elif item.status is InstrumentStatus.UNVERIFIED:
        if any(value is not None for value in evidence):
            raise ProductionValidationError(f"Для неподтверждённой {_evidence(item)} оставьте номер и даты пустыми")
    elif item.status is InstrumentStatus.ACTIVE:
        if not item.verification_number or not item.verification_number.strip() or item.verified_at is None or item.verification_due is None:
            raise ProductionValidationError(
                f"Для действующего {item.category.value} обязательны номер и обе даты {_evidence(item)}")
    # Даты поверки — календарные дни (instrument_validity): сравниваются днями, не моментами — старая запись хранит
    # полночь прежнего пояса, новая — полдень цеха.
    verified_at, due = item.verified_at, item.verification_due
    if verified_at is not None and due is not None and due_day(due) < due_day(verified_at):
        raise ProductionValidationError(f"Дата окончания {_evidence(item)} раньше даты {_evidence(item)}")
    item = replace(item, verification_number=item.verification_number.strip() if item.verification_number is not None else None)
    seen = {item.id}
    parent_id = item.parent_id
    while parent_id is not None:
        if parent_id in seen:
            raise ProductionValidationError("Циклическая связь родительских СИ запрещена")
        seen.add(parent_id)
        parent = repository.get(parent_id)
        if parent is None:
            raise ProductionValidationError("Родительское СИ не найдено")
        if parent.kind is not InstrumentKind.MEASURING:
            raise ProductionValidationError("Родителем может быть только средство измерений")
        parent_id = parent.parent_id
    # Номера сравниваются без регистра, пробелов и ведущих нулей: «си.35» — тот же номер, что «СИ.035». Уже живущие
    # пары разного написания («СИ.20» и «СИ.020») правке других полей не мешают — отказ только новому номеру.
    key = instrument_number_key(item.inventory_number)
    same = [other for other in repository.list()
            if other.id != item.id and instrument_number_key(other.inventory_number) == key]
    if any(other.inventory_number == item.inventory_number for other in same) or same and (
            stored_number != item.inventory_number):
        raise ProductionValidationError("СИ с таким инвентарным номером уже есть")
    owner = repository.by_inventory_number(item.inventory_number)
    if owner is not None and instrument_number_key(owner.inventory_number) != key:
        # Прежний номер (0241) не выдаётся снова — ни другой записи, ни своей: история только пополняется.
        whose = "этой записи" if owner.id == item.id else f"записи {owner.inventory_number}"
        raise ProductionValidationError(f"Номер {item.inventory_number} — прежний номер {whose}; "
                                        "прежние номера повторно не выдаются")
    if item.serial_number and any(other.id != item.id and other.serial_number.strip() == item.serial_number
                                  for other in repository.list()):
        raise ProductionValidationError("СИ с таким заводским / собственным номером уже есть")
    return item


def instrument_snapshot(item: MeasurementInstrument) -> dict:
    """JSON-safe aggregate values shared by all catalog audit writers."""
    result = {}
    for attribute in fields(item):
        value = getattr(item, attribute.name)
        if isinstance(value, (UUID, datetime)):
            value = value.isoformat() if isinstance(value, datetime) else str(value)
        elif isinstance(value, (InstrumentKind, InstrumentStatus, InstrumentCategory)):
            value = value.value
        elif isinstance(value, dict):
            value = dict(value)
        result[attribute.name] = value
    return result


def _instrument_audit_context(command) -> dict:
    if command.source not in {"quality", "references", "excel", "migration"}:
        raise ProductionValidationError("Неизвестный источник изменения СИ")
    return {"source": command.source,
            "legacy_unit_id": str(command.legacy_unit_id) if command.legacy_unit_id else None}


def register_instrument(command: RegisterInstrumentCommand, uow: QualityUnitOfWork) -> MeasurementInstrument:
    with uow:
        item = register_instrument_in_transaction(command, uow)
        uow.commit()
        return item


def register_instrument_in_transaction(command: RegisterInstrumentCommand, uow: QualityUnitOfWork) -> MeasurementInstrument:
    """Use the caller's transaction; the workflow owns commit/rollback and authorization."""
    context = _instrument_audit_context(command)
    uow.instruments.lock_tree()
    if command.kind is InstrumentKind.MEASURING and command.status is InstrumentStatus.INACTIVE:
        raise ProductionValidationError("Недопустимый статус регистрации СИ")
    item = MeasurementInstrument(id=uuid4(), version=1, warehouse_writeoff_id=command.warehouse_writeoff_id, **{
        name: getattr(command, name) for name in INSTRUMENT_EDITABLE
    })
    item = replace(item, **{key: stored_day(getattr(item, key)) for key in VERIFICATION_DATES})
    item = _validated_instrument(item, uow.instruments)
    uow.instruments.save(item)
    _audit(item.id, "production.instrument_registered", command.actor, command.now, {
        **context, "before": None, "after": instrument_snapshot(item),
        "inventory_number": item.inventory_number, "kind": item.kind.value, "category": item.category.value,
        "parent_id": str(item.parent_id) if item.parent_id else None,
        "quantity": item.quantity, "warehouse_grn": item.warehouse_grn,
        "warehouse_writeoff_id": str(item.warehouse_writeoff_id) if item.warehouse_writeoff_id else None,
    }, uow)
    return item


def update_instrument(command: UpdateInstrumentCommand, uow: QualityUnitOfWork) -> MeasurementInstrument:
    with uow:
        item = update_instrument_in_transaction(command, uow)
        uow.commit()
        return item


VERIFICATION_DATES = ("verified_at", "verification_due")


def _date_changes(current: MeasurementInstrument, changes: dict) -> dict:
    """Даты поверки в правке. Тот же календарный день, что хранится, — не правка: значение остаётся как записано (старое —
    полночь прежнего пояса), сохранение карточки его не переписывает. Сменился день хотя бы одной — обе пишутся полднем
    своего дня по времени цеха (instrument_validity.stored_day), чтобы в строке не жили две записи дат разного вида."""
    def day(value):
        return None if value is None else due_day(value)
    changes = dict(changes)
    moved = any(key in changes and day(changes[key]) != day(getattr(current, key)) for key in VERIFICATION_DATES)
    for key in VERIFICATION_DATES:
        if moved:
            changes[key] = stored_day(changes.get(key, getattr(current, key)))
        else:
            changes.pop(key, None)
    return changes


def update_instrument_in_transaction(command: UpdateInstrumentCommand, uow: QualityUnitOfWork) -> MeasurementInstrument:
    """Use the caller's transaction; the workflow owns commit/rollback and authorization."""
    context = _instrument_audit_context(command)
    uow.instruments.lock_tree()
    current = uow.instruments.get(command.instrument_id)
    if current is None:
        raise KeyError("СИ не найдено")
    if current.version != command.expected_version:
        raise ConcurrentProductionUpdate("СИ изменилось после загрузки формы")
    if command.changes.keys() - INSTRUMENT_EDITABLE:
        raise ProductionValidationError("Недопустимые поля СИ")
    if current.warehouse_writeoff_id is not None and any(
            key in command.changes and command.changes[key] != getattr(current, key)
            for key in ("quantity", "kind", "warehouse_grn")):
        raise ProductionValidationError(
            "Количество, вид и ГРН принадлежности со склада меняются только возвратом на склад")
    item = replace(current, **_date_changes(current, command.changes), version=current.version + 1)
    if "category" not in command.changes and not category_fits(item.kind, item.category):
        item = replace(item, category=default_category(item.kind))  # вид сменили без категории — категория по виду
    if (current.status is InstrumentStatus.UNVERIFIED and "status" not in command.changes
            and item.kind is InstrumentKind.MEASURING and item.verification_number
            and item.verified_at is not None and item.verification_due is not None):
        item = replace(item, status=InstrumentStatus.ACTIVE)
    item = _validated_instrument(item, uow.instruments, stored_number=current.inventory_number)
    if current.vna_app and item.vna_app != current.vna_app and (adapter := uow.instruments.control_adapter_number(item.id)):
        raise ProductionValidationError(f"Этому ВАЦ назначен контрольный переход {adapter}: пока он назначен, «Программу ВАЦ» не меняют")
    uow.instruments.save(item)
    if instrument_number_key(item.inventory_number) != instrument_number_key(current.inventory_number):
        # Ручная смена номера (карточка, Excel «Инв. номер», переклассификация) — как скрипт перенумерации: прежний
        # номер уходит в историю и остаётся псевдонимом записи, повторно не выдаётся. Другое написание того же
        # номера («во.001» → «ВО.001») — не смена номера.
        actor = (command.actor.name or "").strip()[:255] or str(command.actor.id)
        uow.instruments.record_number_change(item.id, current.inventory_number, item.inventory_number,
                                             renamed_at=command.now, actor=actor)
        _audit(item.id, INSTRUMENT_RENUMBERED, command.actor, command.now, {
            **context, "old": current.inventory_number, "new": item.inventory_number, "category": item.category.value,
            "version": [current.version, item.version],
            "message": f"Смена номера: {current.inventory_number} → {item.inventory_number}",
        }, uow)
    _audit(item.id, "production.instrument_updated", command.actor, command.now, {
        **context, "before": instrument_snapshot(current), "after": instrument_snapshot(item),
        "version": [current.version, item.version],
        "changes": {key: [str(getattr(current, key)), str(getattr(item, key))]
                    for key in INSTRUMENT_EDITABLE if getattr(current, key) != getattr(item, key)},
    }, uow)
    return item


def assign_instrument_serial(instrument_id: UUID, expected_version: int, actor: Actor, now: datetime,
                             uow: QualityUnitOfWork) -> MeasurementInstrument:
    """Assign an empty serial once, with the same tree lock and version check as card edits."""
    with uow:
        uow.instruments.lock_tree()
        current = uow.instruments.get(instrument_id)
        if current is None:
            raise KeyError("СИ не найдено")
        if current.version != expected_version:
            raise ConcurrentProductionUpdate("СИ изменилось после загрузки формы")
        if current.serial_number.strip():
            return current
        context = uow.instruments.serial_contexts([current.id])[current.id]
        assigned = assign_in_house_serial(current, now=now, context=context)
        if assigned is current:
            return current
        item = _validated_instrument(replace(assigned, version=current.version + 1), uow.instruments,
                                     stored_number=current.inventory_number)
        uow.instruments.save(item)
        _audit(item.id, "production.instrument_serial_assigned", actor, now, {
            "inventory_number": item.inventory_number, "serial_number": [current.serial_number, item.serial_number],
            "version": [current.version, item.version],
        }, uow)
        uow.commit()
        return item


def attach_instrument_file(instrument_id: UUID, kind: InstrumentFileKind, file_name: str, content: bytes,
                           actor: Actor, now: datetime, uow: QualityUnitOfWork) -> InstrumentFile:
    file_name = file_name.strip()
    if not file_name or len(file_name) > 255:
        raise ProductionValidationError("Укажите имя файла длиной до 255 символов")
    if not 1 <= len(content) <= MAX_INSTRUMENT_FILE_SIZE:
        raise ProductionValidationError("Размер файла должен быть от 1 байта до 20 МиБ")
    uploaded_at = (now if now.tzinfo is not None else now.replace(tzinfo=SHOP_TZ)).astimezone(timezone.utc)
    with uow:
        if uow.instruments.get(instrument_id) is None:
            raise KeyError("СИ не найдено")
        item = InstrumentFile(id=uuid4(), instrument_id=instrument_id, kind=kind, file_name=file_name,
                              size=len(content), content=content, uploaded_at=uploaded_at, uploaded_by=actor.id,
                              uploaded_by_name=actor.name)
        uow.instrument_files.add(item)
        _audit(instrument_id, "production.instrument_file_uploaded", actor, now, {
            "file_id": str(item.id), "kind": kind.value, "file_name": file_name, "size": item.size,
        }, uow)
        uow.commit()
        return item


def mark_reference_curve(instrument_id: UUID, file_id: UUID, actor: Actor, now: datetime,
                         uow: QualityUnitOfWork) -> InstrumentFile:
    """«Сделать эталонной кривой»: one Touchstone measurement per instrument is the curve the weekly check compares with."""
    with uow:
        item = uow.instrument_files.get(instrument_id, file_id)
        if item is None:
            raise KeyError("Документ СИ не найден")
        if not item.file_name.lower().endswith(".s2p"):
            raise ProductionValidationError("Эталонной кривой может быть только файл замера .s2p")
        if item.is_reference:
            return item
        previous = uow.instrument_files.set_reference(instrument_id, file_id)
        _audit(instrument_id, "production.instrument_reference_curve_set", actor, now, {
            "file_id": str(file_id), "file_name": item.file_name, "previous_file_id": str(previous) if previous else None,
        }, uow)
        uow.commit()
        return uow.instrument_files.get(instrument_id, file_id)


def is_vna_journal_file(file_name: str) -> bool:
    """Замер ВАЦ (.s2p) — запись журнала: на него ссылаются паспорта, этикетки и адаптеры (СТО ФРАК-002-2026, 15.4). И эталонная
    кривая ВАЦ: с ней сравнивали еженедельные проверки, прежние кривые тоже хранят (изм. 3, 14.4.1)."""
    name = file_name.strip().lower()
    return name.startswith(("замер вац", "эталонная кривая вац")) and name.endswith(".s2p")


def instrument_file_deletable(file_name: str, is_reference: bool) -> bool:
    return not (is_reference or is_vna_journal_file(file_name))


def delete_instrument_file(instrument_id: UUID, file_id: UUID, actor: Actor, now: datetime,
                           uow: QualityUnitOfWork) -> None:
    with uow:
        item = uow.instrument_files.get(instrument_id, file_id)
        if item is None:
            raise KeyError("Документ СИ не найден")
        if item.is_reference:
            raise ProductionValidationError("Это эталонная кривая — сначала назначьте эталонной другой замер")
        if is_vna_journal_file(item.file_name):
            raise ProductionValidationError(
                "Замер ВАЦ — запись журнала (СТО ФРАК-002-2026, 15.4), удалять нельзя; ошибочный замер перекрывается новым")
        if not uow.instrument_files.delete(instrument_id, file_id):
            raise KeyError("Документ СИ не найден")
        _audit(instrument_id, "production.instrument_file_deleted", actor, now, {"file_id": str(file_id)}, uow)
        uow.commit()


def inspect_box(command: InspectBoxCommand, uow: QualityUnitOfWork) -> tuple[ProductionBox, QcInspection, Sequence[SerialUnit]]:
    with uow:
        result = inspect_box_in_transaction(command, uow)
        uow.commit()
        return result


# Коробка принята ОТК партией (числом, не по изделиям) с годными → после коммита воркер очереди
# (`workflows/otk_passport_print.py`) отправляет паспорта её принятых изделий на принтер ОТК, если там включено «сразу»
# (владелец 03.12.2026: паспорт — любому изделию, принятому ОТК). Приёмку печать не задерживает и не отменяет.
QC_BOX_ACCEPTED_TOPIC = "production.qc_box_accepted"


def publish_box_accepted(uow, box_id: UUID, task_id: UUID, accepted: int, actor: Actor, now: datetime) -> None:
    """В той же транзакции, что приёмка коробки; у UoW без очереди (тесты) или без годных — ничего."""
    outbox = getattr(uow, "outbox", None)
    if outbox is None or accepted <= 0:
        return
    outbox.add(OutboxMessage(
        id=uuid4(), topic=QC_BOX_ACCEPTED_TOPIC, idempotency_key=f"{QC_BOX_ACCEPTED_TOPIC}:{box_id}", created_at=now,
        payload={"box_id": str(box_id), "task_id": str(task_id), "actor_id": str(actor.id), "actor_name": actor.name,
                 "actor_department": actor.department}))


def inspect_box_in_transaction(command: InspectBoxCommand, uow: QualityUnitOfWork,
                               ) -> tuple[ProductionBox, QcInspection, Sequence[SerialUnit]]:
    """Приёмка коробки ОТК в транзакции вызывающего: числом (партией) или списком решённых изделий (ОТК по изделиям)."""
    box = uow.boxes.get(command.box_id)
    if box is None:
        raise KeyError(f"Production box not found: {command.box_id}")
    # Места коробки делят приёмка партией и решения по изделиям: строка задания под замок до конца транзакции — до
    # проверок версии и «уже принята», чтобы гонка двух приёмок давала понятный отказ, а не нарушение UNIQUE.
    uow.production.lock(box.task_id)
    fresh = getattr(uow.boxes, "fresh", None)
    box = fresh(command.box_id) if fresh is not None else box
    if box is None:
        raise KeyError(f"Production box not found: {command.box_id}")
    if box.version != command.expected_version:
        raise ProductionValidationError("Коробка изменилась после загрузки формы")
    if uow.qc.by_box(box.id) is not None:
        raise ProductionValidationError("Коробка уже принята ОТК")
    task = uow.production.get(box.task_id)
    if task is None:
        raise KeyError(f"Production task not found: {box.task_id}")
    # Сетевой график: ОТК принимает выход финальной операции (из неё выходит изделие), а не max номера.
    if box.operation_id != task.final_operation.id:
        raise ProductionValidationError("ОТК принимает только выход последней операции")
    if box.available != box.available.to_integral_value():
        raise ProductionValidationError("Поштучный контроль требует целого количества")
    if command.accepted < 0 or command.rejected < 0 or command.accepted + command.rejected <= 0:
        raise ProductionValidationError("Укажите количество годных и брака ОТК")
    if command.accepted + command.rejected != int(box.available):
        raise ProductionValidationError("Годные и брак ОТК должны покрывать остаток коробки")
    if len(set(command.instrument_ids)) != len(command.instrument_ids):
        raise ProductionValidationError("Одно СИ выбрано дважды")
    for instrument_id in command.instrument_ids:
        instrument = uow.instruments.get(instrument_id)
        if instrument is None:
            raise ProductionValidationError("Средство измерения не найдено")
        instrument.validate_for(command.now)
    character = str(command.defect_character or "").strip()
    description = str(command.defect_description or "").strip()
    if command.rejected and (not character or not description):
        raise ProductionValidationError("Для брака ОТК обязательны характер и описание")
    by_items = bool(command.accepted_serial_ids or command.rejected_serial_ids)
    # Коробка R — сдано после доработки брака коробки (`qc_pieces.hand_in_box_rework`): ОТК принимает её изделия
    # числом, как любую коробку партией; замеры КСВН до выдачи в доработку не в счёт.
    returned = rework_box_pieces(uow, box.id)
    if returned and by_items:
        raise ProductionValidationError("Коробку, сданную после доработки брака коробки, ОТК принимает числом, а не по "
                                        "изделиям")
    if by_items and (len(command.accepted_serial_ids) != command.accepted
                     or len(command.rejected_serial_ids) != command.rejected):
        raise ProductionValidationError("Номера изделий не сходятся с годными и браком коробки")
    reviews = getattr(uow, "qc_reviews", None)
    # Коробка R не делит мест с изделиями, которые ОТК проверяет по номерам: в ней свои штуки (`queue_boxes`) — её
    # принимают числом и тогда, когда другие изделия КБ на проверке.
    if not by_items and not returned and reviews is not None and reviews.items_in_progress(task.id):
        raise ProductionValidationError(
            "Изделия этого задания проверяются по номерам — решение коробки запишется само, когда решены все её изделия")
    if command.defect_number is not None and not (by_items and command.rejected):
        raise ProductionValidationError("Номер брака изделия переносится только в брак коробки, решённой по изделиям")
    defect_number = (command.defect_number or f"Б-{uow.defects.reserve_number()}") if command.rejected else None
    # Приёмка ОТК и есть подтверждение коробки (владелец, 13.10): мастер её больше не подтверждает.
    updated_box = box.qc_accept(Decimal(command.rejected), command.actor.name, command.now)
    uow.serials.ensure_task(task.id, task.number, task.quantity)
    if by_items:
        serials = uow.serials.assign_qc_items(box.id, command.accepted_serial_ids, command.rejected_serial_ids)
    elif returned:
        serials = uow.serials.assign_qc_rework(box.id, command.accepted, command.rejected, returned)
    else:
        serials = uow.serials.assign_qc(task.id, box.id, command.accepted, command.rejected)
    if not by_items and command.accepted_guard is not None:
        command.accepted_guard(uow, task, [item for item in serials if item.status is SerialStatus.QC_ACCEPTED])
    inspection = QcInspection(
        id=uuid4(), box_id=box.id, inspector_id=command.actor.id,
        inspected_at=command.now, accepted=command.accepted,
        rejected=command.rejected, defect_number=defect_number,
        defect_character=character, defect_description=description,
        instrument_ids=command.instrument_ids,
    )
    uow.boxes.save(updated_box)
    uow.qc.add(inspection)
    # Журнал брака коробки (0269, `qc_pieces.py`): строка на каждое забракованное изделие — та же транзакция, что его
    # «Брак»; решение «Списание» закроет строки (`add_decision`), «Доработка» оставит открытыми.
    rejected_ids = [item.id for item in serials if item.status is SerialStatus.DEFECT]
    if len(rejected_ids) != command.rejected:
        raise ProductionValidationError("Число забракованных изделий не сходится с браком коробки")
    if returned:
        # Коробка R: строки брака, по которому сдано, закрываются (принято / снова брак) раньше новых строк брака R —
        # у изделия одна открытая строка (частичный UNIQUE 0269).
        close_rework_box(uow, box.id, [item.id for item in serials if item.status is SerialStatus.QC_ACCEPTED],
                         rejected_ids, command.actor, command.now)
    uow.qc.add_rejected_pieces(inspection.id, rejected_ids)
    _audit(box.id, "production.qc_accepted", command.actor, command.now, {
        "number": box.number, "status": [box.status.value, updated_box.status.value],
        "accepted": command.accepted, "rejected": command.rejected,
        "defect_number": defect_number,
        "instrument_ids": [str(value) for value in command.instrument_ids],
        **({"by_items": True} if by_items else {}),
        **({"note": command.note} if command.note else {}),
        **({"after_rework": True} if returned else {}),
    }, uow)
    if not by_items:
        # По изделиям паспорт уходит с «Годен» каждого изделия (`qc_item_decision`); партией — с приёмкой коробки.
        publish_box_accepted(uow, box.id, task.id, command.accepted, command.actor, command.now)
    return updated_box, inspection, serials


def decide_qc_rejection(command: DecideQcRejectionCommand, uow: QualityUnitOfWork) -> QcDecision:
    """Решение по браку коробки (`qc_pieces`): «Списание» — штуки выбывают (строки журнала брака закрываются
    `scrapped`); «Доработка» — штуки выданы монтажнику («На доработке», без коробки), КБ не готов, пока их не сдадут
    после доработки и ОТК не примет (`qc_pieces.hand_in_box_rework`) или не спишут остатком; «Использовать как есть» —
    штуки приняты новой коробкой C через проверки ОТК (`qc_pieces.concede_pieces`). Под замком задания, как приёмка
    коробки; `version` — сверка с тем, что видел человек."""
    with uow:
        reject = locked_reject(uow, command.inspection_id)
        check_by_box(uow, reject.inspection)
        inspection = reject.inspection
        if inspection.rejected <= 0:
            raise ProductionValidationError("В проверке ОТК нет забракованных изделий")
        if reject.decision is not None:
            raise ProductionValidationError("Решение по браку ОТК уже принято")
        reject.check(command.version)
        act_reference = str(command.act_reference or "").strip()
        if not act_reference:
            raise ProductionValidationError("Для решения по браку ОТК укажите акт или основание")
        if command.disposition is DefectDisposition.USE_AS_IS and command.use_as_is_refusal is not None:
            if refusal := command.use_as_is_refusal(inspection):
                from .resource_claims import ResourceConflict

                raise ResourceConflict(refusal)   # отказ по состоянию брака — 409, как у брака изделия
        decision = QcDecision(
            id=uuid4(), inspection_id=inspection.id,
            disposition=command.disposition, decided_by=command.actor.name,
            decided_at=command.now, act_reference=act_reference,
        )
        # «Как есть» — сначала коробка C и проверка замера (отказ — до записи решения); «Доработка» — после решения.
        pieces, concession = (decide_pieces(uow, reject, command.disposition, act_reference, command.actor,
                                            command.now, command.accepted_guard)
                              if command.disposition is DefectDisposition.USE_AS_IS else (0, None))
        uow.qc.add_decision(decision)
        if command.disposition is DefectDisposition.REWORK:
            pieces, _none = decide_pieces(uow, reject, command.disposition, act_reference, command.actor, command.now,
                                          None)
        _audit(inspection.id, "production.qc_rejection_decided", command.actor, command.now, {
            "defect_number": inspection.defect_number,
            "disposition": command.disposition.value,
            "act_reference": act_reference,
            **({"pieces": pieces} if pieces else {}),
            **({"concession_box": concession.code or concession.number} if concession is not None else {}),
        }, uow)
        uow.commit()
        return decision
