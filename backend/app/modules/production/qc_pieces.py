"""Брак коробки ОТК поштучно (план «ОТК: возврат доработки по коробке», шаг T1, 22.12.2026).

Приёмка коробки партией с браком (`quality.inspect_box_in_transaction`) пишет в журнал `production_qc_rejected_pieces`
строку на каждое забракованное изделие — в той же транзакции, что «Брак» изделия и проверка ОТК. Строка открыта, пока
судьба изделия не решена до конца, и закрывается исходом:

| Состояние (`piece_state`) | Строка журнала | Решение по браку коробки |
|---|---|---|
| pending — брак ждёт решения | открыта | нет |
| rework — на доработке | открыта, без коробки R | «Доработка» |
| rechecking — сдано после доработки (шаг T2) | открыта, коробка R | «Доработка» |
| use_as_is — решено «как есть», ещё не принято (до шага T2) | открыта | «Использовать как есть» |
| scrapped — списано | `scrapped` | «Списание» или «Списать остаток доработки» |
| conceded — допущено «как есть» (шаг T2) | `conceded` | «Использовать как есть» |
| — (ушло из этого брака) | `accepted` / `rejected_again` | принято или снова забраковано по коробке R |

Ничего не открывается само; статус задания не меняется — «КБ готов» на доске только вычисляется (`box_reject_counts`):
«Доработка» не списание — КБ со штуками на доработке не готов; «Списание» — да. «Использовать как есть» до шага T2
считается, как считали раньше (решённое — выбыло из тиража КБ): строки открыты, на доске — вместе со списанными.

Один читатель — `box_reject_counts` — у доски ОТК (`workflows/qc_board_projects.py`, `workflows/qc_items_api.py`) и
карточки проекта (`workflows/project_now.read_defects`): три места показывают одно и то же.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Iterable, Protocol, Sequence
from uuid import UUID, uuid4

from app.shared.events import AuditEvent
from app.shared.identity import Actor

from .application import ConcurrentProductionUpdate
from .domain import ProductionValidationError
from .traceability import DefectDisposition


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
        """Выбыло из тиража КБ: списано, и «как есть» до шага T2 (как считали раньше)."""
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


BOX_REJECT_REFUSALS = {
    "pending": "Брак записан приёмкой коробки ОТК и ждёт решения — решение принимается по коробке, а не по изделию",
    "rework": "Изделие на доработке по браку коробки — решение принимается по коробке",
    "rechecking": "Изделие сдано после доработки по браку коробки — решение принимается по коробке",
    "use_as_is": "По браку коробки решено «Использовать как есть» — решение принимается по коробке",
}
SCRAPPED_BY_BOX = ("Брак записан приёмкой коробки ОТК: решения ОТК по изделию нет, решать по нему нечего — "
                   "изделие уже списано коробкой")


def box_reject_refusal(uow, serial) -> str:
    """Отказ решать по изделию, забракованному коробкой, — словами его состояния в журнале брака (одним запросом)."""
    pieces = [piece for piece in uow.qc.rejected_pieces([serial.task_id]) if piece.serial_id == serial.id]
    state = next((piece_state(piece) for piece in pieces if piece.open), None)
    return BOX_REJECT_REFUSALS.get(state or "", SCRAPPED_BY_BOX)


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
    решением «Доработка», ещё не сданные после доработки, — «Списано». Решение по браку остаётся «Доработка», основание
    дописывается к акту («…; остаток N шт списан: причина»), действие — в журнале (`production.qc_rework_rest_scrapped`).
    Пока повторной сдачи по коробке нет (шаг T2), это способ честно закрыть КБ. Право — как у решения по браку
    (правка производства). Возвращает, сколько штук списано."""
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
        closed_by = (command.actor.name or "").strip()[:255] or str(command.actor.id)
        serial_ids = [piece.serial_id for piece in rest]
        if uow.qc.close_pieces(inspection.id, serial_ids, PieceOutcome.SCRAPPED, command.now, closed_by) != len(rest):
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
