"""Брак коробки ОТК поштучно (план «ОТК: возврат доработки по коробке»: шаг T1 — журнал и счёт, шаг T2 — возврат
доработки, допуск «как есть» и замена решения; 22.12.2026).

Приёмка коробки партией с браком (`quality.inspect_box_in_transaction`) пишет в журнал `production_qc_rejected_pieces`
строку на каждое забракованное изделие — в той же транзакции, что «Брак» изделия и проверка ОТК. Строка открыта, пока
судьба изделия не решена до конца, и закрывается исходом. Состояния изделия (P0–P5 плана):

| Состояние (`piece_state`) | Изделие | Строка журнала | Кто переводит |
|---|---|---|---|
| P0 pending — брак ждёт решения | «Брак», в коробке B | открыта | приёмка ОТК коробки B |
| P1 rework — на доработке | «На доработке», без коробки | открыта, `released_at` | решение «Доработка» |
| P2 rechecking — сдано после доработки | «В работе», в коробке R | открыта, `rework_box_id` = R | «Сдать после доработки» |
| P3a — принято после доработки | «Принято ОТК», в коробке R | `accepted` | приёмка ОТК коробки R |
| P3b — снова брак | «Брак», в коробке R | `rejected_again`, новая строка P0 проверки R | приёмка ОТК коробки R |
| P4 scrapped — списано | «Брак», в коробке своей проверки | `scrapped` | «Списание», «Списать остаток доработки» |
| P5 conceded — допущено «как есть» | «Принято ОТК», в новой коробке C | `conceded`, `rework_box_id` = C | «Использовать как есть» |
| use_as_is — «как есть» до шага T2 | «Брак», в коробке B | открыта | только старые решения |

Ничего не открывается само; статус задания не меняется — «КБ готов» на доске только вычисляется (`box_reject_counts`):
«Доработка» не списание — изделие должно КБ, пока его не примут снова, не допустят «как есть» или не спишут.

Коробка R («Сдать после доработки») и коробка C («как есть») — `ProductionBox.submitted` финальной операции БЕЗ строк
`production_outputs`: «сделано» операции (`execution._made`) и сдачи не растут, это те же штуки коробки B. Коробка B не
меняется никогда (она может быть уже на складе ГП — `accept_into_stock` повторно её не принимает). Замеры КСВН изделия
до выдачи в доработку не в счёт (`vswr.valid_now`, как `qc_items.vswr_since`): измеренному нужен новый годный замер. При
КСВН по выборке изделие, которое не мерили ни разу, идёт по замеру образца группы — первой попытки образца, до его
первого брака коробкой (`qc_items.sample_vswr`): образец после доработки — свидетель только себе, как и при доработке по
изделию.
Принять R и допустить «как есть» можно только через проверки ОТК (`box_vswr_guard`, `box_use_as_is_refusal`) — отказ
проверки отменяет команду целиком.

Коробки R и C — в журнале (`rework_box_id`): счёт штук по коробкам (`production_plan.final_pieces`) их штук не
добавляет — это штуки коробки B (`BoxJournal`); штуки брака B, которые ещё должны КБ, не покрывают «Готово».

Каждая команда идёт под замком задания (`uow.production.lock`) и сверяет версию брака (`pieces_version`: решение и
строки журнала, прочитанные под замком) — устаревший запрос получает 409, а не другое число.

Один читатель — `box_reject_counts` — у доски ОТК (`workflows/qc_board_projects.py`, `workflows/qc_items_api.py`) и
карточки проекта (`workflows/project_now.read_defects`): три места показывают одно и то же.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal
from enum import Enum
import hashlib
import logging
from typing import Any, Callable, Iterable, Mapping, Protocol, Sequence
from uuid import UUID, uuid4

from app.shared.clock import shop_day
from app.shared.events import AuditEvent
from app.shared.identity import Actor

from .application import ConcurrentProductionUpdate, kb_launched, launched_text
from .domain import ProductionStatus, ProductionTask, ProductionValidationError
from .plan import kit_stage_key
from .traceability import (
    BoxStatus,
    DefectDisposition,
    ProductionBox,
    QcDecision,
    QcInspection,
    SerialStatus,
    SerialUnit,
    factory_number_key,
)


class PieceOutcome(str, Enum):
    SCRAPPED = "scrapped"
    ACCEPTED = "accepted"            # шаг T2: принято ОТК после доработки (коробка R)
    CONCEDED = "conceded"            # шаг T2: допущено «как есть» (новая коробка C)
    REJECTED_AGAIN = "rejected_again"  # шаг T2: снова брак по коробке R — новая строка той проверки


@dataclass(frozen=True)
class RejectedPiece:
    """Строка журнала с тем, что нужно счёту: задание (через коробку проверки) и решение по браку коробки."""
    inspection_id: UUID
    serial_id: UUID
    task_id: UUID
    disposition: DefectDisposition | None
    outcome: PieceOutcome | None = None
    released_at: datetime | None = None
    rework_box_id: UUID | None = None
    closed_at: datetime | None = None
    closed_by: str | None = None

    @property
    def open(self) -> bool:
        return self.outcome is None

    @property
    def at_rework(self) -> bool:
        """P1: выдано в доработку («На доработке», без коробки) и ещё не сдано в коробку R."""
        return self.outcome is None and self.rework_box_id is None and self.released_at is not None


PIECE_STATES = ("pending", "rework", "rechecking", "use_as_is", "scrapped", "conceded")


def piece_state(piece: RejectedPiece) -> str | None:
    """Состояние изделия брака коробки (таблица в начале модуля); None — изделие ушло из этого брака (принято после
    доработки или снова забраковано: его считает проверка коробки R)."""
    if piece.outcome is PieceOutcome.SCRAPPED:
        return "scrapped"
    if piece.outcome is PieceOutcome.CONCEDED:
        return "conceded"
    if piece.outcome is not None:
        return None
    if piece.rework_box_id is not None:
        return "rechecking"
    if piece.disposition is None:
        return "pending"
    if piece.disposition is DefectDisposition.REWORK:
        return "rework"
    if piece.disposition is DefectDisposition.USE_AS_IS:
        return "use_as_is"
    # «Списание» закрывает открытые строки в той же транзакции (`SqlAlchemyQcRepository.add_decision`): открытой
    # строки под ним не бывает; встретилась бы — считается списанной, как решение и говорит.
    return "scrapped"


@dataclass
class BoxRejectCounts:
    """Брак коробок одного задания поштучно. `states` — состояние каждого изделия (для КБ по изделиям)."""
    pending: int = 0
    rework: int = 0
    rechecking: int = 0
    use_as_is: int = 0
    scrapped: int = 0
    conceded: int = 0
    states: dict[UUID, str] = field(default_factory=dict)

    @property
    def written_off(self) -> int:
        """Выбыло из тиража КБ: списано, и «как есть» старых решений (до шага T2 — как считали раньше). Допущенное
        «как есть» шага T2 принято коробкой C — его считает её приёмка, не брак."""
        return self.scrapped + self.use_as_is

    @property
    def defects(self) -> int:
        """«Брак» карточки проекта: ждёт решения + выбыл; штуки на доработке и сданные после неё — не брак."""
        return self.pending + self.written_off


def count_pieces(pieces: Iterable[RejectedPiece]) -> dict[UUID, BoxRejectCounts]:
    """Свёртка строк журнала по заданиям. У изделия считается одна строка: открытая, иначе закрытая списанием или
    допуском (принятые после доработки и снова забракованные строки — не этого брака)."""
    result: dict[UUID, BoxRejectCounts] = {}
    for piece in sorted(pieces, key=lambda item: item.open):   # закрытые раньше: открытая строка изделия — последней
        state = piece_state(piece)
        if state is None:
            continue
        counts = result.setdefault(piece.task_id, BoxRejectCounts())
        setattr(counts, state, getattr(counts, state) + 1)
        counts.states[piece.serial_id] = state
    return result


class PieceRepository(Protocol):
    def rejected_pieces(self, task_ids: Sequence[UUID]) -> list[RejectedPiece]: ...
    def owed_task_ids(self) -> set[UUID]: ...


def box_reject_counts(uow, task_ids: Sequence[UUID]) -> dict[UUID, BoxRejectCounts]:
    """Брак коробок заданий поштучно — один запрос на 500 заданий (`uow.qc.rejected_pieces`); у задания без брака
    коробок строки нет."""
    ids = list(dict.fromkeys(task_ids))
    return count_pieces(uow.qc.rejected_pieces(ids)) if ids else {}


@dataclass(frozen=True)
class BoxJournal:
    """Коробки в журнале брака коробки — для счёта штук по коробкам (`production_plan.final_pieces`, одно правило для
    всех): `returned` — коробки R («Сдать после доработки») и C («как есть»): их штуки — те же штуки коробки B, чья
    `quantity` их уже держит, и не добавляются никогда; `owed` — коробка B → штук её брака, которые ещё должны КБ (ждут
    решения, на доработке, сданы в R и не приняты; снова забракованные — тоже: должны по новой строке)."""
    returned: frozenset[UUID] = frozenset()
    owed: Mapping[UUID, int] = field(default_factory=dict)


def box_journal(rows: Iterable[tuple[UUID, UUID, UUID | None, str | None, str | None]]) -> BoxJournal:
    """(изделие, коробка проверки, коробка R / C строки, исход, решение по браку) всех строк журнала → `BoxJournal`.
    Должное изделие считается у коробки B — первой коробки, забраковавшей его (не R: брак R — то же изделие). Открытая
    строка старого решения «как есть» (до шага T2) — выбыла из тиража, как у `BoxRejectCounts.written_off`, не должна."""
    rows = list(rows)
    returned = frozenset(row[2] for row in rows if row[2] is not None)
    origin: dict[UUID, UUID] = {}
    open_serials: set[UUID] = set()
    for serial_id, box_id, rework_box, outcome, disposition in rows:
        if box_id not in returned:
            origin[serial_id] = box_id
        legacy_as_is = disposition == DefectDisposition.USE_AS_IS.value and rework_box is None
        if outcome is None and not legacy_as_is:
            open_serials.add(serial_id)
    return BoxJournal(returned, dict(Counter(origin[serial] for serial in open_serials if serial in origin)))


BOX_REJECT_REFUSALS = {
    "pending": "Брак записан приёмкой коробки ОТК и ждёт решения — решение принимается по коробке, а не по изделию",
    "rework": "Изделие на доработке по браку коробки — решение принимается по коробке",
    "rechecking": "Изделие сдано после доработки по браку коробки — решение принимается по коробке",
    "use_as_is": "По браку коробки решено «Использовать как есть» — решение принимается по коробке",
}
SCRAPPED_BY_BOX = ("Брак записан приёмкой коробки ОТК: решения ОТК по изделию нет, решать по нему нечего — "
                   "изделие уже списано коробкой")
# Закрытая строка — у каждого исхода своя правда (ревью #1564, повторное: «списано» у принятого — неправда).
CLOSED_REFUSALS = {
    PieceOutcome.SCRAPPED: SCRAPPED_BY_BOX,
    PieceOutcome.ACCEPTED: "Изделие принято ОТК коробкой после доработки по браку коробки — решать по нему нечего",
    PieceOutcome.CONCEDED: ("По браку коробки изделие допущено «Использовать как есть» по акту и принято ОТК — решать "
                            "по нему нечего"),
    PieceOutcome.REJECTED_AGAIN: ("Изделие снова забраковано приёмкой коробки после доработки — решение принимается по "
                                  "той коробке"),
}
OUTCOME_WORDS = {
    PieceOutcome.SCRAPPED: "списано",
    PieceOutcome.ACCEPTED: "принято ОТК после доработки",
    PieceOutcome.CONCEDED: "допущено «Использовать как есть»",
    PieceOutcome.REJECTED_AGAIN: "снова забраковано после доработки",
}


def _latest_closed(pieces: Sequence[RejectedPiece]) -> RejectedPiece | None:
    """Последняя закрытая строка изделия; «снова брак» уступает строке той же минуты (новая проверка — позже по смыслу)."""
    closed = [piece for piece in pieces if not piece.open]
    return max(closed, key=lambda piece: (piece.closed_at or datetime.min,
                                          piece.outcome is not PieceOutcome.REJECTED_AGAIN), default=None)


def piece_refusal(uow, serial) -> str | None:
    """Отказ решать по изделию, забракованному коробкой, — словами его состояния в журнале брака (одним запросом):
    открытая строка — её состояние (ждёт решения, на доработке, сдано после доработки); закрытая — её исход (принято
    после доработки, допущено «как есть», списано, снова брак). Строк нет: «Брак» — «списано коробкой» (брак до
    журнала), иначе None — изделие не из брака коробки."""
    pieces = [piece for piece in uow.qc.rejected_pieces([serial.task_id]) if piece.serial_id == serial.id]
    if not pieces:
        return SCRAPPED_BY_BOX if getattr(serial, "status", None) is SerialStatus.DEFECT else None
    state = next((piece_state(piece) for piece in pieces if piece.open), None)
    if state is not None:
        return BOX_REJECT_REFUSALS.get(state, SCRAPPED_BY_BOX)
    last = _latest_closed(pieces)
    return CLOSED_REFUSALS[last.outcome] if last is not None and last.outcome is not None else SCRAPPED_BY_BOX


@dataclass(frozen=True)
class PieceNote:
    """Изделие брака коробки для окна КБ и карточки изделия ОТК (решения ОТК по самому изделию нет): `state`, `name` —
    состояние плитки и его слова ("" — как без журнала: «Брак — приёмка коробкой»); `refusal` — почему его нельзя
    проверять и решать по изделию, пока оно идёт путём коробки (тот же текст, что у отказа команды); "" — путь пройден."""
    state: str = ""
    name: str = ""
    refusal: str = ""


CLOSED_NAMES = {PieceOutcome.ACCEPTED: "Принято из доработки", PieceOutcome.CONCEDED: "Допущено «как есть»"}


def piece_notes(uow, task_id: UUID) -> dict[UUID, PieceNote]:
    """Изделие → `PieceNote` по журналу брака коробок задания (один запрос, `rejection_facts`). Изделия вне журнала и
    списанного — нет."""
    rows: dict[UUID, list[RejectedPiece]] = {}
    boxes: dict[UUID, tuple] = {}
    for pieces, rework in uow.qc.rejection_facts([task_id]).values():
        boxes.update(rework)
        for piece in pieces:
            rows.setdefault(piece.serial_id, []).append(piece)
    found: dict[UUID, PieceNote] = {}
    for serial_id, pieces in rows.items():
        piece = next((item for item in pieces if item.open), None)
        if piece is None:
            last = _latest_closed(pieces)
            if last is not None and last.outcome in CLOSED_NAMES:
                found[serial_id] = PieceNote("accepted", CLOSED_NAMES[last.outcome])
            continue
        state = piece_state(piece)
        refusal = BOX_REJECT_REFUSALS.get(state or "", SCRAPPED_BY_BOX)
        if state == "rework":
            found[serial_id] = PieceNote("rework", "На доработке — сдать коробкой", refusal)
        elif state == "rechecking":
            number, code = boxes[piece.rework_box_id][:2]
            found[serial_id] = PieceNote("waiting", f"Ждёт ОТК в коробке {code or number}", refusal)
        else:
            found[serial_id] = PieceNote(refusal=refusal)
    return found


def box_reject_refusal(uow, serial) -> str:
    """`piece_refusal` изделия «Брак» без решения по изделию (строк нет — «списано коробкой»)."""
    return piece_refusal(uow, serial) or SCRAPPED_BY_BOX


# --- Брак, решённый по изделиям ------------------------------------------------------------------------------------

ITEMS_REFUSAL = ("Брак {number} ОТК решал по изделиям — решение по изделию принимается в карточке изделия, а не по браку "
                 "коробки")


def items_refusal(uow, inspection: QcInspection) -> str:
    """Брак коробки, который ОТК решил ПО ИЗДЕЛИЯМ (`qc_items.finalize_task_boxes`: у его штук есть попытки ОТК изделий),
    командами брака коробки не решается: у каждого изделия своё решение. Проверяется сам брак
    (`SqlAlchemyQcRepository.rejected_by_items`), а не задание: попытка ОТК другого изделия того же КБ брак, принятый
    числом, не закрывает — иначе его штуки не решить ни по коробке, ни по изделию. Одна проверка для решения (и «как
    есть»), исправления, сдачи после доработки и «Списать остаток»; отмене сдачи она не нужна — та лишь возвращает
    штуки на доработку. "" — можно."""
    return (ITEMS_REFUSAL.format(number=inspection.defect_number or "коробки")
            if uow.qc.rejected_by_items(inspection.id) else "")


def check_by_box(uow, inspection: QcInspection) -> None:
    if refusal := items_refusal(uow, inspection):
        raise ProductionValidationError(refusal)


# --- Версия брака коробки --------------------------------------------------------------------------------------------


def pieces_version(decision: QcDecision | None, pieces: Iterable[RejectedPiece]) -> str:
    """Версия брака коробки для команд по нему: решение (слово и акт) и состояние каждой строки журнала. Отдаётся в
    GET, команда сверяет её под замком задания — что-то изменилось после загрузки формы → 409. Время не входит:
    оно меняется только вместе с состоянием."""
    head = f"{decision.id}|{decision.disposition.value}|{decision.act_reference}" if decision is not None else "-"
    rows = sorted(f"{piece.serial_id}|{int(piece.released_at is not None)}|{piece.rework_box_id or ''}|"
                  f"{piece.outcome.value if piece.outcome else ''}" for piece in pieces)
    return hashlib.sha256("\n".join([head, *rows]).encode("utf-8")).hexdigest()[:16]


def _label(inspection: QcInspection) -> str:
    return inspection.defect_number or "коробки"


def _stale(inspection: QcInspection) -> ConcurrentProductionUpdate:
    return ConcurrentProductionUpdate(f"Брак {_label(inspection)} изменился после загрузки — обновите страницу")


def _closed_by(actor: Actor) -> str:
    return (actor.name or "").strip()[:255] or str(actor.id)


@dataclass(frozen=True)
class BoxReject:
    """Брак коробки, прочитанный под замком задания: проверка, её коробка, задание, решение и строки журнала."""
    inspection: QcInspection
    box: ProductionBox
    task: ProductionTask
    decision: QcDecision | None
    pieces: tuple[RejectedPiece, ...]

    @property
    def version(self) -> str:
        return pieces_version(self.decision, self.pieces)

    @property
    def label(self) -> str:
        return _label(self.inspection)

    def check(self, version: str | None) -> None:
        """`version` — что видел человек (None — без проверки: старый клиент окна решения)."""
        if version is not None and version != self.version:
            raise _stale(self.inspection)


def locked_reject(uow, inspection_id: UUID) -> BoxReject:
    """Брак коробки под замком задания — тем же, что у приёмки коробки ОТК и «Списать остаток доработки»: строки
    брака задания меняет одна транзакция за раз; решение и строки читаются после замка (свежими)."""
    inspection = uow.qc.get(inspection_id)
    if inspection is None:
        raise KeyError(f"QC inspection not found: {inspection_id}")
    box = uow.boxes.get(inspection.box_id)
    if box is None:
        raise KeyError(f"Production box not found: {inspection.box_id}")
    uow.production.lock(box.task_id)
    task = uow.production.get(box.task_id)
    if task is None:
        raise KeyError(f"Production task not found: {box.task_id}")
    return BoxReject(inspection, box, task, uow.qc.decision_for(inspection.id),
                     tuple(uow.qc.rejected_pieces_of(inspection.id)))


AcceptedGuard = Callable[[Any, ProductionTask, Sequence[SerialUnit]], None]


# --- Переходы изделий (в транзакции вызывающего, под замком задания) -------------------------------------------------


def _place(piece: RejectedPiece, box_id: UUID) -> tuple[SerialStatus, UUID | None]:
    """Где изделие строки сейчас: на доработке — без коробки; иначе «Брак» в коробке своей проверки."""
    return (SerialStatus.REWORK, None) if piece.at_rework else (SerialStatus.DEFECT, box_id)


def _move(uow, reject: BoxReject, pieces: Sequence[RejectedPiece], target: tuple[SerialStatus, UUID | None]) -> None:
    """Изделия строк — из их места (`_place`) в `target`; хоть одно не там — брак изменился (409), ничего не пишется."""
    groups: dict[tuple[SerialStatus, UUID | None], list[UUID]] = {}
    for piece in pieces:
        groups.setdefault(_place(piece, reject.box.id), []).append(piece.serial_id)
    for place, ids in groups.items():
        if place != target and uow.serials.relocate(ids, place, target) != len(ids):
            raise _stale(reject.inspection)


def release_pieces(uow, reject: BoxReject, pieces: Sequence[RejectedPiece], now: datetime) -> int:
    """«Доработка» (P0 или P4 → P1): изделие «На доработке» без коробки (как `qc_items.dispose_item`), строка открыта с
    `released_at` — замеры КСВН до этой минуты не в счёт. Списанная строка открывается снова только этой командой
    (решение «Списание» исправлено на «Доработка»)."""
    if not pieces:
        return 0
    _move(uow, reject, pieces, (SerialStatus.REWORK, None))
    ids = [piece.serial_id for piece in pieces]
    if uow.qc.release_pieces(reject.inspection.id, ids, now) != len(ids):
        raise _stale(reject.inspection)
    return len(ids)


def scrap_pieces(uow, reject: BoxReject, pieces: Sequence[RejectedPiece], actor: Actor, now: datetime) -> int:
    """«Списание» открытых строк без коробки R (P0, P1 → P4): изделие с доработки — снова «Брак» в коробке своей
    проверки; строка закрыта `scrapped`."""
    if not pieces:
        return 0
    _move(uow, reject, pieces, (SerialStatus.DEFECT, reject.box.id))
    ids = [piece.serial_id for piece in pieces]
    if uow.qc.close_pieces(reject.inspection.id, ids, PieceOutcome.SCRAPPED, now, _closed_by(actor)) != len(ids):
        raise _stale(reject.inspection)
    return len(ids)


CONCESSION_TEXT = "Допуск по браку {number}"


def concede_pieces(uow, reject: BoxReject, pieces: Sequence[RejectedPiece], act: str, actor: Actor, now: datetime,
                   guard: AcceptedGuard | None) -> ProductionBox:
    """«Использовать как есть» (P0, P1 или P4 → P5): НОВАЯ коробка C финальной операции (без сдач), принята ОТК сразу —
    проверка «принято n, брак 0» с текстом «Допуск по браку Б-N: акт»; изделия «Принято ОТК» в ней, строки — `conceded`.
    Коробка B не меняется. Сначала проверка годного замера КСВН (`guard`, тот же `box_vswr_guard`, что у приёмки
    коробки; замеры до выдачи в доработку не в счёт) — отказ отменяет допуск целиком, до любой записи. Паспорта —
    обычным событием приёмки коробки (`quality.publish_box_accepted`)."""
    from .quality import publish_box_accepted

    task = reject.task
    by_id = {serial.id: serial for serial in uow.serials.list_for_task(task.id)}
    chosen = [by_id[piece.serial_id] for piece in pieces if piece.serial_id in by_id]
    if not pieces or len(chosen) != len(pieces):
        raise _stale(reject.inspection)
    if guard is not None:
        guard(uow, task, chosen)
    final = task.final_operation
    count = len(pieces)
    submitted = ProductionBox.submitted(
        task_id=task.id, operation_id=final.id, item=task.item, operation_position=final.position,
        operator_id=actor.id, number=uow.boxes.reserve_number(), good=Decimal(count), actor=actor.name, now=now,
        code=uow.boxes.reserve_code(project=task.project, item=task.item, operator_id=actor.id, day=shop_day(now)))
    box = submitted.qc_accept(Decimal(0), actor.name, now)
    uow.boxes.save(box)
    uow.qc.add(QcInspection(
        id=uuid4(), box_id=box.id, inspector_id=actor.id, inspected_at=now, accepted=count, rejected=0,
        defect_number=None, defect_character="",
        defect_description=f"{CONCESSION_TEXT.format(number=reject.label)}: {act}", instrument_ids=()))
    _move(uow, reject, pieces, (SerialStatus.QC_ACCEPTED, box.id))
    # Строки — `conceded` с коробкой C (`rework_box_id`): счёт штук по коробкам знает, что C — штуки коробки B.
    ids = [piece.serial_id for piece in pieces]
    if uow.qc.concede_pieces(reject.inspection.id, ids, box.id, now, _closed_by(actor)) != count:
        raise _stale(reject.inspection)
    uow.audit.add(AuditEvent(
        id=uuid4(), aggregate_id=box.id, event_type="production.qc_accepted", actor=actor, occurred_at=now, details={
            "number": box.number, "status": [submitted.status.value, box.status.value], "accepted": count,
            "rejected": 0, "defect_number": None, "instrument_ids": [], "concession": reject.label,
        }))
    publish_box_accepted(uow, box.id, task.id, count, actor, now)
    return box


def decide_pieces(uow, reject: BoxReject, disposition: DefectDisposition, act: str, actor: Actor, now: datetime,
                  guard: AcceptedGuard | None) -> tuple[int, ProductionBox | None]:
    """Первое решение по браку коробки — изделиям (P0): «Доработка» выдаёт их монтажнику, «как есть» допускает новой
    коробкой C. «Списание» закрывает строки само (`SqlAlchemyQcRepository.add_decision`). → (штук, коробка C)."""
    waiting = [piece for piece in reject.pieces if piece.open and piece.rework_box_id is None]
    if disposition is DefectDisposition.REWORK:
        return release_pieces(uow, reject, waiting, now), None
    if disposition is DefectDisposition.USE_AS_IS and waiting:
        return len(waiting), concede_pieces(uow, reject, waiting, act, actor, now, guard)
    return len(waiting), None


# --- «Сдать после доработки» по браку коробки (P1 → P2) --------------------------------------------------------------

QC_REWORK_HANDED_IN = "production.qc_rework_handed_in"


@dataclass(frozen=True)
class HandInBoxReworkCommand:
    inspection_id: UUID
    numbers: tuple[str, ...]   # заводские или серийные номера, как их набрал / отсканировал монтажник
    version: str               # версия брака (`pieces_version`), которую видел человек
    actor: Actor
    now: datetime
    privileged: bool = False   # мастер или администратор — за любого; иначе участник задания


@dataclass(frozen=True)
class HandInResult:
    box: ProductionBox
    serial_ids: tuple[UUID, ...]
    rest: int                  # осталось на доработке по этому браку
    version: str


def _resolve(uow, task: ProductionTask, serials: Sequence[SerialUnit], text: str) -> SerialUnit:
    """Изделие задания по номеру: заводской (ключ скана — регистр, «K/К», нули k) или серийный; чужое задание и
    неизвестный номер — отказ, называющий номер."""
    key = factory_number_key(text)
    for serial in serials:
        if key is not None and serial.factory_number and factory_number_key(serial.factory_number) == key:
            return serial
        if serial.serial_number.upper() == text.upper():
            return serial
    other = uow.serials.by_number(text)
    if other is not None and other.task_id != task.id:
        owner = uow.production.get(other.task_id)
        raise ProductionValidationError(
            f"Изделие {text} — из задания {owner.number if owner is not None else 'другого'}, а не {task.number}")
    raise ProductionValidationError(f"Изделия {text} нет в задании {task.number} — проверьте номер")


def _not_on_rework(uow, reject: BoxReject, text: str, piece: RejectedPiece | None) -> str:
    if piece is None:
        return f"Изделие {text} не забраковано приёмкой с браком {reject.label} — сдавать его после доработки нечего"
    if piece.open and piece.rework_box_id is not None:
        box = uow.boxes.get(piece.rework_box_id)
        where = (box.code or box.number) if box is not None else "после доработки"
        return f"Изделие {text} уже сдано после доработки — ждёт ОТК в коробке {where}"
    if piece.open:
        return f"Изделие {text} не выдано в доработку по браку {reject.label} — сначала решение «Доработка»"
    return f"Изделие {text} по браку {reject.label} уже {OUTCOME_WORDS[piece.outcome]}"


def hand_in_box_rework(command: HandInBoxReworkCommand, uow) -> HandInResult:
    """«Сдать после доработки» по браку коробки: штуки, выданные в доработку (P1), — по номерам в НОВУЮ коробку R
    финальной операции, без сдач (`production_outputs`): «сделано» и сдачи не растут. Изделия «В работе» в коробке R,
    строки журнала — с `rework_box_id`; коробка R ждёт ОТК, как любая сданная, и принимается той же приёмкой коробки
    (`quality.inspect_box_in_transaction`). Меньше штук, чем на доработке, — можно (остальное остаётся должным); больше,
    чужой номер, номер не с доработки этого брака — отказ с номером. Участник задания; `privileged` (правка
    производства, администратор) — вместо участия."""
    texts = [str(item or "").strip() for item in command.numbers]
    texts = [item for item in texts if item]
    if not texts:
        raise ProductionValidationError("Укажите номера изделий, сданных после доработки")
    from .qc_items import NotTaskMember, task_members

    with uow:
        reject = locked_reject(uow, command.inspection_id)
        task = reject.task
        check_by_box(uow, reject.inspection)
        reject.check(command.version)
        if not command.privileged and command.actor.id not in task_members(task):
            raise NotTaskMember("Сдать после доработки может участник задания, мастер или администратор")
        if task.status is ProductionStatus.CANCELLED:
            raise ProductionValidationError(f"Задание {task.number} отменено — сдавать после доработки некуда")
        if reject.decision is None or reject.decision.disposition is not DefectDisposition.REWORK:
            raise ProductionValidationError(
                f"Сдать после доработки можно только брак коробки с решением «Доработка», а у {reject.label} — "
                + (f"«{reject.decision.disposition.value}»" if reject.decision is not None else "решения нет"))
        on_rework = {piece.serial_id: piece for piece in reject.pieces if piece.at_rework}
        if not on_rework:
            raise ProductionValidationError(f"По браку {reject.label} на доработке штук нет — сдавать нечего")
        if len(set(texts)) > len(on_rework):
            raise ProductionValidationError(
                f"По браку {reject.label} на доработке {len(on_rework)} шт, а номеров {len(set(texts))} — "
                "больше, чем на доработке, не сдаётся")
        serials = list(uow.serials.list_for_task(task.id))
        by_serial = {piece.serial_id: piece for piece in reject.pieces}
        chosen: list[UUID] = []
        for text in texts:
            serial = _resolve(uow, task, serials, text)
            if serial.id in chosen:
                raise ProductionValidationError(f"Изделие {text} указано дважды")
            if serial.id not in on_rework:
                raise ProductionValidationError(_not_on_rework(uow, reject, text, by_serial.get(serial.id)))
            chosen.append(serial.id)
        final = task.final_operation
        box = ProductionBox.submitted(
            task_id=task.id, operation_id=final.id, item=task.item, operation_position=final.position,
            operator_id=command.actor.id, number=uow.boxes.reserve_number(), good=Decimal(len(chosen)),
            actor=command.actor.name, now=command.now,
            code=uow.boxes.reserve_code(project=task.project, item=task.item, operator_id=command.actor.id,
                                        day=shop_day(command.now)))
        uow.boxes.save(box)
        if uow.serials.relocate(chosen, (SerialStatus.REWORK, None), (SerialStatus.IN_PROGRESS, box.id)) != len(chosen):
            raise _stale(reject.inspection)
        if uow.qc.set_rework_box(reject.inspection.id, chosen, box.id) != len(chosen):
            raise _stale(reject.inspection)
        rest = len(on_rework) - len(chosen)
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=reject.inspection.id, event_type=QC_REWORK_HANDED_IN, actor=command.actor,
            occurred_at=command.now, details={
                "defect_number": reject.inspection.defect_number, "box": box.code or box.number,
                "task_number": task.number, "numbers": texts, "handed": len(chosen), "rest": rest,
                "box_id": str(box.id), "serial_ids": [str(value) for value in chosen],
            }))
        after = pieces_version(reject.decision, uow.qc.rejected_pieces_of(reject.inspection.id))
        uow.commit()
        return HandInResult(box, tuple(chosen), rest, after)


# --- Приёмка ОТК коробки R (P2 → P3a / P3b) — из `quality.inspect_box_in_transaction` ------------------------------


def rework_box_pieces(uow, box_id: UUID) -> frozenset[UUID]:
    """Изделия, сданные в коробку R после доработки (открытые строки с этой коробкой). Пусто — коробка обычная."""
    pieces = getattr(uow.qc, "pieces_in_rework_box", None)
    return frozenset(piece.serial_id for piece in pieces(box_id)) if pieces is not None else frozenset()


def close_rework_box(uow, box_id: UUID, accepted: Sequence[UUID], rejected: Sequence[UUID], actor: Actor,
                     now: datetime) -> None:
    """Приёмка коробки R: годные — строки `accepted`, брак — `rejected_again` (его новые строки пишет приёмка — после
    этого, чтобы у изделия была одна открытая строка)."""
    for ids, outcome in ((accepted, PieceOutcome.ACCEPTED), (rejected, PieceOutcome.REJECTED_AGAIN)):
        if ids and uow.qc.close_rework_pieces(box_id, ids, outcome, now, _closed_by(actor)) != len(ids):
            raise ConcurrentProductionUpdate("Коробка после доработки изменилась — обновите страницу")


# --- «Отменить сдачу после доработки» (P2 → P1) ----------------------------------------------------------------------

QC_REWORK_HAND_IN_CANCELLED = "production.qc_rework_hand_in_cancelled"
RETURN_REFUSAL = ("Коробка {box} — сдача после доработки по браку {number}: вернуть её монтажнику нельзя. Ошибочную "
                  "сдачу отменяет «Отменить сдачу после доработки» (штуки снова на доработке), остальное решает приёмка "
                  "ОТК")


def journal_box_refusal(uow, box) -> str:
    """Почему коробку из журнала брака (R ждёт ОТК) нельзя «Вернуть…» монтажнику (`execution.return_box`): «Исправить»
    правит сдачу, а у коробки R сдач нет — она застряла бы. "" — коробка не из журнала."""
    finder = getattr(uow.qc, "pieces_in_rework_box", None)
    pieces = list(finder(box.id)) if finder is not None else []
    if not pieces:
        return ""
    inspection = uow.qc.get(pieces[0].inspection_id)
    return RETURN_REFUSAL.format(box=box.code or box.number or box.id,
                                 number=(inspection.defect_number if inspection is not None else "") or "коробки")


@dataclass(frozen=True)
class CancelHandInCommand:
    box_id: UUID              # коробка R — одна сдача после доработки одного брака
    expected_version: int     # версия коробки R, которую видел человек (принята ОТК, исправлено решение — 409)
    reason: str
    actor: Actor
    now: datetime
    privileged: bool = False  # мастер или администратор; иначе — тот, кто сдал (участник задания)


@dataclass(frozen=True)
class CancelHandInResult:
    inspection_id: UUID
    serial_ids: tuple[UUID, ...]
    version: str              # версия брака после отмены


def cancel_box_rework_hand_in(command: CancelHandInCommand, uow) -> CancelHandInResult:
    """«Отменить сдачу после доработки» по браку коробки (образец — `execution.cancel_rework_hand_in` брака цеха):
    сдача по ошибке, пока ОТК не принимал коробку R. Штуки снова «На доработке» без коробки (P1, строки без коробки R,
    `released_at` — эта минута: замер, сделанный в R, после новой переделки не в счёт),
    коробка R удаляется так же, как отменённая сдача брака цеха (`SqlAlchemyBoxRepository.holds` пуст —
    `delete_with_outputs`; сдач у R нет). Всё о сдаче — в журнал действий (`production.qc_rework_hand_in_cancelled`);
    outbox нет. Тот, кто сдал (участник задания), мастер или администратор; версия коробки — защита от устаревшей формы."""
    reason = str(command.reason or "").strip()
    if not reason:
        raise ProductionValidationError("Укажите, почему отменяется сдача после доработки")
    if len(reason) > 2000:
        raise ProductionValidationError("Причина — не длиннее 2000 знаков")
    from .qc_items import NotTaskMember, task_members

    with uow:
        box = uow.boxes.get(command.box_id)
        if box is None:
            raise KeyError(f"Production box not found: {command.box_id}")
        held = list(uow.qc.pieces_in_rework_box(box.id))
        if not held:
            if uow.qc.by_box(box.id) is not None:
                raise ProductionValidationError(
                    f"Коробку {box.code or box.number} ОТК уже принял — отменить сдачу нельзя")
            raise ProductionValidationError(
                f"Коробка {box.code or box.number} — не сдача после доработки брака коробки: отменять нечего")
        reject = locked_reject(uow, held[0].inspection_id)
        if reject.decision is None or reject.decision.disposition is not DefectDisposition.REWORK:
            # Под «Списанием» штука из R не вернётся на доработку: ни сдать, ни списать её было бы нечем (тупик).
            raise ProductionValidationError(
                f"Решение по браку {reject.label} уже «{reject.decision.disposition.value if reject.decision else '—'}» — "
                "коробку после доработки решает приёмка ОТК")
        box = uow.boxes.fresh(command.box_id)
        if box is None:
            raise ConcurrentProductionUpdate("Сдачу после доработки уже отменили — обновите страницу")
        if box.version != command.expected_version:
            raise ConcurrentProductionUpdate("Коробка после доработки изменилась — обновите страницу")
        label = box.code or box.number
        if uow.qc.by_box(box.id) is not None:
            raise ProductionValidationError(f"Коробку {label} ОТК уже принял — отменить сдачу нельзя")
        mine = command.actor.id == box.operator_id and command.actor.id in task_members(reject.task)
        if not command.privileged and not mine:
            raise NotTaskMember("Отменить сдачу после доработки может тот, кто сдал, мастер или администратор")
        held = [piece for piece in reject.pieces if piece.open and piece.rework_box_id == box.id]
        ids = [piece.serial_id for piece in held]
        if not ids:
            raise _stale(reject.inspection)
        if uow.serials.relocate(ids, (SerialStatus.IN_PROGRESS, box.id), (SerialStatus.REWORK, None)) != len(ids):
            raise _stale(reject.inspection)
        if uow.qc.clear_rework_box(box.id, ids, command.now) != len(ids):
            raise _stale(reject.inspection)
        reasons = list(uow.boxes.holds(box.id))
        if box.status is not BoxStatus.OPERATOR_CLOSED or box.consumed or box.reserved or box.rejected or reasons:
            raise ProductionValidationError(
                f"Сдачу после доработки не отменить: коробка {label} — "
                + "; ".join(reasons or [f"она «{box.status.value}»"]))
        numbers = [serial.factory_number or serial.serial_number for serial in uow.serials.list_for_task(reject.task.id)
                   if serial.id in set(ids)]
        uow.boxes.delete_with_outputs(box.id)
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=reject.inspection.id, event_type=QC_REWORK_HAND_IN_CANCELLED, actor=command.actor,
            occurred_at=command.now, details={
                # Плоско, не объектом: журнал действий показывает ключи с подписью (`auditLabels.ts`).
                "defect_number": reject.inspection.defect_number, "box": label, "task_number": reject.task.number,
                "numbers": numbers, "pieces": len(ids), "operator": box.closed_by or "",
                "handed_in_at": box.created_at.isoformat(), "reason": reason,
                "box_id": str(box.id), "serial_ids": [str(value) for value in ids],
            }))
        version = pieces_version(reject.decision, uow.qc.rejected_pieces_of(reject.inspection.id))
        uow.commit()
        return CancelHandInResult(reject.inspection.id, tuple(ids), version)


# --- «Исправить решение» по браку коробки ----------------------------------------------------------------------------

QC_REJECTION_REPLACED = "production.qc_rejection_replaced"
CONCEDED_FINAL = ("Допуск «Использовать как есть» по браку {number} уже принят ОТК новой коробкой{box} — паспорта "
                  "изделий поставлены в печать; исправить решение нельзя")


@dataclass(frozen=True)
class ReplaceBoxDecisionCommand:
    inspection_id: UUID
    disposition: DefectDisposition
    act_reference: str
    version: str
    actor: Actor
    now: datetime
    # Те же проверки, что у первого решения «как есть» (`decide_qc_rejection`): класс дефекта СТО и замер КСВН.
    use_as_is_refusal: Callable[[QcInspection], str] | None = None
    accepted_guard: AcceptedGuard | None = None
    # Тираж КБ задания (`launchable.kb_runs`; None — не задан): сказать, что с исправлением запущено больше него.
    kb_run: Callable[[ProductionTask], int | None] | None = None


@dataclass(frozen=True)
class RunOverrun:
    """Списанное сняли, а вместо него уже запустили: по КБ запущено больше тиража. Исправлению не мешает."""
    kb: str
    launched: int      # занимает тираж — без списанного ОТК
    written_off: int   # ещё списано по КБ другими решениями
    run: int
    replacements: tuple[str, ...]  # не отменённые задания КБ, запущенные после списания

    @property
    def over(self) -> int:
        return self.launched - self.run

    @property
    def text(self) -> str:
        return (f"По {self.kb} теперь {launched_text(self.launched, self.written_off, self.run)} — на {self.over} больше тиража"
                + (f": замена уже запущена ({', '.join(self.replacements)})" if self.replacements else ""))


@dataclass(frozen=True)
class ReplaceResult:
    decision: QcDecision
    pieces: int
    box: ProductionBox | None
    version: str
    overrun: RunOverrun | None = None


def _kb_launched(uow, task: ProductionTask) -> tuple[list[ProductionTask], int, int]:
    return kb_launched(task.project, kit_stage_key(task.project, task.item), uow)


def _run_to_warn(command: ReplaceBoxDecisionCommand, task: ProductionTask) -> int | None:
    """Тираж КБ для предупреждения. Его читают из техкарт и карточек проектов — чужая сломанная карта исправлению решения не
    мешает: не прочиталось — в журнал ошибок, решение записывается без предупреждения."""
    if command.kb_run is None:
        return None
    try:
        return command.kb_run(task)
    except Exception:  # noqa: BLE001 — предупреждение не важнее самого решения
        logging.exception("Тираж %s %s не прочитан: решение по браку исправляется без сверки с тиражом", task.project, task.item)
        return None


def _concession_box(uow, reject: BoxReject) -> str:
    """Коробка C допуска «как есть» по журналу брака (`rework_box_id` строки `conceded`) — код для отказа."""
    box_id = next((piece.rework_box_id for piece in reject.pieces
                   if piece.outcome is PieceOutcome.CONCEDED and piece.rework_box_id), None)
    box = uow.boxes.get(box_id) if box_id is not None else None
    return f" {box.code or box.number}" if box is not None else ""


def _affected(uow, reject: BoxReject, target: DefectDisposition) -> list[RejectedPiece]:
    """Штуки, которые решение ещё держит в созданном им состоянии, — их и переводит исправление (отказ — словами)."""
    before = reject.decision.disposition
    number = reject.label
    if before is DefectDisposition.REWORK:
        rest = [piece for piece in reject.pieces if piece.open and piece.rework_box_id is None]
        moved = [piece for piece in reject.pieces if not (piece.open and piece.rework_box_id is None)]
        if target is DefectDisposition.SCRAP:
            if not rest:
                raise ProductionValidationError(
                    f"По браку {number} на доработке штук нет — исправлять нечего: сданные после доработки решает "
                    "ОТК приёмкой их коробки")
            return rest
        if moved:
            raise ProductionValidationError(
                f"По браку {number} {len(moved)} шт уже сданы после доработки или списаны — «Использовать как есть» "
                "можно, только пока все штуки на доработке")
        return rest
    if before is DefectDisposition.SCRAP:
        scrapped = [piece for piece in reject.pieces if piece.outcome is PieceOutcome.SCRAPPED]
        if len(scrapped) != len(reject.pieces):
            raise ProductionValidationError(
                f"По браку {number} не все штуки в списании ({len(reject.pieces) - len(scrapped)} шт уже нет) — "
                "исправить решение нельзя")
        if not scrapped:
            raise ProductionValidationError(f"По браку {number} штук в журнале нет — исправлять нечего")
        return scrapped
    # «Использовать как есть»: до шага T2 только записывалось (строки открыты, штуки «Брак» в коробке B) — такое
    # исправляется; допуск шага T2 уже принят коробкой C и ушёл в паспорта — нет.
    legacy = [piece for piece in reject.pieces if piece.open and piece.rework_box_id is None
              and piece.released_at is None]
    if not legacy or len(legacy) != len(reject.pieces):
        raise ProductionValidationError(CONCEDED_FINAL.format(number=number, box=_concession_box(uow, reject)))
    return legacy


def replace_box_decision(command: ReplaceBoxDecisionCommand, uow) -> ReplaceResult:
    """«Исправить решение» по браку коробки (образец — `execution.scrap_rework_rest`): решение одно (UNIQUE) — оно
    меняется на новое слово с новым актом, прежнее — в журнале действий (`production.qc_rejection_replaced`, плоские
    ключи «решение было», «акт был», «решил», «когда решено»). Переводятся только штуки, которые решение ещё держит в
    созданном им состоянии: «Доработка» → «Списание» — штуки на доработке (P1 → P4; сданные после доработки решает
    приёмка их коробки R); другие направления — только пока ни одна штука не ушла дальше. «Как есть» — новая коробка C
    через проверки ОТК; допуск, уже принятый коробкой C (шаг T2), не исправляется. Открытые коробки R этого брака
    получают новую версию: форма приёмки R, открытая до исправления, устарела. Право — правка производства."""
    act = str(command.act_reference or "").strip()
    if not act:
        raise ProductionValidationError("Для исправления решения по браку ОТК укажите акт или основание")
    with uow:
        reject = locked_reject(uow, command.inspection_id)
        check_by_box(uow, reject.inspection)
        reject.check(command.version)
        decision = reject.decision
        if decision is None:
            raise ProductionValidationError(f"По браку {reject.label} решения ещё нет — исправлять нечего")
        if decision.disposition is command.disposition:
            raise ProductionValidationError(f"Решение по браку {reject.label} уже «{decision.disposition.value}»")
        pieces = _affected(uow, reject, command.disposition)
        # Снятое «Списание» снова занимает тираж. Замок задания держит и замок проекта (`production.lock`): запуск замены
        # либо уже виден здесь, либо дождётся исправления и получит отказ по тиражу.
        run = _run_to_warn(command, reject.task) if decision.disposition is DefectDisposition.SCRAP else None
        before = _kb_launched(uow, reject.task)[1] if run is not None else 0
        concession = None
        if command.disposition is DefectDisposition.USE_AS_IS:
            if command.use_as_is_refusal is not None and (refusal := command.use_as_is_refusal(reject.inspection)):
                from .resource_claims import ResourceConflict

                raise ResourceConflict(refusal)
            concession = concede_pieces(uow, reject, pieces, act, command.actor, command.now, command.accepted_guard)
        elif command.disposition is DefectDisposition.REWORK:
            release_pieces(uow, reject, pieces, command.now)
        else:
            scrap_pieces(uow, reject, pieces, command.actor, command.now)
        after = QcDecision(id=decision.id, inspection_id=decision.inspection_id, disposition=command.disposition,
                           decided_by=command.actor.name, decided_at=command.now, act_reference=act)
        if not uow.qc.replace_decision(decision, after):
            raise _stale(reject.inspection)
        for box_id in sorted({piece.rework_box_id for piece in reject.pieces if piece.open and piece.rework_box_id},
                             key=str):
            waiting = uow.boxes.fresh(box_id)
            if waiting is not None and waiting.status in (BoxStatus.OPERATOR_CLOSED, BoxStatus.CONFIRMED):
                uow.boxes.save(replace(waiting, version=waiting.version + 1))
        overrun = None
        if run is not None:
            tasks, launched, written_off = _kb_launched(uow, reject.task)
            if launched > max(run, before):
                overrun = RunOverrun(str(reject.task.item).rsplit(".", 1)[-1], launched, written_off, run, tuple(
                    task.number for task in sorted(tasks, key=lambda item: item.number)
                    if task.status is not ProductionStatus.CANCELLED and task.id != reject.task.id
                    and task.created_at >= decision.decided_at))
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=reject.inspection.id, event_type=QC_REJECTION_REPLACED, actor=command.actor,
            occurred_at=command.now, details={
                # Плоско, не объектом: журнал действий показывает ключи с подписью (`auditLabels.ts`).
                "defect_number": reject.inspection.defect_number, "box": reject.box.code or reject.box.number,
                "before_disposition": decision.disposition.value, "before_act_reference": decision.act_reference,
                "before_decided_by": decision.decided_by, "before_decided_at": decision.decided_at.isoformat(),
                "disposition": command.disposition.value, "act_reference": act, "pieces": len(pieces),
                "concession_box": (concession.code or concession.number) if concession is not None else None,
                "serial_ids": [str(piece.serial_id) for piece in pieces],
                # Числа — как в словах предупреждения и отказа запуска: запущено всего, из него списано.
                **({"launched": overrun.launched + overrun.written_off, "run": overrun.run,
                    **({"scrapped": overrun.written_off} if overrun.written_off else {}), "over_run": overrun.over,
                    "replacements": ", ".join(overrun.replacements)} if overrun is not None else {}),
            }))
        version = pieces_version(after, uow.qc.rejected_pieces_of(reject.inspection.id))
        uow.commit()
        return ReplaceResult(after, len(pieces), concession, version, overrun)


# --- «Списать остаток доработки» -------------------------------------------------------------------------------------

QC_REWORK_REST_SCRAPPED = "production.qc_rework_rest_scrapped"


@dataclass(frozen=True)
class ScrapBoxReworkRestCommand:
    inspection_id: UUID
    pieces: int       # сколько штук на доработке видел человек — изменилось с тех пор → отказ, а не другое число
    reason: str
    actor: Actor
    now: datetime


def scrap_box_rework_rest(command: ScrapBoxReworkRestCommand, uow) -> int:
    """«Списать остаток доработки» брака коробки (образец — `execution.scrap_rework_rest` брака цеха): штуки брака с
    решением «Доработка», ещё не сданные после доработки, — «Списано» (изделие с доработки — снова «Брак» в коробке
    своей проверки). Решение по браку остаётся «Доработка», основание дописывается к акту («…; остаток N шт списан:
    причина»), действие — в журнале (`production.qc_rework_rest_scrapped`). Право — как у решения по браку (правка
    производства). Возвращает, сколько штук списано."""
    reason = str(command.reason or "").strip()
    if not reason:
        raise ProductionValidationError("Укажите, почему остаток доработки списывается")
    with uow:
        inspection = uow.qc.get(command.inspection_id)
        if inspection is None:
            raise KeyError(f"QC inspection not found: {command.inspection_id}")
        box = uow.boxes.get(inspection.box_id)
        if box is None:
            raise KeyError(f"Production box not found: {inspection.box_id}")
        # Тот же замок, что у приёмки коробки ОТК: строки брака задания меняет одна транзакция за раз.
        uow.production.lock(box.task_id)
        check_by_box(uow, inspection)
        decision = uow.qc.decision_for(inspection.id)
        if decision is None or decision.disposition is not DefectDisposition.REWORK:
            raise ProductionValidationError("Списать остаток можно только у брака коробки с решением «Доработка»")
        rest = [piece for piece in uow.qc.rejected_pieces_of(inspection.id)
                if piece.open and piece.rework_box_id is None]
        if not rest:
            raise ProductionValidationError("Остатка доработки нет — списывать нечего")
        if len(rest) != command.pieces:
            raise ConcurrentProductionUpdate(
                f"На доработке уже {len(rest)} шт, а не {command.pieces} — обновите страницу")
        closed_by = _closed_by(command.actor)
        serial_ids = [piece.serial_id for piece in rest]
        if uow.qc.close_pieces(inspection.id, serial_ids, PieceOutcome.SCRAPPED, command.now, closed_by) != len(rest):
            raise ConcurrentProductionUpdate("Остаток доработки изменился — обновите страницу")
        back = [piece.serial_id for piece in rest if piece.at_rework]
        if back and uow.serials.relocate(back, (SerialStatus.REWORK, None), (SerialStatus.DEFECT, box.id)) != len(back):
            raise ConcurrentProductionUpdate("Остаток доработки изменился — обновите страницу")
        act = f"{decision.act_reference}; остаток {len(rest)} шт списан: {reason}"
        if not uow.qc.amend_decision_act(decision.id, decision.act_reference, act):
            raise ConcurrentProductionUpdate("Решение по браку изменилось — обновите страницу")
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=inspection.id, event_type=QC_REWORK_REST_SCRAPPED, actor=command.actor,
            occurred_at=command.now, details={
                "defect_number": inspection.defect_number, "box": box.code or box.number, "scrapped": len(rest),
                "serial_ids": [str(value) for value in serial_ids], "reason": reason,
                # Плоско, не объектом: журнал действий показывает ключи с подписью (`auditLabels.ts`).
                "before_disposition": decision.disposition.value, "before_act_reference": decision.act_reference,
            }))
        uow.commit()
        return len(rest)


# --- Чтение для экранов ----------------------------------------------------------------------------------------------


# Все состояния строки для экранов (`piece_word`): use_as_is — только старые решения «как есть» (до шага T2).
PIECE_WORDS = ("pending", "rework", "rechecking", "accepted", "conceded", "scrapped", "rejected_again", "use_as_is")


def reject_counts(pieces: Iterable[RejectedPiece]) -> dict[str, int]:
    """Штуки одного брака по состояниям (`piece_word`), все ключи — у списка браков, окна брака и «Моих заданий»."""
    counts = dict.fromkeys(PIECE_WORDS, 0)
    for piece in pieces:
        counts[piece_word(piece)] += 1
    return counts


def rework_boxes(boxes: Mapping[UUID, tuple[str | None, str | None, int, bool]]) -> list[dict[str, Any]]:
    """Коробки R брака для экрана («Отменить сдачу» — пока `inspected` false; `version` — тело отмены)."""
    return [{"id": str(box_id), "number": number, "code": code, "version": version, "inspected": inspected}
            for box_id, (number, code, version, inspected) in boxes.items()]


def piece_word(piece: RejectedPiece) -> str:
    """Состояние строки для экрана: `piece_state` или исход строки, ушедшей из этого брака (accepted, rejected_again)."""
    return piece_state(piece) or (piece.outcome.value if piece.outcome is not None else "")
