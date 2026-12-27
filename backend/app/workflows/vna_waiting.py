"""Ждёт ли изделие замера КСВН сейчас — одно правило для стенда ВАЦ (`GET /vswr/tasks/{id}`) и очереди ВАЦ."""

from __future__ import annotations

from app.modules.production.traceability import SerialStatus
from app.modules.production.vswr import HELD, VswrVerdict

ENOUGH = frozenset({VswrVerdict.PASS.value, HELD})   # годен или ждёт подтверждения контролёра: новый замер не нужен


def awaits_measurement(*, status: SerialStatus | str, planned: bool, verdict: str | None, reworked: bool = False,
                       task_done: bool = False, boxed: bool = False) -> bool:
    """Ждёт — изделие «В работе», а замера в счёт нет: не мерили, замер негодный или неполный, или его сделали до доработки
    (`reworked` — и вне плана). `verdict` — готовность последнего замера (`vswr.readiness`). Забракованное («Брак»), отданное в
    доработку и ушедшее в коробку ОТК — не ждут; принятое без годного замера ждёт позднего (`vswr.record_vswr`).
    `task_done` передаёт только очередь ВАЦ: из заданий «Выполнено» в ней лишь вернувшиеся из доработки (`boxed` — в коробке после неё).
    Стенд его не передаёт: «Выполнено» ставится по сдаче этапа, а не по решению ОТК, и неизмеренные изделия в нём бывают."""
    if SerialStatus(status) is not SerialStatus.IN_PROGRESS:
        return False
    if reworked:
        return True
    return planned and verdict not in ENOUGH and (not task_done or boxed)
