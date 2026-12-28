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

import re
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Any, Callable, Collection, Mapping, Protocol, Sequence
from uuid import UUID, uuid4

from app.shared.clock import SHOP_TZ
from app.shared.events import AuditEvent
from app.shared.identity import Actor

from .application import ConcurrentProductionUpdate
from .domain import ProductionTask, ProductionValidationError
from .qc_pieces import piece_refusal
from .quality import InspectBoxCommand, inspect_box_in_transaction
from .resource_claims import ResourceConflict
from .traceability import (
    DefectDisposition,
    InstrumentKind,
    ProductionBox,
    QcDecision,
    SerialStatus,
    SerialUnit,
    factory_number_key,
)
from .vswr import AFTER_REWORK_GAP, LossVerdict, VswrMeasurement, VswrVerdict, awaits_confirmation, valid_now


class ReviewState(str, Enum):
    OPEN = "open"
    ACCEPTED = "accepted"
    REWORK = "rework"
    REJECTED = "rejected"


STATE_NAMES = {ReviewState.OPEN: "Ждёт ОТК", ReviewState.ACCEPTED: "Годен", ReviewState.REWORK: "На доработке",
               ReviewState.REJECTED: "Брак"}
CHECK_KINDS = ("visual", "dimensions", "marking", "vswr", "continuity", "insulation", "passport")
# Строки, где «годно» ставится с действующим СИ (поверка не просрочена, подтверждена); «Размеры» — или с числом (`record_check`).
MEASURED_KINDS = frozenset({"dimensions", "continuity", "insulation"})
# Результат этих строк пишет не контролёр кнопкой: КСВН — из замера на ВАЦ, паспорт — при «Годен» (ОТК-3).
AUTOMATIC_KINDS = frozenset({"vswr", "passport"})
DIMENSION_REFUSAL = "Размер — положительное число, например 12,5"
_DIMENSION = re.compile(r"[0-9]{1,6}(?:[.,][0-9]{1,4})?")
_NUM = r"(?<![0-9.,])([0-9]{1,3}(?: [0-9]{3})+(?:[.,][0-9]+)?|[0-9]+(?:[.,][0-9]+)?)"
_SIGNED = r"([0-9]+(?:[.,][0-9]+)?)"
_PLUS_MINUS = re.compile(_NUM + r"\s*±\s*" + _SIGNED + r"(\s*%)?")
_PLUS_AND_MINUS = re.compile(_NUM + r"\s*\+\s*" + _SIGNED + r"\s*/\s*[-−–]\s*" + _SIGNED + r"(?![0-9,.]|\s*%)")
_FROM_TO = re.compile(r"(?<![0-9.,-])от\s+" + _SIGNED + r"\s+до\s+" + _SIGNED + r"(?:\s*мм)?\s*$")
_RANGE = re.compile(r"(?<![0-9A-Za-zА-Яа-я.,\-–−])" + _SIGNED + r"\s*[-–−]\s*" + _SIGNED + r"\s*мм\s*$")

# Знак, за которым идёт отклонение: минус — только сразу после числа (иначе это тире), «+» и «±» — всегда.
_DEVIATION = re.compile(r"(?:[+±]|[0-9]\s*[-–−])\s*$")


def dimension_value(text: Any, stored: str = "") -> str:
    """Измеренный размер, мм: положительное число с запятой или точкой; хранится как набран, только с десятичной запятой
    («1,20» остаётся «1,20», «12.50» → «12,50»): разрешение прибора — часть записи ОТК. Пусто — не записано; значение,
    которое уже записано в строке (окно шлёт его обратно с «годно»), не перепроверяется; иное — отказ."""
    raw = str(text or "").strip()
    if not raw or (stored and raw == stored.strip()):
        return raw
    if _DIMENSION.fullmatch(raw) is None or Decimal(raw.replace(",", ".")) <= 0:
        raise ProductionValidationError(DIMENSION_REFUSAL)
    return raw.replace(".", ",")


def _to_float(text: str) -> float:
    return float(text.replace(" ", "").replace(",", "."))


def tolerance_range(criterion: str) -> tuple[float, float] | None:
    """Поле допуска из критерия строки — только однозначные записи: «N ±d [мм]», «N +a/-b», «от a до b», «a – b мм» в
    конце. Всё прочее (проценты, «+0,2 -0,5», номера документов, несколько допусков, строка из нескольких пунктов) — None:
    неверный вердикт хуже отсутствующего."""
    if "; " in criterion:
        return None
    found: set[tuple[float, float]] = set()
    for match in _PLUS_MINUS.finditer(criterion):
        if match[3]:
            return None
        nominal, delta = _to_float(match[1]), _to_float(match[2])
        found.add((nominal - delta, nominal + delta))
    for match in _PLUS_AND_MINUS.finditer(criterion):
        nominal = _to_float(match[1])
        found.add((nominal - _to_float(match[3]), nominal + _to_float(match[2])))
    for pattern in (_FROM_TO, _RANGE):
        for match in pattern.finditer(criterion):
            # «10 +0,2 -0,5 мм» — отклонения от числа, а не диапазон «от 0,2 до 0,5»: годный размер стал бы «вне допуска».
            # «Высота обжима - 1,14 - 1,24 мм» — дефис отделяет название: числа перед ним нет, диапазон читается.
            if pattern is _RANGE and _DEVIATION.search(criterion[:match.start()]):
                return None
            low, high = _to_float(match[1]), _to_float(match[2])
            if low <= high:
                found.add((low, high))
    return next(iter(found)) if len(found) == 1 else None


def out_of_tolerance(check: ReviewCheck) -> bool | None:
    """Записанный размер вне допуска критерия строки; None — размера нет или допуск не разобрать."""
    if check.kind != "dimensions" or not check.value:
        return None
    limits = tolerance_range(check.criterion)
    if limits is None or _DIMENSION.fullmatch(check.value.strip()) is None:
        return None
    measured = _to_float(check.value.strip())
    return not (limits[0] - 1e-9 <= measured <= limits[1] + 1e-9)


def size_beyond(review: "QcReview | None") -> "ReviewCheck | None":
    """Строка «Размеры» открытой попытки с числом вне допуска — без отметки или с «годно» (так записывали до 28.12.2026):
    принять изделие нельзя, это дефект размера."""
    return next((check for check in review.checks if out_of_tolerance(check)), None) if _is_open(review) else None


def size_unmarked(review: "QcReview | None") -> "ReviewCheck | None":
    """Строка «Размеры» открытой попытки: размер записан, решения нет (допуск не разобран) — ждёт отметки контролёра."""
    return next((check for check in review.checks if check.kind == "dimensions" and check.value.strip()
                 and check.result is None), None) if _is_open(review) else None


def _is_open(review: "QcReview | None") -> bool:
    return review is not None and review.state is ReviewState.OPEN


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


def outcome_at(review) -> datetime | None:
    """Когда решена судьба изделия (`QcReview` или строка попытки): допущено «как есть» — решением мастера (`disposed_at`), иначе —
    решением контролёра (`decided_at`; списание брака — тоже: негодным его признал ОТК). Одно правило у даты приёмки КБ и коробки."""
    return (review.disposed_at or review.decided_at) if review.disposition == DefectDisposition.USE_AS_IS else review.decided_at


class QcReviewRepository(Protocol):
    def serial(self, serial_id: UUID) -> SerialUnit | None: ...
    def for_serial(self, serial_id: UUID) -> Sequence[QcReview]: ...
    def for_task(self, task_id: UUID) -> Sequence[QcReview]: ...
    def rejected_by_task(self, task_ids: Sequence[UUID]) -> Mapping[UUID, int]: ...
    def add(self, review: QcReview) -> None: ...
    def save(self, review: QcReview, expected_version: int) -> None: ...
    def queue_boxes(self, task_id: UUID | None = None) -> Sequence[ProductionBox]: ...
    def set_serial_status(self, serial_id: UUID, status: SerialStatus, expected: SerialStatus) -> None: ...
    def add_defects(self, review_id: UUID, defects: Sequence["ReviewDefect"]) -> None: ...
    def defects(self, review_ids: Sequence[UUID]) -> Mapping[UUID, Sequence["ReviewDefect"]]: ...
    def left_others_waiting(self, serial_ids: Sequence[UUID]) -> set[tuple[UUID, int]]: ...


# --- Свидетель КСВН: одно правило для приёмки ОТК и паспорта ---------------------------------------------------------
#
# Владелец 03.12.2026 (через координатора; координатор 08–09.12.2026 — ревью PR #1289): паспорта — ни изделия, ни
# партии — и приёмки, которая к нему ведёт, нет без годного замера КСВН, которого требует ЭТК. «КСВН каждое» — свой
# замер изделия; «КСВН 1 из N» и изделие вне выборки ОТК — замер образца его группы (свидетель), измеренный и годный;
# КБ, у которой ЭТК КСВН не проверяет (жгут, 708К. «не проверять»), — без замера. Правило одно (`witness_of`): его
# зовут «Годен», «Использовать как есть», приёмка по выборке и партией, проверка коробки, закрытие коробок, поздний
# замер, паспорт изделия и партии, электронный паспорт, вкладка «Паспорта», карточки ОТК. Где взять позицию свидетеля
# по ЭТК — слой workflows (`otk_sample.vswr_rule`); здесь — только решение.
#
# 1. Свой замер изделия, если он есть, решает всегда: годен (PASS — худшее из КСВН и затухания, подтверждён контролёром)
#    — покрыто; негоден, неполный, ждёт подтверждения, старый «на границе» — нет, чей бы замер ни покрывал группу.
#    «Использовать как есть» негодный замер годным не делает. Свой — замер текущей попытки ОТК (`standing_vswr`: после
#    «На доработку» нужен новый).
# 2. Своего замера нет: ЭТК не требует КСВН изделия — покрыто; свидетель — само изделие — нет; свидетель — образец
#    группы — покрыто, только если годен замер образца в его ПЕРВОЙ попытке ОТК (`sample_vswr`: последний замер до
#    первого «На доработку» / «Брак» образца) — замер изделия таким, каким собрана группа. Образец, забракованный в
#    первой попытке по другому дефекту, с годным замером группу покрывает; образец, чей замер первой попытки негоден, —
#    нет, и перемер после доработки этого не меняет: тогда каждое изделие группы — только своим годным замером.
# 3. Брак коробки (0269, `qc_pieces`) — то же самое, что «Брак» изделия: первый брак образца коробкой кончает его первую
#    попытку (`VswrOutcome.box_rejects`), а замер до выдачи в доработку за изделием больше не стоит (`vswr.valid_now`).
#    Образец после доработки — свидетель только себе. И сплошной контроль выборки ОТК (`escalation`) брак коробки
#    включает так же, как «Брак» изделия.

PASS_VALUE = VswrVerdict.PASS.value
_OUTCOME_GAPS = {VswrVerdict.FAIL.value: "замер КСВН негоден", VswrVerdict.HELD.value: "замер КСВН ждёт подтверждения ОТК",
                 VswrVerdict.BORDER.value: "старый замер КСВН «на границе» — нужен новый замер"}
# QUALITY-04: КСВН в норме, а замер «Брак» — он не покрыл полосу нормы (или конец): не дефект 5.8.1, а неполный замер.
# Одна формулировка у «Годен», «Принять партию», «как есть», паспорта и вкладки (ревью #1289).
INCOMPLETE_WHAT = "замер КСВН неполный — нужен новый замер"
INCOMPLETE = "последний " + INCOMPLETE_WHAT


def _value(outcome) -> str | None:
    return getattr(outcome, "value", outcome)


@dataclass(frozen=True)
class VswrWitness:
    """Чей замер КСВН стоит за изделием (`position`, `number`; `own` — его собственный), его готовность (`outcome`:
    pass | fail | held | border; None — замера, который в счёт, нет), неполный ли он (`incomplete`) и есть ли замер
    другой попытки (`other_attempt`: у своего — только до «На доработку», нужен новый; у образца — только после его
    первой попытки, группу он не покрывает)."""
    position: int
    number: str
    own: bool
    outcome: str | None
    incomplete: bool = False
    other_attempt: bool = False

    @property
    def passes(self) -> bool:
        return self.outcome == PASS_VALUE

    @property
    def gap(self) -> str | None:
        """Почему изделие не покрыто; None — покрыто."""
        if self.passes:
            return None
        what = INCOMPLETE_WHAT if self.incomplete else _OUTCOME_GAPS.get(self.outcome or "", "нет замера КСВН")
        if self.own:
            if self.outcome is None:
                return AFTER_REWORK_GAP if self.other_attempt else "нет годного замера КСВН"
            return f"последний {what}"
        if self.outcome is None:
            return (f"образец выборки {self.number}: замер первой попытки отсутствует, измерьте изделие"
                    if self.other_attempt else f"образец выборки {self.number}: не измерен")
        return f"образец выборки {self.number}: {what} в первой попытке ОТК"

    def as_json(self) -> dict:
        return {"position": self.position, "number": self.number, "own": self.own, "outcome": self.outcome,
                "incomplete": self.incomplete, "other_attempt": self.other_attempt, "passes": self.passes}


# (готовность замера, неполный ли, есть ли замер другой попытки); (None, False, False) — изделие не мерили вовсе.
Fact = tuple[str | None, bool, bool]
NO_FACT: Fact = (None, False, False)


def _fact(measurement, measured: bool = False) -> Fact:
    """`VswrMeasurement` / `VswrOutcome`, который в счёт, → факт; его нет, но изделие мерили (`measured`) — замер есть
    только в другой попытке."""
    if measurement is None:
        return None, False, measured
    return _value(measurement.outcome), bool(getattr(measurement, "incomplete", False)), False


def witness_of(position: int, number: str, witness_position: int | None, own: Fact,
               sample: Callable[[int], tuple[str, Fact]]) -> VswrWitness | None:
    """Свидетель КСВН изделия `position` (правило см. выше). `witness_position` — по ЭТК (None — КСВН не требуется);
    `own` — свой замер текущей попытки (или признак, что изделие мерили в прежней попытке); `sample(позиция)` — (номер
    образца, его замер первой попытки ОТК). Изделие, которое мерили, решает своим замером всегда: замер прежней попытки
    (до «На доработку») не в счёт — нужен новый, образец группы его не заменяет (финальное ревью #1289). None — изделие
    КСВН не держит."""
    if own[0] is not None or own[2] or witness_position == position:
        return VswrWitness(position, number, True, own[0], own[1], own[2])
    if witness_position is None:
        return None
    sample_number, (outcome, incomplete, later) = sample(witness_position)
    return VswrWitness(witness_position, sample_number, False, outcome, incomplete, later)


def stands(attempt: int, opened_at: datetime | None, reworked: bool, measured_at: datetime) -> bool:
    """Стоит ли последний замер за текущей попыткой ОТК изделия: после «На доработку» — нет (нужен новый); у попытки
    после доработки — только сделанный после её открытия («Сдать после доработки»)."""
    if reworked:
        return False
    return attempt <= 1 or opened_at is None or _aware(measured_at) > _aware(opened_at)


def standing_vswr(review, last):
    """Свой замер изделия для правила свидетеля: последний замер, если он стоит за текущей попыткой (`stands`).
    `review` — последняя попытка ОТК (`QcReview`), `last` — последний замер (`VswrMeasurement` / `VswrOutcome`);
    замер до доработки по браку коробки не в счёт (`valid_now`)."""
    last = valid_now(last)
    if last is None or review is None:
        return last
    reworked = review.state is ReviewState.REWORK or review.disposition is DefectDisposition.REWORK
    return last if stands(review.attempt, review.opened_at, reworked, last.measured_at) else None


def first_decision(reviews) -> datetime | None:
    """Когда первая попытка ОТК изделия кончилась «На доработку» или «Брак» (`state` — значение или ReviewState)."""
    return min((_aware(review.decided_at) for review in reviews if review.decided_at is not None
                and _value(review.state) in (ReviewState.REWORK.value, ReviewState.REJECTED.value)), default=None)


def sample_vswr(reviews, measurements):
    """Замер образца для его группы: последний замер его ПЕРВОЙ попытки ОТК — до первого «На доработку» / «Брак»
    (`first_decision`) и до первого брака коробкой (`box_rejects`); решения такого нет — последний замер. Замеры после —
    уже другого изделия (после доработки)."""
    cutoff = first_decision(reviews)
    eligible = [item for item in measurements
                if not item.box_rejects and (cutoff is None or _aware(item.measured_at) <= cutoff)]
    return max(eligible, key=lambda item: item.attempt, default=None)


@dataclass(frozen=True)
class VswrRule:
    """Позиция свидетеля КСВН изделия по ЭТК задания (`otk_sample.vswr_rule`): `witness` — для приёмки (с учётом
    сплошного контроля после негодного образца — тогда каждое изделие выборки КСВН мерится само); `planned` — по плану
    ЭТК без него, для паспорта и закрытия коробок (принятое раньше по выборке паспорт не теряет). None — КСВН не нужен.
    `refresh(uow, task_id)` — то же правило со сплошным контролем, прочитанным в транзакции под замком задания
    (`locked`): решение не опирается на признак, посчитанный до замка."""
    witness: Callable[[SerialUnit], int | None] = lambda _serial: None
    planned: Callable[[SerialUnit], int | None] = lambda _serial: None
    refresh: Callable[[object, UUID], "VswrRule"] | None = None
    # Правила нет (ЭТК задания не прочитана, `otk_sample.read_task_etk`): ПРИНЯТЬ нельзя ничего — «Годен», «как есть»,
    # партия, выборка — отказ с этим текстом; брак, доработка и списание записываются; принятое раньше в коробку ОТК не
    # идёт (`finalize_task_boxes`). "" — правило есть.
    refusal: str = ""

    def locked(self, uow, task_id: UUID) -> "VswrRule":
        return self.refresh(uow, task_id) if self.refresh is not None else self


# Пометка решения ОТК, принятого, когда ЭТК задания не прочитана (журнал `production.qc_item_decided`, поле `etk`):
# не строка чек-листа — строк по непрочитанной ЭТК нет.
ETK_UNREAD_NOTE = "ЭТК не прочитана на момент решения"
EMPTY_CHECKLIST = "«Годен» нельзя: у попытки ОТК нет строк чек-листа, а ЭТК задания их не даёт — проверьте ЭТК"


# Явно «КСВН не проверяется» (не коаксиальная сборка, «не проверять»): команды ОТК требуют правило всегда — забытое
# правило не должно молча его отключать (ревью #1289, п. 5).
NO_VSWR = VswrRule()


def _label(serial: SerialUnit) -> str:
    return serial.factory_number or f"№ {serial.position}"


def vswr_witnesses(serials: Sequence[SerialUnit], reviews: Sequence["QcReview"], measurements: Sequence,
                   witness: Callable[[SerialUnit], int | None]) -> dict[UUID, VswrWitness | None]:
    """Свидетель каждого изделия задания (`witness_of`) по всем его попыткам ОТК и замерам (`VswrMeasurement` или
    лёгкие `VswrOutcome` из `uow.vswr.outcomes(task_id=…)`) — без запросов на изделие."""
    by_position = {serial.position: serial for serial in serials}
    latest = latest_reviews(reviews)
    reviews_of: dict[UUID, list] = {}
    for review in reviews:
        reviews_of.setdefault(review.serial_id, []).append(review)
    measured: dict[UUID, list] = {}
    for item in measurements:
        measured.setdefault(item.serial_id, []).append(item)
    last = {serial_id: max(items, key=lambda item: item.attempt) for serial_id, items in measured.items()}

    def sample(position: int) -> tuple[str, Fact]:
        found = by_position.get(position)
        if found is None:
            return f"№ {position}", NO_FACT
        return _label(found), _fact(sample_vswr(reviews_of.get(found.id, ()), measured.get(found.id, ())),
                                    bool(measured.get(found.id)))

    return {serial.id: witness_of(serial.position, _label(serial), witness(serial),
                                  _fact(standing_vswr(latest.get(serial.id), last.get(serial.id)),
                                        serial.id in last), sample)
            for serial in serials}


def item_witness(uow, serial: SerialUnit, review: "QcReview | None",
                 witness: Callable[[SerialUnit], int | None]) -> VswrWitness | None:
    """`witness_of` одного изделия в открытой транзакции: свой последний замер и (нужно — ) замер образца в первой
    попытке ОТК (лёгкие запросы `uow.vswr.outcomes`)."""
    own = max(uow.vswr.outcomes(serial_ids=[serial.id]), key=lambda item: item.attempt, default=None)

    def sample(position: int) -> tuple[str, Fact]:
        found = uow.serials.by_position(serial.task_id, position)
        if found is None:
            return f"№ {position}", NO_FACT
        outcomes = uow.vswr.outcomes(serial_ids=[found.id])
        return _label(found), _fact(sample_vswr(list(uow.qc_reviews.for_serial(found.id)), outcomes), bool(outcomes))

    return witness_of(serial.position, _label(serial), witness(serial), _fact(standing_vswr(review, own), own is not None),
                      sample)


def vswr_withheld(serials: Sequence[SerialUnit], reviews: Sequence["QcReview"], measurements: Sequence,
                  witness: Callable[[SerialUnit], int | None]) -> set[UUID]:
    """Изделия без паспорта по правилу свидетеля (по плану ЭТК — `VswrRule.planned`)."""
    found = vswr_witnesses(serials, reviews, measurements, witness)
    return {serial_id for serial_id, item in found.items() if item is not None and not item.passes}


# Изделие сдано в ОТК, а годного замера КСВН, которого требует ЭТК, у него нет: состояние экрана вместо «Ждёт ОТК» /
# «Проверяется» — сначала замер, решать по нему нечего (владелец 28.12.2026).
WAIT_MEASURE, WAIT_CONFIRM = "Ждёт замера", "Ждёт подтверждения замера"
# Размер записан числом, а «годно» или «не годно» сказать может только контролёр (`size_unmarked`).
WAIT_SIZE = "Ждёт отметки размера"


def measure_wait(review: "QcReview | None", witness: "VswrWitness | None") -> str:
    """`WAIT_MEASURE` / `WAIT_CONFIRM` / `WAIT_SIZE` у ждущего ОТК изделия; "" — ждать нечего или изделие негодно: свой замер
    «брак», проверка «не годно» и размер вне допуска — это брак или доработка, а не ожидание. Одно правило у доски, карточек,
    реестра и «Принять партию» — тот же свидетель (`witness_of`), что у приёмки."""
    if _is_open(review) and (any(check.result == "fail" for check in review.checks) or size_beyond(review)):
        return ""
    if witness is None or witness.passes:
        return WAIT_SIZE if size_unmarked(review) else ""
    if witness.own and witness.outcome == VswrVerdict.FAIL.value and not witness.incomplete:
        return ""
    return WAIT_CONFIRM if witness.own and witness.outcome == VswrVerdict.HELD.value else WAIT_MEASURE


class QcRefused(ResourceConflict):
    """Отказ по состоянию изделия или партии (а не по вводу): 409 (`production.api._execution`)."""


class VswrMissing(QcRefused):
    """Приёмка без годного замера КСВН, которого требует ЭТК (правило свидетеля): 409 с номерами изделий."""


MEASURE_FIRST = "Сначала измерьте КСВН: «как есть» не заменяет замер"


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
    # Дефекты СТО / свои (1–10, `ReviewDefect`): у «Брак» вместо пары character+description, у «На доработку» — по желанию.
    defects: tuple["ReviewDefect", ...] = ()
    # «Годен» без контролёра: годный окончательный замер ВАЦ, остальной чек-лист уже «годно» (owner 02.12.2026).
    # Контролёр записывается как AUTOMATIC_INSPECTOR (id — того, кто мерил: FK на пользователя), мерявший — в журнале.
    automatic: bool = False
    operator: Actor | None = None
    # Свидетель КСВН по ЭТК задания: «Годен» без годного замера, которого требует ЭТК, — отказ 409 (`VswrMissing`).
    vswr: VswrRule = field(kw_only=True)   # обязательно: NO_VSWR — только явно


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
    # Свидетель КСВН по ЭТК задания: «как есть» без годного замера, которого требует ЭТК, — отказ (`use_as_is_refusal`).
    vswr: VswrRule = field(kw_only=True)   # обязательно: NO_VSWR — только явно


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


def hand_in_hold(uow, task: ProductionTask, box: ProductionBox, etk_unread: Callable[[ProductionTask], str] | None = None) -> str:
    """Почему сданную коробку последней операции нельзя забрать из очереди ОТК («Отменить сдачу после доработки…», «Вернуть…»);
    "" — можно. Одно правило у каждого действия, убирающего места; звать под замком задания.
    Какие изделия в какой коробке, ERP не знает, а мест в очереди ровно столько, сколько сдано. Забрать место, пока принятые
    изделия ждут закрытия своих коробок, — ждущее выпадет из очереди, а принятому может не хватить места: полная коробка не
    закроется (координатор 28.12.2026). Начатая проверка держит так же, брак — если ему не хватит места: уйти могут только
    нетронутые штуки. Остались одни изделия на доработке — можно: их сдадут заново (иначе ошибочную сдачу, чью штуку ОТК
    вернул монтажнику, не отменить). Коробка не в очереди изделий (другая операция, коробка R, возвращена) — можно."""
    if getattr(uow, "qc_reviews", None) is None:
        return ""
    boxes = final_boxes(uow.qc_reviews.queue_boxes(task.id), task)
    if all(item.id != box.id for item in boxes):
        return ""
    queue = task_queue(boxes, uow.serials.list_for_task(task.id), uow.qc_reviews.for_task(task.id))
    here = [queue.latest[serial.id] for serial in queue.reviewed]
    rework = [review for review in here if review.state is ReviewState.REWORK or review.disposition is DefectDisposition.REWORK]
    undecided = sum(review.state is ReviewState.REJECTED and review.disposition is None for review in here)
    waiting = len(batch_candidates(queue))
    steps = [text for count, text in ((waiting, f"решите ждущие изделия в ОТК: {waiting}"),
                                      (undecided, f"решите брак ОТК: {undecided}"),
                                      (len(rework), f"дождитесь изделий с доработки: {len(rework)}")) if count]
    # Решать и ждать нечего — держит правило замера: ЭТК не прочиталась или у принятого нет годного замера КСВН. Прочиталась,
    # измерили — коробку закроет и проверка воркера (`workflows/qc_box_sweep.py`).
    closes = "коробку закроет проверка (раз в 5 минут), следующее «Годен» ОТК по этому заданию или следующая сдача"
    if steps:
        first = " — сначала " + ", ".join(steps)
    elif why := etk_unread(task) if etk_unread else "":
        first = f". ЭТК задания не прочиталась ({why}): откройте техкарту задания и проверьте её; {closes}"
    else:
        first = f" — {closes}; принятому без годного замера КСВН сначала нужен замер"
    if accepted := sum(review.accepted_outcome for review in here):
        return f"ОТК уже принял изделий: {accepted}, а их коробки не закрыты{first}"
    if checked := sum(review.state is ReviewState.OPEN for review in here):
        return f"ОТК уже проверяет изделий: {checked} — сначала решите их в ОТК"
    left = queue.capacity - int(box.available)
    if len(here) > left and (rejected := len(here) - len(rework)):   # брак тоже занимает место: списанное закроет коробку
        return f"у ОТК изделий с браком: {rejected}, а мест без этой коробки останется {left}{first}"
    if placed := sum(review.box_id == box.id for review in here):
        return f"в ней уже списанные ОТК изделия: {placed}{first}"
    return ""


def full_box_closing(uow, task: ProductionTask, rule_of: Callable[[], VswrRule]) -> Callable[[datetime, str], list[UUID]] | None:
    """Появилось место (сдача, сдача после доработки, исправление возвращённой коробки) или недостававший замер: окончательно
    решённые изделия без закрытой коробки занимают место сразу, полная коробка закрывается (`finalize_task_boxes`) — решать по
    ним уже нечего, и следующего решения ОТК может не быть. Звать под замком задания ДО записи (ЭТК читает другая база);
    вернувшееся — после неё, в той же транзакции, со словами для журнала («закрыта сдачей»). None — таких изделий нет, ЭТК не
    читается. Коробку принимает контролёр, чьё решение по её изделиям последнее, а не тот, кто сдал или мерил."""
    if getattr(uow, "qc_reviews", None) is None or not uow.qc_reviews.items_in_progress(task.id):
        return None
    out = {serial.id for serial in uow.serials.list_for_task(task.id) if serial.current_box_id is None
           and serial.status is not SerialStatus.FINISHED_GOODS}
    if not any(review.final and review.serial_id in out for review in latest_reviews(uow.qc_reviews.for_task(task.id)).values()):
        return None
    rule = rule_of()
    return lambda now, note: finalize_task_boxes(uow, task, None, now, vswr=rule, note=note)


def _box_inspector(items: Sequence[QcReview]) -> Actor:
    """Кто принял коробку, закрытую не решением ОТК (сдачей, замером): контролёр последнего решения по изделиям ЭТОЙ коробки —
    как если бы его решение и закрыло её; другие контролёры — в журнале своих изделий."""
    last = max((item for item in items if item.inspector_id is not None), key=lambda item: (_aware(item.decided_at), item.serial_id))
    return Actor(id=last.inspector_id, name=last.inspector_name, department="ОТК")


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
                 checklist: Sequence[ReviewCheck], etk_revision: int | None, now: datetime, *,
                 unread: bool = False) -> QcReview:
    """Открытая попытка изделия; нет — открыть новую (первую или после доработки), если изделие сдано в ОТК. `unread` —
    ЭТК задания не прочитана: новая попытка — без строк чек-листа (их нет), только для решения «Брак» / «На доработку»,
    которое записывается тут же; открытой она не остаётся. Открытая попытка БЕЗ строк, а ЭТК сейчас даёт чек-лист, —
    строки собираются из ЭТК сейчас (результатов у такой попытки нет — терять нечего); строки открытой попытки не
    переписываются никогда."""
    reviews = list(uow.qc_reviews.for_serial(serial.id))
    latest = max(reviews, key=lambda item: item.attempt, default=None)
    if latest is not None and latest.state is ReviewState.OPEN:
        if latest.version != expected_version:
            raise ConcurrentProductionUpdate("Изделие уже проверяет другой контролёр — обновите карточку")
        if not latest.checks and checklist:
            return replace(latest, checks=_validated_checklist(checklist), etk_revision=etk_revision)
        return latest
    if expected_version != 0:
        raise ConcurrentProductionUpdate("Попытка ОТК изделия изменилась — обновите карточку")
    _check_norm_revision(task, etk_revision)
    if latest is None and (serial.status is not SerialStatus.IN_PROGRESS or serial.current_box_id is not None) and (
            refusal := piece_refusal(uow, serial)):
        # Штука брака коробки (ждёт решения, на доработке, сдана в R, принята, допущена) — теми же словами, что карточка.
        raise ProductionValidationError(refusal)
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
                      checks=() if unread and not checklist else _validated_checklist(checklist))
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
        value = dimension_value(command.value, check.value) if check.kind == "dimensions" else str(command.value or "").strip()[:500]
        result = command.result
        if check.kind == "marking" and value:
            result = _marking_result(serial, value)
        # «Размеры» — обоими способами (владелец 28.12.2026: «и так и так»): число или «годно» с прибором; в журнале — как дано.
        # Число в допуске строки само значит «годно»; допуск не разобрать — решает контролёр. «Годно» против числа вне
        # допуска не записывается никогда, с прибором тоже: паспорт напечатал бы «соответствует» с этим числом.
        measured = check.kind == "dimensions" and _DIMENSION.fullmatch(value) is not None
        beyond = out_of_tolerance(replace(check, value=value)) if measured else None
        if result is None and beyond is False:
            result = "ok"
        if result not in (None, "ok", "fail"):
            raise ProductionValidationError("Результат проверки — «годно» или «не годно»")
        if result == "ok" and beyond:
            raise ProductionValidationError(f"«{check.title}»: {value} мм вне допуска — отметьте «Не годно» или исправьте размер")
        instrument_id = command.instrument_id
        if instrument_id is not None:
            instrument = uow.instruments.get(instrument_id)
            if instrument is None:
                raise ProductionValidationError("Средство измерения не найдено")
            instrument.validate_for(command.now, allow_control=check.kind == "dimensions")
        elif result == "ok" and check.kind in MEASURED_KINDS:
            if check.kind != "dimensions":
                raise ProductionValidationError(f"«{check.title}»: выберите действующее СИ, которым проверено")
            if not measured:
                raise ProductionValidationError(f"«{check.title}»: впишите размер или выберите СИ, которым проверено")
        updated_check = replace(check, result=result, value=value, instrument_id=instrument_id,
                                checked_by=command.actor.name if result else "", checked_at=command.now if result else None)
        updated = replace(review, version=review.version + 1,
                          checks=tuple(updated_check if item.position == check.position else item for item in review.checks))
        uow.qc_reviews.save(updated, review.version)
        _audit(uow, serial.id, "production.qc_item_checked", command.actor, command.now, {
            "attempt": review.attempt, "position": check.position, "kind": check.kind, "result": result, "value": value,
            "out_of_tolerance": out_of_tolerance(replace(check, value=value)),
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
    """Замер, который в счёт текущей попытке: не до доработки по браку коробки (`valid_now`) и после `since`."""
    measurement = valid_now(measurement)
    if measurement is None:
        return None
    if since is not None and _aware(measurement.measured_at) <= _aware(since):
        return None
    return measurement


def _aware(moment: datetime) -> datetime:
    from datetime import timezone
    return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment


# С 04.12.2026 решает один замер (≤ норма + U — годно, СТО ФРАК-002-2026 п. 13.3, #1191/#1198); «на границе» бывает
# только у замера, записанного раньше, и годным он не становится — решает новый замер изделия (`vswr.py`, `repeat_of`).
LEGACY_BORDER = "КСВН: старый замер «на границе» (до 04.12.2026) — нужен новый замер"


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
                problems.append(LEGACY_BORDER)
            elif vswr.verdict is not VswrVerdict.PASS:
                problems.append(INCOMPLETE if vswr.incomplete else "КСВН не годен")
            elif awaits_confirmation(vswr):
                problems.append("КСВН годен через переход без подтверждённых данных — нужно подтверждение контролёра")
            elif vswr.outcome is not VswrVerdict.PASS:
                problems.append("Затухание выше нормы")
        elif item.result == "ok" and out_of_tolerance(item):
            problems.append(f"«{item.title}» — {item.value} мм вне допуска")
        elif item.result != "ok":
            problems.append(f"«{item.title}» — {'не годно' if item.result == 'fail' else 'не проверено'}")
    return problems


def _sift(uow, serial: SerialUnit, review: QcReview, decision: str, decided: dict, *, reason: str = "",
          defect_character: str = "", defect_description: str = "") -> tuple[QcReview, dict]:
    """«На доработку» (причина; изделие монтажнику — «Мои задания») или «Брак» (дефект СТО + описание, номер Б-N) —
    одно правило для решения по изделию и для отсеянных при приёмке партией. → (решённая попытка, что в журнал)."""
    if decision == "rework":
        reason = str(reason or "").strip()
        if not reason:
            raise ProductionValidationError("Укажите, что доработать")
        updated = replace(review, state=ReviewState.REWORK, reason=reason, **decided)
        uow.qc_reviews.set_serial_status(serial.id, SerialStatus.REWORK, SerialStatus.IN_PROGRESS)
        return updated, {"reason": reason}
    character = str(defect_character or "").strip()
    description = str(defect_description or "").strip()
    if not character or not description:
        raise ProductionValidationError("Для брака ОТК обязательны причина по СТО и описание")
    number = f"Б-{uow.defects.reserve_number()}"
    updated = replace(review, state=ReviewState.REJECTED, defect_number=number, defect_character=character,
                      defect_description=description, **decided)
    uow.qc_reviews.set_serial_status(serial.id, SerialStatus.DEFECT, SerialStatus.IN_PROGRESS)
    return updated, {"defect_number": number, "defect_character": character}


def decide_item(command: DecideItemCommand, uow) -> QcReview:
    unread = bool(command.vswr.refusal)
    if unread and command.decision == "accept":   # правила нет (ЭТК не прочитана) — «Годен» нельзя
        raise VswrMissing(command.vswr.refusal)
    with uow:
        serial, task = _locked_serial(uow, command.serial_id)
        if command.decision == "accept" and not command.checklist:
            stored = max(uow.qc_reviews.for_serial(serial.id), key=lambda item: item.attempt, default=None)
            if stored is not None and stored.state is ReviewState.OPEN and not stored.checks:
                # Открытая попытка без строк, а строк из ЭТК сейчас не собрать — судить «Годен» не по чему. Есть строки в
                # ЭТК — `_open_review` собирает их в попытку, и «Годен» судится обычным правилом.
                raise ProductionValidationError(EMPTY_CHECKLIST)
        review = _open_review(uow, serial, task, command.expected_version, command.checklist,
                              command.etk_revision, command.now, unread=unread)
        decided = dict(inspector_id=command.actor.id, inspector_name=command.actor.name, decided_at=command.now,
                       version=review.version + 1)
        details: dict = {"attempt": review.attempt, "decision": command.decision}
        if unread:   # пометка решения, а не строка чек-листа
            details["etk"] = ETK_UNREAD_NOTE
        if command.decision == "accept":
            reviews = list(uow.qc_reviews.for_serial(serial.id))
            vswr = current_vswr(uow.vswr.latest_for_serial(serial.id), vswr_since(reviews, review.attempt))
            problems = acceptance_problems(review, vswr)
            if problems:
                raise ProductionValidationError("«Годен» нельзя: " + "; ".join(problems))
            # Строка КСВН чек-листа обязательна только у изделия выборки; свидетель — у любого (правило одно, см. выше).
            witness = item_witness(uow, serial, review, command.vswr.locked(uow, task.id).witness)
            if witness is not None and not witness.passes:
                raise VswrMissing(f"«Годен» нельзя: {witness.gap} — паспорт без годного замера КСВН, которого требует "
                                  "ЭТК, не выдаётся (решение владельца 03.12.2026). Сначала замер на стенде ВАЦ")
            checks = tuple(replace(item, result="ok", value=f"{vswr.max_vswr}", vswr_measurement_id=vswr.id,
                                   instrument_id=vswr.instrument_id, checked_by=vswr.inspector_name,
                                   checked_at=vswr.measured_at)
                           if item.kind == "vswr" and vswr is not None and vswr.outcome is VswrVerdict.PASS else item
                           for item in review.checks)
            updated = replace(review, state=ReviewState.ACCEPTED, checks=checks, **decided)
            if command.automatic:
                updated = replace(updated, reason=AUTOMATIC_ACCEPTANCE, inspector_name=AUTOMATIC_INSPECTOR)
                details["automatic"] = AUTOMATIC_ACCEPTANCE
                if command.operator is not None:
                    details.update(operator=command.operator.name, operator_id=str(command.operator.id))
        elif command.decision in ("rework", "reject"):
            defects: tuple[ReviewDefect, ...] = ()
            reason, character, description = command.reason, command.defect_character, command.defect_description
            if command.defects:
                defects = _validated_sift(SiftedItem(serial.id, command.decision, command.defects), serial)
                reason, character, description = defect_texts(defects)
            updated, found = _sift(uow, serial, review, command.decision, decided, reason=reason,
                                   defect_character=character, defect_description=description)
            details.update(found)
            if defects:
                details["defects"] = defects_journal(defects)
        else:
            raise ProductionValidationError("Решение ОТК — «Годен», «На доработку» или «Брак»")
        uow.qc_reviews.save(updated, review.version)
        if command.decision in ("rework", "reject") and command.defects:
            uow.qc_reviews.add_defects(updated.id, defects)
        _audit(uow, serial.id, "production.qc_item_decided", command.actor, command.now, details)
        # Последнее ждавшее ушло на доработку или в брак — коробки, которые держала «Принять партию», закрываются сейчас.
        if updated.final or _boxes_on_hold(uow, latest_reviews(uow.qc_reviews.for_task(task.id)).values()):
            finalize_task_boxes(uow, task, command.actor, command.now, vswr=command.vswr)
        uow.commit()
        return updated


MINOR_CLASS = "Малозначительный"
USE_AS_IS_CLAUSE = ("СТО ФРАК-001-2026, п. 5.3.7: «Допускается» — только малозначительный дефект, прямо указанный в "
                    "разделе 4 (критический и значительный — не допускаются, п. 3.2)")


def defect_class_refusal(number: str, defects: Sequence["ReviewDefect"]) -> str:
    """«Как есть» по классу дефектов (СТО ФРАК-001-2026 п. 5.3.7, п. 3.2): каждый дефект — с кодом раздела 4 СТО и
    классом «Малозначительный»; без кода или класса — не классифицирован, при сомнении берётся более тяжёлый класс
    (СТО ФРАК-003-2026, разд. 5). "" — можно. Одно правило для брака изделия и брака коробки."""
    heavy = [defect for defect in defects if not defect.code or (defect.defect_class or "").strip() != MINOR_CLASS]
    if defects and not heavy:
        return ""
    named = "; ".join(f"{defect.title} — {(defect.defect_class or 'класс не указан').lower()}" for defect in heavy[:3])
    return (f"«Использовать как есть» по {number} нельзя: " + (named if named else "дефект записан без кода и класса СТО")
            + f". {USE_AS_IS_CLAUSE}. Решение — «Доработка» или «Списание»")


def use_as_is_refusal(review: QcReview, defects: Sequence["ReviewDefect"], vswr: VswrMeasurement | None,
                      witness: VswrWitness | None = None) -> str:
    """Почему «Использовать как есть» нельзя (QUALITY-M02, координатор 08.12.2026), "" — можно. Решение о
    несоответствии допускает ДЕФЕКТ, никогда не отсутствие или негодность замера: негодный замер попытки — дефект 5.8.1 /
    5.8.2, критический, какой бы дефект ни записали; неполный замер — нужен новый (та же формулировка, что у
    `batch_block`); класс дефектов — `defect_class_refusal`; ЭТК требует замер КСВН изделия (свой или образца группы —
    свидетель `witness`), а годного нет — «Сначала измерьте КСВН»."""
    number = review.defect_number or "брак"
    if vswr is not None and vswr.outcome is VswrVerdict.FAIL:
        if vswr.incomplete:
            return f"«Использовать как есть» по {number} нельзя: {INCOMPLETE}. {MEASURE_FIRST}"
        what = "КСВН вне нормы (5.8.1)" if vswr.verdict is VswrVerdict.FAIL else "затухание выше нормы (5.8.2)"
        return (f"«Использовать как есть» по {number} нельзя: последний замер — {what}, дефект критический. "
                f"{USE_AS_IS_CLAUSE}. Решение — «Доработка» или «Списание»")
    if refusal := defect_class_refusal(number, defects):
        return refusal
    if witness is not None and not witness.passes:
        return (f"«Использовать как есть» по {number} нельзя: {witness.gap}. {MEASURE_FIRST} (изделие в браке можно "
                "мерить до решения)")
    return ""


def dispose_item(command: DisposeItemCommand, uow) -> QcReview:
    """Решение по браку ОТК изделия («Ресурсное планирование»): Доработка — изделие монтажнику; Списание и
    «Использовать как есть» — окончательно, коробка принимается, когда решены все её изделия. «Как есть» — только
    малозначительный дефект (`use_as_is_refusal`, СТО-001 п. 5.3.7) и сразу выводит изделие из «Брак»."""
    act = str(command.act_reference or "").strip()
    if not act:
        raise ProductionValidationError("Для решения по браку укажите акт или основание")
    with uow:
        serial, task = _locked_serial(uow, command.serial_id)
        reviews = list(uow.qc_reviews.for_serial(serial.id))
        review = max(reviews, key=lambda item: item.attempt, default=None)
        # Изделие брака коробки (журнал 0269): решение — по коробке; отказ называет его состояние (ждёт решения, на
        # доработке, сдано после доработки, принято снова, допущено «как есть», списано, снова брак).
        if review is None and (refusal := piece_refusal(uow, serial)):
            raise ProductionValidationError(refusal)
        if review is None or review.state is not ReviewState.REJECTED:
            raise ProductionValidationError("У изделия нет брака ОТК на решение")
        if review.disposition is not None:
            raise ProductionValidationError("Решение по браку изделия уже принято")
        if review.version != command.expected_version:
            raise ConcurrentProductionUpdate("Брак изделия изменился — обновите данные")
        if command.disposition is DefectDisposition.USE_AS_IS and command.vswr.refusal:
            raise QcRefused(command.vswr.refusal)
        if command.disposition is DefectDisposition.USE_AS_IS:
            refusal = use_as_is_refusal(review, uow.qc_reviews.defects([review.id]).get(review.id, ()),
                                        current_vswr(uow.vswr.latest_for_serial(serial.id),
                                                     vswr_since(reviews, review.attempt)),
                                        item_witness(uow, serial, review, command.vswr.locked(uow, task.id).witness))
            if refusal:
                raise QcRefused(refusal)
        updated = replace(review, disposition=command.disposition, disposed_by=command.actor.name,
                          disposed_at=command.now, act_reference=act, version=review.version + 1)
        uow.qc_reviews.save(updated, review.version)
        if command.disposition is DefectDisposition.REWORK:
            uow.qc_reviews.set_serial_status(serial.id, SerialStatus.REWORK, SerialStatus.DEFECT)
        elif command.disposition is DefectDisposition.USE_AS_IS:
            # QUALITY-05: допущенное решением — не брак с этой минуты: как «Годен» до приёмки коробки («В работе»,
            # место в коробке), коробка ставит «Принято ОТК». Реестр, паспорт (`acceptance_of`) и ОТК видят одно.
            uow.qc_reviews.set_serial_status(serial.id, SerialStatus.IN_PROGRESS, SerialStatus.DEFECT)
        _audit(uow, serial.id, "production.qc_item_disposed", command.actor, command.now, {
            "attempt": review.attempt, "defect_number": review.defect_number,
            "disposition": command.disposition.value, "act_reference": act})
        if updated.final:
            finalize_task_boxes(uow, task, command.actor, command.now, vswr=command.vswr)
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


# --- Выборочный контроль ОТК (владелец 03.12.2026; ЭТК «Контроль ОТК», `etk_builder.otk_control`) -------------------
#
# Партия — одно производственное задание (ПЗ); позиция изделия в задании — порядок заводских номеров. «Каждое изделие»
# (`all`) — как раньше. «1 шт. на партию» (`batch`) — ОТК проверяет изделие 1, остальные покрыты им; «1 из N»
# (`sample`) — проверяется первое из каждых N, изделие p покрыто образцом s = p − ((p − 1) % N) (группа [s, s + N − 1]);
# «без проверки» (`none`) — изделия принимает ОТК кнопкой по ЭТК, без измерений. Изделие вне выборки, сданное в ОТК,
# принимается «по выборке», когда его образец «Годен» и задание не переведено на сплошной контроль.
# Сплошной контроль (практика ГОСТ Р ИСО 2859-1): «На доработку» или «Брак» ОТК любому изделию задания или негодный
# замер (КСВН или затухание) любого изделия задания — дальше каждое ещё не принятое изделие проверяется само. Негодный
# замер, после которого то же изделие перемерено годно до решения ОТК (переподключение на стенде), не в счёт. Признак не хранится: он выводится из
# попыток ОТК и замеров; принятые раньше изделия остаются принятыми.

SAMPLE_MODES = frozenset({"batch", "sample", "none"})
BY_SAMPLE = "Принято по выборке"
WITHOUT_CHECK = "Принято без проверки по ЭТК"
OUT_OF_SAMPLE = "вне выборки"
VSWR_OUT_OF_SAMPLE = "вне выборки — не меряется"
DECISION_NAMES = {ReviewState.REWORK: "На доработку", ReviewState.REJECTED: "Брак"}


def covering_sample(mode: str, every: int | None, position: int) -> int | None:
    """Позиция образца, которым покрыто изделие `position`: каждое — оно само; 1 на партию — 1; 1 из N —
    p − ((p − 1) % N); без проверки — None."""
    if mode == "none":
        return None
    if mode == "batch":
        return 1
    if mode == "sample":
        every = int(every or 50)
        return position - ((position - 1) % every)
    return position


@dataclass(frozen=True)
class Escalation:
    escalated: bool
    reason: str = ""
    serial_id: UUID | None = None
    at: datetime | None = None


NOT_ESCALATED = Escalation(False)


def _superseded(failed: VswrMeasurement, measurements: Sequence[VswrMeasurement], reviews: Sequence[QcReview]) -> bool:
    """Негодный замер перекрыт: позже то же изделие перемерено годно, и между замерами ОТК его не решало — ни по изделию,
    ни браком коробки (та же попытка ОТК — переподключение на стенде, а не доработка)."""
    start = _aware(failed.measured_at)
    for later in measurements:
        if later.serial_id != failed.serial_id or later.attempt <= failed.attempt or later.outcome is not VswrVerdict.PASS:
            continue
        if later.box_rejects != failed.box_rejects:
            continue
        end = _aware(later.measured_at)
        if not any(review.serial_id == failed.serial_id and review.decided_at is not None
                   and start < _aware(review.decided_at) <= end for review in reviews):
            return True
    return False


def latest_measurements(measurements: Sequence[VswrMeasurement]) -> dict[UUID, VswrMeasurement]:
    """Последний (по попытке) замер каждого изделия."""
    latest: dict[UUID, VswrMeasurement] = {}
    for measurement in measurements:
        current = latest.get(measurement.serial_id)
        if current is None or measurement.attempt > current.attempt:
            latest[measurement.serial_id] = measurement
    return latest


def standing_and_stale(measurements: Sequence[VswrMeasurement]) -> tuple[dict[UUID, VswrMeasurement], set[UUID]]:
    """(последний замер изделий, за которыми он стоит; изделия, переделанные после последнего замера, — нужен новый,
    `vswr.valid_now`) — для «померено N из M» и списков стенда."""
    latest = latest_measurements(measurements)
    standing = {serial_id: item for serial_id, item in latest.items() if valid_now(item) is not None}
    return standing, set(latest) - set(standing)


def failed_latest(measurements: Sequence[VswrMeasurement]) -> set[UUID]:
    """Изделия, последний замер которых негоден (КСВН или затухание): их по выборке не принимают."""
    return {serial_id for serial_id, item in latest_measurements(measurements).items() if item.outcome is VswrVerdict.FAIL}


def conceded(review: QcReview | None) -> bool:
    """Изделие допущено решением о несоответствии «Использовать как есть»."""
    return (review is not None and review.state is ReviewState.REJECTED
            and review.disposition is DefectDisposition.USE_AS_IS)


def numbers_list(serials: Sequence[SerialUnit], limit: int = 5) -> str:
    shown = ", ".join(serial.factory_number or f"№ {serial.position}" for serial in serials[:limit])
    return shown + (f" и ещё {len(serials) - limit}" if len(serials) > limit else "")


def escalation(mode: str, every: int | None, serials: Sequence[SerialUnit], reviews: Sequence[QcReview],
               measurements: Sequence[VswrMeasurement],
               box_rejects: Sequence[tuple[UUID, datetime, str]] = ()) -> Escalation:
    """Переведено ли задание на сплошной контроль: самое раннее «На доработку» / «Брак» ОТК по любому изделию задания —
    и брак коробки, принятой числом (`box_rejects`: изделие, когда, № брака — `uow.qc.box_rejects`), — или негодный замер
    (КСВН или затухание) любого изделия, не перекрытый годным перемером в той же попытке ОТК; «каждое изделие» — не
    бывает. `measurements` — все замеры задания."""
    if mode not in SAMPLE_MODES:
        return NOT_ESCALATED
    by_id = {serial.id: serial for serial in serials}
    found: list[tuple[datetime, str, UUID]] = []
    for review in reviews:
        serial = by_id.get(review.serial_id)
        if serial is None or review.state not in (ReviewState.REWORK, ReviewState.REJECTED) or review.decided_at is None:
            continue
        number = serial.factory_number or f"№ {serial.position}"
        found.append((review.decided_at, f"{number}: «{DECISION_NAMES[review.state]}» ОТК", serial.id))
    for serial_id, rejected_at, defect in box_rejects:
        if (serial := by_id.get(serial_id)) is not None:
            number = serial.factory_number or f"№ {serial.position}"
            found.append((rejected_at, f"{number}: брак коробки {defect} ОТК", serial.id))
    for measurement in measurements:
        serial = by_id.get(measurement.serial_id)
        if serial is None or measurement.outcome is not VswrVerdict.FAIL or _superseded(measurement, measurements, reviews):
            continue
        number = serial.factory_number or f"№ {serial.position}"
        what = "КСВН" if measurement.verdict is VswrVerdict.FAIL else "затухание"
        found.append((measurement.measured_at, f"{number}: {what} не годен", serial.id))
    if not found:
        return NOT_ESCALATED
    at, text, serial_id = min(found, key=lambda item: _aware(item[0]))
    # SQLite отдаёт время без пояса — оно уже время цеха; PostgreSQL — с поясом: показываем по времени цеха.
    shown = at.astimezone(SHOP_TZ) if at.tzinfo is not None else at
    return Escalation(True, f"Сплошной контроль: {text} ({shown:%d.%m.%Y %H:%M})", serial_id, at)


def task_escalation(uow, task_id: UUID, mode: str, every: int | None) -> Escalation:
    """`escalation` по данным задания из базы (изделия, попытки ОТК, замеры КСВН, брак коробок)."""
    if mode not in SAMPLE_MODES:
        return NOT_ESCALATED
    serials = list(uow.serials.list_for_task(task_id))
    return escalation(mode, every, serials, list(uow.qc_reviews.for_task(task_id)), list(uow.vswr.list_for_task(task_id)),
                      _box_rejects(uow, task_id, serials))


def _box_rejects(uow, task_id: UUID, serials: Sequence[SerialUnit]) -> Sequence[tuple[UUID, datetime, str]]:
    """`uow.qc.box_rejects` — только если брак коробкой мог быть: забракованное коробкой изделие уже никогда не «В работе»
    без коробки (в коробке B или R, «На доработке», принято). Свежему заданию лишний запрос не нужен (доска, очередь ВАЦ)."""
    if all(serial.status is SerialStatus.IN_PROGRESS and serial.current_box_id is None for serial in serials):
        return ()
    return uow.qc.box_rejects(task_id)


def accepted_by_sample(review: QcReview | None) -> bool:
    """Изделие принято «по выборке» или «без проверки по ЭТК» (а не своим чек-листом)."""
    return (review is not None and review.state is ReviewState.ACCEPTED
            and (review.reason.startswith(BY_SAMPLE) or review.reason.startswith(WITHOUT_CHECK)))


@dataclass(frozen=True)
class CoveredItem:
    serial: SerialUnit
    sample: SerialUnit | None   # None — режим «без проверки»


def coverable(mode: str, every: int | None, queue: TaskQueue, serials: Sequence[SerialUnit],
              escalated: Escalation, failed: Collection[UUID] = ()) -> list[CoveredItem]:
    """Сданные в ОТК изделия без попыток, которые сейчас можно принять по выборке: образец «Годен» (1 на партию,
    1 из N) или режим «без проверки»; задание на сплошном контроле — ни одного; изделие, чей последний замер негоден
    (`failed`, `failed_latest`), — никогда."""
    if mode not in SAMPLE_MODES or escalated.escalated:
        return []
    by_position = {serial.position: serial for serial in serials}
    found = []
    for serial in queue.waiting:
        if serial.id in failed:
            continue
        if mode == "none":
            found.append(CoveredItem(serial, None))
            continue
        position = covering_sample(mode, every, serial.position)
        if position is None or position == serial.position:
            continue
        sample = by_position.get(position)
        review = queue.latest.get(sample.id) if sample is not None else None
        # Образец, принятый партией ОТК, сам не проверен — изделий своей группы он не покрывает.
        if (review is not None and review.state is ReviewState.ACCEPTED and not accepted_by_sample(review)
                and not accepted_by_batch(review)):
            found.append(CoveredItem(serial, sample))
    return found


@dataclass(frozen=True)
class AcceptBySampleCommand:
    task_id: UUID
    mode: str
    every: int | None
    checklist_of: Callable[[SerialUnit], Sequence[ReviewCheck]]
    etk_revision: int | None
    actor: Actor
    now: datetime
    expected_version: int | None = None   # версия задания на экране; None — без проверки (автоматически)
    strict: bool = False                  # кнопка ОТК: нечего принимать / сплошной контроль — отказ с причиной
    # Свидетель КСВН по ЭТК задания: изделие без годного замера, которого требует ЭТК (своего или образца группы КСВН),
    # по выборке не принимается (`witness_of`).
    vswr: VswrRule = field(kw_only=True)   # обязательно: NO_VSWR — только явно


def _sample_text(mode: str, every: int | None) -> str:
    return "1 шт. на партию" if mode == "batch" else f"1 из {every}"


def accept_by_sample(command: AcceptBySampleCommand, uow) -> list[UUID]:
    """Принять по выборке сданные изделия, покрытые годным образцом (или все сданные — «без проверки»): по изделию
    попытка ОТК «Годен» (контролёр — кто нажал или чьё решение образца её вызвало), чек-лист ЭТК скопирован без
    обязательных строк со значением «вне выборки», причина «Принято по выборке: <№ образца> годен (1 из N)» или
    «Принято без проверки по ЭТК»; журнал `production.qc_item_accepted_by_sample`; коробки — `finalize_task_boxes`.
    → id принятых изделий."""
    if command.mode not in SAMPLE_MODES:
        if command.strict:
            raise ProductionValidationError("ЭТК задания: «Контроль ОТК» — каждое изделие; по выборке принимать нечего")
        return []
    with uow:
        uow.production.lock(command.task_id)
        task = uow.production.get(command.task_id)
        if task is None:
            raise KeyError("Задание не найдено")
        if command.expected_version is not None and task.version != command.expected_version:
            raise ConcurrentProductionUpdate("Задание изменилось — обновите карточку")
        _check_norm_revision(task, command.etk_revision)
        serials = list(uow.serials.list_for_task(task.id))
        measurements = list(uow.vswr.list_for_task(task.id))
        escalated = escalation(command.mode, command.every, serials, list(uow.qc_reviews.for_task(task.id)), measurements,
                               _box_rejects(uow, task.id, serials))
        if escalated.escalated and command.strict:
            raise ProductionValidationError(f"{escalated.reason} — каждое изделие проверяется по чек-листу")
        covered = coverable(command.mode, command.every, _queue(uow, task), serials, escalated,
                            failed_latest(measurements))
        if command.vswr.refusal:
            if command.strict:
                raise VswrMissing(command.vswr.refusal)
            return []
        if not covered:
            if command.strict:
                raise ProductionValidationError("Принимать по выборке нечего: нет сданных изделий с годным образцом")
            return []
        last = latest_measurements(measurements)
        task_reviews = list(uow.qc_reviews.for_task(task.id))
        latest = latest_reviews(task_reviews)
        witnesses = vswr_witnesses(serials, task_reviews, measurements, command.vswr.locked(uow, task.id).witness)
        missing = [item.serial for item in covered
                   if (found := witnesses.get(item.serial.id)) is not None and not found.passes]
        if missing and command.strict:
            raise VswrMissing(f"ЭТК требует замер КСВН, годного нет: " + "; ".join(
                f"{_label(serial)} — {witnesses[serial.id].gap}" for serial in missing[:5])
                + (f" и ещё {len(missing) - 5}" if len(missing) > 5 else "")
                + " — сначала замер на стенде ВАЦ (паспорт без замера не выдаётся)")
        withheld = {serial.id for serial in missing}
        covered = [item for item in covered if item.serial.id not in withheld]
        # Свой годный замер изделия — в строку КСВН его попытки (в паспорт идёт только он).
        measured = {item.serial.id: own for item in covered
                    if (own := standing_vswr(latest.get(item.serial.id), last.get(item.serial.id))) is not None
                    and own.outcome is VswrVerdict.PASS}
        accepted = []
        for item in covered:
            # ЭТК без проверок ОТК — одна строка «Приёмка по ЭТК» (попытка ОТК без строк не бывает).
            checklist = tuple(command.checklist_of(item.serial)) or (ReviewCheck(
                position=1, kind="visual", title="Приёмка по ЭТК", criterion="по технологической документации",
                source="ЭТК «Контроль ОТК»", tools="—", required=False),)
            vswr = measured.get(item.serial.id)
            checks = tuple(replace(check, required=False, result="ok", value=f"{vswr.max_vswr}", vswr_measurement_id=vswr.id,
                                   instrument_id=vswr.instrument_id, checked_by=vswr.inspector_name,
                                   checked_at=vswr.measured_at)
                           if check.kind == "vswr" and vswr is not None else
                           replace(check, required=False,
                                   value=VSWR_OUT_OF_SAMPLE if check.kind == "vswr" else
                                   ("без проверки" if item.sample is None else OUT_OF_SAMPLE))
                           for check in _validated_checklist(checklist))
            if item.sample is None:
                reason = WITHOUT_CHECK
            else:
                number = item.sample.factory_number or f"№ {item.sample.position}"
                reason = f"{BY_SAMPLE}: {number} годен ({_sample_text(command.mode, command.every)})"
            review = QcReview(id=uuid4(), serial_id=item.serial.id, attempt=1, state=ReviewState.ACCEPTED, version=1,
                              etk_revision=command.etk_revision, opened_at=command.now, checks=checks,
                              inspector_id=command.actor.id, inspector_name=command.actor.name,
                              decided_at=command.now, reason=reason)
            uow.qc_reviews.add(review)
            _audit(uow, item.serial.id, "production.qc_item_accepted_by_sample", command.actor, command.now, {
                "mode": command.mode, "every": command.every, "reason": reason,
                "sample_serial_id": str(item.sample.id) if item.sample else None,
                "sample": (item.sample.factory_number or item.sample.serial_number) if item.sample else None})
            accepted.append(item.serial.id)
        finalize_task_boxes(uow, task, command.actor, command.now, vswr=command.vswr)
        uow.commit()
        return accepted


def task_complete(serials: Sequence[SerialUnit], reviews: Sequence[QcReview], quantity: int) -> bool:
    """Все изделия задания решены ОТК (годен, списан, «использовать как есть» или принято коробкой) — ждущих и
    проверяемых нет."""
    if not serials or len(serials) < quantity:
        return False
    latest = latest_reviews(reviews)
    for serial in serials:
        review = latest.get(serial.id)
        if serial.status in (SerialStatus.QC_ACCEPTED, SerialStatus.FINISHED_GOODS):
            continue
        if review is None or not review.final:
            return False
    return True


def finalize_task_boxes(uow, task: ProductionTask, actor: Actor | None, now: datetime, *, vswr: VswrRule, note: str = "") -> list[UUID]:
    """Окончательные решения по изделиям — в коробки ОТК: каждое ещё не привязанное занимает место в первой по сдаче
    коробке; коробка, все места которой заняты решёнными изделиями, принимается ОТК (`inspect_box_in_transaction`) с
    этими номерами — годные и «использовать как есть» годными, списанные браком (решение «Списание» пишется и на
    коробку). Принятое изделие без годного замера, которого требует ЭТК (свидетель по плану ЭТК, `witness_of`: решение
    до 09.12.2026 или образец группы перемерен негодно), места не занимает — его коробка ждёт замера (поздний замер,
    `vswr.record_vswr`), «Принято ОТК» без замера не ставится. Возвращает принятые коробки.

    Партия принята, а кто-то остался ждать (`left_others_waiting`) — ни одна коробка не закрывается, пока ждут: какие изделия в какой
    коробке, ERP не знает, и принятые первыми закрыли бы коробку, в которой лежит неизмеренное (координатор 28.12.2026).

    `actor` — чьё решение закрывает; None — закрывает не решение ОТК, а сдача или замер (`note` — чем, в журнал приёмки коробки):
    принявшим записан `_box_inspector`."""
    boxes = final_boxes(uow.qc_reviews.queue_boxes(task.id), task)
    if not boxes:
        return []
    serials = {item.id: item for item in uow.serials.list_for_task(task.id)}
    reviews = list(uow.qc_reviews.for_task(task.id))
    latest = latest_reviews(reviews)
    if batch_candidates(task_queue(boxes, list(serials.values()), reviews)) and _boxes_on_hold(uow, latest.values()):
        return []
    bound: dict[UUID, list[QcReview]] = {box.id: [] for box in boxes}
    for review in latest.values():
        if review.box_id in bound:
            bound[review.box_id].append(review)

    # Свидетели всех изделий задания — одним запросом замеров (без трасс), а не запросами на каждое изделие.
    witnesses = (vswr_witnesses(list(serials.values()), reviews, uow.vswr.outcomes(task_id=task.id), vswr.planned)
                 if any(review.final and review.accepted_outcome and review.box_id is None for review in latest.values())
                 else {})

    def held(review: QcReview) -> bool:
        if vswr.refusal:   # правила нет — принятое в коробку не идёт, «Принято ОТК» не ставится
            return review.accepted_outcome
        found = witnesses.get(review.serial_id)
        return review.accepted_outcome and found is not None and not found.passes

    pending = sorted((review for review in latest.values()
                      if review.final and review.box_id is None and serials[review.serial_id].current_box_id is None
                      and not held(review)),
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
            defect_character=character, defect_description=description, instrument_ids=(),
            actor=actor or _box_inspector(items), now=now, note=note, accepted_serial_ids=accepted, rejected_serial_ids=tuple(item.serial_id for item in scrapped),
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


# --- Приёмка партией ОТК (владелец 07.12.2026: «принять партию, кроме отсеянных») -------------------------------------
#
# Одно действие на задание (КБ с заводскими номерами): ОТК принимает все сданные в ОТК и ещё не решённые изделия
# (ждут или проверяются), кроме отсеянных и ждущих замера. Ждущее замера (`measure_wait`; владелец 28.12.2026: «принять
# измеренные, а неизмеренные оставить ждать») решения не получает: остаётся в партии, коробка с ним не закрывается.
# Отсеянное — 1–10 дефектов (СТО задания или свой текст) с местом и решение
# «На доработку» / «Брак» — то же правило, что у решения по изделию (`_sift`). Любой режим «Контроля ОТК», и на
# сплошном контроле тоже. Замер КСВН, которого требует ЭТК, обязателен (решение владельца 03.12.2026; исключение агента
# от 07.12 снято координатором 08.12.2026 — `vswr_gaps`, 409); прозвонка и изоляция без записи — предупреждение и
# журнал. Изделие, чей последний замер негоден (или проверка открытой попытки «не годно»), принять нельзя — только
# отсеять.

BY_BATCH = "Принято партией ОТК"
BATCH_VALUE = "партией"
DEFECTS_MAX = 10
LOCATION_MAX = 500
DEFECT_NAME_MAX = 255
DEFECT_CODE_MAX = 32
# Подсказка дефекта для отсева по негодной проверке открытой попытки (СТО ФРАК-001-2026, разд. 4.13).
FAILED_CHECK_CODES = {"continuity": "4.13.1", "insulation": "4.13.3"}


def accepted_by_batch(review: QcReview | None) -> bool:
    """Изделие принято «партией ОТК» (а не своим чек-листом и не по выборке)."""
    return review is not None and review.state is ReviewState.ACCEPTED and review.reason.startswith(BY_BATCH)


def left_others_waiting(uow, reviews: Collection[QcReview]) -> bool:
    """Есть ли среди принятых изделий принятые партией, часть которой осталась ждать: коробки и паспорт партии — когда решены
    остальные. Решает журнал приёмки (`waiting` события `production.qc_item_accepted_by_batch`), а не слова причины."""
    accepted = {review.serial_id: review.attempt for review in reviews if review.state is ReviewState.ACCEPTED}
    return bool(accepted) and any(accepted.get(serial_id) == attempt
                                  for serial_id, attempt in uow.qc_reviews.left_others_waiting(list(accepted)))


def _boxes_on_hold(uow, latest: Collection[QcReview]) -> bool:
    return left_others_waiting(uow, [review for review in latest if review.box_id is None])


def hand_in_waits(uow, task: ProductionTask) -> bool:
    """Есть ли сданные в ОТК и ещё не решённые изделия задания."""
    return bool(batch_candidates(_queue(uow, task)))


@dataclass(frozen=True)
class ReviewDefect:
    """Дефект отсеянного изделия (`production_qc_review_defects`): код и класс СТО (свой текст — без кода), где и что."""
    position: int
    code: str | None
    name: str
    defect_class: str | None
    location: str

    @property
    def title(self) -> str:
        return f"{self.code} {self.name}" if self.code else self.name


@dataclass(frozen=True)
class SiftedItem:
    serial_id: UUID
    decision: str   # rework | reject
    defects: tuple[ReviewDefect, ...]


@dataclass(frozen=True)
class BatchBlock:
    """Почему изделие не принимается партией и что подсказать для отсева (`code` None — подсказки нет)."""
    reason: str
    code: str | None = None
    location: str = ""


def vswr_text(value) -> str:
    return f"{float(value):.2f}".replace(".", ",")


def _mhz_text(value) -> str:
    return f"{int(round(float(value))):,}".replace(",", " ")


def _vswr_place(measurement: VswrMeasurement) -> str:
    norm = f" > {vswr_text(measurement.norm_vswr_max)}" if measurement.norm_vswr_max is not None else ""
    return f"{vswr_text(measurement.max_vswr)} при {_mhz_text(measurement.max_vswr_mhz)} МГц{norm}"


def _loss_place(measurement: VswrMeasurement) -> str:
    if measurement.loss_peak_db is None:
        return "затухание выше нормы"
    location = f"{vswr_text(measurement.loss_peak_db)} дБ"
    if measurement.loss_peak_mhz is not None:
        location += f" при {_mhz_text(measurement.loss_peak_mhz)} МГц"
    if measurement.loss_norm_db is not None:
        location += f" > {vswr_text(measurement.loss_norm_db)} дБ"
    return location


def batch_block(review: QcReview | None, measurement: VswrMeasurement | None) -> BatchBlock | None:
    """Принять партией нельзя: замер текущей попытки негоден (КСВН или затухание), старый «на границе» (нужен новый замер) или ждёт
    подтверждения ОТК (#1151), или проверка открытой попытки «не годно», или её размер вне допуска либо без отметки. `measurement` — замер текущей попытки
    (`attempt_measurement`): замер до «Сдать после доработки» не в счёт — изделие без замера."""
    if measurement is not None and measurement.outcome is VswrVerdict.BORDER:
        return BatchBlock(LEGACY_BORDER)
    if measurement is not None and measurement.outcome is VswrVerdict.HELD:
        return BatchBlock("замер КСВН ждёт подтверждения ОТК")
    if measurement is not None and measurement.outcome is VswrVerdict.FAIL:
        if measurement.incomplete:
            # QUALITY-04: неполный замер — нужен новый, подсказки дефекта нет (та же формулировка, что у «как есть»).
            return BatchBlock(INCOMPLETE, None, measurement.verdict_reason or "замер не покрывает полосу нормы")
        if measurement.verdict is VswrVerdict.FAIL:
            return BatchBlock("последний замер КСВН негоден", "5.8.1", _vswr_place(measurement))
        return BatchBlock("последний замер: затухание выше нормы", "5.8.2", _loss_place(measurement))
    if review is not None and review.state is ReviewState.OPEN:
        failed = next((check for check in review.checks if check.result == "fail"), None)
        if failed is not None:
            code = FAILED_CHECK_CODES.get(failed.kind)
            return BatchBlock(f"«{failed.title}» — не годно", code,
                              (failed.value or f"{failed.title}: не годно") if code else "")
    if (beyond := size_beyond(review)) is not None:
        return BatchBlock(f"«{beyond.title}»: {beyond.value} мм вне допуска")
    if (unmarked := size_unmarked(review)) is not None:
        return BatchBlock(f"«{unmarked.title}»: {unmarked.value} мм без отметки — отметьте «Годно» или «Не годно»")
    return None


_CRIMP_HEIGHT = re.compile(r"высот\S* обжима", re.IGNORECASE)
_LENGTH = re.compile(r"длин", re.IGNORECASE)
_PART_LENGTH = re.compile(r"зачист|разделк|луж|трубк", re.IGNORECASE)


def dimension_defect(check: ReviewCheck, codes: Collection[str]) -> tuple[str | None, str, str]:
    """Дефект из «Размеров — не годно»: (код, имя, измеренное и требование). Код СТО — только когда вид размера назван
    однозначно и код есть в дефектах задания; иначе без кода, под именем самой проверки. То же правило, что в окне изделия
    (`QcItemWindow.dimensionDefect`)."""
    criterion = "; ".join(dict.fromkeys(part.strip() for part in check.criterion.split("; ") if part.strip()))
    text = f"{check.title} {criterion}"
    height = _CRIMP_HEIGHT.search(text) is not None
    length = _LENGTH.search(text) is not None and _PART_LENGTH.search(text) is None
    code = None if height == length else "4.3.14" if height else "4.1.1"
    value = check.value.strip()
    place = "; ".join(filter(None, (f"{value} мм" if value else "", f"требование: {criterion}" if criterion else "")))
    return code if code in codes else None, f"{check.title} — не годно", place[:LOCATION_MAX]


def batch_suggestions(review: QcReview | None, measurement: VswrMeasurement | None,
                      codes: Collection[str]) -> list[tuple[str | None, str, str]]:
    """Дефекты для отсева изделия, которое партией не принять (`batch_block`), — по одному на каждую проверку «не годно»:
    КСВН, затухание, строки открытой попытки. (код из дефектов задания или None, имя, место). Неполный замер — не дефект
    (QUALITY-04): для него подсказки нет."""
    found: list[tuple[str | None, str, str]] = []
    if measurement is not None and measurement.outcome is VswrVerdict.FAIL:
        if measurement.verdict is VswrVerdict.FAIL and not measurement.incomplete:
            found.append(("5.8.1", "КСВН вне нормы", _vswr_place(measurement)))
        if measurement.loss_verdict is LossVerdict.FAIL:
            found.append(("5.8.2", "Затухание сборки выше нормы", _loss_place(measurement)))
    for check in review.checks if review is not None and review.state is ReviewState.OPEN else ():
        if check.result != "fail" and not out_of_tolerance(check):
            continue
        if check.kind == "dimensions":
            found.append(dimension_defect(check, codes))
        elif check.kind in FAILED_CHECK_CODES:
            found.append((FAILED_CHECK_CODES[check.kind], f"{check.title} — не годно",
                          check.value or f"{check.title}: не годно"))
    return [(code if code in codes else None, name, place) for code, name, place in found][:DEFECTS_MAX]


def missing_measurements(checks: Sequence[ReviewCheck], measurement: VswrMeasurement | None, *,
                         vswr_required: bool, in_sample: bool) -> tuple[str, ...]:
    """Замеры, которых ЭТК требует от этого изделия, а их нет — ключи колонок окна «Принять партию»:
    КСВН — по правилу ЭТК «Контроль КСВН» (`vswr_required`, `etk_builder.vswr_required`: требует и при «Контроль ОТК —
    без проверки»), нет замера текущей попытки (`attempt_measurement`); прозвонка и изоляция — пункты ОТК, только у
    изделия, которое ОТК проверяет само (`in_sample`: «каждое», образец выборки, сплошной контроль), строка не записана.
    Прозвонку и изоляцию окно только предупреждает, журнал помнит; без замера КСВН партия не принимается
    (`vswr_gaps`, 409)."""
    missing = ["vswr"] if vswr_required and measurement is None else []
    if in_sample:
        missing += [kind for kind in ("continuity", "insulation")
                    if any(check.kind == kind and check.required and check.result is None for check in checks)]
    return tuple(missing)


def batch_candidates(queue: TaskQueue) -> list[SerialUnit]:
    """Сданные в ОТК и ещё не решённые изделия задания: без попытки (ждут) или с открытой попыткой (проверяются) —
    по порядку заводских номеров. На доработке, в браке и уже решённые — не здесь."""
    open_ = [serial for serial in queue.reviewed
             if (review := queue.latest.get(serial.id)) is not None and review.state is ReviewState.OPEN]
    return sorted((*open_, *queue.waiting), key=lambda serial: serial.position)


def not_handed(serials: Sequence[SerialUnit], queue: TaskQueue) -> int:
    """Изделия задания, которые цех ещё не сдал в ОТК: без попытки ОТК, не в очереди и не приняты коробкой."""
    waiting = {serial.id for serial in queue.waiting}
    return sum(1 for serial in serials if serial.id not in waiting and queue.latest.get(serial.id) is None
               and serial.status is SerialStatus.IN_PROGRESS and serial.current_box_id is None)


def attempt_measurement(serial: SerialUnit, review: QcReview | None, reviews: Sequence[QcReview],
                        last: VswrMeasurement | None) -> VswrMeasurement | None:
    """Замер текущей попытки ОТК изделия (`review` — его последняя попытка): первая — любой последний замер, после
    доработки — только сделанный после «Сдать после доработки»; иначе None (изделие без замера)."""
    if last is None:
        return None
    attempt = review.attempt if review is not None and review.state is ReviewState.OPEN else (
        (review.attempt + 1) if review is not None else 1)
    return current_vswr(last, vswr_since([item for item in reviews if item.serial_id == serial.id], attempt))


# --- Замер КСВН при приёмке партией (QUALITY-06, -M01; координатор 08.12.2026 по решению владельца 03.12.2026) --------
#
# Партией принимается только изделие, чей свидетель КСВН годен (`witness_of`, правило одно для всех путей); иначе — 409
# со списком (`VswrMissing`), ничего не принимается. Решает замер свидетеля, а не решение ОТК по нему: отсеять образец в
# этой же партии покрытие его группы не снимает (сплошной контроль после отсева — для следующих решений, `escalation`).


@dataclass(frozen=True)
class VswrGap:
    """Изделие без годного замера КСВН, которого требует ЭТК: его свидетель (`witness_of`) не годен."""
    serial: SerialUnit
    witness: VswrWitness

    @property
    def text(self) -> str:
        return self.witness.gap or ""


def vswr_gaps(serials: Collection[SerialUnit], witnesses: Mapping[UUID, VswrWitness | None]) -> list[VswrGap]:
    return [VswrGap(serial, found) for serial in serials
            if (found := witnesses.get(serial.id)) is not None and not found.passes]


def vswr_gaps_message(gaps: Sequence[VswrGap]) -> str:
    """Отказ «Принять партию» (409): какие изделия без своего годного замера, чьи образцы не в порядке и что делать."""
    own = [gap.serial for gap in gaps if gap.witness.own]
    samples: dict[int, tuple[VswrWitness, list[SerialUnit]]] = {}
    for gap in gaps:
        if not gap.witness.own:
            samples.setdefault(gap.witness.position, (gap.witness, []))[1].append(gap.serial)
    parts = []
    if own:
        parts.append(f"нет годного замера КСВН у {len(own)} шт.: {numbers_list(own)}")
    if samples:
        parts.append("; ".join(f"{witness.gap} (за ним {numbers_list(covered, 3)})"
                               for witness, covered in list(samples.values())[:5]))
    actions = []
    if own:
        actions.append(f"измерьте КСВН изделий {numbers_list(own)} на стенде ВАЦ")
    if samples:
        actions.append("измерьте годно образец " + ", ".join(witness.number for witness, _ in samples.values()))
    todo = ", ".join(actions)
    return ("Принять партию нельзя — ЭТК требует замер КСВН, паспорт без годного замера не выдаётся (решение владельца "
            f"03.12.2026): {'; '.join(parts)}. {todo[:1].upper()}{todo[1:]} или снимите непокрытые изделия с "
            "приёмки (отсейте)")


@dataclass(frozen=True)
class AcceptBatchCommand:
    task_id: UUID
    expected_version: int
    sifted: tuple[SiftedItem, ...]
    checklist_of: Callable[[SerialUnit], Sequence[ReviewCheck]]
    etk_revision: int | None
    actor: Actor
    now: datetime
    # Изделия, которые контролёр видел в окне; None — без проверки. Другой набор — партия изменилась (409).
    expected_items: frozenset[UUID] | None = None
    # Изделия, которые остаются ждать замера или отметки размера: решения по ним нет, в журнал не идут. None — окно до
    # 28.12.2026: все не отсеянные принимаются, изделие без годного замера — отказ. Сервер проверяет обе стороны: оставленное
    # и правда ждёт сейчас (`measure_wait`), принимаемое проходит то же правило; иначе — «партия изменилась», ничего не записано.
    waiting: frozenset[UUID] | None = None
    # Чего из требуемого ЭТК не мерили у принимаемого изделия (`missing_measurements` с правилом задания) — в журнал.
    missing_of: Callable[[SerialUnit, Sequence[ReviewCheck], VswrMeasurement | None], tuple[str, ...]] = (
        lambda _serial, _checks, _measurement: ())
    # Свидетель КСВН по ЭТК задания (`otk_sample.vswr_rule`, `witness_of`); NO_VSWR — КСВН не проверяется.
    vswr: VswrRule = field(kw_only=True)   # обязательно: NO_VSWR — только явно


@dataclass(frozen=True)
class BatchAcceptResult:
    accepted: tuple[UUID, ...]
    rework: tuple[UUID, ...]
    rejected: tuple[UUID, ...]
    defect_numbers: tuple[str, ...]
    # Остались ждать замера — решения по ним нет.
    waiting: tuple[UUID, ...] = ()
    # Принятые без записи прозвонки / изоляции, которых требует ЭТК (`missing_measurements`; без КСВН партия не принимается).
    unmeasured: tuple[UUID, ...] = ()


def _number(serial: SerialUnit) -> str:
    return serial.factory_number or f"№ {serial.position}"


def _validated_sift(item: SiftedItem, serial: SerialUnit) -> tuple[ReviewDefect, ...]:
    if item.decision not in ("rework", "reject"):
        raise ProductionValidationError("Решение по отсеянному изделию — «На доработку» или «Брак»")
    if not 1 <= len(item.defects) <= DEFECTS_MAX:
        raise ProductionValidationError(f"{_number(serial)}: у отсеянного изделия — от 1 до {DEFECTS_MAX} дефектов")
    defects = []
    for position, defect in enumerate(item.defects, 1):
        code = str(defect.code or "").strip() or None
        name = str(defect.name or "").strip()
        location = str(defect.location or "").strip()
        if not name:
            raise ProductionValidationError(f"{_number(serial)}: укажите дефект")
        if code is not None and len(code) > DEFECT_CODE_MAX:
            raise ProductionValidationError(f"{_number(serial)}: код дефекта длиннее {DEFECT_CODE_MAX} знаков")
        if len(name) > DEFECT_NAME_MAX:
            raise ProductionValidationError(f"{_number(serial)}: дефект длиннее {DEFECT_NAME_MAX} знаков")
        if not location:
            raise ProductionValidationError(f"{_number(serial)}: укажите, где и что именно (дефект «{name}»)")
        if len(location) > LOCATION_MAX:
            raise ProductionValidationError(f"{_number(serial)}: «где и что» длиннее {LOCATION_MAX} знаков")
        defects.append(ReviewDefect(position=position, code=code, name=name,
                                    defect_class=(str(defect.defect_class or "").strip()[:DEFECT_CODE_MAX] or None),
                                    location=location))
    return tuple(defects)


def defect_texts(defects: Sequence[ReviewDefect]) -> tuple[str, str, str]:
    """(причина доработки, характер брака, описание брака) из дефектов — одно правило для изделия и для партии."""
    return ("; ".join(f"{defect.title}: {defect.location}" for defect in defects), defects[0].title[:DEFECT_NAME_MAX],
            "; ".join(defect.location for defect in defects))


def defects_journal(defects: Sequence[ReviewDefect]) -> list[dict]:
    return [{"code": defect.code, "name": defect.name, "class": defect.defect_class, "location": defect.location}
            for defect in defects]


def _batch_checks(checks: Sequence[ReviewCheck], measurement: VswrMeasurement | None) -> tuple[ReviewCheck, ...]:
    """Чек-лист принятого партией: проверенное по изделию остаётся как есть; КСВН — годный замер текущей попытки, если
    он есть (ссылка на замер); остальное — «партией», не обязательно (в паспорт не идёт — значения не выдумываются)."""
    rows = []
    for check in checks:
        if check.kind == "vswr" and measurement is not None:
            rows.append(replace(check, required=False, result="ok", value=f"{measurement.max_vswr}",
                                vswr_measurement_id=measurement.id, instrument_id=measurement.instrument_id,
                                checked_by=measurement.inspector_name or "ВАЦ", checked_at=measurement.measured_at))
        elif check.result is not None and check.kind != "vswr":
            rows.append(check)
        else:
            rows.append(replace(check, required=False, value=BATCH_VALUE, result=None, checked_by="", checked_at=None,
                                vswr_measurement_id=None))
    return tuple(rows)


SIFT_ADVICE = ". Отсейте их с дефектом"


def _changed(command: AcceptBatchCommand, refusal: QcRefused) -> Exception:
    """Окно назвало, кто ждёт замера, и остальных обещало принять: отказ по изделию значит, что с тех пор его перемерили или
    проверили, — окно устарело (показать новое), а не «отсейте»: совет прежнего окна в текст не идёт."""
    if command.waiting is None:
        return refusal
    return ConcurrentProductionUpdate(f"Партия изменилась — обновите окно. {str(refusal).removesuffix(SIFT_ADVICE)}")


def accept_batch(command: AcceptBatchCommand, uow) -> BatchAcceptResult:
    """«Принять партию»: в одной транзакции под замком задания (версия задания — как на экране) отсеянные изделия —
    «На доработку» / «Брак» с дефектами (`production_qc_review_defects`), ждущие замера (`command.waiting`) — без решения,
    остальные сданные в ОТК — «Годен» с причиной «Принято партией ОТК»; журнал `production.qc_item_decided` (отсеянные, `batch`) и
    `production.qc_item_accepted_by_batch`; коробки — `finalize_task_boxes`."""
    with uow:
        uow.production.lock(command.task_id)
        task = uow.production.get(command.task_id)
        if task is None:
            raise KeyError("Задание не найдено")
        if task.version != command.expected_version:
            raise ConcurrentProductionUpdate("Задание изменилось — обновите окно")
        _check_norm_revision(task, command.etk_revision)
        serials = {serial.id: serial for serial in uow.serials.list_for_task(task.id)}
        reviews = list(uow.qc_reviews.for_task(task.id))
        queue = _queue(uow, task)
        candidates = batch_candidates(queue)
        ids = {serial.id for serial in candidates}
        if command.expected_items is not None and command.expected_items != ids:
            raise ConcurrentProductionUpdate("Партия изменилась — обновите окно")
        sifted: dict[UUID, tuple[SiftedItem, tuple[ReviewDefect, ...]]] = {}
        for item in command.sifted:
            serial = serials.get(item.serial_id)
            if serial is None:
                raise ProductionValidationError("Отсеянное изделие не из этого задания — обновите окно")
            if item.serial_id in sifted:
                raise ProductionValidationError(f"{_number(serial)}: изделие отсеяно дважды")
            if item.serial_id not in ids:
                raise ProductionValidationError(f"{_number(serial)} не в очереди ОТК задания — обновите окно")
            sifted[item.serial_id] = (item, _validated_sift(item, serial))
        if not candidates:
            raise ProductionValidationError("Принимать нечего: сданных в ОТК и не решённых изделий задания нет")
        left = command.waiting or frozenset()
        if left - ids:
            raise ConcurrentProductionUpdate("Партия изменилась — обновите окно")
        if left & sifted.keys():
            raise ProductionValidationError(f"{_number(serials[next(iter(left & sifted.keys()))])}: изделие и отсеяно, и оставлено "
                                            "ждать замера")
        if left and not sifted and left == ids:
            raise ProductionValidationError("Принимать нечего: все сданные изделия ждут замера или отметки размера")
        remaining = [serial for serial in candidates if serial.id not in left]
        measurements = list(uow.vswr.list_for_task(task.id))
        last = latest_measurements(measurements)
        blocked = [(serial, block) for serial in remaining if serial.id not in sifted
                   and (block := batch_block(queue.latest.get(serial.id), attempt_measurement(
                       serial, queue.latest.get(serial.id), reviews, last.get(serial.id)))) is not None]
        if blocked:
            # Отказ по состоянию изделий (409, как и `VswrMissing` этого же POST): 422 — только неверный ввод.
            raise _changed(command, QcRefused(
                "Принять нельзя — " + "; ".join(f"{_number(serial)}: {block.reason}" for serial, block in blocked[:5])
                + (f" и ещё {len(blocked) - 5}" if len(blocked) > 5 else "") + SIFT_ADVICE))
        if command.vswr.refusal and any(serial.id not in sifted for serial in remaining):
            raise VswrMissing(command.vswr.refusal)   # отсеять с дефектом можно, принять — нет
        witnesses = vswr_witnesses(list(serials.values()), reviews, measurements,
                                   command.vswr.locked(uow, task.id).witness)
        waits = {serial.id: measure_wait(queue.latest.get(serial.id), witnesses.get(serial.id)) for serial in candidates if serial.id in left}
        if resolved := [serial for serial in candidates if serial.id in left and not waits[serial.id]]:
            raise ConcurrentProductionUpdate(f"Партия изменилась — обновите окно: уже не ждут {numbers_list(resolved)}")
        gaps = vswr_gaps([serial for serial in remaining if serial.id not in sifted], witnesses)
        if gaps:
            raise _changed(command, VswrMissing(vswr_gaps_message(gaps)))
        accepted, rework, rejected, numbers, unmeasured = [], [], [], [], []
        reason = BY_BATCH + (f", отсеяно {len(sifted)} из {len(candidates)}" if sifted else "") + (
            ", ждут " + ", ".join(f"{what} {count}" for what, count in (
                ("отметки размера", sum(word == WAIT_SIZE for word in waits.values())),
                ("замера", sum(word != WAIT_SIZE for word in waits.values()))) if count) if left else "")
        for serial in remaining:
            latest = queue.latest.get(serial.id)
            review = latest if latest is not None and latest.state is ReviewState.OPEN else None
            if review is None:
                # Ждёт ОТК без попытки: попытка открывается сейчас с чек-листом ЭТК изделия (без строк — «Приёмка по ЭТК»).
                # ЭТК не прочитана (`refusal`): сюда доходят только отсеянные — их решение без строк чек-листа.
                checklist = () if command.vswr.refusal else tuple(command.checklist_of(serial)) or (ReviewCheck(
                    position=1, kind="visual", title="Приёмка по ЭТК", criterion="по технологической документации",
                    source="ЭТК «Контроль ОТК»", tools="—", required=False),)
                review = QcReview(id=uuid4(), serial_id=serial.id, attempt=(latest.attempt + 1) if latest else 1,
                                  state=ReviewState.OPEN, version=1, etk_revision=command.etk_revision,
                                  opened_at=command.now, checks=_validated_checklist(checklist) if checklist else ())
                fresh_review = True
            else:
                fresh_review = False
            decided = dict(inspector_id=command.actor.id, inspector_name=command.actor.name,
                           decided_at=command.now, version=review.version + 1)
            if serial.id in sifted:
                item, defects = sifted[serial.id]
                if fresh_review:
                    uow.qc_reviews.add(review)
                text, character, description = defect_texts(defects)
                updated, found = _sift(uow, serial, review, item.decision, decided, reason=text,
                                       defect_character=character, defect_description=description)
                uow.qc_reviews.save(updated, review.version)
                uow.qc_reviews.add_defects(updated.id, defects)
                _audit(uow, serial.id, "production.qc_item_decided", command.actor, command.now, {
                    "attempt": review.attempt, "decision": item.decision, "batch": True, **found,
                    "defects": defects_journal(defects), **({"etk": ETK_UNREAD_NOTE} if command.vswr.refusal else {})})
                (rework if item.decision == "rework" else rejected).append(serial.id)
                if updated.defect_number:
                    numbers.append(updated.defect_number)
                continue
            measurement = attempt_measurement(serial, review, reviews, last.get(serial.id))
            if measurement is not None and measurement.outcome is not VswrVerdict.PASS:
                measurement = None   # «ждёт подтверждения» / «на границе» — не годный замер: в паспорт не идёт
            missing = command.missing_of(serial, review.checks, measurement)
            if missing:
                unmeasured.append(serial.id)
            updated = replace(review, state=ReviewState.ACCEPTED, reason=reason,
                              checks=_batch_checks(review.checks, measurement), **decided)
            if fresh_review:
                uow.qc_reviews.add(replace(updated, version=1))
            else:
                uow.qc_reviews.save(updated, review.version)
            _audit(uow, serial.id, "production.qc_item_accepted_by_batch", command.actor, command.now, {
                "attempt": review.attempt, "reason": reason, "accepted": len(remaining) - len(sifted),
                "sifted": len(sifted), **({"waiting": len(left)} if left else {}), "vswr_measurement_id": str(measurement.id) if measurement else None,
                "unmeasured": list(missing)})
            accepted.append(serial.id)
        if not left:   # кто-то ждёт — ни одной коробки: их закроет нажатие, после которого ждущих нет
            finalize_task_boxes(uow, task, command.actor, command.now, vswr=command.vswr)
        uow.commit()
        return BatchAcceptResult(tuple(accepted), tuple(rework), tuple(rejected), tuple(numbers),
                                 waiting=tuple(serial.id for serial in candidates if serial.id in left), unmeasured=tuple(unmeasured))
