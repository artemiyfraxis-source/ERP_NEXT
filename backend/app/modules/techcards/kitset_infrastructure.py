"""SQLAlchemy persistence for project kitsets («Наборы») and the register of their КД attachments.

The КД files are stored in the database with their register row (owner, 29.09: off Google Drive); `file_id` / `url`
are kept read-only for rows attached while КД lived on Drive."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import JSON, CheckConstraint, DateTime, Index, Integer, LargeBinary, String, Text, Uuid, delete, func, select, text, update
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.shared.persistence import Base
from app.shared.advisory_lock import lock_project_run

from .kitsets import (
    KitAssembly, KitComponent, KitDocument, KitExclusion, KitLot, Kitset, KitsetVersionConflict, project_key,
)


class KitsetRow(Base):
    __tablename__ = "techcard_kitsets"
    __table_args__ = (
        Index("ux_techcard_kitsets_project_key", "project_key", unique=True),
        CheckConstraint(
            "folder_url IS NULL OR ((folder_url LIKE 'http://%' OR folder_url LIKE 'https://%') AND LENGTH(folder_url) <= 1024)",
            name="ck_techcard_kitsets_folder_url",
        ),
    )

    project: Mapped[str] = mapped_column(String(255), primary_key=True)
    project_key: Mapped[str] = mapped_column(String(255), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    customer: Mapped[str] = mapped_column(String(512), nullable=False)
    calc_source: Mapped[str] = mapped_column(String(1024), nullable=False)
    assemblies: Mapped[list] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_by: Mapped[str] = mapped_column(String(255), nullable=False)
    folder_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)

    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}


class KitDocumentRow(Base):
    __tablename__ = "techcard_kitset_documents"
    __table_args__ = (Index("ix_techcard_kitset_documents_project", "project", "item_index"),)

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    project: Mapped[str] = mapped_column(String(255), nullable=False)
    item_index: Mapped[str] = mapped_column(String(64), nullable=False)
    file_name: Mapped[str] = mapped_column(String(512), nullable=False)
    content_type: Mapped[str | None] = mapped_column(String(255), nullable=True)
    size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # The card lists the register without the bytes; they are read only for the download.
    content: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True, deferred=True)
    file_id: Mapped[str] = mapped_column(String(255), nullable=False)
    url: Mapped[str] = mapped_column(String(1024), nullable=False)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    uploaded_by: Mapped[str] = mapped_column(String(255), nullable=False)


# At most one LINKED harness drawing per position (migration 0089): two «Вернуть» or two first saves at once — the
# second one hits this index instead of leaving the position with two drawings.
_LINKED_HARNESS = text("content_type = 'application/vnd.fraxis.harness+json'")
Index(
    "ux_techcard_kitset_documents_linked_harness", KitDocumentRow.project, func.upper(KitDocumentRow.item_index),
    unique=True, sqlite_where=_LINKED_HARNESS, postgresql_where=_LINKED_HARNESS,
)


class KitExclusionRow(Base):
    """«КБ снята с заказа» (migration 0265): who, when and why a КБ left the order, and who returned it. Keyed by the
    project key and the КБ index, apart from the assemblies JSON, so «Обновить из расчёта» does not drop it. No foreign
    key: a project is renamed by its key."""

    __tablename__ = "techcard_kit_exclusions"
    __table_args__ = (
        CheckConstraint(
            "item_index = UPPER(item_index) AND LENGTH(TRIM(item_index)) > 0", name="ck_techcard_kit_exclusions_index",
        ),
        CheckConstraint("LENGTH(TRIM(reason)) > 0", name="ck_techcard_kit_exclusions_reason"),
        CheckConstraint(
            "(restored_by IS NULL AND restored_at IS NULL) OR (restored_by IS NOT NULL AND restored_at IS NOT NULL)",
            name="ck_techcard_kit_exclusions_restored",
        ),
        CheckConstraint(
            "restored_at IS NULL OR restored_at >= excluded_at", name="ck_techcard_kit_exclusions_restored_after",
        ),
        Index("ix_techcard_kit_exclusions_project", "project_key"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    project_key: Mapped[str] = mapped_column(String(255), nullable=False)
    project: Mapped[str] = mapped_column(String(255), nullable=False)
    item_index: Mapped[str] = mapped_column(String(64), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    excluded_by: Mapped[str] = mapped_column(String(255), nullable=False)
    excluded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    restored_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    restored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# At most one live exclusion per КБ: two «Снять с заказа» at once — the second hits this index.
_LIVE_EXCLUSION = text("restored_at IS NULL")
Index(
    "ux_techcard_kit_exclusions_live", KitExclusionRow.project_key, KitExclusionRow.item_index,
    unique=True, sqlite_where=_LIVE_EXCLUSION, postgresql_where=_LIVE_EXCLUSION,
)


def _exclusion(row: KitExclusionRow) -> KitExclusion:
    return KitExclusion(
        id=row.id, item_index=row.item_index, reason=row.reason, excluded_by=row.excluded_by,
        excluded_at=row.excluded_at, restored_by=row.restored_by, restored_at=row.restored_at,
    )


def _component_json(component: KitComponent) -> dict[str, Any]:
    lot = component.lot
    return {
        "art": component.article, "type": component.type, "name": component.name, "link": component.link,
        "per": str(component.per_unit), "scrap": str(component.scrap_pct),
        "lot": None if lot is None else {
            "lot_id": str(lot.lot_id) if lot.lot_id else None,
            "warehouse": lot.warehouse, "grn": lot.grn, "package": lot.package,
        },
        **({"manual": True} if component.manual else {}),
        # Поля строки из ERP партнёра — только когда заданы: прежний JSON читается и пишется как был.
        **({"tolling": True} if component.tolling else {}),
        **({"supplier": component.supplier} if component.supplier else {}),
        **({"in_kp": component.in_kp} if component.in_kp else {}),
        **({} if component.src_per is None else {"src_per": str(component.src_per)}),
        **({} if component.src_scrap is None else {"src_scrap": str(component.src_scrap)}),
        **({"drawing_name": component.drawing_name} if component.drawing_name else {}),
    }


def _component(value: dict[str, Any]) -> KitComponent:
    lot = value.get("lot")
    return KitComponent(
        article=value.get("art", ""), type=value.get("type", ""), name=value.get("name", ""),
        link=value.get("link", ""), per_unit=Decimal(value.get("per") or "0"),
        scrap_pct=Decimal(value.get("scrap") or "0"),
        lot=None if not lot else KitLot(
            lot_id=UUID(lot["lot_id"]) if lot.get("lot_id") else None,
            warehouse=lot.get("warehouse", ""), grn=lot.get("grn", ""), package=lot.get("package", ""),
        ),
        manual=bool(value.get("manual")),
        tolling=bool(value.get("tolling")),
        supplier=value.get("supplier") or "", in_kp=value.get("in_kp") or "",
        src_per=None if value.get("src_per") is None else Decimal(value["src_per"]),
        src_scrap=None if value.get("src_scrap") is None else Decimal(value["src_scrap"]),
        drawing_name=value.get("drawing_name") or "",
    )


class SqlAlchemyKitsetRepository:
    def __init__(self, session: Session):
        self.session = session

    def _cards(self, where=None) -> list[tuple[str, Kitset]]:
        """Cards with their exclusion rows in ONE statement (outer join by the project key): the projects table and the
        card keep their fixed statement budget."""
        statement = (
            select(KitsetRow, KitExclusionRow)
            .outerjoin(KitExclusionRow, KitExclusionRow.project_key == KitsetRow.project_key)
            # History in the order it happened, even within one clock tick (restore and exclude again): a closed row
            # before the open one of the same moment, then by when it was closed; the id only breaks exact twins.
            .order_by(
                KitsetRow.project, KitExclusionRow.excluded_at, KitExclusionRow.restored_at.is_(None),
                KitExclusionRow.restored_at, KitExclusionRow.id,
            )
        )
        if where is not None:
            statement = statement.where(where)
        found: dict[str, tuple[KitsetRow, list[KitExclusion]]] = {}
        for card, exclusion in self.session.execute(statement):
            entry = found.setdefault(card.project_key, (card, []))
            if exclusion is not None:
                entry[1].append(_exclusion(exclusion))
        return [(card.project_key, self._domain(card, tuple(exclusions))) for card, exclusions in found.values()]

    @staticmethod
    def _domain(row: KitsetRow, exclusions: tuple[KitExclusion, ...] = ()) -> Kitset:
        return Kitset(
            project=row.project, customer=row.customer, calc_source=row.calc_source,
            assemblies=tuple(
                KitAssembly(
                    index=item["index"], name=item.get("name", ""), run=Decimal(item.get("run") or "0"),
                    components=tuple(_component(component) for component in item.get("components") or []),
                    calc_ops=None if item.get("calc_ops") is None else tuple(item["calc_ops"]),
                    run_manual=bool(item.get("run_manual")),
                )
                for item in row.assemblies
            ),
            updated_at=row.updated_at, updated_by=row.updated_by, created_at=row.created_at, version=row.version,
            folder_url=row.folder_url or "",
            exclusions=exclusions,
        )

    def get(self, project: str) -> Kitset | None:
        cards = self._cards(KitsetRow.project_key == project_key(project))
        return cards[0][1] if cards else None

    def for_projects(self, projects) -> dict[str, Kitset]:
        """Kitsets of several projects in one query, by `project_key` (the ETK list reads its ГРН bindings so)."""
        keys = {project_key(project) for project in projects if str(project or "").strip()}
        if not keys:
            return {}
        return dict(self._cards(KitsetRow.project_key.in_(keys)))

    def list(self) -> list[Kitset]:
        return [card for _, card in self._cards()]

    def save(self, kitset: Kitset, *, expected_version: int | None = None) -> None:
        """Write the card. `expected_version` — save only over that stored version (`KitsetVersionConflict`
        otherwise): the row is re-read from the database under the project lock taken just before, in the
        transaction of the write. On PostgreSQL every card save takes that advisory lock, so no other save can commit
        between this read and our commit; on SQLite the database write lock serialises writers. The mapper's version
        column (`UPDATE … WHERE version = <read>`) backs it up either way."""
        lock_project_run(self.session, kitset.project)
        statement = select(KitsetRow).where(KitsetRow.project_key == project_key(kitset.project))
        if expected_version is not None:
            statement = statement.execution_options(populate_existing=True)
        row = self.session.scalar(statement)
        if expected_version is not None and (row is None or row.version != expected_version):
            raise KitsetVersionConflict(
                f"Карточка {kitset.project}: версия {row.version if row is not None else 'нет'}, "
                f"ожидалась {expected_version}")
        if row is None:
            row = KitsetRow(project=kitset.project, project_key=project_key(kitset.project))
            self.session.add(row)
        row.version = kitset.version
        row.customer = kitset.customer
        row.calc_source = kitset.calc_source
        row.folder_url = kitset.folder_url or None
        row.assemblies = [
            {
                "index": assembly.index, "name": assembly.name, "run": str(assembly.run),
                "components": [_component_json(component) for component in assembly.components],
                **({} if assembly.calc_ops is None else {"calc_ops": [dict(row) for row in assembly.calc_ops]}),
                **({"run_manual": True} if assembly.run_manual else {}),
            }
            for assembly in kitset.assemblies
        ]
        row.created_at = kitset.created_at
        row.updated_at = kitset.updated_at
        row.updated_by = kitset.updated_by
        self._save_exclusions(kitset)

    def _save_exclusions(self, kitset: Kitset) -> None:
        """New exclusion rows are added, a restored one is closed; a row is never deleted or reopened here, and a card
        written without its exclusions (a reader that built it anew) leaves the stored rows as they are."""
        if not kitset.exclusions:
            return
        key = project_key(kitset.project)
        stored = {
            row.id: row for row in self.session.scalars(
                select(KitExclusionRow).where(KitExclusionRow.project_key == key)
            )
        }
        for item in kitset.exclusions:
            row = stored.get(item.id)
            if row is None:
                self.session.add(KitExclusionRow(
                    id=item.id, project_key=key, project=kitset.project, item_index=item.item_index,
                    reason=item.reason, excluded_by=item.excluded_by, excluded_at=item.excluded_at,
                    restored_by=item.restored_by, restored_at=item.restored_at,
                ))
            elif row.restored_at is None and item.restored_at is not None:
                row.restored_by = item.restored_by
                row.restored_at = item.restored_at
        # The partial UNIQUE index sees the closing UPDATE before the new row of a repeat exclusion.
        self.session.flush()

    def delete(self, project: str) -> int:
        lock_project_run(self.session, project)
        key = project_key(project)
        self.session.execute(delete(KitExclusionRow).where(KitExclusionRow.project_key == key))
        result = self.session.execute(delete(KitsetRow).where(KitsetRow.project_key == key))
        return result.rowcount or 0

    # ── КД ──

    @staticmethod
    def _document(row: KitDocumentRow) -> KitDocument:
        return KitDocument(
            id=row.id, project=row.project, item_index=row.item_index, file_name=row.file_name,
            content_type=row.content_type or "", size=row.size, uploaded_at=row.uploaded_at,
            uploaded_by=row.uploaded_by, file_id=row.file_id, url=row.url,
        )

    def documents(self, project: str) -> list[KitDocument]:
        rows = self.session.scalars(
            select(KitDocumentRow).where(KitDocumentRow.project == project).order_by(KitDocumentRow.uploaded_at)
        )
        return [self._document(row) for row in rows]

    def add_document(self, document: KitDocument, content: bytes) -> None:
        self.session.add(KitDocumentRow(
            id=document.id, project=document.project, item_index=document.item_index,
            file_name=document.file_name, content_type=document.content_type, size=len(content), content=content,
            file_id=document.file_id, url=document.url,
            uploaded_at=document.uploaded_at, uploaded_by=document.uploaded_by,
        ))

    def document(self, project: str, document_id: UUID) -> KitDocument | None:
        row = self.session.get(KitDocumentRow, document_id)
        return None if row is None or row.project != project else self._document(row)

    def document_content(self, project: str, document_id: UUID) -> tuple[KitDocument, bytes] | None:
        """The file for the download; None when the row is not this project's or has no bytes (Drive-only)."""
        row = self.session.get(KitDocumentRow, document_id)
        if row is None or row.project != project or row.content is None:
            return None
        return self._document(row), row.content

    def document_heads(self, project: str, document_ids: Sequence[UUID], size: int) -> dict[UUID, bytes]:
        """The first `size` bytes of the project's files, to tell their type without reading them whole; a row without
        bytes (Drive-only) is left out."""
        if not document_ids:
            return {}
        rows = self.session.execute(
            select(KitDocumentRow.id, func.substr(KitDocumentRow.content, 1, size, type_=LargeBinary))
            .where(KitDocumentRow.project == project, KitDocumentRow.id.in_(document_ids), KitDocumentRow.content.is_not(None))
        )
        return {document_id: bytes(head) for document_id, head in rows}

    def drive_only_documents(self) -> list[KitDocument]:
        """Historical rows with a Drive file id and no bytes yet — what the one-time import brings over."""
        rows = self.session.scalars(
            select(KitDocumentRow)
            .where(KitDocumentRow.content.is_(None), KitDocumentRow.file_id != "")
            .order_by(KitDocumentRow.project, KitDocumentRow.uploaded_at)
        )
        return [self._document(row) for row in rows]

    def store_content(self, document_id: UUID, content_type: str, content: bytes) -> int:
        """Bytes into a row that has none (the import); a row that already has them is left alone."""
        result = self.session.execute(
            update(KitDocumentRow)
            .where(KitDocumentRow.id == document_id, KitDocumentRow.content.is_(None))
            .values(content=content, content_type=content_type, size=len(content))
        )
        return result.rowcount or 0

    def replace_content(
        self, project: str, document_id: UUID, *, file_name: str, content_type: str, content: bytes,
        uploaded_at: datetime, uploaded_by: str, expected_uploaded_at: datetime,
    ) -> int:
        """A document edited inside ERP (the harness drawing) saved over itself — one register row per document, not
        a row per save. 0 when the row is gone or someone saved it after `expected_uploaded_at` (read from this row
        in the same transaction): the caller reports a conflict instead of overwriting their save."""
        result = self.session.execute(
            update(KitDocumentRow)
            .where(
                KitDocumentRow.id == document_id, KitDocumentRow.project == project,
                KitDocumentRow.uploaded_at == expected_uploaded_at,
            )
            .values(
                file_name=file_name, content_type=content_type, content=content, size=len(content),
                uploaded_at=uploaded_at, uploaded_by=uploaded_by,
            )
            .execution_options(synchronize_session=False)
        )
        return result.rowcount or 0

    def relabel_document(self, project: str, document_id: UUID, *, from_type: str, to_type: str) -> int:
        """Change the content type of a register row that still has `from_type` (the harness drawing unlinked from its
        position and linked back — the row and its bytes stay). 0 when the row is gone or already relabelled."""
        result = self.session.execute(
            update(KitDocumentRow)
            .where(
                KitDocumentRow.id == document_id, KitDocumentRow.project == project,
                KitDocumentRow.content_type == from_type,
            )
            .values(content_type=to_type)
        )
        return result.rowcount or 0

    def delete_document(self, project: str, document_id: UUID) -> int:
        result = self.session.execute(
            delete(KitDocumentRow).where(KitDocumentRow.project == project, KitDocumentRow.id == document_id)
        )
        return result.rowcount or 0
