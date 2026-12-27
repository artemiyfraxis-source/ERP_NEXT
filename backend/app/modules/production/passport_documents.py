"""Архив выданных паспортов качества изделий (0226, решение 27.11.2026 «PDF-архив + бумага»).

Паспорт выдан — его PDF лежит здесь и не меняется: перепечатка, «PDF» и электронный паспорт отдают те же байты. Строка
привязана к изделию и к основанию — замеру, по которому ОТК решило «Годно» (`basis_key` = id замера), к выборке
партии «1 из N» (`basis_key` = «sample:» + отпечаток последних замеров выборки) или — у изделия без замера КСВН (0235,
владелец 03.12.2026: паспорт любому изделию, принятому ОТК) — к принятой попытке ОТК изделия («review:<id>») или к
коробке, которой изделие принято партией («box:<id>»). Новый замер — новое основание и новая
версия паспорта; старая остаётся. Правки нет ни в коде (репозиторий умеет только добавить и прочитать), ни в базе:
UPDATE запрещён триггером миграции, всё прочее держат CHECK, UNIQUE и FK.

Время на листе (0271): `issued_local` — когда выдан, `decided_local` — решение ОТК, как оно напечатано; оба — стенные часы
цеха в день выдачи, без пояса. Их печатают и показывают (перевыпуск, электронный паспорт, «Паспорта»); `issued_at` — только
момент. Сменился пояс цеха — на выданном документе время то же.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from types import SimpleNamespace
import hashlib
import re
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    Uuid,
    and_,
    func,
    or_,
    select,
    text,
)
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.shared.persistence import Base, wall_stamp_of

PDF_LIMIT = 20 * 1024 * 1024
REISSUE = "#r"   # перевыпуск: основание + «#r<n>» (n ≥ 2), без новой миграции


class ProductionPassportDocumentRow(Base):
    __tablename__ = "production_passport_documents"
    __table_args__ = (
        UniqueConstraint("serial_id", "basis_key", name="uq_production_passport_basis"),
        UniqueConstraint("serial_id", "version", name="uq_production_passport_version"),
        CheckConstraint("version >= 1", name="ck_production_passport_version"),
        CheckConstraint("factory_number LIKE 'FRX._%'", name="ck_production_passport_factory_number"),
        CheckConstraint("length(trim(basis_key)) > 0", name="ck_production_passport_basis"),
        CheckConstraint("measurement_id IS NOT NULL OR basis_key LIKE 'sample:%' OR basis_key LIKE 'review:%' "
                        "OR basis_key LIKE 'box:%'", name="ck_production_passport_measurement"),
        CheckConstraint("length(trim(file_name)) > 0", name="ck_production_passport_file_name"),
        CheckConstraint("length(pdf) BETWEEN 1 AND 20971520", name="ck_production_passport_pdf"),
        CheckConstraint("length(sha256) = 64", name="ck_production_passport_sha256"),
        CheckConstraint("length(trim(issued_by)) > 0", name="ck_production_passport_issued_by"),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    serial_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey(
        "production_serials.id", ondelete="RESTRICT", name="fk_production_passport_serial"), nullable=False, index=True)
    measurement_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), ForeignKey(
        "production_vswr_measurements.id", ondelete="RESTRICT", name="fk_production_passport_measurement"), nullable=True)
    basis_key: Mapped[str] = mapped_column(String(80), nullable=False)
    version: Mapped[int] = mapped_column(Integer(), nullable=False)
    factory_number: Mapped[str] = mapped_column(String(128), nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    pdf: Mapped[bytes] = mapped_column(LargeBinary(), nullable=False, deferred=True)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    issued_local: Mapped[datetime] = mapped_column(DateTime(), nullable=False, default=wall_stamp_of("issued_at"))
    decided_local: Mapped[datetime] = mapped_column(DateTime(), nullable=False, default=wall_stamp_of("issued_at"))
    issued_by: Mapped[str] = mapped_column(String(255), nullable=False)


@dataclass(frozen=True)
class PassportDocument:
    id: UUID
    serial_id: UUID
    measurement_id: UUID | None
    basis_key: str
    version: int
    factory_number: str
    file_name: str
    sha256: str
    issued_at: datetime
    issued_by: str
    issued_local: datetime
    decided_local: datetime


def _domain(row: ProductionPassportDocumentRow) -> PassportDocument:
    return PassportDocument(id=row.id, serial_id=row.serial_id, measurement_id=row.measurement_id, basis_key=row.basis_key,
                            version=row.version, factory_number=row.factory_number, file_name=row.file_name,
                            sha256=row.sha256, issued_at=row.issued_at, issued_by=row.issued_by,
                            issued_local=row.issued_local, decided_local=row.decided_local)


class SqlAlchemyPassportDocumentRepository:
    """Только добавить и прочитать: выданный паспорт не правится и не удаляется из приложения."""

    def __init__(self, session: Session):
        self.session = session

    def find(self, serial_id: UUID, basis_key: str) -> tuple[PassportDocument, bytes] | None:
        """Последняя выдача основания: сама «basis_key» или её перевыпуск «basis_key#r<n>» (то же основание, новая
        версия, `reissue`)."""
        row = self._latest_row(serial_id, basis_key)
        return (_domain(row), row.pdf) if row is not None else None

    def _latest_row(self, serial_id: UUID, basis_key: str) -> ProductionPassportDocumentRow | None:
        return self.session.scalar(select(ProductionPassportDocumentRow).where(
            ProductionPassportDocumentRow.serial_id == serial_id, or_(
                ProductionPassportDocumentRow.basis_key == basis_key,
                ProductionPassportDocumentRow.basis_key.startswith(basis_key + REISSUE, autoescape=True)))
            .order_by(ProductionPassportDocumentRow.version.desc()).limit(1))

    def latest_of(self, serial_id: UUID, basis_key: str) -> PassportDocument | None:
        """`find` без PDF: последняя выдача основания (штампы листа)."""
        row = self._latest_row(serial_id, basis_key)
        return _domain(row) if row is not None else None

    def versions(self, serial_id: UUID) -> list[PassportDocument]:
        """Все выданные редакции паспорта изделия, первая первой (лист регистрации изменений), без PDF."""
        return [_domain(row) for row in self.session.scalars(select(ProductionPassportDocumentRow).where(
            ProductionPassportDocumentRow.serial_id == serial_id).order_by(ProductionPassportDocumentRow.version))]

    def latest_by_serial(self, serial_ids) -> dict[UUID, PassportDocument]:
        """Последняя версия паспорта каждого изделия (для реестра «Паспорта»); без PDF."""
        ids = list(serial_ids)
        if not ids:
            return {}
        result: dict[UUID, PassportDocument] = {}
        for start in range(0, len(ids), 500):
            rows = self.session.scalars(select(ProductionPassportDocumentRow).where(
                ProductionPassportDocumentRow.serial_id.in_(ids[start:start + 500]))
                .order_by(ProductionPassportDocumentRow.serial_id, ProductionPassportDocumentRow.version))
            for row in rows:
                result[row.serial_id] = _domain(row)
        return result

    def issue(self, *, serial_id: UUID, measurement_id: UUID | None, basis_key: str, factory_number: str, file_name: str,
              pdf: bytes, issued_at: datetime, issued_by: str,
              decided_local: datetime | None = None) -> tuple[PassportDocument, bytes]:
        """Положить паспорт в архив; основание уже выдано — вернуть выданный, не новый. `decided_local` — решение ОТК, как
        оно напечатано на листе; None — на листе стоит день выдачи. Параллельная выдача того же
        основания или версии упирается в UNIQUE: IntegrityError — вызывающий читает выданный в новой транзакции (без
        savepoint: pysqlite отпускает savepoint до первой записи как commit)."""
        existing = self.find(serial_id, basis_key)
        if existing is not None:
            return existing
        version = (self.session.scalar(select(func.max(ProductionPassportDocumentRow.version)).where(
            ProductionPassportDocumentRow.serial_id == serial_id)) or 0) + 1
        row = ProductionPassportDocumentRow(
            id=uuid4(), serial_id=serial_id, measurement_id=measurement_id, basis_key=basis_key, version=version,
            factory_number=factory_number, file_name=file_name, pdf=pdf, sha256=hashlib.sha256(pdf).hexdigest(),
            issued_at=issued_at, issued_by=issued_by, decided_local=decided_local)
        self.session.add(row)
        self.session.flush()
        return _domain(row), pdf

    def reissue(self, *, serial_id: UUID, basis_key: str, pdf: bytes, issued_at: datetime,
                issued_by: str) -> tuple[PassportDocument, PassportDocument] | None:
        """Перевыпуск: новая версия по тому же основанию (замеру) с заново построенным PDF; прежние версии остаются.
        (прежняя последняя, новая) или None, если основание ещё не выдавалось. Гонка — IntegrityError (UNIQUE)."""
        last = self.find(serial_id, basis_key)
        if last is None:
            return None
        count = self.session.scalar(select(func.count()).select_from(ProductionPassportDocumentRow).where(
            ProductionPassportDocumentRow.serial_id == serial_id, or_(
                ProductionPassportDocumentRow.basis_key == basis_key,
                ProductionPassportDocumentRow.basis_key.startswith(basis_key + REISSUE, autoescape=True)))) or 0
        previous = last[0]
        newest = self.session.scalar(select(func.max(ProductionPassportDocumentRow.version)).where(
            ProductionPassportDocumentRow.serial_id == serial_id)) or 0   # как `issue`: max по изделию, не по основанию
        row = ProductionPassportDocumentRow(
            id=uuid4(), serial_id=serial_id, measurement_id=previous.measurement_id,
            basis_key=f"{basis_key}{REISSUE}{count + 1}", version=newest + 1,
            factory_number=previous.factory_number, file_name=previous.file_name, pdf=pdf,
            sha256=hashlib.sha256(pdf).hexdigest(), issued_at=issued_at, issued_by=issued_by,
            decided_local=previous.decided_local)      # решение то же — и напечатано с тем же временем
        self.session.add(row)
        self.session.flush()
        return previous, _domain(row)


# --- Паспорт на партию (0236, владелец 03.12.2026) --------------------------------------------------------------------
#
# Задание с «Контролем ОТК» 1 шт. на партию, 1 из N или без проверки получает один паспорт на партию вместо паспортов
# изделий. Строка — задание, основание (`basis_key` «batch:» + отпечаток принятых изделий и вердиктов образцов), версия,
# номер «ПС.<проект>.<КБ>.П<n>» (n закрепляется первой выдачей: наибольший выданный n того же проекта и изделия + 1;
# номер первой выдачи UNIQUE — двух заданий с одним номером не бывает), количество и первый / последний заводской
# номер партии. Как и паспорт изделия: только добавить и прочитать; UPDATE запрещён триггером миграции.
BATCH_FIRST_ISSUE = "version = 1"


_BATCH_SEQ = re.compile(r"\.П(\d+)$")


class ProductionBatchPassportDocumentRow(Base):
    __tablename__ = "production_batch_passport_documents"
    __table_args__ = (
        UniqueConstraint("task_id", "basis_key", name="uq_production_batch_passport_basis"),
        UniqueConstraint("task_id", "version", name="uq_production_batch_passport_version"),
        Index("uq_production_batch_passport_number", "number", unique=True,
              sqlite_where=text(BATCH_FIRST_ISSUE), postgresql_where=text(BATCH_FIRST_ISSUE)),
        CheckConstraint("version >= 1", name="ck_production_batch_passport_version"),
        CheckConstraint("number LIKE 'ПС.%'", name="ck_production_batch_passport_number"),
        CheckConstraint("basis_key LIKE 'batch:_%'", name="ck_production_batch_passport_basis"),
        CheckConstraint("quantity >= 1", name="ck_production_batch_passport_quantity"),
        CheckConstraint("first_factory_number LIKE 'FRX._%' AND last_factory_number LIKE 'FRX._%'",
                        name="ck_production_batch_passport_factory_number"),
        CheckConstraint("length(trim(file_name)) > 0", name="ck_production_batch_passport_file_name"),
        CheckConstraint("length(pdf) BETWEEN 1 AND 20971520", name="ck_production_batch_passport_pdf"),
        CheckConstraint("length(sha256) = 64", name="ck_production_batch_passport_sha256"),
        CheckConstraint("length(trim(issued_by)) > 0", name="ck_production_batch_passport_issued_by"),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    task_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey(
        "production_tasks.id", ondelete="RESTRICT", name="fk_production_batch_passport_task"), nullable=False, index=True)
    number: Mapped[str] = mapped_column(String(160), nullable=False)
    basis_key: Mapped[str] = mapped_column(String(80), nullable=False)
    version: Mapped[int] = mapped_column(Integer(), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer(), nullable=False)
    first_factory_number: Mapped[str] = mapped_column(String(128), nullable=False)
    last_factory_number: Mapped[str] = mapped_column(String(128), nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    pdf: Mapped[bytes] = mapped_column(LargeBinary(), nullable=False, deferred=True)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    issued_local: Mapped[datetime] = mapped_column(DateTime(), nullable=False, default=wall_stamp_of("issued_at"))
    decided_local: Mapped[datetime] = mapped_column(DateTime(), nullable=False, default=wall_stamp_of("issued_at"))
    issued_by: Mapped[str] = mapped_column(String(255), nullable=False)


@dataclass(frozen=True)
class BatchPassportDocument:
    id: UUID
    task_id: UUID
    number: str
    basis_key: str
    version: int
    quantity: int
    first_factory_number: str
    last_factory_number: str
    file_name: str
    sha256: str
    issued_at: datetime
    issued_by: str
    issued_local: datetime
    decided_local: datetime


def _batch(row: ProductionBatchPassportDocumentRow) -> BatchPassportDocument:
    return BatchPassportDocument(
        id=row.id, task_id=row.task_id, number=row.number, basis_key=row.basis_key, version=row.version,
        quantity=row.quantity, first_factory_number=row.first_factory_number,
        last_factory_number=row.last_factory_number, file_name=row.file_name, sha256=row.sha256,
        issued_at=row.issued_at, issued_by=row.issued_by,
        issued_local=row.issued_local, decided_local=row.decided_local)


class SqlAlchemyBatchPassportDocumentRepository:
    """Только добавить и прочитать: выданный паспорт на партию не правится и не удаляется из приложения."""

    def __init__(self, session: Session):
        self.session = session

    def find(self, task_id: UUID, basis_key: str) -> tuple[BatchPassportDocument, bytes] | None:
        """Последняя выдача основания: сама «basis_key» или её перевыпуск «basis_key#r<n>»."""
        row = self.session.scalar(select(ProductionBatchPassportDocumentRow).where(
            ProductionBatchPassportDocumentRow.task_id == task_id, or_(
                ProductionBatchPassportDocumentRow.basis_key == basis_key,
                ProductionBatchPassportDocumentRow.basis_key.startswith(basis_key + REISSUE, autoescape=True)))
            .order_by(ProductionBatchPassportDocumentRow.version.desc()).limit(1))
        return (_batch(row), row.pdf) if row is not None else None

    def versions(self, task_id: UUID) -> list[BatchPassportDocument]:
        return [_batch(row) for row in self.session.scalars(select(ProductionBatchPassportDocumentRow).where(
            ProductionBatchPassportDocumentRow.task_id == task_id).order_by(ProductionBatchPassportDocumentRow.version))]

    def latest_by_task(self, task_ids) -> dict[UUID, BatchPassportDocument]:
        ids = list(task_ids)
        result: dict[UUID, BatchPassportDocument] = {}
        for start in range(0, len(ids), 500):
            for row in self.session.scalars(select(ProductionBatchPassportDocumentRow).where(
                    ProductionBatchPassportDocumentRow.task_id.in_(ids[start:start + 500]))
                    .order_by(ProductionBatchPassportDocumentRow.task_id, ProductionBatchPassportDocumentRow.version)):
                result[row.task_id] = _batch(row)
        return result

    def next_seq(self, project: str, item: str) -> int:
        """n следующего паспорта на партию проекта и изделия: наибольший уже выданный n + 1 (первый — 1). Удалённые или
        ещё не выданные задания номера не сдвигают."""
        from .infrastructure import ProductionTaskRow

        numbers = self.session.scalars(select(ProductionBatchPassportDocumentRow.number).join(
            ProductionTaskRow, ProductionTaskRow.id == ProductionBatchPassportDocumentRow.task_id).where(
            ProductionTaskRow.project == project, ProductionTaskRow.item == item,
            ProductionBatchPassportDocumentRow.version == 1))
        seqs = [int(found.group(1)) for found in (_BATCH_SEQ.search(number) for number in numbers) if found]
        return max(seqs, default=0) + 1

    def issue(self, *, task_id: UUID, number: str, basis_key: str, quantity: int, first_factory_number: str,
              last_factory_number: str, file_name: str, pdf: bytes, issued_at: datetime,
              issued_by: str, decided_local: datetime | None = None) -> tuple[BatchPassportDocument, bytes]:
        """Положить паспорт на партию в архив; основание уже выдано — вернуть выданный. Номер — первой выдачи
        задания (n закрепляется). Гонка — IntegrityError по UNIQUE (основание, версия или номер первой выдачи):
        вызывающий читает выданный заново или берёт следующий номер."""
        existing = self.find(task_id, basis_key)
        if existing is not None:
            return existing
        earlier = self.versions(task_id)
        row = ProductionBatchPassportDocumentRow(
            id=uuid4(), task_id=task_id, number=earlier[0].number if earlier else number, basis_key=basis_key,
            version=(earlier[-1].version if earlier else 0) + 1, quantity=quantity,
            first_factory_number=first_factory_number, last_factory_number=last_factory_number, file_name=file_name,
            pdf=pdf, sha256=hashlib.sha256(pdf).hexdigest(), issued_at=issued_at, issued_by=issued_by,
            decided_local=decided_local)
        self.session.add(row)
        self.session.flush()
        return _batch(row), pdf

    def reissue(self, *, task_id: UUID, basis_key: str, pdf: bytes, issued_at: datetime,
                issued_by: str) -> tuple[BatchPassportDocument, BatchPassportDocument] | None:
        """Перевыпуск паспорта на партию: новая версия по тому же основанию, номер и состав — прежние. (прежняя
        последняя, новая) или None, если основание ещё не выдавалось."""
        last = self.find(task_id, basis_key)
        if last is None:
            return None
        previous = last[0]
        count = len([doc for doc in self.versions(task_id)
                     if doc.basis_key == basis_key or doc.basis_key.startswith(basis_key + REISSUE)])
        row = ProductionBatchPassportDocumentRow(
            id=uuid4(), task_id=task_id, number=previous.number, basis_key=f"{basis_key}{REISSUE}{count + 1}",
            version=max(doc.version for doc in self.versions(task_id)) + 1, quantity=previous.quantity, first_factory_number=previous.first_factory_number,
            last_factory_number=previous.last_factory_number, file_name=previous.file_name, pdf=pdf,
            sha256=hashlib.sha256(pdf).hexdigest(), issued_at=issued_at, issued_by=issued_by,
            decided_local=previous.decided_local)
        self.session.add(row)
        self.session.flush()
        return previous, _batch(row)


@dataclass(frozen=True)
class RegisterItem:
    """Строка реестра «Паспорта»: изделие задания с замером КСВН, принятым ОТК изделием или выданным паспортом (без
    номера задания «ПЗ-…»)."""
    task_id: UUID
    project: str
    item: str
    name: str
    techcard_id: UUID | None
    techcard_revision: int | None
    position: int
    factory_number: str | None
    verdict: str | None          # готовность последнего замера (`vswr.readiness`: pass|fail|border|held); None — не измерено
    measured_at: datetime | None
    document: PassportDocument | None
    measurement_id: UUID | None = None   # id последнего замера (основание паспорта сборки)
    status: str = ""             # состояние изделия («Принято ОТК», «Сдано на ГП», …)
    item_accepted: bool = False  # принято ОТК по изделию (паспорт печатается сразу), коробка может быть ещё не принята
    conceded: bool = False       # допущено решением о несоответствии «Использовать как есть» (паспорт — с № Б-…)
    repeat: bool = False         # последний замер — перемер старой серии «на границе» (`repeat_of`): ждёт контролёра, если и он border
    # Правило свидетеля КСВН (`qc_items.witness_of`): (готовность, неполный ли) своего замера текущей попытки ОТК
    # (`qc_items.stands`) и замера ПЕРВОЙ попытки, когда изделие — образец группы (`qc_items.sample_vswr`), третье —
    # замер есть, но только в другой попытке (`qc_items.Fact`); (None, False, False) — изделие не мерили.
    standing: tuple[str | None, bool, bool] = (None, False, False)
    as_sample: tuple[str | None, bool, bool] = (None, False, False)
    in_box: bool = False         # изделие принято коробкой ОТК (`current_box_id`): «Сдано на ГП» без коробки — не принято ОТК
    by_batch: bool = False       # последняя попытка ОТК — «Принято партией ОТК» (паспорт — на партию принятых партией)


def passport_register(session: Session, project: str | None = None) -> list[RegisterItem]:
    """Изделия заданий, у которых есть замер КСВН, принятое ОТК изделие или выданный паспорт (все позиции таких
    заданий); `project` — один проект. Три запроса без PDF и файлов замеров."""
    from .infrastructure import (
        ProductionQcReviewRow,
        ProductionSerialRow,
        ProductionTaskRow,
        ProductionVswrMeasurementRow,
        box_marks,
    )
    from .qc_items import BY_BATCH, ReviewState, sample_vswr, stands
    from .traceability import DefectDisposition, SerialStatus
    from .vswr import is_incomplete, readiness, valid_now

    measured = select(ProductionSerialRow.task_id).join(
        ProductionVswrMeasurementRow, ProductionVswrMeasurementRow.serial_id == ProductionSerialRow.id)
    archived = select(ProductionSerialRow.task_id).join(
        ProductionPassportDocumentRow, ProductionPassportDocumentRow.serial_id == ProductionSerialRow.id)
    # Только отбор заданий для чтения (все изделия таких заданий): «принято» у изделия решает `otk_accepted_status` по `in_box`.
    accepted = select(ProductionSerialRow.task_id).where(ProductionSerialRow.status.in_(
        (SerialStatus.QC_ACCEPTED.value, SerialStatus.FINISHED_GOODS.value)))
    # Принятое по изделию (паспорт печатается сразу после «Годен»), даже если коробка ещё не принята.
    reviewed = select(ProductionSerialRow.task_id).join(
        ProductionQcReviewRow, ProductionQcReviewRow.serial_id == ProductionSerialRow.id).where(
        or_(ProductionQcReviewRow.state == ReviewState.ACCEPTED.value,
            and_(ProductionQcReviewRow.state == ReviewState.REJECTED.value,
                 ProductionQcReviewRow.disposition == DefectDisposition.USE_AS_IS.value)))
    query = (select(ProductionSerialRow, ProductionTaskRow)
             .join(ProductionTaskRow, ProductionTaskRow.id == ProductionSerialRow.task_id)
             .where(ProductionSerialRow.task_id.in_(measured.union(archived, accepted, reviewed).scalar_subquery()))
             .order_by(ProductionTaskRow.project, ProductionTaskRow.item, ProductionSerialRow.position))
    if project is not None:
        query = query.where(ProductionTaskRow.project == project)
    pairs = session.execute(query).all()
    ids = [serial.id for serial, _task in pairs]
    latest: dict[UUID, tuple[int, str, datetime, bool]] = {}
    latest_id: dict[UUID, UUID] = {}
    facts: dict[UUID, list[SimpleNamespace]] = {}   # замеры изделия (попытка, когда, готовность, неполный ли)
    for start in range(0, len(ids), 500):
        for (serial_id, attempt, verdict, loss, at, measurement_id, manual, meta, repeat_of, top, norm, box_rejects,
             before_rework) in session.execute(select(
                ProductionVswrMeasurementRow.serial_id, ProductionVswrMeasurementRow.attempt,
                ProductionVswrMeasurementRow.verdict, ProductionVswrMeasurementRow.loss_verdict,
                ProductionVswrMeasurementRow.measured_at, ProductionVswrMeasurementRow.id,
                ProductionVswrMeasurementRow.verdict_manual, ProductionVswrMeasurementRow.file_meta,
                ProductionVswrMeasurementRow.repeat_of, ProductionVswrMeasurementRow.max_vswr,
                ProductionVswrMeasurementRow.norm_vswr_max, *box_marks(),
        ).where(ProductionVswrMeasurementRow.serial_id.in_(ids[start:start + 500]))):
            # Готовность — худшее из КСВН и затухания (0226); «held» — «Годно», ждущее подтверждения контролёра.
            ready = readiness(verdict, loss, manual, meta)
            facts.setdefault(serial_id, []).append(SimpleNamespace(
                attempt=attempt, measured_at=at, outcome=ready, incomplete=is_incomplete(verdict, top, norm, manual=manual),
                box_rejects=box_rejects, before_rework=before_rework))
            if serial_id not in latest or attempt > latest[serial_id][0]:
                latest[serial_id] = (attempt, ready, at, repeat_of is not None)
                latest_id[serial_id] = measurement_id
    documents = SqlAlchemyPassportDocumentRepository(session).latest_by_serial(ids)
    last_review: dict[UUID, tuple[int, bool, bool]] = {}
    standing_of: dict[UUID, tuple[datetime | None, bool]] = {}
    by_batch: dict[UUID, bool] = {}
    decisions: dict[UUID, list[SimpleNamespace]] = {}
    for start in range(0, len(ids), 500):
        for serial_id, attempt, state, disposition, opened_at, decided_at, reason in session.execute(select(
                ProductionQcReviewRow.serial_id, ProductionQcReviewRow.attempt, ProductionQcReviewRow.state,
                ProductionQcReviewRow.disposition, ProductionQcReviewRow.opened_at, ProductionQcReviewRow.decided_at,
                ProductionQcReviewRow.reason,
        ).where(ProductionQcReviewRow.serial_id.in_(ids[start:start + 500]))):
            decisions.setdefault(serial_id, []).append(SimpleNamespace(state=state, decided_at=decided_at))
            if serial_id not in last_review or attempt > last_review[serial_id][0]:
                conceded = state == ReviewState.REJECTED.value and disposition == DefectDisposition.USE_AS_IS.value
                last_review[serial_id] = (attempt, state == ReviewState.ACCEPTED.value or conceded, conceded)
                standing_of[serial_id] = (opened_at, state == ReviewState.REWORK.value
                                          or disposition == DefectDisposition.REWORK.value)
                by_batch[serial_id] = state == ReviewState.ACCEPTED.value and str(reason or "").startswith(BY_BATCH)

    def standing(serial_id: UUID) -> SimpleNamespace | None:
        """Свой замер текущей попытки ОТК (`vswr.valid_now`, `qc_items.stands`)."""
        if serial_id not in latest:
            return None
        opened_at, reworked = standing_of.get(serial_id, (None, False))
        attempt = last_review.get(serial_id, (0, False, False))[0]
        last = valid_now(max(facts[serial_id], key=lambda item: item.attempt))
        return last if last is not None and stands(attempt, opened_at, reworked, last.measured_at) else None

    def item(serial, task) -> RegisterItem:
        own = standing(serial.id)
        sample = sample_vswr(decisions.get(serial.id, ()), facts.get(serial.id, ()))
        return RegisterItem(
            task_id=task.id, project=task.project, item=task.item, name=task.name or "", techcard_id=task.techcard_id,
            # Ревизия, по которой ОТК судит задание: «Обновить норму ОТК» (0228) или закреплённая.
            techcard_revision=task.qc_norm_revision if task.qc_norm_revision is not None else task.techcard_revision,
            position=serial.position, factory_number=serial.factory_number,
            verdict=latest[serial.id][1] if serial.id in latest else None,
            measured_at=latest[serial.id][2] if serial.id in latest else None, document=documents.get(serial.id),
            measurement_id=latest_id.get(serial.id),
            status=serial.status, in_box=serial.current_box_id is not None,
            item_accepted=serial.status != SerialStatus.DEFECT.value and last_review.get(serial.id, (0, False, False))[1],
            conceded=serial.status != SerialStatus.DEFECT.value and last_review.get(serial.id, (0, False, False))[2],
            repeat=latest[serial.id][3] if serial.id in latest else False,
            standing=((own.outcome, own.incomplete, False) if own is not None
                      else (None, False, serial.id in facts)),
            as_sample=((sample.outcome, sample.incomplete, False) if sample is not None
                       else (None, False, serial.id in facts)),
            by_batch=by_batch.get(serial.id, False),
        )

    return [item(serial, task) for serial, task in pairs]
