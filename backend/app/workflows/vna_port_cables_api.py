"""«Кабели на портах» in the window of the VNA (owner, 25.12.2026: «провода наоборот стоят»): a person says which test cable and
which permanent adapter are on port 1 and which on port 2 (`vna_port_cables`; read by everything through `vna_port_adapters`).

It is a statement about what is screwed on, not a command: nothing goes to the instrument, no calibration is touched and no
record is rewritten. A session keeps the cables it was opened with, so while one is open nothing is taken."""

from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from app.modules.production.application import ConcurrentProductionUpdate
from app.modules.production.domain import ProductionValidationError
from app.modules.production.infrastructure import ProductionInstrumentRow
from app.modules.production.vna_control_standard import VNA_APP
from app.modules.production.vna_port_adapters import StatedPorts
from app.modules.production.vna_port_cables import PortCablesRepository
from app.modules.production.vna_session_infrastructure import VnaSessionRepository
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from . import vna_bench_api as bench
from .vna_measurement_api import Factory, Now, Person

router = APIRouter(tags=["production"])
EVENT = "production.vna_port_cables_stated"
SESSION_OPEN = "Закройте сеанс: кабели на портах меняют между сеансами"
Pair = Annotated[list[UUID], Field(min_length=2, max_length=2)]


class PortCablesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instrument_id: UUID | None = None   # the bench VNA by default
    version: int = Field(ge=0)          # of the statement on the screen; 0 — none yet, by number
    cables: Pair                        # port 1, port 2
    adapters: Pair | None               # the same; None — not two permanent adapters stand there


def _standing(uow, vna) -> StatedPorts:
    """What stands on the ports now, as the window shows it before a session: `port_cables` of the skeleton."""
    now = bench._card_stand(uow, vna).get("port_cables")
    if now is None:
        raise bench.Refusal("station_setup", "В карточке ВАЦ должно быть два тестовых кабеля — по одному на порт")
    keys = lambda cards: tuple(UUID(one["instrument_id"]) for one in cards)  # noqa: E731
    return StatedPorts(keys(now["cables"]), keys(now["adapters"]) if now["adapters"] else None)


def _named(uow, ports: StatedPorts) -> list[dict]:
    """For the journal: the numbers and the ids, port by port."""
    number = lambda key: uow.session.get(ProductionInstrumentRow, key).inventory_number  # noqa: E731
    adapters = ports.adapters or (None, None)
    return [dict(port=port, cable=number(cable), cable_id=str(cable), adapter=number(adapter) if adapter else None,
                 adapter_id=str(adapter) if adapter else None)
            for port, (cable, adapter) in enumerate(zip(ports.cables, adapters), start=1)]


def _stated(payload: PortCablesInput, now: StatedPorts) -> StatedPorts:
    """Only the order is stated: the same two cables and the same two adapters that stand there, read again under the lock."""
    if set(payload.cables) != set(now.cables):
        raise ProductionValidationError("Укажите оба кабеля, что стоят на портах, — по одному на порт")
    if set(payload.adapters or ()) != set(now.adapters or ()):
        raise ProductionValidationError("Укажите оба постоянных перехода, что стоят на портах, — по одному на порт")
    return StatedPorts(tuple(payload.cables), tuple(payload.adapters) if payload.adapters else None)


@router.post(bench.PREFIX + "/port-cables")
def state_port_cables(payload: PortCablesInput, principal: Person, now: Now, factory: Factory):
    with bench._refusals():
        with factory() as uow:
            vna = bench._station(uow, payload.instrument_id)
            if vna is None or vna.vna_app != VNA_APP:
                raise bench.Refusal("station_setup", "В реестре нет карточки ВАЦ S2VNA с заводским номером")
            idle = bench._session_row(uow, vna.id)
            vna_id, idle_id = vna.id, idle.id if idle else None
        if idle_id:
            bench._expire(factory, now, session_id=idle_id)   # a session idle 12 h stands in nobody's way, as at an opening
        with factory() as uow:   # one writer of production at a time: no session opens between the question and the row
            vna = uow.session.get(ProductionInstrumentRow, vna_id)
            if VnaSessionRepository(uow.session).active(vna_id, (vna.serial_number or "").strip()):
                raise bench.Refusal("session_open", SESSION_OPEN)
            statement = PortCablesRepository(uow.session)
            try:   # before anything else: the cards of the window were those of that statement
                statement.expect(vna_id, payload.version, now)
            except ConcurrentProductionUpdate as error:
                raise bench.Refusal("cables_changed", str(error)) from error
            was = _standing(uow, vna)
            ports = _stated(payload, was)
            if ports != statement.stated(vna_id):   # the order by number, once said, is a statement too
                statement.state(vna_id, ports, payload.version, principal.actor, now)
                uow.audit.add(AuditEvent(
                    id=uuid4(), aggregate_id=vna_id, event_type=EVENT, occurred_at=now,
                    actor=Actor(id=principal.actor.id, name=principal.actor.name, department=principal.actor.department),
                    details=dict(vna=vna.inventory_number, was=_named(uow, was), now=_named(uow, ports))))
            state = bench._state(uow, principal, now, vna=vna)
            uow.commit()
            return state
