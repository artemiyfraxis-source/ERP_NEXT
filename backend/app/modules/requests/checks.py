"""Server checks of NEW request input (walk 21.12.2026, RQ-16).

The form, the Excel paste and the import from a calculation used to be the only guard: the API took a procurement
deadline of 01.01.2020, a planned date before the deadline and a price of −5. These checks run where new input comes
in — `POST /api/requests`, `/validate`, `/import` — and nowhere else: a request already stored is read, opened and
moved along its statuses whatever its dates (a reorder copies an old request's dates on purpose). The database
holds the same line for new rows (migration 0268: prices ≥ 0, planned date ≥ deadline).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from .domain import RequestDraft, ValidationError, apply_draft_defaults


def _day(value: date) -> str:
    return f"{value:%d.%m.%Y}"


def check_new_draft(draft: RequestDraft, today: date) -> None:
    """``draft`` as filed; omitted dates take their defaults first (they always pass)."""
    filled = apply_draft_defaults(draft, today)
    deadline, planned = filled.procurement_deadline, filled.planned_date
    if deadline < today:
        raise ValidationError(f"срок закупки {_day(deadline)} уже прошёл — укажите сегодня ({_day(today)}) или позже")
    if planned < deadline:
        raise ValidationError(f"план. дата {_day(planned)} раньше срока закупки {_day(deadline)}")
    for label, value in (("Цена", filled.price), ("Цена с НДС", filled.price_with_vat)):
        if value is not None and value < 0:
            raise ValidationError(f"{label} не может быть отрицательной")


def check_new_drafts(drafts: Sequence[RequestDraft], today: date) -> None:
    """The whole batch, the failing position named as `create_request_batch` names it."""
    for index, draft in enumerate(drafts, start=1):
        try:
            check_new_draft(draft, today)
        except ValidationError as error:
            raise ValidationError(f"Позиция {index}: {error}") from error


def check_import_drafts(drafts: Sequence[RequestDraft], today: date) -> None:
    """An import names the failing position by its name, as `build_import_drafts` does."""
    for draft in drafts:
        try:
            check_new_draft(draft, today)
        except ValidationError as error:
            raise ValidationError(f"{error}: {draft.name}") from error
