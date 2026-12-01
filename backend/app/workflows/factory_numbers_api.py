"""«Выдать заводские номера» изделиям задания без печати этикеток (владелец 01.12.2026: «в паспорте должны быть понятные
номера»).

Заводской номер FRX.<проект>.<изделие>.<k> (0222) выдавался только печатью номерной этикетки; у задания, чья ЭТК
номерных этикеток не печатает (831К. КБ1), паспорт показывал внутреннюю позицию «ПЗ-0083-0001». Здесь номера выдаёт
тот же распределитель, что у печати (`allocate_factory_numbers_in`), в том же порядке замков: advisory-замок проекта →
строка задания → строки изделий. Изделие — из ЭТК (`factory_scope`: шаблон FRX…{№}, обозначение технолога), иначе
«КБ<n>» позиции. Выданное не меняется: повтор ничего не делает, а печать этикеток потом берёт хранимые номера.
"""

from datetime import datetime
from typing import Annotated, Callable
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from app.modules.production.api import production_uow_factory
from app.modules.production.application import (ConcurrentProductionUpdate, allocate_factory_numbers_in,
                                                issue_mark_serials_in)
from app.modules.production.domain import ProductionStatus
from app.shared.clock import moscow_now
from app.shared.http_auth import Principal, require_section
from app.workflows.marking_labels import checked, issued_document
from app.workflows.marking_progress import factory_scope

router = APIRouter(prefix="/api/production/tasks", tags=["production"])
# Мастер (Производство) или ОТК (паспорт) на правку.
factory_numbers_principal = require_section(("production", "quality"), "edit",
                                            detail="Выдать заводские номера может Производство или ОТК на правку.")
NO_ETK = {"operations": []}   # нет выданной ЭТК — изделие «КБ<n>» позиции (`serial_source`)


class IssueInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1, strict=True)


@router.post("/{task_id}/factory-numbers")
def issue_factory_numbers(
    task_id: UUID, payload: IssueInput,
    principal: Annotated[Principal, Depends(factory_numbers_principal)],
    factory: Annotated[Callable, Depends(production_uow_factory)],
    now: Annotated[datetime, Depends(moscow_now)],
) -> dict:
    def run():
        with factory() as uow:
            uow.production.lock(task_id)   # advisory-замок проекта → строка задания (как у печати)
            task = uow.production.get(task_id)
            if task is None:
                raise KeyError("Задание не найдено")
            if task.version != payload.version:
                raise ConcurrentProductionUpdate("Задание изменилось после загрузки — обновите экран")
            if task.status is ProductionStatus.CANCELLED:
                raise ValueError(f"Задание {task.number} отменено — заводские номера не выдаются")
            try:
                document, _revision = issued_document(task, uow, lock=False)
            except KeyError:
                document = NO_ETK
            designation, template, legacy = factory_scope(task, document or NO_ETK, uow)
            if not designation:
                raise ValueError(f"У позиции «{task.item}» нет обозначения изделия для заводского номера — "
                                 "задайте его в ЭТК")
            serial_range = issue_mark_serials_in(task, False, principal.actor, now, uow,
                                                 None if legacy else designation)
            if serial_range is None:
                raise ValueError(f"Номера изделий задания {task.number} освобождены — заводские номера не выдаются")
            issued = allocate_factory_numbers_in(task, serial_range, designation, principal.actor, now, uow,
                                                 template=template)
            units = uow.serials.list_for_task(task.id)
            if not units or any(not unit.factory_number for unit in units):
                raise ValueError(f"Заводской номер для проекта «{task.project}» и изделия «{designation}» "
                                 "не составить — проверьте проект и обозначение изделия")
            uow.commit()
            return {"task_id": str(task.id), "issued": len(issued), "serials": [
                {"position": unit.position, "serial_number": unit.serial_number, "factory_number": unit.factory_number}
                for unit in sorted(units, key=lambda unit: unit.position)]}
    return checked(run)
