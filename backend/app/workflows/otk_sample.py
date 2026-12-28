"""Выборочный контроль ОТК задания (владелец 03.12.2026: «заказ на 500 шт., если нас не просили делать проверку каждого
и не было предъявленных требований, мы будем опционально делать проверку выборочно одной шт из всех или из 50, как я
решу в генераторе, или вообще проверки не будет; и соответственно на основе этого выдавать паспорт на партию»).

Партия — одно производственное задание (ПЗ). Настройка — в ЭТК («Контроль ОТК» генератора, `build_config.otkControl`,
`etk_builder.otk_control`): каждое изделие (по умолчанию), 1 шт. на партию, 1 из N, без проверки. Здесь — состояние
контроля задания для экранов и стенда ВАЦ (`OtkState`: режим, образцы, сплошной контроль после негодного образца) и
приёмка по выборке с чек-листом ЭТК изделия (`accept_covered`; правило — `production/qc_items.accept_by_sample`).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from contextvars import ContextVar
from datetime import datetime
from enum import Enum
from typing import Any
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError

from app.modules.production.qc_items import (
    NO_VSWR,
    NOT_ESCALATED,
    SAMPLE_MODES,
    AcceptBySampleCommand,
    Escalation,
    VswrMissing,
    VswrRule,
    accept_by_sample,
    conceded,
    covering_sample,
    defect_class_refusal,
    full_box_closing,
    item_witness,
    task_escalation,
    vswr_witnesses,
)
from app.modules.production.domain import ProductionValidationError
from app.modules.production.traceability import SerialStatus, SerialUnit
from app.modules.techcards.etk_builder import (
    VSWR_SAMPLE_EVERY,
    measure_in_sample,
    otk_control,
    otk_control_text,
    otk_in_sample,
    vswr_required,
)
from app.shared.identity import Actor

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class OtkState:
    """«Контроль ОТК» задания по его ЭТК и сплошной контроль, выведенный из попыток ОТК и замеров."""
    control: Mapping[str, Any]
    escalation: Escalation = NOT_ESCALATED

    @property
    def mode(self) -> str:
        return str(self.control.get("mode") or "all")

    @property
    def every(self) -> int | None:
        return self.control.get("every")

    @property
    def sampled(self) -> bool:
        """Режим с выборкой или без проверки: паспорт на партию, приёмка по выборке."""
        return self.mode in SAMPLE_MODES

    @property
    def escalated(self) -> bool:
        return self.escalation.escalated

    def in_sample(self, position: int) -> bool:
        """Изделие проверяет ОТК само: образец выборки, «каждое изделие» или задание на сплошном контроле."""
        return self.escalated or otk_in_sample(self.control, position)

    def measured(self, vswr_control: Mapping[str, Any] | None, position: int) -> bool:
        """Мерить ли изделие на ВАЦ: «Контроль КСВН» и «Контроль ОТК» (или сплошной контроль)."""
        return measure_in_sample(vswr_control, self.control, position, self.escalated)

    def sample_of(self, position: int) -> int | None:
        """Позиция образца, покрывающего изделие; само — образец или без проверки — None."""
        if not self.sampled or self.mode == "none":
            return None
        sample = covering_sample(self.mode, self.every, position)
        return sample if sample != position else None

    @property
    def text(self) -> str:
        """«выборочно 1 из 50» / «1 шт. на партию» / «без проверки» / «каждое изделие»."""
        return otk_control_text(self.control) or "каждое изделие"

    @property
    def board_text(self) -> str:
        """Подпись группы доски ОТК: «ОТК 1 из 50», «ОТК 1 шт. на партию», «ОТК без проверки»; сплошной контроль —
        «сплошной — выборка не прошла»; каждое изделие — пусто."""
        if not self.sampled:
            return ""
        if self.escalated:
            return "сплошной — выборка не прошла"
        return {"sample": f"ОТК 1 из {self.every}", "batch": "ОТК 1 шт. на партию"}.get(self.mode, "ОТК без проверки")

    def as_json(self) -> dict[str, Any]:
        return {"mode": self.mode, "every": self.every, "text": self.text, "escalated": self.escalated,
                "escalation_reason": self.escalation.reason}


def coax_vswr_control(document: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """«Контроль КСВН» ЭТК коаксиальной сборки (сборка в `build_config.coax` или норма КСВН ЭТК); иначе None."""
    from .coax_vswr_api import NORM_KEY, coax_config, etk_control

    document = document if isinstance(document, Mapping) else {}
    norm = document.get(NORM_KEY) if isinstance(document.get(NORM_KEY), Mapping) else {}
    return etk_control(document, norm) if coax_config(document) is not None or norm else None


def vswr_requirement(vswr: Mapping[str, Any] | None,
                     document: Mapping[str, Any] | None) -> Callable[[SerialUnit], bool] | None:
    """Требует ли ЭТК замер КСВН изделия до паспорта (`etk_builder.vswr_required`); не коаксиальная сборка — None."""
    if vswr is None:
        return None
    control = otk_control(document)
    return lambda serial: vswr_required(vswr, control, serial.position)


def _witness(vswr: Mapping[str, Any], otk: OtkState) -> Callable[[SerialUnit], int | None]:
    """Позиция свидетеля КСВН изделия по ЭТК: само изделие, если стенд его меряет (`OtkState.measured`: «Контроль КСВН»
    и «Контроль ОТК», на сплошном контроле — каждое изделие выборки КСВН); иначе образец ОТК (1 шт. на партию / 1 из N),
    если его меряют; иначе первое изделие его группы «Контроль КСВН 1 из N», если его меряют; иначе None."""
    def witness(serial: SerialUnit) -> int | None:
        position = serial.position
        if otk.measured(vswr, position):
            return position
        sample = otk.sample_of(position)
        if sample is not None and otk.measured(vswr, sample):
            return sample
        if vswr.get("mode") == "sample":
            first = position - ((position - 1) % int(vswr.get("every") or VSWR_SAMPLE_EVERY))
            if first != position and otk.measured(vswr, first):
                return first
        return None

    return witness


def vswr_rule(vswr: Mapping[str, Any] | None, otk: OtkState) -> VswrRule:
    """Свидетель КСВН задания для правила `qc_items.witness_of` (одно для приёмки и паспорта): `witness` — с учётом
    сплошного контроля задания (приёмка), `planned` — по плану ЭТК (паспорт, закрытие коробок). `vswr` — «Контроль
    КСВН» коаксиальной сборки; None (не коаксиальная, «не проверять», 708К.) — КСВН не требуется."""
    if vswr is None or vswr.get("mode") == "none":
        return NO_VSWR

    def refresh(uow, task_id: UUID) -> VswrRule:
        """Сплошной контроль — по попыткам и замерам, прочитанным под замком задания (ревью #1289, п. 7)."""
        control = otk.control
        escalated = (task_escalation(uow, task_id, control["mode"], control.get("every"))
                     if otk.mode in SAMPLE_MODES else NOT_ESCALATED)
        return VswrRule(witness=_witness(vswr, OtkState(control, escalated)), planned=_witness(vswr, OtkState(control)))

    return VswrRule(witness=_witness(vswr, otk), planned=_witness(vswr, OtkState(otk.control)), refresh=refresh)


def document_vswr_rule(document: Mapping[str, Any] | None, otk: OtkState | None = None) -> VswrRule:
    """`vswr_rule` по документу ЭТК (без сплошного контроля, если `otk` не задан)."""
    return vswr_rule(coax_vswr_control(document), otk or OtkState(otk_control(document)))


# ЭТК задания не нашлась: замер, которого она могла бы требовать, не проверить — каждое изделие мерится само.
MEASURE_OWN = VswrRule(witness=lambda serial: serial.position, planned=lambda serial: serial.position)


def _no_card_rule(measured: Callable[[], bool] | bool) -> VswrRule:
    """Карточки ЭТК нет (случай (г), правило до решения владельца прежнее): у задания уже есть замер КСВН (сборка явно
    коаксиальная) — каждое изделие мерится само (`MEASURE_OWN`); замеров нет — замер не требуется (жгут без ЭТК)."""
    return MEASURE_OWN if (measured() if callable(measured) else measured) else NO_VSWR


def etk_vswr_rule(document: Mapping[str, Any] | None, etk: Mapping[str, Any], measured: Callable[[], bool] | bool,
                  otk: OtkState | None = None) -> VswrRule:
    """Правило замера КСВН по уже прочитанной ЭТК (`read_task_etk` — там же «не прочитана»): карточка есть — по её
    документу (`document_vswr_rule`), карточки нет — `_no_card_rule`."""
    if etk.get("techcard_id"):
        return document_vswr_rule(document, otk)
    return _no_card_rule(measured)


# --- Что ЭТК задания говорит о замере КСВН: одно место для всех (QC-ETK-UNREAD, координатор 21.12.2026) ---------------
#
# Владелец: паспорта нет без годного замера там, где ЭТК его требует. «ЭТК не прочиталась» — не «КСВН не требуется»:
# такое изделие паспорт не получает и ОТК его не принимает, пока ЭТК не прочитается (уже выданные паспорта и записи
# журнала не трогаются — правило вперёд).


class EtkCase(str, Enum):
    """Четыре ответа `read_task_etk` (значение — код причины для экранов и счёта)."""
    VSWR = "ETK_VSWR"          # (а) ЭТК прочитана и требует замер КСВН
    NO_VSWR = "ETK_NO_VSWR"    # (б) ЭТК прочитана, КСВН не требуется: жгут, «Контроль КСВН: не проверять» (708К.)
    UNREAD = "ETK_UNREAD"      # (в) ЭТК задания есть, но не прочитана: изделие ждёт, паспорта нет
    NO_CARD = "ETK_NO_CARD"    # (г) карточки ЭТК у задания нет вовсе — правило прежнее (`_no_card_rule`), решает владелец


ETK_UNREAD = EtkCase.UNREAD.value   # код причины «ждёт» (реестр `passport_reason`, вкладка «Паспорта»)
ETK_UNREAD_TEXT = "ЭТК задания не прочитана — паспорт не выпускается; откройте техкарту задания и проверьте её"
ETK_UNREAD_REFUSAL = ("ЭТК задания не прочитана — ОТК не принимает изделия и новый паспорт не выпускается, пока техкарта "
                      "задания не откроется; брак и доработку записать можно")
VSWR_GAP = "VSWR"   # код причины «ждёт»: нет годного замера КСВН, которого требует ЭТК


class HeldReason(str):
    """Почему паспорт изделия ждёт: текст для экрана (сама строка) и стабильный код (`code`: `ETK_UNREAD` | `VSWR`)."""
    code: str

    def __new__(cls, text: str, code: str) -> "HeldReason":
        made = super().__new__(cls, text)
        made.code = code
        return made


UNREAD_REASON = HeldReason(ETK_UNREAD_TEXT, ETK_UNREAD)


def reason_code(reason: str | None) -> str:
    """Код причины «ждёт» (`HeldReason.code`); простая строка — пробел свидетеля КСВН (`VSWR`); нет причины — ""."""
    if reason is None:
        return ""
    return getattr(reason, "code", VSWR_GAP)


class EtkUnread(VswrMissing):
    """Приёмка коробки ОТК по заданию, чью ЭТК не прочитать (`EtkCase.UNREAD`): 409 с понятным текстом там же, где
    отказ «нет годного замера КСВН»."""


# Документ ЭТК — словарь, но его разбор правилом КСВН упал (форма не та): «не прочитана», причина — в журнал. Только
# вокруг разбора документа; ошибки базы (`OperationalError` и др.) и программы в остальном коде падают ошибкой запроса
# (5xx; сообщение воркера повторяется), а не «ЭТК не прочитана».
PARSE_ERRORS: tuple[type[BaseException], ...] = (TypeError, ValueError, AttributeError, KeyError)

# Правила нет: принять ничего нельзя (отказ с текстом), брак/доработка/списание записываются (`VswrRule.refusal`).
UNREAD_RULE = VswrRule(refusal=ETK_UNREAD_REFUSAL)


@dataclass(frozen=True)
class TaskEtk:
    """ЭТК задания глазами ОТК: случай (`EtkCase`), документ, ссылка и текущая ревизия (как у `_task_etk`), почему не
    прочитана (`cause`, для журнала)."""
    case: EtkCase
    document: dict[str, Any]
    etk: dict[str, Any]
    current: dict[str, Any] | None = None
    cause: str = ""
    kind: str = ""   # (в): вид причины для экрана — `UNPARSED` / `NO_OPERATIONS` / `NO_LAUNCH_CARD`

    @property
    def unread(self) -> bool:
        return self.case is EtkCase.UNREAD

    @property
    def code(self) -> str:
        return self.case.value

    def rule(self, measured: Callable[[], bool] | bool, otk: OtkState | None = None) -> VswrRule:
        """Правило свидетеля КСВН (`vswr_rule`): (а)/(б) — по документу ЭТК, (г) — `_no_card_rule`; (в) — `UNREAD_RULE`:
        принять нельзя ничего, брак записывается."""
        if self.case is EtkCase.UNREAD:
            return UNREAD_RULE
        if self.case is EtkCase.NO_CARD:
            return _no_card_rule(measured)
        return document_vswr_rule(self.document, otk)


def read_task_etk(techcards_factory: Callable[[], Any] | None, task, reader: Callable[..., Any] | None = None) -> TaskEtk:
    """Прочитать ЭТК задания (`coax_vswr_api._task_etk`) и сказать, что она требует (`EtkCase`). Не прочитана (в):
    документ не словарь (`EtkUnreadable`), карточка, с которой задание запущено, не находится, в документе нет операций,
    разбор документа правилом КСВН упал (`PARSE_ERRORS`). Ошибка базы — не (в): она падает ошибкой запроса. Без
    подключённых техкарт (`techcards_factory` None — только тестовые и частичные сборки приложения) — как (г). Причина
    пишется в журнал один раз на чтение. `reader` — `_task_etk` модуля вызывающего (по умолчанию `coax_vswr_api`)."""
    from . import coax_vswr_api

    try:
        document, etk, current = (reader or coax_vswr_api._task_etk)(techcards_factory, task)
    except coax_vswr_api.EtkUnreadable as error:
        return _unread(task, f"{type(error).__name__}: {error}", kind=UNPARSED, error=error)
    if techcards_factory is None:
        return TaskEtk(EtkCase.NO_CARD, document, etk, current, "техкарты не подключены")
    if not etk.get("techcard_id"):
        if getattr(task, "techcard_id", None):
            return _unread(task, f"карточка ЭТК {task.techcard_id}, с которой запущено задание, не найдена", kind=NO_LAUNCH_CARD)
        return TaskEtk(EtkCase.NO_CARD, document, etk, current)
    operations = document.get("operations")
    if not isinstance(operations, list) or not any(isinstance(item, Mapping) for item in operations):
        return _unread(task, f"в документе ЭТК {etk.get('item_index')} (ревизия {etk.get('revision')}) нет операций", etk,
                       kind=NO_OPERATIONS)
    try:
        rule = document_vswr_rule(document)
        rule.planned(_FIRST)   # разбор ленивый: первое изделие проверяет форму «Контроля КСВН» и «Контроля ОТК»
    except PARSE_ERRORS as error:
        return _unread(task, f"документ ЭТК {etk.get('item_index')} не разобран — {type(error).__name__}: {error}", etk,
                       kind=UNPARSED, error=error)
    return TaskEtk(EtkCase.NO_VSWR if rule is NO_VSWR else EtkCase.VSWR, document, etk, current)


class _First:
    position = 1


_FIRST = _First()


# Вид причины «ЭТК не прочитана» — для администратора на экране (шапка КБ, доска ОТК); подробность — в журнале.
UNPARSED = "документ не разбирается"
NO_OPERATIONS = "в документе нет операций"
NO_LAUNCH_CARD = "карта запуска не найдена"


# Проверка коробок (`qc_box_sweep`) читает одну и ту же ЭТК каждые несколько минут и говорит о непрочитанной сама, раз в сутки.
_quiet: ContextVar[bool] = ContextVar("otk_etk_quiet", default=False)


def read_task_etk_quietly(techcards_factory: Callable[[], Any] | None, task) -> TaskEtk:
    """`read_task_etk` без строки в журнал о непрочитанной ЭТК."""
    token = _quiet.set(True)
    try:
        return read_task_etk(techcards_factory, task)
    finally:
        _quiet.reset(token)


def _unread(task, cause: str, etk: Mapping[str, Any] | None = None, *, kind: str,
            error: BaseException | None = None) -> TaskEtk:
    log.log(logging.DEBUG if _quiet.get() else logging.WARNING, "ОТК: ЭТК задания %s (%s %s) не прочитана — %s; паспорт не выпускается",
                getattr(task, "number", None) or getattr(task, "id", ""), getattr(task, "project", ""),
                getattr(task, "item", ""), cause, exc_info=error)
    empty = {"techcard_id": None, "item_index": "", "product_name": "", "revision": None, "current_revision": None,
             "fallback": None}
    return TaskEtk(EtkCase.UNREAD, {}, {**empty, **(etk or {})}, None, cause, kind)


PROGRAM_ERROR = "ошибка программы"


def contained(read: Callable[[], Any], task, logged: dict, fallback: Callable[[TaskEtk], Any] | None = None):
    """Чтение ЭТК одного задания внутри страницы многих заданий (реестр, карточка КБ, доска ОТК): ошибка программы — это
    задание «ЭТК не прочитана» с видом `PROGRAM_ERROR` (страница отвечает, остальные задания как обычно), в журнал —
    `log.exception` один раз на запрос (`logged`); ошибка базы и сессии (`SQLAlchemyError`: `DBAPIError`,
    `PendingRollbackError`, `InvalidRequestError`…) падает ошибкой запроса. `fallback(etk)` —
    что вернуть вместо прочитанного (по умолчанию сам `TaskEtk`)."""
    try:
        return read()
    except SQLAlchemyError:
        raise
    except Exception as error:  # noqa: BLE001 — одно задание не роняет страницу; база — выше
        if not logged.get("done"):
            logged["done"] = True
            log.exception("ОТК: ЭТК задания %s не разобрана — ошибка программы; задание показано «ЭТК не прочитана»",
                          getattr(task, "number", None) or getattr(task, "id", ""))
        empty = {"techcard_id": None, "item_index": "", "product_name": "", "revision": None, "current_revision": None,
                 "fallback": None}
        broken = TaskEtk(EtkCase.UNREAD, {}, empty, None, f"{type(error).__name__}: {error}", PROGRAM_ERROR)
        return fallback(broken) if fallback is not None else broken


def etk_unread(context: Mapping[str, Any]) -> bool:
    """ЭТК задания в контексте `build_plan` не прочитана (`EtkCase.UNREAD`)."""
    read = context.get("etk_read")
    return read is not None and read.unread


def context_vswr_rule(context: Mapping[str, Any]) -> VswrRule:
    """`vswr_rule` по контексту `qc_plan_api.build_plan` (контроль КСВН, состояние ОТК задания); ЭТК не прочитана —
    `UNREAD_RULE` (принять нельзя, брак записывается); без карточки ЭТК — `_no_card_rule`."""
    read: TaskEtk | None = context.get("etk_read")
    if read is not None and read.case in (EtkCase.UNREAD, EtkCase.NO_CARD):
        return read.rule(context.get("measured") or False)
    etk = context.get("etk")
    if etk is not None and not etk.get("techcard_id"):
        return etk_vswr_rule(None, etk, context.get("measured") or False)
    return vswr_rule(context.get("control") if context["coax"] else None, context["otk"])


def late_vswr_gap(document: Mapping[str, Any] | None, etk: Mapping[str, Any] | None = None, *,
                  read: "TaskEtk | None" = None) -> Callable[[Any, SerialUnit, Any], str | None]:
    """Для `vswr.RecordVswrCommand.vswr_gap` — поздний замер изделия, уже принятого ОТК (ревью #1289, п. 2, 6): можно,
    только если годного замера, которого требует ЭТК, нет и СВОЕГО замера у изделия нет (непокрыто — нет замера или
    образец группы не годен) → текст пробела. Свой замер есть и не годен — решение ОТК принято по нему: отказ с причиной.
    Принятое «как есть» — ещё и класс дефектов (`defect_class_refusal`, СТО-001 п. 5.3.7): старое «как есть» по
    критическому или значительному дефекту поздним замером паспорт не получает. Покрыто — None (после решения не мерят).
    `etk` — ссылка на ЭТК (`_task_etk`): правило замера то же, что у окна и реестра (`etk_vswr_rule`), в том числе без карточки
    ЭТК, но с замерами задания — иначе изделие, принятое без замера, ждало бы замера, который нельзя записать. `read` —
    ЭТК из `read_task_etk` (одно правило со всеми): не прочитана — замер записывается как факт (причина — «ЭТК не
    прочитана»), паспорта и приёмки по нему всё равно нет, пока ЭТК не прочитается."""

    def gap(uow, serial: SerialUnit, review) -> str | None:
        if read is not None and read.unread:
            return ETK_UNREAD_TEXT
        measured = lambda: bool(list(uow.vswr.outcomes(task_id=serial.task_id)))  # noqa: E731
        planned = (read.rule(measured) if read is not None else document_vswr_rule(document) if etk is None
                   else etk_vswr_rule(document, etk, measured)).planned
        found = item_witness(uow, serial, review, planned)
        if found is None or found.passes:
            return None
        if found.own and found.outcome is not None:
            raise ProductionValidationError(
                f"Поздний замер не записывается: у изделия свой замер — {found.gap}; решение ОТК принято по нему")
        if conceded(review):
            refusal = defect_class_refusal(review.defect_number or "брак",
                                           uow.qc_reviews.defects([review.id]).get(review.id, ()))
            if refusal:
                raise ProductionValidationError(f"Поздний замер не записывается: {refusal}")
        return found.gap

    return gap


def otk_state_in(uow, task_id: UUID, document: Mapping[str, Any] | None) -> OtkState:
    """Состояние в открытой транзакции производства."""
    control = otk_control(document)
    if control["mode"] not in SAMPLE_MODES:
        return OtkState(control)
    return OtkState(control, task_escalation(uow, task_id, control["mode"], control.get("every")))


def otk_state(uow_factory: Callable[[], Any], task, document: Mapping[str, Any] | None) -> OtkState:
    control = otk_control(document)
    if control["mode"] not in SAMPLE_MODES:
        return OtkState(control)
    with uow_factory() as uow:
        return otk_state_in(uow, task.id, document)


def accept_covered(task, actor: Actor, now: datetime, factory, techcards, refs, *, expected_version: int | None = None,
                   strict: bool = False) -> list[UUID]:
    """Принять по выборке всё, что сейчас покрыто годным образцом (или всё сданное — «без проверки»), с чек-листом ЭТК
    каждого изделия. Без выборки в ЭТК — ничего ([]). `strict` — кнопка ОТК: нечего принять — отказ с причиной; изделие,
    которому ЭТК велит замер КСВН, без годного замера не принимается (`strict` — отказ `VswrMissing`, 409)."""
    from .qc_items_api import _checklist
    from .qc_plan_api import build_plan

    plan, context = build_plan(task, now, factory, techcards, refs)
    state: OtkState = context["otk"]
    if etk_unread(context) and not strict:   # ЭТК не прочитана: тихо ничего (кнопка — `EtkUnread`, 409)
        return []
    if not state.sampled and not strict:
        return []
    return accept_by_sample(AcceptBySampleCommand(
        task_id=task.id, mode=state.mode, every=state.every,
        checklist_of=lambda serial: _checklist(plan, context, serial), etk_revision=plan["etk"]["revision"],
        actor=actor, now=now, expected_version=expected_version, strict=strict, vswr=context_vswr_rule(context)),
        factory())


MEASURE_THEN_ACCEPT = "сначала замер на стенде ВАЦ, затем приёмка коробки (паспорт без замера не выдаётся)"
# «Как есть» по браку коробки: изделие «Брак» в коробке или «На доработке», замер ему сервер не запишет
# (`vswr._measurable`) — совет «сначала замер» был бы тупиком. Замер ему делают, пока оно ждёт ОТК после доработки.
MEASURE_AFTER_REWORK = ("пока изделие в браке коробки или на доработке, замер не записать. Путь: «Доработка» → «Сдать после "
                        "доработки» → замер на стенде ВАЦ → приёмка коробки ОТК (паспорт без замера не выдаётся)")


def etk_rule(read: TaskEtk, uow, task) -> VswrRule:
    """Правило замера КСВН задания для закрытия коробок — по прочитанной ЭТК, по плану (`VswrRule.planned`)."""
    return read.rule(lambda: bool(list(uow.vswr.outcomes(task_id=task.id))))


def full_box_closer(techcards_factory) -> Callable[[Any, Any], Callable[[datetime, str], object] | None]:
    """`execution.BoxCloser`: место в очереди ОТК появляется — коробки, чьи изделия уже решены, закрываются
    (`qc_items.full_box_closing`). ЭТК читается, только когда такие изделия есть; не прочитана — принятое в коробку не идёт."""
    def prepare(uow, task) -> Callable[[datetime, str], object] | None:
        return full_box_closing(uow, task, lambda: etk_rule(read_task_etk(techcards_factory, task), uow, task))

    return prepare


def etk_unread_why(techcards_factory) -> Callable[[Any], str]:
    """`execution.EtkUnread`: вид причины, по которой ЭТК задания не прочиталась; "" — прочиталась."""
    return lambda task: read.kind if (read := read_task_etk(techcards_factory, task)).unread else ""


CLOSED_BY_MEASUREMENT = "закрыта замером КСВН"


def close_measured_boxes(uow_factory, techcards_factory, task_id: UUID, now: datetime) -> int:
    """Записан годный замер — у принятых раньше изделий задания он мог быть последним, чего не хватало: полные коробки закрываются
    сейчас. Своей транзакцией и только из воркера: запись замера держит строку задания, а здесь первым берётся замок ПРОЕКТА
    (`production.lock`), потом строка. Нет решённых изделий без закрытой коробки — без замков. Повтор ничего не меняет."""
    with uow_factory() as uow:
        if not uow.qc_reviews.items_in_progress(task_id):
            return 0
        uow.production.lock(task_id)
        close = full_box_closer(techcards_factory)(uow, uow.production.get(task_id))
        if close is None:
            return 0
        closed = close(now, CLOSED_BY_MEASUREMENT)
        uow.commit()
        return len(closed)


def box_vswr_guard(techcards_factory) -> Callable[[Any, Any, Sequence[SerialUnit]], None]:
    """Проверка приёмки коробки ОТК партией (`InspectBoxCommand.accepted_guard`, владелец через координатора
    03.12.2026): изделие без годного замера КСВН, которого требует ЭТК (свидетель `witness_of` с учётом сплошного
    контроля), коробкой не принять — `VswrMissing` (409) с номерами, ничего не принимается. ЭТК не прочитана —
    `EtkUnread` (409): коробку не принять. Та же проверка — у «как есть» по браку коробки (`qc_pieces.concede_pieces`)."""

    def guard(uow, task, serials: Sequence[SerialUnit]) -> None:
        if not serials:
            return
        read = read_task_etk(techcards_factory, task)
        if read.unread:
            raise EtkUnread(ETK_UNREAD_REFUSAL)
        rule = read.rule(lambda: bool(list(uow.vswr.outcomes(task_id=task.id))),
                         otk_state_in(uow, task.id, read.document))
        reviews = getattr(uow, "qc_reviews", None)
        task_reviews = list(reviews.for_task(task.id)) if reviews is not None else []
        everyone = list(uow.serials.list_for_task(task.id))
        witnesses = vswr_witnesses(everyone, task_reviews, uow.vswr.outcomes(task_id=task.id), rule.witness)
        missing = [serial for serial in serials if (found := witnesses.get(serial.id)) is not None and not found.passes]
        if missing:
            raise VswrMissing("ЭТК требует замер КСВН, годного нет: " + "; ".join(
                f"{serial.factory_number or f'№ {serial.position}'} — {witnesses[serial.id].gap}" for serial in missing[:5])
                + (f" и ещё {len(missing) - 5}" if len(missing) > 5 else "")
                + " — " + (MEASURE_AFTER_REWORK if any(serial.status in (SerialStatus.DEFECT, SerialStatus.REWORK)
                                                       for serial in missing) else MEASURE_THEN_ACCEPT))

    return guard
