"""Выборочный контроль ОТК задания (владелец 03.12.2026: «заказ на 500 шт., если нас не просили делать проверку каждого
и не было предъявленных требований, мы будем опционально делать проверку выборочно одной шт из всех или из 50, как я
решу в генераторе, или вообще проверки не будет; и соответственно на основе этого выдавать паспорт на партию»).

Партия — одно производственное задание (ПЗ). Настройка — в ЭТК («Контроль ОТК» генератора, `build_config.otkControl`,
`etk_builder.otk_control`): каждое изделие (по умолчанию), 1 шт. на партию, 1 из N, без проверки. Здесь — состояние
контроля задания для экранов и стенда ВАЦ (`OtkState`: режим, образцы, сплошной контроль после негодного образца) и
приёмка по выборке с чек-листом ЭТК изделия (`accept_covered`; правило — `production/qc_items.accept_by_sample`).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from app.modules.production.qc_items import (
    NOT_ESCALATED,
    SAMPLE_MODES,
    AcceptBySampleCommand,
    Escalation,
    VswrMissing,
    accept_by_sample,
    covering_sample,
    latest_reviews,
    numbers_list,
    task_escalation,
    vswr_withheld,
)
from app.modules.production.traceability import SerialUnit
from app.modules.techcards.etk_builder import (
    VSWR_SAMPLE_EVERY,
    measure_in_sample,
    otk_control,
    otk_control_text,
    otk_in_sample,
    vswr_required,
)
from app.shared.identity import Actor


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


def vswr_witness(vswr: Mapping[str, Any] | None, otk: OtkState) -> Callable[[SerialUnit], int | None]:
    """Чей годный замер КСВН покрывает изделие по ЭТК (`qc_items.batch_vswr_gaps`, QUALITY-06/M01): само изделие, если
    стенд его меряет (`OtkState.measured`: «Контроль КСВН» и «Контроль ОТК», на сплошном контроле — каждое); иначе
    образец ОТК (1 шт. на партию / 1 из N), если его меряют; иначе первое изделие его группы «Контроль КСВН 1 из N»,
    если его меряют. None — КСВН изделия ЭТК не проверяет (не коаксиальная сборка, «не проверять», 708К.)."""
    if vswr is None:
        return lambda _serial: None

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
    if not state.sampled and not strict:
        return []
    required = vswr_requirement(context["control"] if context["coax"] else None, context["document"])
    return accept_by_sample(AcceptBySampleCommand(
        task_id=task.id, mode=state.mode, every=state.every,
        checklist_of=lambda serial: _checklist(plan, context, serial), etk_revision=plan["etk"]["revision"],
        actor=actor, now=now, expected_version=expected_version, strict=strict,
        vswr_required=required or (lambda serial: False)), factory())


def box_vswr_guard(techcards_factory) -> Callable[[Any, Any, Sequence[SerialUnit]], None]:
    """Проверка приёмки коробки ОТК партией (`InspectBoxCommand.accepted_guard`, владелец через координатора
    03.12.2026): коаксиальную сборку, которую ЭТК велит мерить, без годного замера КСВН или решения «использовать
    как есть» коробкой не принять — `VswrMissing` (409) с номерами, ничего не принимается. Изделия вне выборки ОТК и
    не коаксиальные — как раньше."""
    from .coax_vswr_api import _task_etk

    def guard(uow, task, serials: Sequence[SerialUnit]) -> None:
        if not serials:
            return
        document, _etk, _current = _task_etk(techcards_factory, task)
        required = vswr_requirement(coax_vswr_control(document), document)
        if required is None:
            return
        reviews = getattr(uow, "qc_reviews", None)
        latest = latest_reviews(list(reviews.for_task(task.id))) if reviews is not None else {}
        missing = vswr_withheld(serials, latest, list(uow.vswr.list_for_task(task.id)), required)
        if missing:
            numbers = numbers_list([serial for serial in serials if serial.id in missing])
            raise VswrMissing(f"ЭТК требует замер КСВН, годного замера нет: {numbers} — сначала замер на стенде ВАЦ, "
                              "затем приёмка коробки (паспорт без замера не выдаётся)")

    return guard
