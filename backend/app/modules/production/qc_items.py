"""ОТК по изделиям (владелец 27.11.2026, план ОТК v2 §1; таблицы 0224).

Единица ОТК — изделие (`production_serials`, с 0222 — с заводским номером FRX.<проект>.<изделие>.<k>). Сданная с
финальной операции коробка на N шт открывает N изделий задания «Ждут ОТК»: номера внутри задания взаимозаменяемы до
решения, какое изделие в руках — решает скан. Попытка ОТК изделия (`QcReview`) держит чек-лист, собранный из ЭТК в момент
открытия (критерии копируются — поменяли ЭТК, история не меняется). Решение: «Годен»; «На доработку» (причина) — изделие
монтажнику, после «Сдать после доработки» новая попытка, все проверки заново; «Брак» (дефект СТО + описание) — решение
по браку «Ресурсного планирования»: Доработка (как «На доработку») / Списание / Использовать как есть (акт).

Когда у каждого изделия коробки есть окончательное решение (годен, списание, использовать как есть), коробка
принимается ОТК по-старому (`inspect_box_in_transaction` с этими номерами): ГП, брак и отчёты работают как раньше.
Изделие на доработке держит свою коробку: она ждёт, пока его не примут или не спишут.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum
from typing import Protocol, Sequence
from uuid import UUID, uuid4

from app.shared.events import AuditEvent
from app.shared.identity import Actor

from .application import ConcurrentProductionUpdate
from .domain import ProductionTask, ProductionValidationError
from .quality import InspectBoxCommand, inspect_box_in_transaction
from .traceability import (
    DefectDisposition,
    InstrumentKind,
    ProductionBox,
    QcDecision,
    SerialStatus,
    SerialUnit,
    factory_number_key,
)
from .vswr import VswrMeasurement, VswrVerdict


class ReviewState(str, Enum):
    OPEN = "open"
    ACCEPTED = "accepted"
    REWORK = "rework"
    REJECTED = "rejected"


STATE_NAMES = {ReviewState.OPEN: "Ждёт ОТК", ReviewState.ACCEPTED: "Годен", ReviewState.REWORK: "На доработке",
               ReviewState.REJECTED: "Брак"}
CHECK_KINDS = ("visual", "dimensions", "marking", "vswr", "continuity", "insulation", "passport")
# Строки, где «годно» ставится только с действующим СИ (поверка не просрочена, подтверждена).
MEASURED_KINDS = frozenset({"dimensions", "continuity", "insulation"})
# Результат этих строк пишет не контролёр кнопкой: КСВН — из замера на ВАЦ, паспорт — при «Годен» (ОТК-3).
AUTOMATIC_KINDS = frozenset({"vswr", "passport"})
FINAL_DISPOSITIONS = frozenset({DefectDisposition.SCRAP, DefectDisposition.USE_AS_IS})


@dataclass(frozen=True)
class ReviewCheck:
    position: int
    kind: str
    title: str
    criterion: str
    source: str
    tools: str
    required: bool
    result: str | None = None
    value: str = ""
    instrument_id: UUID | None = None
    vswr_measurement_id: UUID | None = None
    checked_by: str = ""
    checked_at: datetime | None = None


@dataclass(frozen=True)
class QcReview:
    id: UUID
    serial_id: UUID
    attempt: int
    state: ReviewState
    version: int
    etk_revision: int | None
    opened_at: datetime
    checks: tuple[ReviewCheck, ...]
    box_id: UUID | None = None
    inspector_id: UUID | None = None
    inspector_name: str = ""
    decided_at: datetime | None = None
    reason: str = ""
    defect_number: str | None = None
    defect_character: str = ""
    defect_description: str = ""
    disposition: DefectDisposition | None = None
    disposed_by: str = ""
    disposed_at: datetime | None = None
    act_reference: str = ""

    @property
    def final(self) -> bool:
        """Окончательное решение — изделие уходит в коробку ОТК: годен, списан или «использовать как есть»."""
        return self.state is ReviewState.ACCEPTED or (
            self.state is ReviewState.REJECTED and self.disposition in FINAL_DISPOSITIONS)

    @property
    def accepted_outcome(self) -> bool:
        return self.state is ReviewState.ACCEPTED or self.disposition is DefectDisposition.USE_AS_IS

    def check(self, position: int) -> ReviewCheck:
        found = next((item for item in self.checks if item.position == position), None)
        if found is None:
            raise ProductionValidationError(f"В чек-листе изделия нет строки {position}")
        return found


class QcReviewRepository(Protocol):
    def serial(self, serial_id: UUID) -> SerialUnit | None: ...
    def for_serial(self, serial_id: UUID) -> Sequence[QcReview]: ...
    def for_task(self, task_id: UUID) -> Sequence[QcReview]: ...
    def add(self, review: QcReview) -> None: ...
    def save(self, review: QcReview, expected_version: int) -> None: ...
    def queue_boxes(self, task_id: UUID | None = None) -> Sequence[ProductionBox]: ...
    def set_serial_status(self, serial_id: UUID, status: SerialStatus, expected: SerialStatus) -> None: ...


@dataclass(frozen=True)
class RecordCheckCommand:
    serial_id: UUID
    position: int
    result: str | None
    value: str
    instrument_id: UUID | None
    expected_version: int
    checklist: tuple[ReviewCheck, ...]
    etk_revision: int | None
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class DecideItemCommand:
    serial_id: UUID
    decision: str  # accept | rework | reject
    expected_version: int
    checklist: tuple[ReviewCheck, ...]
    etk_revision: int | None
    actor: Actor
    now: datetime
    reason: str = ""
    defect_character: str = ""
    defect_description: str = ""
    # «Годен» без контролёра: годный окончательный замер ВАЦ, остальной чек-лист уже «годно» (owner 02.12.2026).
    # Контролёр записывается как AUTOMATIC_INSPECTOR (id — того, кто мерил: FK на пользователя), мерявший — в журнале.
    automatic: bool = False
    operator: Actor | None = None


AUTOMATIC_ACCEPTANCE = "автоматическая приёмка по замеру ВАЦ"
AUTOMATIC_INSPECTOR = "автоматически (стенд ВАЦ)"


@dataclass(frozen=True)
class DisposeItemCommand:
    serial_id: UUID
    disposition: DefectDisposition
    act_reference: str
    expected_version: int
    actor: Actor
    now: datetime


# --- Чтение: кто из изделий задания сейчас в ОТК -------------------------------------------------------------------


def latest_reviews(reviews: Sequence[QcReview]) -> dict[UUID, QcReview]:
    latest: dict[UUID, QcReview] = {}
    for review in reviews:
        if review.serial_id not in latest or review.attempt > latest[review.serial_id].attempt:
            latest[review.serial_id] = review
    return latest


def in_qc(serial: SerialUnit, review: QcReview | None) -> bool:
    """Изделие уже в ОТК этого круга: у него есть попытка, а коробка ОТК ещё не принята (номер не в коробке)."""
    return review is not None and serial.current_box_id is None and serial.status is not SerialStatus.FINISHED_GOODS


def fresh(serial: SerialUnit, review: QcReview | None) -> bool:
    """Изделие без попыток ОТК, ещё в работе и не в коробке — может оказаться в руках контролёра."""
    return review is None and serial.current_box_id is None and serial.status is SerialStatus.IN_PROGRESS


@dataclass(frozen=True)
class TaskQueue:
    """Изделия задания в ОТК: `capacity` — штук в сданных и не принятых коробках финальной операции; `reviewed` —
    изделия с попыткой (в ОТК этого круга); `waiting` — первые по номеру свободные изделия на оставшиеся места."""
    capacity: int
    reviewed: tuple[SerialUnit, ...]
    waiting: tuple[SerialUnit, ...]
    latest: dict[UUID, QcReview]

    @property
    def free_slots(self) -> int:
        return max(self.capacity - len(self.reviewed), 0)


def task_queue(boxes: Sequence[ProductionBox], serials: Sequence[SerialUnit], reviews: Sequence[QcReview]) -> TaskQueue:
    latest = latest_reviews(reviews)
    capacity = sum(int(box.available) for box in boxes)
    ordered = sorted(serials, key=lambda item: item.position)
    reviewed = tuple(item for item in ordered if in_qc(item, latest.get(item.id)))
    free = [item for item in ordered if fresh(item, latest.get(item.id))]
    return TaskQueue(capacity, reviewed, tuple(free[:max(capacity - len(reviewed), 0)]), latest)


# --- Запись ----------------------------------------------------------------------------------------------------------


def _audit(uow, aggregate_id: UUID, event_type: str, actor: Actor, now: datetime, details: dict) -> None:
    uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=aggregate_id, event_type=event_type, actor=actor,
                             occurred_at=now, details=details))


def _locked_serial(uow, serial_id: UUID) -> tuple[SerialUnit, ProductionTask]:
    serial = uow.qc_reviews.serial(serial_id)
    if serial is None:
        raise KeyError("Изделие не найдено")
    # Места в коробках задания делят все контролёры: решения по изделиям одного задания идут по очереди.
    uow.production.lock(serial.task_id)
    serial = uow.qc_reviews.serial(serial_id)
    task = uow.production.get(serial.task_id)
    if task is None:
        raise KeyError("Задание изделия не найдено")
    return serial, task


def final_boxes(boxes: Sequence[ProductionBox], task: ProductionTask) -> list[ProductionBox]:
    """Сданные и не принятые ОТК коробки финальной операции задания (из неё выходит изделие), по порядку сдачи."""
    final = task.final_operation.id
    return sorted((box for box in boxes if box.operation_id == final),
                  key=lambda box: (box.closed_at or box.created_at, box.id))


def _queue(uow, task: ProductionTask) -> TaskQueue:
    return task_queue(final_boxes(uow.qc_reviews.queue_boxes(task.id), task), uow.serials.list_for_task(task.id),
                      uow.qc_reviews.for_task(task.id))


def _validated_checklist(checklist: Sequence[ReviewCheck]) -> tuple[ReviewCheck, ...]:
    positions = [item.position for item in checklist]
    if not checklist or len(set(positions)) != len(positions):
        raise ProductionValidationError("Чек-лист ОТК изделия пуст или с повторами строк")
    for item in checklist:
        if item.kind not in CHECK_KINDS or not item.title.strip() or item.position < 1:
            raise ProductionValidationError("Недопустимая строка чек-листа ОТК")
    return tuple(replace(item, result=None, value="", instrument_id=None, vswr_measurement_id=None, checked_by="",
                         checked_at=None) for item in sorted(checklist, key=lambda row: row.position))


def _check_norm_revision(task: ProductionTask, etk_revision: int | None) -> None:
    """Чек-лист собран до «Обновить норму ОТК» (задание под тем же замком, что и `refresh_qc_norm`): попытка с
    критерием прежней нормы не открывается — изделие судится одной нормой."""
    if etk_revision is not None and task.acceptance_revision is not None and etk_revision != task.acceptance_revision:
        raise ConcurrentProductionUpdate("Норма ОТК задания обновлена — обновите карточку изделия")


def _open_review(uow, serial: SerialUnit, task: ProductionTask, expected_version: int,
                 checklist: Sequence[ReviewCheck], etk_revision: int | None, now: datetime) -> QcReview:
    """Открытая попытка изделия; нет — открыть новую (первую или после доработки), если изделие сдано в ОТК."""
    reviews = list(uow.qc_reviews.for_serial(serial.id))
    latest = max(reviews, key=lambda item: item.attempt, default=None)
    if latest is not None and latest.state is ReviewState.OPEN:
        if latest.version != expected_version:
            raise ConcurrentProductionUpdate("Изделие уже проверяет другой контролёр — обновите карточку")
        return latest
    if expected_version != 0:
        raise ConcurrentProductionUpdate("Попытка ОТК изделия изменилась — обновите карточку")
    _check_norm_revision(task, etk_revision)
    if serial.status is SerialStatus.REWORK:
        raise ProductionValidationError("Изделие на доработке у монтажника — проверка после «Сдать после доработки»")
    if serial.status is not SerialStatus.IN_PROGRESS or serial.current_box_id is not None:
        raise ProductionValidationError(f"Изделие «{serial.status.value}» — ОТК по нему уже решён")
    if latest is not None and not (latest.state is ReviewState.REWORK or latest.disposition is DefectDisposition.REWORK):
        raise ProductionValidationError("ОТК по изделию уже решён")
    queue = _queue(uow, task)
    if latest is None and queue.free_slots <= 0:
        raise ProductionValidationError(
            "Изделие ещё не сдано в ОТК: все сданные изделия задания уже на проверке — дождитесь сдачи коробки")
    review = QcReview(id=uuid4(), serial_id=serial.id, attempt=(latest.attempt + 1) if latest else 1,
                      state=ReviewState.OPEN, version=1, etk_revision=etk_revision, opened_at=now,
                      checks=_validated_checklist(checklist))
    uow.qc_reviews.add(review)
    return review


def _marking_result(serial: SerialUnit, value: str) -> str:
    """Скан этикетки — номер этого изделия? Заводской номер сравнивается ключом скана (регистр, «K/К», нули k)."""
    text = value.strip()
    if serial.factory_number:
        return "ok" if factory_number_key(text) == factory_number_key(serial.factory_number) else "fail"
    return "ok" if text.upper() == serial.serial_number.upper() else "fail"


def record_check(command: RecordCheckCommand, uow) -> QcReview:
    with uow:
        serial, task = _locked_serial(uow, command.serial_id)
        review = _open_review(uow, serial, task, command.expected_version, command.checklist,
                              command.etk_revision, command.now)
        check = review.check(command.position)
        if check.kind in AUTOMATIC_KINDS:
            raise ProductionValidationError(f"«{check.title}» записывается сам: КСВН — замером на ВАЦ, паспорт — при «Годен»")
        value = str(command.value or "").strip()[:500]
        result = command.result
        if check.kind == "marking" and value:
            result = _marking_result(serial, value)
        if result not in (None, "ok", "fail"):
            raise ProductionValidationError("Результат проверки — «годно» или «не годно»")
        instrument_id = command.instrument_id
        if instrument_id is not None:
            instrument = uow.instruments.get(instrument_id)
            if instrument is None:
                raise ProductionValidationError("Средство измерения не найдено")
            instrument.validate_for(command.now, allow_control=check.kind == "dimensions")
        elif result == "ok" and check.kind in MEASURED_KINDS:
            raise ProductionValidationError(f"«{check.title}»: выберите действующее СИ, которым проверено")
        updated_check = replace(check, result=result, value=value, instrument_id=instrument_id,
                                checked_by=command.actor.name if result else "", checked_at=command.now if result else None)
        updated = replace(review, version=review.version + 1,
                          checks=tuple(updated_check if item.position == check.position else item for item in review.checks))
        uow.qc_reviews.save(updated, review.version)
        _audit(uow, serial.id, "production.qc_item_checked", command.actor, command.now, {
            "attempt": review.attempt, "position": check.position, "kind": check.kind, "result": result, "value": value,
            "instrument_id": str(instrument_id) if instrument_id else None,
            "without_verification": bool(instrument_id and instrument.kind is InstrumentKind.CONTROL)})
        uow.commit()
        return updated


def vswr_since(reviews: Sequence[QcReview], attempt: int) -> datetime | None:
    """Попытка после доработки требует нового замера: годится только замер после «Сдать после доработки» — тогда
    открывается новая попытка (`rework_done`). Первая попытка берёт любой замер изделия. Попытки ещё нет (старые
    данные) — после последнего решения ОТК по изделию."""
    if attempt <= 1:
        return None
    current = next((item for item in reviews if item.attempt == attempt), None)
    if current is not None:
        return current.opened_at
    previous = [item.disposed_at or item.decided_at for item in reviews if item.attempt < attempt and item.decided_at]
    return max(previous, default=None)


def current_vswr(measurement: VswrMeasurement | None, since: datetime | None) -> VswrMeasurement | None:
    if measurement is None:
        return None
    if since is not None and _aware(measurement.measured_at) <= _aware(since):
        return None
    return measurement


def _aware(moment: datetime) -> datetime:
    from datetime import timezone
    return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment


def acceptance_problems(review: QcReview, vswr: VswrMeasurement | None) -> list[str]:
    """Почему «Годен» нельзя: обязательная строка не «годно», КСВН не померен, не годен или «на границе», затухание
    выше нормы (0226: готовность — худшее из КСВН и затухания)."""
    problems = []
    for item in review.checks:
        if not item.required or item.kind == "passport":
            continue
        if item.kind == "vswr":
            if vswr is None:
                problems.append("КСВН не померен")
            elif vswr.verdict is VswrVerdict.BORDER:
                problems.append("КСВН на границе допуска — нужен повтор")
            elif vswr.verdict is not VswrVerdict.PASS:
                problems.append("КСВН не годен")
            elif vswr.outcome is not VswrVerdict.PASS:
                problems.append("Затухание выше нормы")
        elif item.result != "ok":
            problems.append(f"«{item.title}» — {'не годно' if item.result == 'fail' else 'не проверено'}")
    return problems


def decide_item(command: DecideItemCommand, uow) -> QcReview:
    with uow:
        serial, task = _locked_serial(uow, command.serial_id)
        review = _open_review(uow, serial, task, command.expected_version, command.checklist,
                              command.etk_revision, command.now)
        decided = dict(inspector_id=command.actor.id, inspector_name=command.actor.name, decided_at=command.now,
                       version=review.version + 1)
        details: dict = {"attempt": review.attempt, "decision": command.decision}
        if command.decision == "accept":
            reviews = list(uow.qc_reviews.for_serial(serial.id))
            vswr = current_vswr(uow.vswr.latest_for_serial(serial.id), vswr_since(reviews, review.attempt))
            problems = acceptance_problems(review, vswr)
            if problems:
                raise ProductionValidationError("«Годен» нельзя: " + "; ".join(problems))
            checks = tuple(replace(item, result="ok", value=f"{vswr.max_vswr}", vswr_measurement_id=vswr.id,
                                   instrument_id=vswr.instrument_id, checked_by=vswr.inspector_name,
                                   checked_at=vswr.measured_at)
                           if item.kind == "vswr" and vswr is not None else item for item in review.checks)
            updated = replace(review, state=ReviewState.ACCEPTED, checks=checks, **decided)
            if command.automatic:
                updated = replace(updated, reason=AUTOMATIC_ACCEPTANCE, inspector_name=AUTOMATIC_INSPECTOR)
                details["automatic"] = AUTOMATIC_ACCEPTANCE
                if command.operator is not None:
                    details.update(operator=command.operator.name, operator_id=str(command.operator.id))
        elif command.decision == "rework":
            reason = str(command.reason or "").strip()
            if not reason:
                raise ProductionValidationError("Укажите, что доработать")
            updated = replace(review, state=ReviewState.REWORK, reason=reason, **decided)
            uow.qc_reviews.set_serial_status(serial.id, SerialStatus.REWORK, SerialStatus.IN_PROGRESS)
            details["reason"] = reason
        elif command.decision == "reject":
            character = str(command.defect_character or "").strip()
            description = str(command.defect_description or "").strip()
            if not character or not description:
                raise ProductionValidationError("Для брака ОТК обязательны причина по СТО и описание")
            number = f"Б-{uow.defects.reserve_number()}"
            updated = replace(review, state=ReviewState.REJECTED, defect_number=number, defect_character=character,
                              defect_description=description, **decided)
            uow.qc_reviews.set_serial_status(serial.id, SerialStatus.DEFECT, SerialStatus.IN_PROGRESS)
            details.update(defect_number=number, defect_character=character)
        else:
            raise ProductionValidationError("Решение ОТК — «Годен», «На доработку» или «Брак»")
        uow.qc_reviews.save(updated, review.version)
        _audit(uow, serial.id, "production.qc_item_decided", command.actor, command.now, details)
        if updated.final:
            finalize_task_boxes(uow, task, command.actor, command.now)
        uow.commit()
        return updated


def dispose_item(command: DisposeItemCommand, uow) -> QcReview:
    """Решение по браку ОТК изделия («Ресурсное планирование»): Доработка — изделие монтажнику; Списание и
    «Использовать как есть» — окончательно, коробка принимается, когда решены все её изделия."""
    act = str(command.act_reference or "").strip()
    if not act:
        raise ProductionValidationError("Для решения по браку укажите акт или основание")
    with uow:
        serial, task = _locked_serial(uow, command.serial_id)
        reviews = list(uow.qc_reviews.for_serial(serial.id))
        review = max(reviews, key=lambda item: item.attempt, default=None)
        if review is None or review.state is not ReviewState.REJECTED:
            raise ProductionValidationError("У изделия нет брака ОТК на решение")
        if review.disposition is not None:
            raise ProductionValidationError("Решение по браку изделия уже принято")
        if review.version != command.expected_version:
            raise ConcurrentProductionUpdate("Брак изделия изменился — обновите данные")
        updated = replace(review, disposition=command.disposition, disposed_by=command.actor.name,
                          disposed_at=command.now, act_reference=act, version=review.version + 1)
        uow.qc_reviews.save(updated, review.version)
        if command.disposition is DefectDisposition.REWORK:
            uow.qc_reviews.set_serial_status(serial.id, SerialStatus.REWORK, SerialStatus.DEFECT)
        _audit(uow, serial.id, "production.qc_item_disposed", command.actor, command.now, {
            "attempt": review.attempt, "defect_number": review.defect_number,
            "disposition": command.disposition.value, "act_reference": act})
        if updated.final:
            finalize_task_boxes(uow, task, command.actor, command.now)
        uow.commit()
        return updated


class NotTaskMember(PermissionError):
    """«Сдать после доработки» нажимает только участник задания, мастер или администратор."""


def task_members(task: ProductionTask) -> frozenset[UUID]:
    """Бригада задания и исполнители, назначенные на его операции."""
    return frozenset(task.team) | frozenset(person for operation in task.operations for person in operation.operator_ids)


def rework_done(serial_id: UUID, actor: Actor, now: datetime, uow, *, checklist: Sequence[ReviewCheck],
                etk_revision: int | None, privileged: bool = False) -> QcReview:
    """«Сдать после доработки»: изделие снова «В работе», новая попытка ОТК открыта сейчас — все проверки и замер КСВН
    заново (замер до этой минуты не годится, `vswr_since`). Нажимает участник задания; мастер и администратор —
    `privileged`."""
    with uow:
        serial, task = _locked_serial(uow, serial_id)
        if not privileged and actor.id not in task_members(task):
            raise NotTaskMember("Сдать после доработки может участник задания, мастер или администратор")
        if serial.status is not SerialStatus.REWORK:
            raise ProductionValidationError(f"Изделие не на доработке, а «{serial.status.value}»")
        _check_norm_revision(task, etk_revision)
        reviews = list(uow.qc_reviews.for_serial(serial.id))
        latest = max(reviews, key=lambda item: item.attempt, default=None)
        uow.qc_reviews.set_serial_status(serial.id, SerialStatus.IN_PROGRESS, SerialStatus.REWORK)
        review = QcReview(id=uuid4(), serial_id=serial.id, attempt=(latest.attempt + 1) if latest else 1,
                          state=ReviewState.OPEN, version=1, etk_revision=etk_revision, opened_at=now,
                          checks=_validated_checklist(checklist))
        uow.qc_reviews.add(review)
        _audit(uow, serial.id, "production.qc_item_rework_done", actor, now, {"attempt": review.attempt})
        uow.commit()
        return review


def finalize_task_boxes(uow, task: ProductionTask, actor: Actor, now: datetime) -> list[UUID]:
    """Окончательные решения по изделиям — в коробки ОТК: каждое ещё не привязанное занимает место в первой по сдаче
    коробке; коробка, все места которой заняты решёнными изделиями, принимается ОТК (`inspect_box_in_transaction`) с
    этими номерами — годные и «использовать как есть» годными, списанные браком (решение «Списание» пишется и на
    коробку). Возвращает принятые коробки."""
    boxes = final_boxes(uow.qc_reviews.queue_boxes(task.id), task)
    if not boxes:
        return []
    serials = {item.id: item for item in uow.serials.list_for_task(task.id)}
    reviews = list(uow.qc_reviews.for_task(task.id))
    latest = latest_reviews(reviews)
    bound: dict[UUID, list[QcReview]] = {box.id: [] for box in boxes}
    for review in latest.values():
        if review.box_id in bound:
            bound[review.box_id].append(review)
    pending = sorted((review for review in latest.values()
                      if review.final and review.box_id is None and serials[review.serial_id].current_box_id is None),
                     key=lambda review: (review.disposed_at or review.decided_at, review.serial_id))
    for review in pending:
        box = next((box for box in boxes if len(bound[box.id]) < int(box.available)), None)
        if box is None:
            break
        placed = replace(review, box_id=box.id, version=review.version + 1)
        uow.qc_reviews.save(placed, review.version)
        bound[box.id].append(placed)
    inspected = []
    for box in boxes:
        items = bound[box.id]
        if not items or len(items) != int(box.available):
            continue
        accepted = tuple(item.serial_id for item in items if item.accepted_outcome)
        scrapped = [item for item in items if not item.accepted_outcome]
        scrapped.sort(key=lambda item: item.defect_number or "")
        character = "; ".join(dict.fromkeys(item.defect_character for item in scrapped))[:255]
        description = "; ".join(f"{serials[item.serial_id].factory_number or f'№ {serials[item.serial_id].position}'} "
                                f"({item.defect_number}): {item.defect_description}" for item in scrapped)
        _box, inspection, _serials = inspect_box_in_transaction(InspectBoxCommand(
            box_id=box.id, expected_version=box.version, accepted=len(accepted), rejected=len(scrapped),
            defect_character=character, defect_description=description, instrument_ids=(), actor=actor, now=now,
            accepted_serial_ids=accepted, rejected_serial_ids=tuple(item.serial_id for item in scrapped),
            defect_number=scrapped[0].defect_number if scrapped else None,
        ), uow)
        if scrapped:
            # «Списание» коробки — решение тех, кто списал изделия, и время последнего из них, а не того, кто закрыл
            # коробку своим решением по другому изделию.
            last = max(scrapped, key=lambda item: item.disposed_at)
            uow.qc.add_decision(QcDecision(
                id=uuid4(), inspection_id=inspection.id, disposition=DefectDisposition.SCRAP,
                decided_by="; ".join(dict.fromkeys(item.disposed_by for item in scrapped))[:255],
                decided_at=last.disposed_at,
                act_reference="; ".join(dict.fromkeys(item.act_reference for item in scrapped))))
        inspected.append(box.id)
    return inspected
