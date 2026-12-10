"""HTTP: «Компетенции» одним сохранением — правки нескольких монтажников записываются вместе или не записываются вовсе.

Окно «Компетенции» — таблица операции × монтажники. Мастер правит клетки у нескольких людей и жмёт одну кнопку
«Сохранить N изменений». Каждый монтажник приходит со своей полной матрицей (`skills`, как в PUT /skills/{id}) и с тем,
что окно видело при открытии (`expected`). Если на сервере у кого-то из них уже не то (правил другой компьютер),
сервер отказывает целиком (409) и ничего не пишет: чужая правка не затирается молча (проход 08.12, PROD-05)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text

from app.shared.advisory_lock import lock_key
from app.shared.clock import moscow_now
from app.shared.events import AuditEvent
from app.shared.http_auth import Principal, production_edit_principal

from .api import SkillPayload, production_uow_factory
from .application import UnitOfWork
from .domain import OperatorSkill, ProductionValidationError


router = APIRouter(prefix="/api/production/skills", tags=["production"])


class OperatorSkillsChange(BaseModel):
    operator_id: UUID
    # Что окно показало при открытии — сверка с сервером перед записью.
    expected: list[SkillPayload] = Field(max_length=5000)
    # Новая полная матрица монтажника: строки, которых нет, удаляются («—» — не задано).
    skills: list[SkillPayload] = Field(max_length=5000)


class SaveSkillsPayload(BaseModel):
    operators: list[OperatorSkillsChange] = Field(min_length=1, max_length=500)


Row = tuple[str, bool, int, Decimal]


def _row(code: str, allowed: bool, stars: int, coefficient: Decimal) -> Row:
    return code, allowed, stars, coefficient.normalize()


def save_skills(payload: SaveSkillsPayload, uow: UnitOfWork, actor, now: datetime) -> None:
    with uow:
        session = getattr(uow, "session", None)
        if session is not None and session.get_bind().dialect.name == "postgresql":
            session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock_key("production-skills", "all")})
        ids = [change.operator_id for change in payload.operators]
        if len(set(ids)) != len(ids):
            raise ProductionValidationError("Монтажник указан дважды")
        operators = {}
        for operator_id in ids:
            operator = uow.operators.get(operator_id)
            if operator is None or not operator.active:
                raise ProductionValidationError("Оператора нет в справочнике сотрудников")
            operators[operator_id] = operator
        current: dict[UUID, set[Row]] = {operator_id: set() for operator_id in ids}
        for item in uow.skills.list():
            if item.operator_id in current:
                current[item.operator_id].add(_row(item.operation_code, item.allowed, item.stars, item.coefficient))
        stale = [
            operators[change.operator_id].name for change in payload.operators
            if {_row(item.operation_code, item.allowed, item.stars, item.coefficient) for item in change.expected}
            != current[change.operator_id]
        ]
        if stale:
            raise StaleSkills(stale)
        for change in payload.operators:
            codes = [item.operation_code for item in change.skills]
            if len(set(codes)) != len(codes):
                raise ProductionValidationError("Код операции указан дважды")
            skills = tuple(OperatorSkill(
                operator_id=change.operator_id, operation_code=item.operation_code,
                allowed=item.allowed, stars=item.stars, coefficient=item.coefficient,
            ) for item in change.skills)
            uow.skills.replace_for_operator(change.operator_id, skills)
            uow.audit.add(AuditEvent(
                id=uuid4(), aggregate_id=change.operator_id,
                event_type="production.skills_replaced", actor=actor, occurred_at=now,
                details={
                    "operator": operators[change.operator_id].name, "skills": len(skills),
                    "allowed": sum(item.allowed for item in skills),
                },
            ))
        uow.commit()


class StaleSkills(Exception):
    def __init__(self, names: list[str]):
        super().__init__(names)
        self.names = names


@router.put("", status_code=204)
def save_many(
    payload: SaveSkillsPayload,
    principal: Annotated[Principal, Depends(production_edit_principal)],
    now: Annotated[datetime, Depends(moscow_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
) -> None:
    try:
        save_skills(payload, uow_factory(), principal.actor, now)
    except StaleSkills as error:
        raise HTTPException(status_code=409, detail=(
            f"Компетенции изменены на другом компьютере: {', '.join(error.names)}. "
            "Ваши правки не записаны — загрузите таблицу заново."
        )) from error
    except ProductionValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
