"""Pure request-domain rules ported from the SUPPLYMAP intake flow."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from decimal import Decimal, DecimalException, ROUND_HALF_UP
from enum import Enum
from typing import Iterable, Sequence
from uuid import UUID, uuid4

from app.shared.clock import shop_today
from app.shared.identity import Actor


TASK_TYPE = "Закупка"
DEFAULT_CATEGORY = "Общепром"
# «Опытный образец (НИОКР)» — то же, что RND (владелец 29.09.2026): старое значение из импорта и
# Excel-шаблонов принимается и записывается как RND (миграция 0070 перевела и старые заявки).
PURPOSE_ALIASES = {"опытный образец (ниокр)": "RND", "опытный образец": "RND"}
STATIC_PURPOSES = (
    "RND",
    "FRX",
    "Хоз деятельность",
    "Обеспечение производства",
    "Ремонт и обслуживание",
    "Склад",
    "Расходники",
)
# the purpose belongs to the project. A commercial project (registry «591К.3») always
# carries this purpose; it is implicit and never part of the editable purposes directory.
COMMERCIAL_PURPOSE = "Коммерческий проект"
DELIVERY_POINTS = (
    "г. Москва, ул. 6-я Радиальная, д. 17",
    "г. Раменское, ул. 100-й Свирской Дивизии, д. 52",
)
# ТИП is a combobox (REQUEST_FORM_FIELDS): pick one or type your own.
ITEM_TYPES = ("ЗИП", "Оборудование", "Расходники", "Комплектующие", "Инструмент", "СИЗ", "Услуга")
UNITS = ("шт", "кг", "м", "л", "уп", "компл")
CATEGORIES = ("Общепром", "ИП", "ОП")
# Owner 05.10.2026: a purchase line needs only what nobody can guess. Everything else has a default that the
# form shows and the buyer can change: the shipping point is the first one (the buyer's «Готов к запросу» needs
# it), ТИП «Комплектующие», ДОК. КАЧЕСТВА by the category rule («Нет» for Общепром), СРОК ЗАКУПКИ today + 7 days,
# ПЛАНОВАЯ ДАТА today + 14 days. A field counts as omitted when it is None; a blank string is still an error.
REQUIRED_FIELDS = ("purpose", "name", "quantity", "unit")
DEFAULT_ITEM_TYPE = "Комплектующие"
DEFAULT_DEADLINE_DAYS = 7
DEFAULT_PLANNED_DAYS = 14


class ValidationError(ValueError):
    """A request violates a business invariant."""


# № ПРОЕКТА (SUPPLYMAP Schema.gs projNoNorm_/projNoValid_): <цифры>К[буква] или <цифры>МФ, необязательные
# серия «.<1–3 буквы>» и подномера «.<цифры≥1>»; старая схема П<гг><мм>-<n>[.<n>]. «К» кириллическая:
# формат проверяется по СЫРОЙ строке, поэтому латинская K отклоняется, чтобы номер ввели верно.
_PROJECT_HOMOGLYPHS = str.maketrans("KCEOPAHTMBXY", "КСЕОРАНТМВХУ")
_PROJECT_NUMBER = re.compile(
    r"(?:[1-9]\d*(?:К[А-Я]?|МФ)(?:\.(?:[А-Я]{1,3}|[1-9]\d*))*\.?|П\d{4}-[1-9]\d*(?:\.[1-9]\d*)?)"
)
# «Внутренний проект»: ВП-001, number grows past 999 without padding.
_INTERNAL_PROJECT = re.compile(r"ВП-\d{3,}")
_PROJECT_WITHOUT_VERSION = re.compile(r"([1-9]\d*(?:К[А-Я]?|МФ)(?:\.[А-Я]{1,3})?)\.?")


def project_reference_valid(value: str | None) -> bool:
    text = re.sub(r"\s+", "", _text(value).upper())
    if _PROJECT_NUMBER.fullmatch(text):
        return True
    return bool(_INTERNAL_PROJECT.fullmatch(text))


def normalize_project_reference(value: str | None) -> str:
    """Canonical form: upper case, no spaces, Latin homoglyphs folded, «2000К» → «2000К.1»."""
    normalized = re.sub(r"\s+", "", _text(value).upper()).translate(_PROJECT_HOMOGLYPHS)
    match = _PROJECT_WITHOUT_VERSION.fullmatch(normalized)
    return f"{match.group(1)}.1" if match else normalized


def ensure_projects_registered(
    references: Sequence[str | None], registered: Iterable[str] | None
) -> None:
    """Every project reference must be an open registry project; ``None`` = registry unavailable."""
    if registered is None:
        return
    known = {normalize_project_reference(item) for item in registered}
    for index, reference in enumerate(references, start=1):
        if not _text(reference):
            continue
        project = normalize_project_reference(reference)
        if project not in known:
            raise ValidationError(
                f"Позиция {index}: проект «{project}» не найден в реестре открытых проектов"
            )


def import_project_warning(project: str | None, registered: Iterable[str] | None) -> str | None:
    """`importRequests_` (Imports.gs:72-79): an unknown calc project is a warning, never a refusal."""
    text = _text(project)
    if not text:
        return None
    if not project_reference_valid(text):
        return f"№ ПРОЕКТА «{text}» не в формате 591К.3 — проект записан только в назначение"
    try:
        ensure_projects_registered([text], registered)
    except ValidationError:
        return (
            f"Проект «{normalize_project_reference(text)}» не найден в реестре открытых проектов — "
            "импорт не заблокирован (переходный период)"
        )
    return None


class RequestStatus(str, Enum):
    NEW = "Новый"
    IN_WORK = "В работе"
    APPROVAL = "Согласование"
    IN_TRANSIT = "В пути"
    CLOSED = "Закрыто"
    CANCELLED = "Отменено"


@dataclass(frozen=True)
class RequestDraft:
    purpose: str
    delivery_point: str | None
    name: str
    item_type: str | None
    quantity: Decimal
    unit: str
    quality_document: str | None
    procurement_deadline: date | None
    planned_date: date | None
    project_reference: str | None = None
    category: str | None = None
    design_article: str | None = None
    link: str | None = None
    price: Decimal | None = None
    price_with_vat: Decimal | None = None
    comment: str | None = None


@dataclass(frozen=True)
class Request:
    id: UUID
    legacy_id: str
    designation: str
    status: RequestStatus
    version: int
    created_at: datetime
    actor: Actor
    task_type: str
    priority: str
    line_sum: Decimal | None
    purpose: str
    project_reference: str | None
    delivery_point: str
    name: str
    item_type: str
    category: str
    design_article: str | None
    quantity: Decimal
    unit: str
    link: str | None
    quality_document: str
    procurement_deadline: date
    planned_date: date
    price: Decimal | None
    price_with_vat: Decimal | None
    comment: str | None
    procurement_actor: Actor | None = None
    creation_key: str = ""
    creation_index: int = 0
    creation_fingerprint: str = ""

    def start_procurement(self, actor: Actor) -> Request:
        if self.status is not RequestStatus.NEW:
            raise ValidationError("В работу можно взять только новую заявку")
        _validate_actor(actor)
        return replace(
            self,
            status=RequestStatus.IN_WORK,
            version=self.version + 1,
            procurement_actor=actor,
        )

    def queue_for_procurement(self) -> Request:
        """A request filed from the techcard/spec goes to Procurement at once (owner, 06.10): «В работе» with
        nobody's name on it — the line lands in «Неразобранные», the one who filed it is not its buyer."""
        if self.status is not RequestStatus.NEW:
            raise ValidationError("В закупку сразу уходит только новая заявка")
        return replace(
            self,
            status=RequestStatus.IN_WORK,
            version=self.version + 1,
            procurement_actor=None,
        )

    def retransfer(self, actor: Actor) -> Request:
        """Repeated «В закупку» (Pipeline.gs:98-112): a new aggregate version, so a new handoff event.

        Procurement turns it into a new revision line; the earlier line stays as history.
        """
        if self.status is not RequestStatus.IN_WORK:
            raise ValidationError("Повторно перенести можно только заявку «В работе»")
        _validate_actor(actor)
        return replace(self, version=self.version + 1, procurement_actor=actor)

    def correct(self, edit: RequestEdit, *, today: date) -> Request:
        """RQ-10 (walk 21.12.2026): the initiator fixes a request while it is «Новый» — nobody in purchasing has it yet.
        НАЗНАЧЕНИЕ and № ПРОЕКТА stay: they gave the request its designation («591К.3.004»); a wrong project is withdrawn
        and filed anew. A new version, so a concurrent «В закупку» or a second window loses (version check)."""
        _ensure_new(self, "исправить")
        draft = validate_edit(self, edit, today)
        return replace(
            self,
            version=self.version + 1,
            priority=derive_priority(draft.procurement_deadline, today),
            line_sum=calculate_line_sum(draft.price_with_vat, draft.quantity),
            delivery_point=draft.delivery_point,
            name=draft.name,
            item_type=draft.item_type,
            category=draft.category or DEFAULT_CATEGORY,
            design_article=draft.design_article,
            quantity=draft.quantity,
            unit=draft.unit,
            link=draft.link,
            quality_document=draft.quality_document,
            procurement_deadline=draft.procurement_deadline,
            planned_date=draft.planned_date,
            price=draft.price,
            price_with_vat=draft.price_with_vat,
            comment=draft.comment,
        )

    def withdraw(self) -> Request:
        """RQ-10: the initiator takes back a request nobody in purchasing has seen — «Отменено», kept as history."""
        _ensure_new(self, "отозвать")
        return replace(self, status=RequestStatus.CANCELLED, version=self.version + 1)


@dataclass(frozen=True)
class RequestEdit:
    """What the request window changes (RQ-10): every field of the line except НАЗНАЧЕНИЕ and № ПРОЕКТА."""

    delivery_point: str
    name: str
    item_type: str | None
    quantity: Decimal
    unit: str
    quality_document: str | None
    procurement_deadline: date
    planned_date: date
    category: str | None = None
    design_article: str | None = None
    link: str | None = None
    price: Decimal | None = None
    price_with_vat: Decimal | None = None
    comment: str | None = None


def _ensure_new(request: Request, verb: str) -> None:
    if request.status is RequestStatus.NEW:
        return
    if request.status is RequestStatus.CANCELLED:
        raise ValidationError(f"Заявка {request.legacy_id} уже отозвана — {verb} её нельзя")
    raise ValidationError(
        f"Заявка {request.legacy_id} уже передана в закупку — {verb} её нельзя; напишите закупщику"
    )


def validate_edit(request: Request, edit: RequestEdit, today: date) -> RequestDraft:
    """The edited fields pass the rules of a new request (`validate_draft`, `check_storable`); НАЗНАЧЕНИЕ and № ПРОЕКТА
    are not edited, so they are not checked again — an old request filed before a purpose rule stays correctable.
    A срок закупки in the past is refused only when it was changed (an old request keeps its own)."""
    neutral = RequestDraft(
        purpose=STATIC_PURPOSES[0],
        project_reference=None,
        delivery_point=edit.delivery_point,
        name=edit.name,
        item_type=edit.item_type,
        quantity=edit.quantity,
        unit=edit.unit,
        quality_document=edit.quality_document,
        procurement_deadline=edit.procurement_deadline,
        planned_date=edit.planned_date,
        category=edit.category,
        design_article=edit.design_article,
        link=edit.link,
        price=edit.price,
        price_with_vat=edit.price_with_vat,
        comment=edit.comment,
    )
    draft = replace(
        validate_draft(neutral, today), purpose=request.purpose, project_reference=request.project_reference,
    )
    deadline = draft.procurement_deadline
    if deadline != request.procurement_deadline and deadline < today:
        raise ValidationError(
            f"срок закупки {deadline:%d.%m.%Y} уже прошёл — укажите сегодня ({today:%d.%m.%Y}) или позже"
        )
    check_storable(draft)
    return draft


# Russian names of the fields the request window changes, in the window's order — for the journal of an edit.
EDIT_FIELD_LABELS = (
    ("name", "Наименование"),
    ("item_type", "Тип"),
    ("design_article", "Артикул КД"),
    ("quantity", "Кол-во"),
    ("unit", "Ед. изм."),
    ("delivery_point", "Склад"),
    ("procurement_deadline", "Срок закупки"),
    ("planned_date", "План. дата"),
    ("category", "Категория"),
    ("quality_document", "Док. качества"),
    ("price", "Цена"),
    ("price_with_vat", "Цена с НДС"),
    ("link", "Ссылка"),
    ("comment", "Комментарий"),
)


def _shown(value: object) -> str:
    if value is None or value == "":
        return "—"
    if isinstance(value, date):
        return f"{value:%d.%m.%Y}"
    if isinstance(value, Decimal):
        return format(value.normalize(), "f").replace(".", ",")
    return str(value)


def request_changes(before: Request, after: Request) -> dict[str, str]:
    """«Кол-во»: «1,5 → 15» for every field the edit changed."""
    changes: dict[str, str] = {}
    for field, label in EDIT_FIELD_LABELS:
        old, new = getattr(before, field), getattr(after, field)
        if old != new:
            changes[label] = f"{_shown(old)} → {_shown(new)}"
    return changes


@dataclass(frozen=True)
class ProcurementRequestedSnapshot:
    source_request_id: UUID
    legacy_id: str
    idempotency_key: str
    request_date: date
    initiator: str
    department: str
    task_type: str
    designation: str
    project_reference: str | None
    priority: str
    delivery_point: str
    planned_date: date
    link: str | None
    item_type: str
    design_article: str | None
    category: str
    calculated_name: str
    calculated_quantity: Decimal
    calculated_unit: str
    quality_document: str
    calculated_price: Decimal | None
    calculated_price_with_vat: Decimal | None
    calculated_sum: Decimal | None
    initiator_id: UUID | None = None
    # Who pressed «В закупку» (owner, 05.10): Procurement puts the line on their desk «В работе».
    buyer: Actor | None = None


def _text(value: str | None) -> str:
    return str(value or "").strip()


def _validate_actor(actor: Actor) -> None:
    if not _text(actor.name):
        raise ValidationError("Не определён сотрудник")


def apply_quality_document_rule(category: str | None, value: str | None) -> str:
    normalized_category = _text(category) or DEFAULT_CATEGORY
    current = _text(value)
    if normalized_category.casefold() == "оп":
        return "Да"
    if normalized_category.casefold() == "ип" and not current:
        return "Да"
    # RQ-1 (Schema.gs passportRule_): Общепром — «Нет» по умолчанию, но можно поставить «Да».
    if normalized_category.casefold() == "общепром" and not current:
        return "Нет"
    return current


def apply_draft_defaults(draft: RequestDraft, today: date | None = None) -> RequestDraft:
    """Fill the fields the employee left out (None); what was typed is never touched."""
    today = today or shop_today()
    deadline = draft.procurement_deadline or today + timedelta(days=DEFAULT_DEADLINE_DAYS)
    return replace(
        draft,
        delivery_point=DELIVERY_POINTS[0] if draft.delivery_point is None else draft.delivery_point,
        item_type=DEFAULT_ITEM_TYPE if draft.item_type is None else draft.item_type,
        procurement_deadline=deadline,
        # Never before the deadline (RQ-16, 21.12.2026): a far deadline moves the default planned date with it.
        planned_date=draft.planned_date or max(today + timedelta(days=DEFAULT_PLANNED_DAYS), deadline),
    )


def _commercial_reference(value: str | None) -> bool:
    text = re.sub(r"\s+", "", _text(value).upper())
    return bool(_PROJECT_NUMBER.fullmatch(text))


def validate_draft(
    draft: RequestDraft, today: date | None = None, directory_purposes: Sequence[str] | None = None,
) -> RequestDraft:
    """``directory_purposes`` (None — the fixed list) replaces the fixed purpose list by the
    editable directory plus «Коммерческий проект», and ties that purpose to commercial project numbers."""
    draft = apply_draft_defaults(draft, today)
    allowed = STATIC_PURPOSES if directory_purposes is None else (*directory_purposes, COMMERCIAL_PURPOSE)
    purpose_by_key = {item.casefold(): item for item in allowed}
    purpose_key = _text(draft.purpose).casefold()
    purpose = purpose_by_key.get(purpose_key) or PURPOSE_ALIASES.get(purpose_key)
    if purpose is None:
        raise ValidationError("Недопустимое НАЗНАЧЕНИЕ: выберите значение из справочника")

    if directory_purposes is not None:
        commercial = _commercial_reference(draft.project_reference)
        if commercial and purpose != COMMERCIAL_PURPOSE:
            raise ValidationError(
                f"проект «{normalize_project_reference(draft.project_reference)}» — коммерческий, "
                f"назначение «{COMMERCIAL_PURPOSE}»"
            )
        if purpose == COMMERCIAL_PURPOSE and not commercial:
            raise ValidationError(f"назначение «{COMMERCIAL_PURPOSE}» — только для проекта заказчика (591К.3)")

    delivery_point_by_key = {item.casefold(): item for item in DELIVERY_POINTS}
    delivery_point = delivery_point_by_key.get(_text(draft.delivery_point).casefold())
    if delivery_point is None:
        raise ValidationError("Недопустимая ТОЧКА ОТГРУЗКИ: выберите значение из справочника")

    category_by_key = {item.casefold(): item for item in CATEGORIES}
    category = category_by_key.get((_text(draft.category) or DEFAULT_CATEGORY).casefold())
    if category is None:
        raise ValidationError("Недопустимая КАТЕГОРИЯ")
    unit_by_key = {item.casefold(): item for item in UNITS}
    unit = unit_by_key.get(_text(draft.unit).casefold())
    if unit is None:
        raise ValidationError("Недопустимая ЕД.ИЗМ: выберите значение из справочника")
    quality_document = apply_quality_document_rule(category, draft.quality_document)
    project_reference = _text(draft.project_reference)
    if project_reference and not project_reference_valid(project_reference):
        raise ValidationError(
            f"Недопустимый № ПРОЕКТА «{project_reference}»: нужен формат 591К.3 (кириллическая «К»), "
            "51МФ.1 или П2510-1.2"
        )
    normalized = replace(
        draft,
        purpose=purpose,
        project_reference=normalize_project_reference(project_reference) or None,
        delivery_point=delivery_point,
        name=_text(draft.name),
        item_type=_text(draft.item_type),
        unit=unit,
        quality_document=quality_document,
        category=category,
        design_article=_text(draft.design_article) or None,
        link=_text(draft.link) or None,
        comment=_text(draft.comment) or None,
    )

    missing = [
        label
        for label, value in (
            ("ТОЧКА ОТГРУЗКИ", normalized.delivery_point),
            ("НАИМЕНОВАНИЕ", normalized.name),
            ("ТИП", normalized.item_type),
            ("ЕД.ИЗМ", normalized.unit),
            ("ДОК. КАЧЕСТВА", normalized.quality_document),
        )
        if not value
    ]
    if missing:
        raise ValidationError("Не заполнены обязательные поля: " + ", ".join(missing))
    if normalized.quantity <= 0:
        raise ValidationError("КОЛ-ВО должно быть больше нуля")
    if normalized.quality_document not in {"Да", "Нет"}:
        raise ValidationError("ДОК. КАЧЕСТВА должен быть «Да» или «Нет»")
    return normalized


def check_storable(draft: RequestDraft) -> None:
    """What the database holds for every new request (migration 0268, walk 21.12.2026 RQ-16), refused here first so
    every writer — the form, an import, «Состав ЗКП», the techcard, a reorder — gets the same words, not a failed flush.
    ``draft`` has its dates filled (`apply_draft_defaults`)."""
    deadline, planned = draft.procurement_deadline, draft.planned_date
    if deadline is not None and planned is not None and planned < deadline:
        raise ValidationError(f"плановая дата {planned:%d.%m.%Y} раньше срока закупки {deadline:%d.%m.%Y}")
    for label, value in (("Цена", draft.price), ("Цена с НДС", draft.price_with_vat)):
        if value is not None and value < 0:
            raise ValidationError(f"{label} не может быть отрицательной")


def derive_priority(deadline: date, today: date) -> str:
    days = (deadline - today).days
    if days <= 3:
        return "Очень срочно"
    if days <= 7:
        return "Срочно"
    if days <= 14:
        return "Не срочно"
    return "В свободное время"


def calculate_line_sum(price_with_vat: Decimal | None, quantity: Decimal) -> Decimal | None:
    if price_with_vat is None:
        return None
    try:
        return (price_with_vat * quantity).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except DecimalException as error:
        raise ValidationError("Не удалось рассчитать сумму строки") from error


def next_legacy_id(existing_ids: Iterable[str], day: date, prefix: str = "SM") -> str:
    stem = f"{prefix}-{day:%Y%m%d}-"
    highest = 0
    for existing in existing_ids:
        value = str(existing)
        if not value.startswith(stem):
            continue
        suffix = value[len(stem) :]
        if suffix.isdigit():
            highest = max(highest, int(suffix))
    return f"{stem}{highest + 1:02d}"


def next_designation(base: str, existing_designations: Iterable[str]) -> str:
    normalized = _text(base)
    if not normalized:
        return ""
    pattern = re.compile(rf"^{re.escape(normalized)}\.(\d+)$")
    highest = 0
    for designation in existing_designations:
        match = pattern.match(_text(designation))
        if match:
            highest = max(highest, int(match.group(1)))
    return f"{normalized}.{highest + 1:03d}"


def create_request_batch(
    drafts: Sequence[RequestDraft],
    *,
    actor: Actor,
    now: datetime,
    existing_legacy_ids: Sequence[str],
    existing_designations: Sequence[str],
    creation_key: str = "",
    creation_fingerprint: str = "",
    designation_base: str | None = None,
    directory_purposes: Sequence[str] | None = None,
) -> list[Request]:
    """``designation_base`` set (import from a calculation) → the whole batch shares ``base.NNN``."""
    if not drafts:
        raise ValidationError("Нет позиций")
    _validate_actor(actor)

    # RQ-2 (Forms.gs:66-67): the failing position is named, «Позиция N: …».
    normalized_drafts = []
    for index, item in enumerate(drafts, start=1):
        try:
            normalized = validate_draft(item, now.date(), directory_purposes)
            check_storable(normalized)
            normalized_drafts.append(normalized)
        except ValidationError as error:
            if str(error).startswith("Позиция "):
                raise
            raise ValidationError(f"Позиция {index}: {error}") from error
    allocated_ids = list(existing_legacy_ids)
    allocated_designations = list(existing_designations)
    designation_by_purpose: dict[str, str] = {}
    requests: list[Request] = []

    for creation_index, item in enumerate(normalized_drafts):
        legacy_id = next_legacy_id(allocated_ids, now.date())
        allocated_ids.append(legacy_id)
        group = _text(designation_base) or designation_group(item)
        if group not in designation_by_purpose:
            designation = next_designation(group, allocated_designations)
            designation_by_purpose[group] = designation
            allocated_designations.append(designation)

        requests.append(
            Request(
                id=uuid4(),
                legacy_id=legacy_id,
                designation=designation_by_purpose[group],
                status=RequestStatus.NEW,
                version=1,
                created_at=now,
                actor=actor,
                task_type=TASK_TYPE,
                priority=derive_priority(item.procurement_deadline, now.date()),
                line_sum=calculate_line_sum(item.price_with_vat, item.quantity),
                purpose=item.purpose,
                project_reference=item.project_reference,
                delivery_point=item.delivery_point,
                name=item.name,
                item_type=item.item_type,
                category=item.category or DEFAULT_CATEGORY,
                design_article=item.design_article,
                quantity=item.quantity,
                unit=item.unit,
                link=item.link,
                quality_document=item.quality_document,
                procurement_deadline=item.procurement_deadline,
                planned_date=item.planned_date,
                price=item.price,
                price_with_vat=item.price_with_vat,
                comment=item.comment,
                creation_key=creation_key,
                creation_index=creation_index,
                creation_fingerprint=creation_fingerprint,
            )
        )
    return requests


def designation_group(item: RequestDraft) -> str:
    """RQ-15 (21.12.2026): a customer project's requests are numbered by the project («614К.1.001»), as an import from
    its calculation is, not all together as «Коммерческий проект.001»; every other purpose by itself."""
    if item.purpose == COMMERCIAL_PURPOSE and _text(item.project_reference):
        return _text(item.project_reference)
    return item.purpose


def build_procurement_requested_snapshot(
    request: Request,
    *,
    today: date,
) -> ProcurementRequestedSnapshot:
    if request.status is not RequestStatus.IN_WORK:
        raise ValidationError('Перенос возможен только после перехода заявки в статус «В работе»')
    return ProcurementRequestedSnapshot(
        source_request_id=request.id,
        legacy_id=request.legacy_id,
        idempotency_key=f"request:{request.id}:procurement:v{request.version}",
        request_date=request.created_at.date(),
        initiator=request.actor.name,
        initiator_id=request.actor.id,
        department=request.actor.department,
        task_type=request.task_type,
        designation=request.designation,
        project_reference=request.project_reference,
        priority=derive_priority(request.procurement_deadline, today),
        delivery_point=request.delivery_point,
        planned_date=request.planned_date,
        link=request.link,
        item_type=request.item_type,
        design_article=request.design_article,
        category=request.category,
        calculated_name=request.name,
        calculated_quantity=request.quantity,
        calculated_unit=request.unit,
        quality_document=request.quality_document,
        calculated_price=request.price,
        calculated_price_with_vat=request.price_with_vat,
        calculated_sum=request.line_sum,
        buyer=request.procurement_actor,
    )


# ── Импорт позиций из расчёта (Imports.gs, Schema.gs `parseZpk_`) ──────────────────────────────

ZPK_UNIT_BY_TYPE = {
    "Кабель": "м", "Провод": "м", "ТУТ": "м", "ТТК": "м", "Шлейф": "м",
    "Оплётка": "м", "Оплетка": "м", "Лента": "м",
}


@dataclass(frozen=True)
class CalcItem:
    """One ЗКП row as read from the calculation, before the employee fills the dialog."""

    item_type: str
    name: str
    quantity: str
    price: str
    price_with_vat: str
    link: str
    country: str
    unit: str
    source_row: int | None = None  # Physical sheet row, not an identity across source revisions.
    source_unit: str = ""  # Explicit source cell, preserved verbatim for provenance.


@dataclass(frozen=True)
class CalcImportItem:
    item_type: str
    name: str
    quantity: Decimal
    unit: str | None
    quality_document: str | None
    planned_date: date | None
    category: str | None = None
    link: str | None = None
    price: Decimal | None = None
    price_with_vat: Decimal | None = None


@dataclass(frozen=True)
class CalcImport:
    project: str
    purpose: str
    delivery_point: str | None
    procurement_deadline: date | None
    items: Sequence[CalcImportItem]


def _norm_header(value: object) -> str:
    return re.sub(r"\s+", " ", str(value)).strip().lower()


def _find_col(header: Sequence[object], needle: str) -> int:
    """`findCol_`: first column whose normalized header contains ``needle``."""
    key = _norm_header(needle)
    for index, value in enumerate(header):
        if key in _norm_header(value):
            return index
    return -1


def normalize_unit(unit: str | None) -> str:
    """Normalize spelling only; packs, rolls and lengths are never converted."""
    value = _text(unit).casefold().rstrip(".")
    return {"м": "м", "m": "м", "метр": "м", "метры": "м", "шт": "шт", "штука": "шт"}.get(value, value)


def unit_for_type(
    item_type: str | None, name: str = "", *, unit: str | None = None, reference_unit: str | None = None,
) -> str:
    """Explicit consumption/reference units win; infer metres only for identifiable materials."""
    explicit = normalize_unit(unit) or normalize_unit(reference_unit)
    if explicit:
        return explicit
    kind = _text(item_type).casefold()
    known = next((value for key, value in ZPK_UNIT_BY_TYPE.items() if key.casefold() == kind), None)
    if known:
        return known
    if re.search(r"(?:^|\W)(?:ттк|тут|опл[её]тка|лента)(?:\W|$)|(?:^|\W)XS[-–‑ ]\d+(?:\W|$)", name, re.I):
        return "м"
    return "шт"


CALC_ZPK_SHEET = "ЗКП"  # CONFIG.ZPK_SHEET — позиции расчёта
CALC_PROJECT_SHEET = "ЗКЗ"  # CONFIG.PROJECT_SHEET — лист с номером проекта
CALC_PROJECT_CELL = "B2"  # CONFIG.PROJECT_CELL — A2 «Название проекта», B2 — номер
CALC_MAX_COLUMNS = 20  # extractFromCalc: Math.min(20, sheet.getLastColumn())


def spreadsheet_id_from_url(url: str | None) -> str:
    """`spreadsheetIdFromUrl_`: the id after ``/d/`` of a Google Sheets link, '' when there is none."""
    match = re.search(r"/d/([a-zA-Z0-9\-_]+)", str(url or ""))
    return match.group(1) if match else ""


def calc_project(project_cell: str | None, title: str | None) -> str:
    """`extractFromCalc`: ЗКЗ!B2 is the project number; empty → the file name without «Расчёт»."""
    return _text(project_cell) or project_from_title(title)


def project_from_title(title: str | None) -> str:
    """`projectFromTitle_`: the calculation file name without the word «Расчёт»."""
    return re.sub(r"\s*расч[ёе]т\s*", " ", str(title or ""), flags=re.IGNORECASE).strip()


def parse_calc_number(value: object) -> Decimal | None:
    """`icrNum_`: spaces (incl. NBSP thousands separators) dropped, decimal comma allowed."""
    text = re.sub(r"\s", "", str(value if value is not None else "")).replace(",", ".", 1)
    match = re.match(r"^[+-]?(\d+(\.\d*)?|\.\d+)", text)
    if not match:
        return None
    return Decimal(match.group(0))


def parse_zpk(grid: Sequence[Sequence[object]]) -> list[CalcItem]:
    """`parseZpk_`: the header row has «Обозначение» and «Без НДС»; rows with an empty Обозначение are skipped."""
    header_row = next(
        (
            index
            for index, row in enumerate(grid)
            if _find_col(row, "Обозначение") >= 0 and _find_col(row, "Без НДС") >= 0
        ),
        -1,
    )
    if header_row < 0:
        return []
    head = grid[header_row]
    columns = {
        "type": _find_col(head, "Тип"),
        "name": _find_col(head, "Обозначение"),
        "qty": _find_col(head, "На проект"),
        "net": _find_col(head, "Без НДС"),
        "vat": _find_col(head, "С НДС"),
        "link": _find_col(head, "Ссылка"),
        "country": _find_col(head, "Место поставки"),
        "unit": next((index for index, value in enumerate(head)
                      if re.sub(r"[\s.]", "", str(value).casefold())
                      in {"едизм", "единицаизмерения", "едизмерения", "ед"}), -1),
    }

    def cell(row: Sequence[object], key: str) -> str:
        index = columns[key]
        if index < 0 or index >= len(row):
            return ""
        return str(row[index] if row[index] is not None else "")

    items: list[CalcItem] = []
    for source_row, row in enumerate(grid[header_row + 1 :], start=header_row + 2):
        name = cell(row, "name").strip()
        if not name:
            continue
        item_type = cell(row, "type")
        items.append(
            CalcItem(
                item_type=item_type,
                name=name,
                quantity=cell(row, "qty"),
                price=cell(row, "net"),
                price_with_vat=cell(row, "vat"),
                link=cell(row, "link"),
                country=cell(row, "country"),
                unit=unit_for_type(item_type, name, unit=cell(row, "unit")),
                source_row=source_row,
                source_unit=cell(row, "unit"),
            )
        )
    return items


def build_import_drafts(payload: CalcImport, directory_purposes: Sequence[str] | None = None) -> list[RequestDraft]:
    """`importRequests_` gates, in its order and wording; nothing is created when one fails.

    One deadline for the whole batch (so one priority), the point is mandatory for «Закупка»,
    every position needs its unit, quality document and planned date. АРТИКУЛ КД = Обозначение.
    """
    items = list(payload.items)
    if not items:
        raise ValidationError("Нет позиций для импорта")
    if payload.procurement_deadline is None:
        raise ValidationError("Не указан дедлайн — заявки не создаются")
    if not _text(payload.delivery_point):
        raise ValidationError("Не выбрана точка отгрузки — заявки не создаются")
    for item in items:
        if not _text(item.unit):
            raise ValidationError(f"Не заполнена Ед.изм: {item.name}")
        if not _text(item.quality_document):
            raise ValidationError(f"Не выбран Документ по качеству (Да/Нет): {item.name}")
        if item.planned_date is None:
            raise ValidationError(f"Не указана план. дата поступления: {item.name}")

    # SUPPLYMAP's import never writes № ПРОЕКТА and never fails on the project (Imports.gs:72-79),
    # so a calc project outside the RQ-4 format stays only in НАЗНАЧЕНИЕ instead of blocking the batch.
    project = _text(payload.project)
    project_reference = project if project_reference_valid(project) else None
    # RQ-07 (21.12.2026): the purposes are checked as the manual form checks them; a customer project's calculation
    # always buys for «Коммерческий проект», whatever the batch's purpose said.
    purpose = payload.purpose
    if directory_purposes is not None and _commercial_reference(project):
        purpose = COMMERCIAL_PURPOSE
    drafts: list[RequestDraft] = []
    for item in items:
        draft = RequestDraft(
            purpose=purpose,
            delivery_point=_text(payload.delivery_point),
            name=item.name,
            item_type=item.item_type,
            quantity=item.quantity,
            unit=_text(item.unit),
            quality_document=_text(item.quality_document),
            procurement_deadline=payload.procurement_deadline,
            planned_date=item.planned_date,
            project_reference=project_reference,
            category=_text(item.category) or DEFAULT_CATEGORY,
            design_article=item.name,
            link=item.link,
            price=item.price,
            price_with_vat=item.price_with_vat,
        )
        try:
            drafts.append(validate_draft(draft, None, directory_purposes))
        except ValidationError as error:
            raise ValidationError(f"{error}: {_text(item.name)}") from error
    return drafts
