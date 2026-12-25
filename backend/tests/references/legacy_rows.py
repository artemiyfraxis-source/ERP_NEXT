"""Rows as an older base may hold them (test helper): written past the repository, which would refuse them today — a live terminal beside an archived one of its
part. Two live ones of one part nobody can write: `terminal_article_keys` has a UNIQUE index."""

from __future__ import annotations

from uuid import uuid4

from app.modules.references.domain import ReferenceEntry, ReferenceKind, TechOperationRecord
from app.modules.references.infrastructure import RECORD_ROWS, SqlAlchemyReferencesUnitOfWork, _write_row


def plant(sessions, record: TechOperationRecord, *, archived: str | None = None) -> TechOperationRecord:
    """The record as it is, `archived` — with this reason in the archive."""
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        if archived is not None:
            key = str(record.id).lower()
            uow.references.add(ReferenceEntry(uuid4(), ReferenceKind.RECORD_ARCHIVE, key, key, archived, 0))
        row = RECORD_ROWS[record.tab.value](id=record.id)
        _write_row(row, record, record.edited_in_erp)
        uow.session.add(row)
        uow.commit()
    return record
